"""Deterministic artifact checks. They prove a file is real and well formed, not that it is good."""
import json, re, csv, zipfile, struct, subprocess
from pathlib import Path
from common import ROOT, safe, sha, path_of

MEDIA_BIN = Path(r'C:\ProgramData\miniconda3\envs\podcast-video\Library\bin')
TEXT_KINDS = {'md', 'text', 'bib', 'csv', 'json'}


def _text(p):
    return p.read_text(encoding='utf-8-sig', errors='replace')


def _duration(p):
    probe = MEDIA_BIN / 'ffprobe.exe'
    if not probe.exists():
        return None
    try:
        out = subprocess.run([str(probe), '-v', 'error', '-show_entries', 'format=duration', '-of', 'json', str(p)],
                             capture_output=True, timeout=60, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        return float(json.loads(out.stdout)['format']['duration'])
    except (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
        return 0.0


def check_file(p, spec):
    """Return a list of problems for one file (empty list = passes)."""
    kind, minimum = spec.get('kind', 'text'), spec.get('min')
    if not p.is_file():
        return ['缺少文件']
    size = p.stat().st_size
    if size == 0:
        return ['文件为空']
    head = p.read_bytes()[:16]
    try:
        if kind in ('md', 'text'):
            n = len(_text(p).strip())
            if minimum and n < minimum:
                return [f'内容过短（{n} 字符，至少 {minimum}）']
            if spec.get('max') and n > spec['max']:
                return [f'内容过长（{n} 字符，最多 {spec["max"]}），请精简，不要拆到其他文件']
        elif kind == 'json':
            data = json.loads(_text(p))
            missing = [k for k in spec.get('keys', []) if not isinstance(data, dict) or k not in data]
            if missing:
                return ['JSON 缺少字段 ' + '、'.join(missing)]
        elif kind == 'csv':
            rows = list(csv.reader(_text(p).splitlines()))
            if len(rows) < 2 or len(rows[0]) < 1:
                return ['CSV 至少需要表头和一行数据']
        elif kind == 'bib':
            n = len(re.findall(r'^\s*@\w+\s*\{', _text(p), re.M))
            if n < (minimum or 1):
                return [f'参考文献条目不足（{n} 条，至少 {minimum}）']
        elif kind == 'docx':
            with zipfile.ZipFile(p) as z:
                if 'word/document.xml' not in z.namelist():
                    return ['不是有效的 DOCX']
        elif kind == 'pdf':
            if not head.startswith(b'%PDF') or size < 1024:
                return ['不是有效的 PDF']
        elif kind == 'png':
            if not head.startswith(b'\x89PNG'):
                return ['不是 PNG 图片']
        elif kind == 'zip':
            with zipfile.ZipFile(p) as z:
                if z.testzip() is not None:
                    return ['ZIP 包损坏']
        elif kind == 'exe':
            if not head.startswith(b'MZ'):
                return ['不是 Windows 可执行文件']
        elif kind == 'wav':
            if not (head.startswith(b'RIFF') and head[8:12] == b'WAVE'):
                return ['不是 WAV 音频']
        elif kind == 'srt':
            if not re.search(r'\d\d:\d\d:\d\d,\d{3}\s*-->\s*\d\d:\d\d:\d\d,\d{3}', _text(p)):
                return ['不是 SRT 字幕']
        elif kind == 'mp4':
            if head[4:8] != b'ftyp':
                return ['不是 MP4 视频']
            d = _duration(p)
            if d is not None and d <= 0.5:
                return ['视频无法解码或时长为 0']
    except (ValueError, zipfile.BadZipFile, OSError, struct.error) as e:
        return [f'无法解析（{type(e).__name__}）']
    return []


SUFFIX_KIND = {'.md': 'md', '.json': 'json', '.csv': 'csv', '.bib': 'bib', '.docx': 'docx', '.pdf': 'pdf',
               '.png': 'png', '.zip': 'zip', '.exe': 'exe', '.wav': 'wav', '.srt': 'srt', '.mp4': 'mp4'}


def check_output(project, run, spec):
    """Check one declared output. Returns (problems, files[{path,sha256,bytes}])."""
    rel = path_of(spec['path'], run)
    target = safe(ROOT / project / rel)
    if spec.get('kind') == 'dir':
        if not target.is_dir():
            return [f'{rel}：缺少目录'], []
        pattern = spec.get('pattern', '*')
        files = sorted(p for p in target.rglob(pattern) if p.is_file())
        problems = []
        if len(files) < spec.get('min', 1):
            problems.append(f'{rel}：{pattern} 文件不足（{len(files)} 个，至少 {spec.get("min", 1)}）')
        for f in files[:200]:
            kind = SUFFIX_KIND.get(f.suffix.lower())
            if kind and kind not in TEXT_KINDS:
                problems += [f'{f.relative_to(ROOT / project).as_posix()}：{x}' for x in check_file(f, {'kind': kind})]
        return problems, [_entry(f) for f in files[:200]]
    problems = check_file(target, spec)
    return [f'{rel}：{x}' for x in problems], ([_entry(target)] if target.is_file() else [])


def _entry(p):
    return dict(path=p.relative_to(ROOT).as_posix(), sha256=sha(p), bytes=p.stat().st_size)


def read_report(project, run, step_id, review=False):
    """Load the step report (work) or verdict (review) the agent was told to write."""
    base = ROOT / project / '10_Quality_Control' / run
    p = safe(base / ('verdicts' if review else 'steps') / f'{step_id}.json')
    if not p.is_file():
        return None, ['未写入' + ('审查结论' if review else '步骤报告') + ' ' + p.relative_to(ROOT / project).as_posix()]
    try:
        data = json.loads(_text(p))
    except ValueError:
        return None, ['步骤报告不是有效 JSON']
    if not isinstance(data, dict):
        return None, ['步骤报告格式无效']
    if review:
        if data.get('verdict') not in ('pass', 'revise'):
            return None, ['审查结论 verdict 必须是 pass 或 revise']
        issues = data.get('issues') or []
        if not isinstance(issues, list):
            return None, ['issues 必须是数组']
    elif data.get('status') not in ('done', 'blocked'):
        return None, ['步骤报告 status 必须是 done 或 blocked']
    return data, []
