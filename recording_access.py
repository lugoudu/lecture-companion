"""Read-only audio discovery and bounded HTTP range streaming. No historical migration."""
import re
import wave
from pathlib import Path
from urllib.parse import urlencode


def duration(path):
    try:
        with wave.open(str(path), 'rb') as wav:
            return wav.getnframes()/wav.getframerate()
    except (OSError, wave.Error, EOFError):
        return 0


def _source_paths(root, session):
    """某个来源会话 stem 对应的录音文件（含分段），沿用目录安全检查。"""
    if not re.fullmatch(r'[0-9-]+', session or ''):
        return []
    directory = (Path(root)/'recordings').resolve()
    candidates = [directory / ('lecture-'+session+'.wav')] + sorted(directory.glob('lecture-'+session+'-part*.wav'))
    return [p for p in candidates
            if p.is_file() and p.resolve().parent == directory]


def available(root, snap):
    return _source_paths(root, snap.get('session_ts', ''))


def enrich(root, snap, archive=None):
    """Add playback hints to an in-memory snapshot only. Old times are estimates."""
    paths = available(root, snap)
    recordings = [{'file': p.name, 'duration': duration(p)} for p in paths]
    snap['recordings'] = recordings
    previous_end = 0
    for line in snap.get('lines', []):
        if 'audio' not in line and len(recordings) == 1:
            try:
                minutes, seconds = line['t'].split(':')
                end = int(minutes)*60+float(seconds)
                limit = recordings[0]['duration']
                start = min(max(0, previous_end-.5), max(0, limit-.1))
                line['audio'] = ([{'file': paths[0].name, 'start': start,
                    'end': min(limit, max(end, start+1)), 'approximate': True}] if limit else [])
                previous_end = end
            except (ValueError, KeyError): pass
        for span in line.get('audio', []):
            # 合并课堂的行来自多个源会话：span 的来源以服务端快照里的
            # source_session 为准（而非请求参数），逐 span 定位各自的原录音。
            span_paths = _source_paths(root, span.get('source_session')) if span.get('source_session') else paths
            if span.get('file') not in {p.name for p in span_paths}: continue
            query = {'recording': span['file']}
            if archive: query['file'] = archive
            span['url'] = '/api/v1/audio?' + urlencode(query)
    for item in recordings:
        query = {'recording': item['file']}
        if archive: query['file'] = archive
        item['url'] = '/api/v1/audio?' + urlencode(query)
    snap.setdefault('notes', [])
    return snap


def serve(handler, root, snap, name):
    # 候选来源 = 本会话时间戳 + 快照内各 span 标注的来源会话（服务端事实）。
    sessions = {snap.get('session_ts', '')}
    for line in snap.get('lines', []):
        for span in line.get('audio', []):
            if span.get('source_session'):
                sessions.add(span['source_session'])
    candidates = [p for session in sorted(sessions) for p in _source_paths(root, session)]
    path = next((p for p in candidates if p.name == name), None)
    if path is None:
        handler.json({'ok': False, 'error': {'code': 'audio_not_found', 'message': '此课堂没有对应的录音文件。'}}, 404)
        return
    with path.open('rb') as stream:
        stream.seek(0, 2); size = stream.tell()
        start, end, code = 0, size-1, 200
        value = handler.headers.get('Range')
        if value:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', value)
            if match and any(match.groups()):
                a, b = match.groups()
                if a:
                    start = int(a); end = min(size-1, int(b)) if b else size-1
                else:
                    start = max(0, size-int(b))
                code = 206
            if not match or not any(match.groups()) or start > end or start >= size:
                handler.send_response(416)
                handler.send_header('Content-Range', 'bytes */'+str(size))
                handler.send_header('Content-Length', '0'); handler.end_headers(); return
        handler.send_response(code)
        handler.send_header('Content-Type', 'audio/wav')
        handler.send_header('Accept-Ranges', 'bytes')
        handler.send_header('Content-Length', str(end-start+1))
        handler.send_header('Cache-Control', 'no-store')
        if code == 206: handler.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        handler.end_headers(); stream.seek(start)
        remaining = end-start+1
        try:
            while remaining:
                block = stream.read(min(65536, remaining))
                if not block: break
                handler.wfile.write(block); remaining -= len(block)
        except (BrokenPipeError, ConnectionResetError): pass
