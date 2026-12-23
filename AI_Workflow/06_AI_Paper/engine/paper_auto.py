"""AI Paper · checks that need no model: plan file, references, download groups, reproduction, numbers in the paper."""
import csv, json, os, re, subprocess, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from common import safe, sha, read_json, write_json, now
import agent_cli as cli

AGENT = {'User-Agent': 'reference-check/1.0'}
DOI = re.compile(r'10\.\d{4,9}/\S+')
WAITS = (0, 2, 5)  # seconds before each try


class Offline(Exception):
    """The reference services cannot be reached; nothing can be said about the references."""


def http_json(url):
    """(status, data). Replaced in the tests."""
    import requests
    r = requests.get(url, headers=AGENT, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


# ---------------------------------------------------------------- small files the engine depends on

def plan_problems(p):
    d, out = read_json(p) or {}, []
    for i, x in enumerate(d.get('decisions') if isinstance(d.get('decisions'), list) else [None]):
        opts = x.get('options') if isinstance(x, dict) else None
        if not (isinstance(x, dict) and x.get('id') and x.get('question') and isinstance(opts, list) and len(opts) > 1 and all(isinstance(o, dict) and o.get('id') and o.get('text') for o in opts)
                and x.get('recommend') in [o['id'] for o in opts]):
            out.append(f'plan.json 的 decisions[{i}] 需要 id、question、至少两个 options（每个含 id 和 text），recommend 必须是其中一个 id')
    ids = [x.get('id') for x in d.get('decisions') or [] if isinstance(x, dict)]
    if len(set(ids)) != len(ids):
        out.append('plan.json 的 decisions 编号重复')
    return out


def parts_of(data, limit):
    """(groups of data that can be processed at the same time, problems)."""
    tasks, files, out, bad = data.get('tasks') or [], data.get('files') or [], [], []
    if not isinstance(tasks, list) or len(tasks) > limit:
        return [], [f'tasks 必须是数组，最多 {limit} 组']
    for i, t in enumerate(tasks):
        ok = isinstance(t, dict) and re.fullmatch(r'[a-z][a-z0-9-]{1,20}', str(t.get('id'))) and t.get('title') and t.get('todo') and isinstance(t.get('paths'), list) and t['paths']
        if not ok or not all(re.match(r'01_Raw_Data/[^/]', str(p)) and '..' not in str(p) for p in t['paths']):
            bad.append(f'tasks[{i}] 需要 id（小写英文短名）、title、todo 和 paths（01_Raw_Data/ 下的目录）')
        else:
            out.append(dict(id=t['id'], title=str(t['title'])[:40], todo=str(t['todo'])[:1500], paths=[str(p).rstrip('/') + '/' for p in t['paths']]))
    if len({t['id'] for t in out}) != len(out):
        bad.append('tasks 的 id 重复')
    seen = [p for t in out for p in t['paths']]
    if any(a != b and a.startswith(b) for a in seen for b in seen) or len(set(seen)) != len(seen):
        bad.append('tasks 之间的 paths 不能重叠')
    return (out if len(out) > 1 else []), bad


def in_part(path, part):
    return any((str(path) + '/').startswith(p) for p in part['paths'])


# ---------------------------------------------------------------- references

def bib_entries(text):
    """{key: {field: value}}, enough of BibTeX for checking."""
    out, heads = {}, list(re.finditer(r'^\s*@(\w+)\s*\{\s*([^,\s]+)\s*,', text, re.M))
    for m, n in zip(heads, [*heads[1:], None]):
        if m.group(1).lower() in ('comment', 'string', 'preamble'):
            continue
        body = text[m.end():n.start() if n else len(text)]
        out[m.group(2)] = {f.group(1).lower(): re.sub(r'[{}]', '', f.group(2) or f.group(3) or '').strip()
                           for f in re.finditer(r'(\w+)\s*=\s*(?:\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}|"([^"]*)"|\d+)', body)}
    return out


def _words(t):
    return set(re.findall(r'[a-z0-9]{3,}', re.sub(r'<[^>]+>|\\[a-z]+', ' ', str(t).lower())))


def _one(doi):
    """{'ok': True/False/None, 'title': …}; None = the services did not answer."""
    for wait in WAITS:
        time.sleep(wait)
        try:
            code, d = http_json('https://doi.org/api/handles/' + doi)
        except Exception:
            continue
        if code == 404 or d.get('responseCode') == 100:
            return dict(ok=False)
        if code == 200 and d.get('responseCode') == 1:
            try:
                code, d = http_json('https://api.crossref.org/works/' + doi)
                return dict(ok=True, title=((d.get('message') or {}).get('title') or [''])[0] if code == 200 else '')
            except Exception:
                return dict(ok=True, title='')
    return dict(ok=None)


def bib_problems(p, cache):
    """(problems, DOIs that could not be checked). Wrong DOIs and DOIs of another paper are certain errors."""
    known, items = read_json(cache, {}) or {}, bib_entries(p.read_text(encoding='utf-8-sig', errors='replace'))
    dois = {k: (m.group(0).rstrip('.,;)') if (m := DOI.search(e.get('doi', '') or e.get('url', ''))) else None) for k, e in items.items()}
    todo = sorted({d for d in dois.values() if d and (known.get(d) or {}).get('ok') is None})
    with ThreadPoolExecutor(6) as pool:
        known.update(zip(todo, pool.map(_one, todo)))
    write_json(cache, known)
    out, unknown = [], []
    for k, e in items.items():
        d = dois[k]
        if not d:
            if not re.match(r'https?://', e.get('url', '')):
                out.append(f'{k}：没有 DOI，也没有网址')
        elif known[d]['ok'] is None:
            unknown.append(d)
        elif known[d]['ok'] is False:
            out.append(f'{k}：DOI {d} 不存在')
        elif known[d].get('title') and (a := _words(e.get('title'))) and len(a & (b := _words(known[d]['title']))) < 0.5 * min(len(a), len(b)):
            out.append(f'{k}：DOI {d} 登记的题目是“{known[d]["title"][:120]}”，与条目不符')
    if todo and len(unknown) == len([d for d in dois.values() if d]):
        raise Offline()
    return out, unknown


# ---------------------------------------------------------------- values in result files

def dig(data, key):
    for k in str(key).split('.'):
        data = data[int(k)] if isinstance(data, list) else data[k]
    return data


def value(base, ref):
    """Number behind one reference: JSON file + dotted key, or CSV file + row + column."""
    p = safe(Path(base) / str(ref['file']))
    if p.suffix.lower() == '.csv':
        with open(p, encoding='utf-8-sig', newline='') as f:
            rows = [r for r in csv.DictReader(f) if all(str(r.get(k)) == str(v) for k, v in (ref.get('row') or {}).items())]
        if len(rows) != 1:
            raise KeyError(f'找到 {len(rows)} 行')
        return float(rows[0][ref['key']])
    return float(dig(json.loads(p.read_text(encoding='utf-8-sig')), ref['key']))


# ---------------------------------------------------------------- reproduction

def reproduce_problems(base, run, p):
    d, out, code = read_json(p) or {}, [], Path(base) / '04_Code' / run
    if not isinstance(d.get('commands'), list) or not d['commands'] or not isinstance(d.get('metrics'), list) or not d['metrics']:
        return ['reproduce.json 需要至少一条命令和一个指标']
    for i, c in enumerate(d['commands']):
        script = str((c or {}).get('script') if isinstance(c, dict) else '')
        if not script.endswith('.py') or '..' in script or not (code / script).is_file() or c.get('python', 'python') not in ('python', 'python_research') or not isinstance(c.get('args', []), list):
            out.append(f'reproduce.json 的 commands[{i}] 无效：script 必须是 04_Code/{run}/ 下存在的 .py 文件，python 只能是 python 或 python_research')
    for i, m in enumerate(d['metrics']):
        try:
            value(Path(base) / '08_Results' / run / 'experiments', m)
            float(m['tolerance'])
        except (KeyError, ValueError, TypeError, IndexError, OSError) as e:
            out.append(f'reproduce.json 的 metrics[{i}] 无法从原结果读取：{type(e).__name__} {str(e)[:80]}')
    return out[:10]


def _state(folder):
    return {p.relative_to(folder).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in folder.rglob('*') if p.is_file() and '__pycache__' not in p.parts}


def reproduce(base, run, minutes, stop):
    """Run the listed commands again with a new output folder and compare. Returns (differences, report text), or None when stopped."""
    base = Path(base)
    d, results, code = read_json(base / f'04_Code/{run}/reproduce.json'), base / f'08_Results/{run}/experiments', base / f'04_Code/{run}'
    work = safe(base / f'12_Logs/{run}/repro/{time.strftime("%m%d-%H%M%S")}')
    out = work / 'out'
    out.mkdir(parents=True, exist_ok=True)
    before, wrong, rows, limit = (_state(results), _state(code)), [], [], time.monotonic() + minutes * 60
    env = dict(cli._env(), AIP_OUT=str(out), MPLBACKEND='Agg', PYTHONDONTWRITEBYTECODE='1')
    for n, c in enumerate(d['commands'], 1):
        exe = cli.toolbox().get(c.get('python', 'python')) or cli.toolbox().get('python')
        args = [exe, str(safe(code / c['script'])), *map(str, c.get('args', []))]
        with open(work / f'{n}.log', 'wb') as log:
            proc = subprocess.Popen(args, cwd=str(base), env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, creationflags=cli.NO_WINDOW)
            while proc.poll() is None:
                if stop() or time.monotonic() > limit:
                    cli._kill(proc)
                    if stop():
                        return None
                    wrong.append(f'第 {n} 条命令超过 {minutes} 分钟')
                    break
                time.sleep(1)
        rows.append(f'- `{c["script"]} {" ".join(map(str, c.get("args", [])))}` 退出码 {proc.poll()}，日志 {(work / f"{n}.log").relative_to(base).as_posix()}')
        if proc.poll():
            tail = (work / f'{n}.log').read_text(encoding='utf-8', errors='replace')[-600:]
            wrong.append(f'命令 {c["script"]} 失败（退出码 {proc.poll()}）：{tail}')
        if wrong:
            break
    table = []
    if not wrong:
        for m in d['metrics']:
            old = value(results, m)
            try:
                new = value(out, m)
                gap = abs(new - old) / (abs(old) or 1) if m.get('relative') else abs(new - old)
                same = gap <= float(m['tolerance'])
            except (KeyError, ValueError, TypeError, IndexError, OSError) as e:
                new, same = f'读不到（{type(e).__name__}）', False
            table.append(f'| {m.get("name", m["key"])} | {old:g} | {new if isinstance(new, str) else format(new, "g")} | {m["tolerance"]}{" 相对" if m.get("relative") else ""} | {"一致" if same else "**不一致**"} |')
            if not same:
                wrong.append(f'{m.get("name", m["key"])}：原结果 {old:g}，重跑 {new}，容差 {m["tolerance"]}')
    for name, old, folder in (('08_Results 中的原结果', before[0], results), ('04_Code 中的代码', before[1], code)):
        if _state(folder) != old:
            wrong.append(f'重跑时改动了 {name}；脚本只能写入 AIP_OUT 指定的目录')
    text = '\n'.join([f'# 程序自动复现', '', f'- 时间：{now()}', f'- 新输出目录：{out.relative_to(base).as_posix()}', *rows, '', '| 指标 | 原结果 | 重跑 | 容差 | 结论 |', '|---|---|---|---|---|', *table,
                      '', f'**结论**：{"全部一致" if not wrong else "有差异"}', *(f'- {w}' for w in wrong), str(d.get('note') or '')])
    return wrong, text


# ---------------------------------------------------------------- the paper

CITE = re.compile(r'\[(-?@[^\]]+)\]')


def cited(text):
    return {k for m in CITE.finditer(text) for k in re.findall(r'@([\w:./+-]*\w)', m.group(1))}


def section(text, names):
    """Text of the sections whose heading contains one of the names, with their subsections."""
    out, level = [], None
    for line in text.splitlines():
        m = re.match(r'(#+)\s*(.+)', line)
        if m:
            if level and len(m.group(1)) <= level:
                level = None
            if not level and re.search(names, m.group(2), re.I):
                level = len(m.group(1))
        elif level:
            out.append(line)
    return '\n'.join(out)


def matches(text, real):
    """Does the printed number equal the real one at the printed precision?"""
    t = re.sub(r'[,\s%]', '', text.replace('−', '-').replace('–', '-'))
    m = re.search(r'-?\d+(?:\.(\d+))?', t)
    return bool(m) and abs(float(m.group(0)) - real) <= 0.5000001 * 10 ** -len(m.group(1) or '')


def factcheck(base, run):
    """(issues, notes, report text) for the manuscript."""
    folder = Path(base) / f'09_Documents/{run}/manuscript'
    text = (folder / 'manuscript.md').read_text(encoding='utf-8-sig', errors='replace')
    issues, notes = [], []
    keys, have = cited(text), bib_entries((folder / 'references.bib').read_text(encoding='utf-8-sig', errors='replace'))
    if not keys:
        issues.append('正文没有 [@引用键] 形式的引用')
    issues += [f'正文引用了 {k}，references.bib 中没有' for k in sorted(keys - set(have))]
    if spare := sorted(set(have) - keys):
        issues.append('references.bib 中有未引用的条目：' + '、'.join(spare[:15]))
    bad, unknown = bib_problems(folder / 'references.bib', Path(base) / f'10_Quality_Control/{run}/doi_cache.json')
    issues += bad
    if unknown:
        notes.append('暂时无法核验的 DOI：' + '、'.join(unknown[:10]))
    listed, right = json.loads((folder / 'numbers.json').read_text(encoding='utf-8-sig')), 0
    listed = listed if isinstance(listed, list) else listed.get('numbers') or []
    for i, n in enumerate(listed):
        try:
            shown, real = str(n['text']), value(base, n) * float(n.get('scale') or 1)
            if shown not in text:
                issues.append(f'numbers.json[{i}] 的“{shown}”不在正文中')
            elif not matches(shown, real):
                issues.append(f'正文写 {shown}，结果文件 {n["file"]} 的 {n["key"]} 是 {real:g}')
            else:
                right += 1
        except (KeyError, ValueError, TypeError, IndexError, OSError) as e:
            issues.append(f'numbers.json[{i}] 无法核对：{type(e).__name__} {str(e)[:100]}')
    known = {x for n in listed if isinstance(n, dict) for x in re.findall(r'\d+\.\d+', str(n.get('text')))}
    body = CITE.sub(' ', section(text, r'abstract|results'))
    body = re.sub(r'\(https?:[^)]*\)|(?:table|figure|fig\.|section|eq\.|version|v)\s*\d+(?:\.\d+)+', ' ', body, flags=re.I)
    if missing := list(dict.fromkeys(x for x in re.findall(r'(?<![\w./-])\d+\.\d+(?!\d|\.\d)', body) if x not in known)):
        issues.append(f'摘要和结果中有 {len(missing)} 个小数没有写进 numbers.json：' + '、'.join(missing[:25]))
    for ref in re.findall(r'!\[[^\]]*\]\(([^)\s]+)', text):
        if not re.match(r'https?:', ref) and not any((b / ref).is_file() for b in (folder, Path(base))):
            issues.append(f'图片不存在：{ref}')
    report = '\n'.join(['# 程序核对：引文和数字', '', f'- 时间：{now()}', f'- 正文引用 {len(keys)} 条，文献库 {len(have)} 条', f'- 与结果文件一致的数字 {right}/{len(listed)}', '',
                        '## 需要修改' if issues else '**结论**：没有发现问题', *(f'- {x}' for x in issues), *(['', '## 说明', *(f'- {x}' for x in notes)] if notes else [])])
    return issues, notes, report
