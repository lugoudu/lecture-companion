"""Cloud tutor configuration and bounded, source-aware learning prompts."""
import json
import os
import socket
import threading
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

DEFAULTS = {
    'glm': {'base_url': 'https://open.bigmodel.cn/api/coding/paas/v4', 'model': 'glm-5.3'},
    'deepseek': {'base_url': 'https://api.deepseek.com', 'model': 'deepseek-flash'},
}
CONFIG_LOCK = threading.RLock()


def read_config(base):
    p = Path(base) / 'config.json'
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}


def profiles(cfg):
    result = {k: dict(v) for k, v in DEFAULTS.items()}
    old = cfg.get('llm', {})
    # Preserve the legacy endpoint, model and key exactly; no silent billing change.
    if old:
        result['glm'].update({k: v for k, v in old.items() if k in ('base_url', 'model', 'api_key')})
    for name in result:
        result[name].update(cfg.get('llm_profiles', {}).get(name, {}))
    return result


def select_llm(cfg, disabled=False):
    if disabled:
        return None
    provider = cfg.get('llm_provider', 'glm')
    p = profiles(cfg).get(provider, profiles(cfg)['glm'])
    key = p.get('api_key') or (os.getenv('DEEPSEEK_API_KEY') if provider == 'deepseek' else
          os.getenv('GLM_API_KEY') or os.getenv('ZHIPUAI_API_KEY'))
    base = p['base_url']
    if not key and provider == 'glm' and os.getenv('OPENAI_API_KEY'):
        key = os.environ['OPENAI_API_KEY']
        base = os.getenv('LLM_BASE_URL', 'https://api.openai.com/v1')
    return {'key': key, 'base': base, 'model': p['model'], 'provider': provider} if key else None


def public_config(cfg):
    ps = profiles(cfg)
    for name, p in ps.items():
        temp = dict(cfg, llm_provider=name)
        p['has_key'] = bool(select_llm(temp))
        p.pop('api_key', None)
    return {'provider': cfg.get('llm_provider', 'glm'), 'profiles': ps}


def candidate_config(cfg, body):
    provider = body.get('provider', 'glm')
    if provider not in DEFAULTS:
        raise ValueError('请选择 GLM 或 DeepSeek')
    result = json.loads(json.dumps(cfg))
    p = profiles(cfg)[provider]
    for key in ('base_url', 'model'):
        if key in body:
            value = str(body[key]).strip()
            if not value:
                raise ValueError('接口地址和模型名称不能为空')
            p[key] = value
    parsed = urlparse(p['base_url'])
    if parsed.scheme not in ('http', 'https') or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError('请输入有效的 HTTP(S) 接口地址')
    if body.get('api_key', '').strip():
        p['api_key'] = body['api_key'].strip()
    result.setdefault('llm_profiles', {})[provider] = p
    result['llm_provider'] = provider
    if provider == 'glm':
        result['llm'] = dict(p)  # Keep older launchers/config tools compatible.
    return result


def save_config(base, cfg):
    p = Path(base) / 'config.json'
    tmp = p.with_suffix('.json.tmp')
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.chmod(0o600)
    tmp.replace(p)


def friendly_error(exc):
    if isinstance(exc, urllib.error.HTTPError):
        code = exc.code
        try:
            payload = exc.read(4096).decode('utf-8', errors='replace').lower()
        except Exception:
            payload = ''
        if code == 402 or '1113' in payload or 'insufficient' in payload or '余额' in payload:
            return '额度或余额不足，请检查当前接口对应的套餐或账户。'
        return {401: 'API Key 无效或已失效，请检查密钥。', 403: '当前账户无权使用此接口或模型。',
                404: '接口地址或模型不存在，请检查设置。', 429: '请求过于频繁或额度已达上限，请稍后重试。',
                400: '接口拒绝了请求，请检查模型名称与接口兼容性。'}.get(code, '模型服务暂不可用（HTTP %s），请稍后重试。' % code)
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return '请求超时，请检查网络或稍后重试。'
    if isinstance(exc, urllib.error.URLError):
        return '无法连接模型服务，请检查网络与接口地址。'
    return '模型响应无法读取，请稍后重试。'


def post(llm, messages, temperature=0.3, extra=None):
    if not llm:
        raise ValueError('请先在设置中配置 AI 助教。')
    payload = {'model': llm['model'], 'messages': messages,
               'temperature': temperature, 'max_tokens': 4096}
    if extra:
        payload.update(extra)
    data = json.dumps(payload).encode()
    req = urllib.request.Request(llm['base'].rstrip('/') + '/chat/completions', data=data,
          headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + llm['key']})
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            value = json.loads(response.read())['choices'][0]['message']['content']
        if not isinstance(value, str) or not value.strip():
            raise ValueError('empty response')
        return value
    except Exception as exc:
        raise RuntimeError(friendly_error(exc)) from None


def chunks(lines, limit=10000):
    block = ''
    for line in lines:
        text = '[%s] %s\n' % (line.get('t', ''), line['text'])
        # Split unusually long individual segments too, without dropping the tail.
        for start in range(0, len(text), limit):
            part = text[start:start + limit]
            if len(block) + len(part) > limit and block:
                yield block
                block = ''
            block += part
    if block:
        yield block


def summarize(llm, lines, reviews, call=post):
    if not lines:
        return '本节暂无转写。已标记的疑问仍保留在复习清单中。'
    pieces = list(chunks(lines))
    summaries = []
    for i, piece in enumerate(pieces):
        summaries.append(call(llm, [{'role': 'system', 'content':
            '你是高级机器学习课程助教。根据转写整理这一段的主题、关键推理与待核实术语，保留时间标记。'
            '转写可能误听；不把猜测当作老师原话，不编造课件或来源。用中文简洁整理，最多800字。'},
            {'role': 'user', 'content': piece}]))
    # Hierarchical reduction prevents very long lectures overflowing the final call.
    while sum(map(len, summaries)) > 14000:
        groups = list(chunks([{'text': s, 't': ''} for s in summaries], 10000))
        summaries = [call(llm, [{'role': 'user', 'content':
            '将这些课堂摘要合并为不超过600字，保留不同主题、时间标记和不确定项：\n' + g}])[:3000] for g in groups]
    doubts = '\n'.join('%s %s' % (r['t'], r['title']) for r in reviews)
    return call(llm, [{'role': 'system', 'content':
        '请生成课后复习笔记：本讲主线、关键概念之间的关系、个人疑问回应、待复习清单。'
        '用清楚的中文及Markdown；必要时解释公式符号。标明原文时间。区分课堂内容与补充解释，'
        '不确定的转写列为待核实，不编造课件页码。不省略后半节主题。'},
        {'role': 'user', 'content': '\n\n'.join(summaries) + '\n个人疑问：\n' + doubts[:4000]}])
