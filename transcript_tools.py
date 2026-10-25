"""Live transcript edits; historical records are never modified by these operations."""
import copy
from datetime import datetime
import uuid

PATHS = ('/line/update', '/line/merge', '/line/undo', '/note', '/note/update', '/note/delete')

# 单段文本（转写行/笔记）的真实契约是字符数；companion 的请求体字节墙由此推导。
MAX_TEXT_CHARS = 30000

class EditError(ValueError):
    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code, self.status = code, status

def text_value(body, name='text', empty_code='empty_text'):
    value = body.get(name)
    if not isinstance(value, str) or not value.strip():
        raise EditError(empty_code, '内容不能为空。')
    if len(value) > MAX_TEXT_CHARS:
        raise EditError('text_too_long', '单段内容不能超过 %d 字。' % MAX_TEXT_CHARS)
    return value.strip()

def history(line, now):
    line.setdefault('first_pass_text', line['text'])
    line['revisions'] = (line.get('revisions', []) + [{'text': line['text'], 'at': now}])[-10:]

def action(c, path, body):
    with c.BEGIN_LOCK:
        if c.STOP['flag']:
            raise EditError('lesson_closed', '课堂已结束，历史记录仅供查看。', 409)
        if body.get('session_id', c.SESSION_ID) != c.SESSION_ID:
            raise EditError('lesson_closed', '课堂已切换，请重新打开内容。', 409)
        with c.STATE.lock:
            d = c.STATE.d
            now = datetime.now().isoformat(timespec='seconds')
            def get_line(ident):
                if type(ident) is not int or ident < 1:
                    raise EditError('invalid_line_id', '段落编号无效。')
                line = next((l for l in d['lines'] if l['id'] == ident), None)
                if line is None:
                    raise EditError('line_not_found', '段落不存在。', 404)
                return line
            notes = d.setdefault('notes', [])
            cancel = []
            if path.startswith('/line/'):
                if path == '/line/merge':
                    ids = body.get('line_ids')
                    if not isinstance(ids, list) or len(ids) != 2:
                        raise EditError('not_adjacent', '请选择相邻的两段。', 409)
                    a, b = [get_line(i) for i in ids]
                    if b['id'] != a['id']+1 or d['lines'].index(b) != d['lines'].index(a)+1:
                        raise EditError('not_adjacent', '只允许合并编号连续的相邻两段。', 409)
                    if a.get('provisional') or b.get('provisional'):
                        raise EditError('line_provisional', '请等待句末校正完成后再合并。', 409)
                    overlap = next((n for n in range(min(len(a['text']), len(b['text'])), 3, -1)
                                    if a['text'][-n:] == b['text'][:n]), 0)
                    # 合并产物受同一单段上限约束；在改动状态前拒绝，避免半截合并。
                    if len(a['text']) + len(b['text']) - overlap > MAX_TEXT_CHARS:
                        raise EditError('text_too_long',
                                        '合并后超过 %d 字上限，请先缩短再合并，或保持分段。' % MAX_TEXT_CHARS)
                    history(a, now)
                    a['text'] += b['text'][overlap:]
                    a['audio'] = a.get('audio', []) + b.get('audio', [])
                    d['lines'].remove(b)
                    for collection in ('cards', 'reviews', 'notes'):
                        for item in d.get(collection, []):
                            if item.get('line_id') == b['id']:
                                item['line_id'] = a['id']
                            for ref in item.get('occurrences', []):
                                if ref.get('line_id') == b['id']:
                                    ref['line_id'] = a['id']; ref['t'] = a['t']
                    d.setdefault('removed_lines', []).append({'id': b['id'], 'revision': d['revision']+1})
                    line = a
                    result = {'line': line, 'removed_lines': [b['id']]}
                    cancel = ids
                else:
                    line = get_line(body.get('line_id'))
                    if path == '/line/undo':
                        if not line.get('revisions'):
                            raise EditError('nothing_to_undo', '没有可撤销的手动修改。', 409)
                        line['text'] = line['revisions'].pop()['text']
                    else:
                        value = text_value(body)
                        if 'lock' in body and type(body['lock']) is not bool:
                            raise EditError('invalid_lock', 'lock 必须为布尔值。')
                        history(line, now)
                        line['text'] = value
                    result = {'line': line}
                    cancel = [line['id']]
                locked = body.get('lock', True) if path == '/line/update' else True
                line.update(locked=locked, edited_at=now if locked else None, provisional=False,
                            line_revision=d['revision']+1)
                if not locked: cancel = []
                for review in d['reviews']:
                    if review.get('line_id') == line['id']:
                        review['context'] = line['text']
                        review['background'] = '\n'.join([l['text'] for l in d['lines'] if l['id'] <= line['id']][-3:])
                        review['pending_line'] = False
            else:
                # Spec: notes are written while transcription is paused.
                if not c.PAUSE['flag']:
                    raise EditError('pause_required', '请先暂停转写，再整理课堂笔记。', 409)
                if path == '/note':
                    value = text_value(body, empty_code='empty_note')
                    line_id = body.get('line_id')
                    if line_id is not None: get_line(line_id)
                    if body.get('position', 'after') != 'after':
                        raise EditError('invalid_position', '笔记仅支持添加在段落之后。')
                    note = {'id': 'n_'+uuid.uuid4().hex, 'line_id': line_id, 'text': value,
                            'created_at': now, 'updated_at': now}
                    notes.append(note)
                    result = {'note': note}
                else:
                    note = next((n for n in notes if n['id'] == body.get('id')), None)
                    if note is None: raise EditError('note_not_found', '笔记不存在。', 404)
                    if path == '/note/delete':
                        notes.remove(note); result = {'removed': True}
                    else:
                        note.update(text=text_value(body, empty_code='empty_note'), updated_at=now)
                        result = {'note': note}
            d['revision'] += 1
            result = copy.deepcopy(result)
        refiner = getattr(c, 'REFINEMENT_QUEUE', None)
        if refiner:
            for ident in cancel: refiner.cancel(ident)
        # Update pending learning input, without treating manual edits as new ASR terms.
        if path.startswith('/line/'):
            with c.PENDING_LOCK:
                c.PENDING['parts'] = [part for part in c.PENDING['parts'] if part['id'] not in cancel]
                c.PENDING['chars'] = sum(len(part['text']) for part in c.PENDING['parts'])
        c.persist_session(strict=True)
        if path.startswith('/line/'): c.persist_transcript(strict=True)
        return result
