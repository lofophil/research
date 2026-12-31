"""AI Paper · engine and command line.

The steps in config/paper.json form a graph. Every step whose inputs are finished starts at once, so roles work side by
side; each step writes only its own files. Two decisions are Phil's: the plan (H1) and the finished paper (H2). A step that
needs him in between waits alone while the others go on.

    python paper.py new "研究问题" [--project 01_Research/05_C_Factor]
    python paper.py run <run_id>          # normally started in the background by the workbench
    python paper.py status <run_id>
    python paper.py kick                  # start what is waiting
    python paper.py daily                 # once a day: website, repository, publishing results
    python paper.py takeover <run_id>     # bring a research run of the former platform here, after its present step
    python paper.py validate
On another computer, without the window (see INSTALL.md in the public repository):
    python paper.py setup [--language en] [--research-python PATH] [--project "Name"]
    python paper.py show <run_id>         # what waits for a decision, and which files to read
    python paper.py approve <run_id> H1 [--choose D1=A D2=B] [--note "..."]
    python paper.py reject <run_id> H1 --note "..." [--restart plan]
    python paper.py comment <run_id> --note "..." [--restart data]
    python paper.py decide <run_id> <step> --note "..."
    python paper.py retry <run_id> <step>
    python paper.py skip-data <run_id> <item>
"""
import sys, os, re, json, time, copy, shutil, threading, subprocess, argparse, msvcrt, hashlib, uuid
from pathlib import Path
from datetime import datetime, timedelta
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / '00_Platform/06_Python_Workers')]  # python -I adds no folders
from common import (ROOT, RUNS, PAPER, PAPER_RUNS, PROJECT_DIRS, now, safe, write_json, read_json, file_lock, registry, path_of, projects, settings,
                    run_path, load_run, edit_run, append_usage, role_choice, cross_policy, product_dir, paper, paper_steps)
import common, checks, downloader, paper_auto
import agent_cli as cli
import pipeline as base  # helpers of the shared platform; its scheduler is not used here

FINAL = ('ACCEPTED', 'CANCELLED')
REPORT = '10_Quality_Control/{run}/'
TICK = 2.0
RETRY = {'throttle', 'unavailable', 'network', 'timeout', 'unknown'}  # try again without Phil
JOBS = {'make': '', 'diagnosis': '诊断', 'answer': '读取你的意见'}
event, label = base.event, base.label


# ---------------------------------------------------------------- the graph

def requires(step):
    return list(dict.fromkeys(step['inputs'] + step['reviews']))


def by_id(s, cfg=None):
    return {x['id']: x for x in paper_steps(s, cfg)}


def below(steps, start):
    """The given steps and everything that uses their results."""
    out = set(start)
    for x in steps.values():  # listed in working order
        if out & set(requires(x)):
            out.add(x['id'])
    return out


def above(steps, sid):
    out, todo = set(), [sid]
    while todo:
        for r in requires(steps[todo.pop()]):
            if r not in out:
                out.add(r)
                todo.append(r)
    return out


def makers(steps, sid):
    """Steps that may be redone to repair this one: itself and the work it rests on, but nothing before H1 once that is approved."""
    up = above(steps, sid) | {sid}
    early = {x for x in steps if steps[x]['phase'] == 1} if steps[sid]['phase'] > 1 else set()
    return [x for x in steps if x in up and x not in early and steps[x]['kind'] == 'work']


def rework_of(steps, step):
    parts = [x for x in steps if steps[x].get('part')] if 'data' in step['rework'] else []
    return parts + step['rework']


def validate(cfg=None):
    cfg = cfg or paper()
    steps = by_id(dict(parts=[dict(id='a', title='A', paths=['01_Raw_Data/a/'], todo='x'), dict(id='b', title='B', paths=['01_Raw_Data/b/'], todo='x')]), cfg)
    roles, seen = {r['id'] for r in cfg['roles']}, set()
    for x in steps.values():
        if any(r not in seen for r in requires(x)):
            raise ValueError(f'{x["id"]} 引用了不存在或位于其后的步骤')
        if x['kind'] in ('work', 'review') and x['role'] not in roles:
            raise ValueError(f'{x["id"]} 的角色未登记')
        seen.add(x['id'])
    if [x['gate'] for x in steps.values() if x['kind'] == 'gate'] != ['H1', 'H2']:
        raise ValueError('必须且只能有 H1、H2 两个人工关卡')
    paths = [o['path'] for x in steps.values() if x['id'] != 'data' for o in x['outputs']]  # data lists the folders its parts write into
    if len(set(paths)) != len(paths):
        raise ValueError('两个步骤写同一个文件')
    return True


# ---------------------------------------------------------------- creating, starting, resetting

def say(s, sid, who, text):
    s['feedback'].setdefault(sid, []).append({'from': who, 'text': str(text)[:4000], 'time': now()})
    del s['feedback'][sid][:-8]


def fresh(old=None):
    old = old or {}
    prev = {k: old[k] for k in ('provider', 'model', 'summary', 'ended', 'verdict', 'outputs', 'basis') if k in old}
    if old.get('status') == 'done':
        prev['done'] = True
    return dict(status='pending', attempts=0, calls=old.get('calls', 0), **({'previous': prev or old.get('previous')} if prev or old.get('previous') else {}))


def reset(s, start, keep_rounds=None):
    """Redo these steps and what follows from them. Agents still working on one of them are stopped (their token is gone)."""
    steps = by_id(s)
    gone = below(steps, start)
    if 'sources' in gone:
        for p in s.pop('parts', None) or []:
            s['steps'].pop('data-' + p['id'], None)
    if {'sources', 'download'} & gone:
        s.pop('fetched', None)
    for sid in gone:
        if sid not in s['steps']:
            continue
        s['steps'][sid] = fresh(s['steps'][sid])
        if steps[sid]['kind'] == 'gate':
            s['gates'].pop(steps[sid]['gate'], None)
        if steps[sid].get('group') not in (None, keep_rounds):
            s['rounds'].pop(steps[sid]['group'], None)
    s['open_issues'] = [i for i in s['open_issues'] if i.get('step') not in gone]
    return gone


def other_next(s, sid):
    """A corrected version is made by the other platform if possible, unless this role does without cross-validation."""
    step = by_id(s)[sid]
    role = role_of(step['role'])
    rec = s['steps'][sid]
    last = (rec.get('previous') or {}).get('provider') or rec.get('provider')
    if last in cli.PROVIDERS and cross_policy(settings(), role, last) != 'off':
        rec['next'] = cli.peer(last)


def role_of(rid, cfg=None):
    return next(r for r in (cfg or paper())['roles'] if r['id'] == rid)


def papers():
    PAPER_RUNS.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted(PAPER_RUNS.glob('R-*.json'), reverse=True):
        try:
            out.append(json.loads(p.read_text(encoding='utf-8')))
        except (ValueError, OSError):
            continue
    return out


def new_run(direction, project=None):
    direction = str(direction).strip()
    if not 4 <= len(direction) <= 3000:
        raise ValueError('请用 4–3000 字写清研究问题')
    known = {p['id']: p['name'] for p in projects()['R']}
    project = project or next(iter(known))
    if project not in known:
        raise ValueError('项目不属于科研论文')
    for d in PROJECT_DIRS:
        (safe(ROOT / project) / d).mkdir(parents=True, exist_ok=True)
    PAPER_RUNS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    rid, n = 'R-' + stamp, 1
    while (PAPER_RUNS / f'{rid}.json').exists() or (RUNS / f'{rid}.json').exists():
        n += 1
        rid = f'R-{stamp}-{n}'
    s = blank(rid, project, known[project], direction)
    event(s, '已创建任务')
    write_json(PAPER_RUNS / f'{rid}.json', s)
    return s


def blank(rid, project, name, direction):
    s = dict(id=rid, flow='paper', line='R', line_name='AI Paper', project=project, project_name=name, direction=direction, created=now(), updated=now(), status='QUEUED',
             steps={}, rounds={}, feedback={}, gates={}, decisions=[], open_issues=[], diagnosed={}, diagnosis={}, limited={}, limited_until={}, history=[],
             usage=dict(calls=0, claude=0, codex=0, seconds=0, tokens=0), usage_log=[], runner={}, version=paper()['version'])
    s['steps'] = {x: fresh() for x in by_id(s)}
    return s


def spawn(*args):
    if os.environ.get('AIWF_NOSPAWN'):
        return False
    flags = 0x00000008 | 0x00000200 | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    subprocess.Popen([base.PYTHON, '-I', '-B', str(Path(__file__).resolve()), *args], cwd=str(ROOT), creationflags=flags, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True


def beating(s):
    hb = (s.get('runner') or {}).get('heartbeat')
    return bool(hb) and datetime.now().astimezone() - datetime.fromisoformat(hb) < timedelta(seconds=base.STALE)


def kick():
    """Start queued papers, and go on with the ones whose process has ended while there was still work (for example after a restart of the computer)."""
    for s in moving():  # the process that waits for the last step may have ended with the computer
        try:
            with file_lock(PAPER_RUNS / f'{s["id"]}.takeover', timeout=0):
                pass
            spawn('takeover', s['id'])
        except TimeoutError:
            pass
    runs, started = papers(), []
    busy = [r for r in runs if beating(r) and r['status'] not in FINAL]
    for r in sorted(runs, key=lambda r: r['created']):
        stopped = r['status'] == 'RUNNING' or r['status'] == 'PAUSED' and not r.get('paused') and (r.get('resume_at') or r.get('need'))
        if beating(r) or not (r['status'] == 'QUEUED' or stopped):
            continue
        if stopped and (r.get('revived') or 0) >= 3:  # keeps dying: leave it for Phil
            continue
        if len(busy) < paper()['limits']['runs'] and spawn('run', r['id']):
            if stopped:
                with edit_run(r['id']) as s:
                    s['revived'] = (s.get('revived') or 0) + 1
            started.append(r['id'])
            busy.append(r)
    return started


# ---------------------------------------------------------------- who does it

def reviewer(s, step, st):
    """(platform, must be this one). Codex work is always judged by Claude Code; otherwise the platform that did not make it."""
    mine = role_choice(st, role_of('R6'))[0]
    made = {s['steps'].get(x, {}).get('provider') for x in step['reviews']}
    return mine or ('claude' if 'codex' in made else 'codex'), bool(mine) or 'codex' in made


def wish(s, step, st, job='make'):
    """(role, platform, model or None = strongest, must be this platform)."""
    rec = s['steps'].get(step['id'], {})
    if job != 'make':
        role, last = role_of('R6'), rec.get('provider')
        mine, model = role_choice(st, role)
        if job == 'judge':
            p, strict = reviewer(s, step, st)
            return role, p, model if p == mine else None, strict
        return role, mine or (cli.peer(last) if last in cli.PROVIDERS and job == 'diagnosis' else 'claude'), model, bool(mine)
    role = role_of(step['role'])
    mine, model = role_choice(st, role)
    if step['kind'] == 'review':
        p, strict = reviewer(s, step, st)
    else:
        usual = mine or role['executor']
        p, strict = rec.get('next') or usual, cross_policy(st, role, usual) == 'off' or not rec.get('next') and not st.get('switch')
    return role, p, model if p == mine else None, strict


def dry(s, p):
    """This platform has no quota at the moment. Without a stated reset time it is tried again after half an hour."""
    until, since = s['limited_until'].get(p), s['limited'].get(p)
    t = datetime.now().astimezone()
    return t < datetime.fromisoformat(until) if until else bool(since) and t - datetime.fromisoformat(since) < timedelta(minutes=base.RETRY_MINUTES)


def choose(s, step, st, job='make'):
    """Platform for the next call. Raises Limit when it has to wait for quota and Paused when only Phil can help."""
    role, p, model, strict = wish(s, step, st, job)
    free = lambda x: bool(st.get(x)) and not dry(s, x)
    if free(p):
        return role, p, model
    if not strict and free(cli.peer(p)):
        return role, cli.peer(p), None
    usable = [x for x in ([p] if strict else [p, cli.peer(p)]) if st.get(x)]
    if not usable:
        raise cli.Paused(f'「{step["title"]}」需要 {label(p)}，该平台已停用。请在「设置」启用，或在「角色」改选模型')
    until = [s['limited_until'].get(x) for x in usable]
    raise cli.Limit('、'.join(map(label, usable)) + ' 额度用尽', min(datetime.fromisoformat(t) for t in until) if all(until) else None)


# ---------------------------------------------------------------- prompts

def outputs_text(s, step):
    old = (s.get('legacy') or {}).get(step['id'])
    paths = old if old is not None else [path_of(o['path'], s['id']) for o in step['outputs']]
    return '\n'.join('  - ' + p for p in paths) or '  - （无文件）'


ENGLISH = ('# Language\nThe person who decides (called Phil in these instructions) reads English. Write every file, report, summary, question, option and plan in English, also where the task '
           'asks for Chinese; keep the required structure, numbering, file names, JSON field names and the values done, blocked, pass, revise, blocker, major and minor. Where a length is given in Chinese characters, '
           'write about half as many English words. '
           'Only a page that is asked for in Chinese next to an English one stays Chinese.')


def header(s, role, cfg):
    fill = lambda t: t.replace('{run}', s['id']).replace('{processes}', str(cfg['limits']['processes']))
    return [f'# 你的角色\n你是「{role["name"]}」（{role["id"]} · {role["en"]}），AI Paper 科研论文工作流中的一名智能体。\n使命：{role["mission"]}',
            '职责：\n' + '\n'.join('- ' + d for d in role['duties']) + '\n禁止：\n' + '\n'.join('- ' + d for d in role['forbidden']),
            '# 规则\n' + '\n'.join('- ' + fill(r) for r in cfg['rules']),
            *([ENGLISH] if settings().get('language') == 'en' else []),
            f'# 任务\n- 编号：{s["id"]}\n- 当前工作目录就是项目目录：{s["project"]}（{s["project_name"]}），所有路径相对此目录\n- Phil 的研究问题：\n{s["direction"]}\n- 最终成品：{cfg["product"]}'] \
        + base.references_text(s) + base.decisions_text(s)


def tools():
    return '# 本机工具（只用已安装的；不要安装系统软件）\n' + cli.toolbox_text()


def make_prompt(s, step, role, cfg, st):
    run, steps, rec = s['id'], by_id(s, cfg), s['steps'][step['id']]
    lines = header(s, role, cfg) + [f'# 本步骤：{step["title"]}（{step["id"]}）']
    if rec.get('next') or s['feedback'].get(step['id']):
        lines.append('**这是修改稿。** 先读原路径上已有的内容和下面的意见，保留可用的部分，在原路径上改好，并在报告中逐条说明改了什么。')
    lines.append(path_of(step['task'], run))
    if any(o.get('check') == 'downloads' for o in step['outputs']) or step['id'] == 'check_data':
        lines.append(downloader.prompt_text())
    if step['id'] == 'site':
        pub = registry()['publishing']
        lines.append(f'网站：{pub["site"]}；新页面路径前缀：{pub["site_paths"]["R"]}')
    inputs = [x for x in step['inputs'] if steps[x]['kind'] != 'gate' and x not in step['reviews']]
    if inputs:
        lines.append('## 可用输入（只读，按需打开）\n' + '\n'.join(f'- {steps[x]["title"]}（{x}）：\n{outputs_text(s, steps[x])}' for x in inputs))
    if step['reviews']:
        lines.append('## 被审查的产物（只读）\n' + '\n'.join(f'- {steps[x]["title"]}（{x}）：\n{outputs_text(s, steps[x])}' for x in step['reviews']))
    must = []
    for o in step['outputs']:
        extra = [f'至少 {o["min"]}' + {'dir': ' 个文件', 'bib': ' 条'}.get(o['kind'], ' 字符')] if o.get('min') else []
        extra += [f'最多 {o["max"]} 字符，超出会被退回'] if o.get('max') else []
        extra += ['文件匹配 ' + o['pattern']] if o.get('pattern') else []
        extra += ['字段含 ' + '、'.join(o['keys'])] if o.get('keys') else []
        must.append(f'- {path_of(o["path"], run)}（{o["kind"]}{"；" + "，".join(extra) if extra else ""}）')
    lines.append('## 必须产出\n' + '\n'.join(must))
    if fb := s['feedback'].get(step['id']):
        lines.append('## 需要处理的意见（逐条处理）\n' + '\n'.join(f'- 来自 {f["from"]}：{f["text"]}' for f in fb))
    if note := st.get('role_notes', {}).get(role['id']):
        lines.append(f'## Phil 对本角色的长期要求\n{note}')
    lines.append(tools())
    if step['kind'] == 'review':
        lines.append(verdict_text(path_of(REPORT, run) + f'verdicts/{step["id"]}.json', rework_of(steps, step), '先写上面的审查报告，再'))
    else:
        lines.append(f'# 完成方式\n产物全部完成后，把步骤报告写到 {path_of(REPORT, run)}steps/{step["id"]}.json（UTF-8 JSON）：\n'
                     '{"status":"done 或 blocked","summary":"做了什么、结果如何","question":"仅 blocked 时：需要 Phil 决定的问题、选项和推荐，否则为空","open_issues":["遗留问题，没有就写空数组"],"no_change":"平时为空。只有意见明确要求本步骤不改，或要改的只是其他步骤的文件，因此本步骤产物与上一版完全相同时，才写原因"}\n'
                     '不得用占位内容冒充完成。最后一条回复只写一句话摘要。')
    return '\n\n'.join(lines)


def verdict_text(path, allowed, first=''):
    return (f'# 完成方式\n只写结论，不修改被审查的产物。{first}把结论写到 {path}（UTF-8 JSON）：\n'
            '{"verdict":"pass 或 revise","score":0到10,"summary":"一句话结论",'
            f'"issues":[{{"severity":"blocker|major|minor","step":"该改哪一步，限 {"、".join(allowed)}","detail":"问题与修改要求"}}],"checked":["实际打开或运行过的文件、命令"]}}\n'
            '只有存在 blocker 或 major 问题时才判 revise。最后一条回复只写一句话结论。')


def check_prompt(s, step, res, cfg):
    steps = by_id(s, cfg)
    return '\n\n'.join(header(s, role_of('R6', cfg), cfg) + [
        f'# 复核：{step["title"]}（{step["id"]}），由 {label(res["provider"])} 完成\n原任务：\n' + path_of(step['task'], s['id']),
        '## 被复核的产物（只读）\n' + outputs_text(s, step),
        '## 对照依据（只读）\n' + '\n'.join(f'- {steps[x]["title"]}：\n{outputs_text(s, steps[x])}' for x in step['inputs'] if steps[x]['kind'] != 'gate'),
        tools(), verdict_text(path_of(REPORT, s['id']) + f'verdicts/{step["id"]}.json', [step['id']])])


def judge_prompt(s, step, wrong, cfg):
    return '\n\n'.join(header(s, role_of('R6', cfg), cfg) + [
        f'# 判断自动复现的差异\n程序在独立目录重跑了实验代码，结果与原来不一致。找出原因，判断是否影响结论：\n' + '\n'.join('- ' + w for w in wrong[:15]),
        f'报告在 10_Quality_Control/{s["id"]}/reproduction.md，重跑的输出和日志在 12_Logs/{s["id"]}/repro/，代码在 04_Code/{s["id"]}/。'
        '只是无害的数值误差或容差定得过严时判 pass 并说明理由；代码、随机种子、路径或结果有错时判 revise。',
        tools(), verdict_text(path_of(REPORT, s['id']) + f'verdicts/{step["id"]}.json', rework_of(by_id(s, cfg), step))])


def lacking(s, step):
    """Files of this step that later steps need and that do not exist."""
    return [p for o in step['outputs'] if not (ROOT / s['project'] / (p := path_of(o['path'], s['id']))).exists()]


def as_is(s, step):
    """Phil takes the result of this step as it is: its problems are noted and the next steps start."""
    r = s['steps'][step['id']]
    issues = [dict(severity=i.get('severity', 'major'), detail=str(i.get('detail', ''))[:500]) for i in (r.get('verdict') or {}).get('issues', [])] + [dict(severity='major', detail=str(p)[:500]) for p in r.get('problems') or []]
    s['open_issues'] += [dict(i, step=step['id']) for i in issues]
    for k in ('ask', 'job', 'hold', 'answer'):
        r.pop(k, None)
    s['feedback'].pop(step['id'], None)  # settled, so it is not raised again later
    r['status'] = 'done'
    return len(issues)


def diagnosis_prompt(s, step, cfg, answer=None):
    steps, rec = by_id(s, cfg), s['steps'][step['id']]
    allowed = makers(steps, step['id'])
    path = path_of(REPORT, s['id']) + f'diagnosis/{step["id"]}.json'
    past = [h for h in s['history'] if h.get('step') == step['id']][-10:]
    issues = (rec.get('verdict') or {}).get('issues') or []
    ask = (rec.get('ask') or {}).get('text') or ''
    lines = header(s, role_of('R6', cfg), cfg) + [
        f'# {"读取 Phil 的答复" if answer else "诊断"}：{step["title"]}（{step["id"]}）',
        '最后一次的问题：\n' + '\n'.join('- ' + str(p) for p in (rec.get('problems') or [])[:12]) if rec.get('problems') else '',
        '审查意见：\n' + '\n'.join(f'- [{i.get("severity")}→{i.get("step")}] {i.get("detail")}' for i in issues[:12]) if issues else '',
        '相关事件：\n' + '\n'.join(f'- {h["time"][5:16]} {h["text"]}' for h in past) if past else '',
        f'提示与回复在 12_Logs/{s["id"]}/agents/，步骤报告在 10_Quality_Control/{s["id"]}/。先打开相关文件再判断。']
    if answer:
        lines.append(f'# Phil 的答复\n当时问他的问题：\n{ask or "见上面的问题"}\n\n他的原话：\n{answer}\n\n按他的答复安排从哪一步接着做，不要再问同一个问题，也不要把答复理解得比原话更宽。'
                     '答复改变了更早的安排时，从最早需要修改的步骤重做；否则从当前步骤接着做。只有答复无法执行或自相矛盾时才写 needs_phil=true。')
    lines.append(f'# 完成方式\n只写诊断，不修改任何产物。写到 {path}（UTF-8 JSON）：\n'
                 f'{{"root_cause":"根因，两三句话","restart_step":"从哪一步重做，限 {"、".join(allowed)}；重做解决不了时为 null","fix_instructions":"给重做者的具体指令，写明哪些已完成的部分保留不动",'
                 '"needs_phil":false,"phil_question":"需要 Phil 决定时：问题、选项 A/B/C 和推荐，让他不看其他文件也能选"' + (',"accept_as_is":false' if answer else '') + '}\n'
                 + ('accept_as_is：只有 Phil 明确表示本步骤按现状接受、不再修改时才写 true，程序随即把本步骤记为完成并执行后面的步骤，不会重做；否则写 false。\n' if answer else '') + '最后一条回复只写一句话结论。')
    return '\n\n'.join(x for x in lines if x)


# ---------------------------------------------------------------- one run

class Engine:
    def __init__(self, run_id, invoke=None):
        self.id, self.invoke, self.cfg = run_id, invoke or cli.invoke, paper()
        self.workers = {}  # step -> thread

    def busy(self):
        self.workers = {k: t for k, t in self.workers.items() if t.is_alive()}
        return set(self.workers)

    # ------------------------------------------------ scheduling

    def settle(self, s, steps):
        """Reviews of the same product finish together, so their author gets all remarks at once."""
        for g in dict.fromkeys(x['group'] for x in steps.values() if x.get('group')):
            mine = [x for x in steps.values() if x.get('group') == g]
            recs = [s['steps'][x['id']] for x in mine]
            if not any(r['status'] == 'revise' for r in recs) or not all(r['status'] in ('revise', 'done') for r in recs):
                continue
            found = [(x, i) for x, r in zip(mine, recs) if r['status'] == 'revise' for i in (r['verdict'].get('issues') or [dict(severity='major', detail=r['verdict'].get('summary') or '需要修改')])]
            rounds, limit = s['rounds'].get(g, 0), self.cfg['limits']['rounds']
            if rounds < limit:
                targets = []
                for x, i in found:
                    may = rework_of(steps, x)
                    t = i.get('step') if i.get('step') in may else may[-1]
                    targets.append(t)
                    say(s, t, x['title'], f'[{i.get("severity", "major")}] {i.get("detail", "")}')
                targets = list(dict.fromkeys(targets))
                event(s, f'{"、".join(x["title"] for x, r in zip(mine, recs) if r["status"] == "revise")} 要求修改（第 {rounds + 1}/{limit} 轮）：' + '、'.join(steps[t]['title'] for t in targets), mine[0]['id'])
                reset(s, targets, keep_rounds=g)
                s['rounds'][g] = rounds + 1
                for t in targets:
                    other_next(s, t)
                return self.settle(s, by_id(s, self.cfg))
            for x, r in zip(mine, recs):
                if r['status'] != 'revise':
                    continue
                issues = r['verdict'].get('issues') or []
                if any(i.get('severity') == 'blocker' for i in issues):
                    r.update(status='pending', job='diagnosis')
                    event(s, f'{x["title"]}：修改 {rounds} 轮后仍有严重问题，由 R6 诊断', x['id'])
                else:
                    r['status'] = 'done'
                    s['open_issues'] += [dict(step=x['id'], severity=i.get('severity', 'major'), detail=str(i.get('detail', ''))[:500]) for i in issues]
                    event(s, f'{x["title"]}：修改轮次用完，{len(issues)} 项非严重问题记入遗留清单', x['id'])

    def act(self, s, busy):
        """Bring the run up to date and return the jobs to start. Must be called with the run locked."""
        steps, st, t, limits = by_id(s, self.cfg), settings(), datetime.now().astimezone(), self.cfg['limits']
        recs = s['steps']
        for x in steps:
            if x not in recs:
                recs[x] = fresh()
        if s.get('cancel') or s.get('pause'):
            if s.get('cancel') or s['pause'] == 'now':
                for x in busy:
                    if recs.get(x, {}).get('status') == 'running':
                        recs[x].update(status='pending', attempts=max(recs[x]['attempts'] - 1, 0))
                        recs[x].pop('token', None)
            if not busy:
                if s.get('cancel'):
                    base.end(s)
                else:
                    s.update(status='PAUSED', pause=False, paused=True, error='已按你的要求暂停')
                    s.pop('resume_at', None)
                    event(s, '已暂停')
                self.leave(s)
            return []
        for x, r in recs.items():  # left by a process that ended
            if r['status'] == 'running' and x not in busy:
                r['status'] = 'pending'
                r.pop('token', None)
                r.pop('acting', None)
                if not r.get('job'):
                    r['attempts'] = max(r.get('attempts', 1) - 1, 0)
                    if steps[x]['kind'] == 'work':
                        say(s, x, '程序', '上次执行中断。原路径上可能有没写完的文件，先核对，可用的保留，接着完成。')
        self.settle(s, steps)
        steps = by_id(s, self.cfg)
        launch, ai = [], sum(recs[x].get('acting') is not None or steps[x]['kind'] in ('work', 'review') for x in busy if x in steps)
        gpu = any(steps[x].get('gpu') for x in busy if x in steps)
        for sid, step in steps.items():
            r = recs[sid]
            if r['status'] == 'need' and downloader.ready(r.get('need') or []):
                r.pop('need')
                r['status'] = 'pending'
                event(s, '数据账号已绑定，继续下载', sid)
            if r['status'] != 'pending' or sid in busy:
                continue
            job = r.get('job') or 'make'
            if r.get('hold') and datetime.fromisoformat(r['hold']['until']) > t:
                continue
            if job == 'make' and (any(recs[d]['status'] != 'done' for d in requires(step)) or step.get('part') and step['part'] not in (s.get('fetched') or [])):
                continue
            if step['kind'] == 'gate':
                r['status'] = 'waiting'
                event(s, '等你' + self.cfg['gates'][step['gate']], sid)
                continue
            call = job != 'make' or step['kind'] in ('work', 'review')
            if call and ai >= limits['agents'] or job == 'make' and step.get('gpu') and gpu:
                continue
            who = None
            if call:
                try:
                    _, who, _ = choose(s, step, st, job)
                except cli.Limit as e:
                    self.hold(r, e)
                    continue
                except cli.Paused as e:
                    self.block(s, step, str(e), 'error')
                    continue
            r.pop('hold', None)
            r.update(status='running', started=now(), token=uuid.uuid4().hex)
            if job == 'make':
                r['attempts'] = r.get('attempts', 0) + 1
            ai, gpu = ai + call, gpu or bool(job == 'make' and step.get('gpu'))
            launch.append((step, job, r['token']))
            event(s, f'{step["title"]} · {JOBS[job] or "开始"}' + (f' · {label(who)}' if who else ''), sid)
        self.summarise(s, steps, busy, launch)
        return launch

    def summarise(self, s, steps, busy, launch):
        """One status for the whole run, for the lists, the website and the decision whether this process may end."""
        recs = {x: s['steps'][x] for x in steps}
        blocked = [x for x in recs if recs[x]['status'] == 'blocked']
        holds = [r['hold'] for r in recs.values() if r['status'] == 'pending' and r.get('hold')]
        need = [n for r in recs.values() if r['status'] == 'need' for n in r['need']]
        gate = next((steps[x]['gate'] for x in recs if recs[x]['status'] == 'waiting'), None)
        for k in ('resume_at', 'need', 'waiting_for'):
            s.pop(k, None)
        s['current'] = next(iter([x['id'] for x, _, _ in launch] + [x for x in steps if x in busy]), None) or (blocked or [None])[0]
        s['error'] = '；'.join(f'{steps[x]["title"]}：{recs[x]["ask"]["text"]}' for x in blocked)[:1500] or None
        if need:
            s['need'] = need
        if launch or busy:
            s['status'] = 'RUNNING'
        elif holds:
            first = min(holds, key=lambda h: h['until'])
            s.update(status='PAUSED', resume_at=first['until'], waiting_for=first['kind'], error=s['error'] or first['why'])
        elif need:
            s.update(status='PAUSED', error=s['error'] or '等你提供数据账号或文件')
        else:
            s['status'] = 'BLOCKED' if blocked else 'WAITING_' + gate if gate else s['status']
            if not blocked and not gate and s['status'] not in FINAL:
                s.update(status='BLOCKED', error='没有可以继续的步骤，请点「继续」；如仍然出现，请检查运行记录')
            self.leave(s)

    def leave(self, s):
        s['runner'].pop('heartbeat', None)

    def hold(self, r, e):
        kind = 'quota' if isinstance(e, cli.Limit) else 'network'
        t = datetime.now().astimezone()
        until = max((e.resets + timedelta(minutes=2)) if getattr(e, 'resets', None) else t + timedelta(minutes=getattr(e, 'minutes', 30)), t + timedelta(minutes=1))
        r['hold'] = dict(until=until.isoformat(timespec='seconds'), kind=kind, why=str(e)[:300])

    def block(self, s, step, text, kind, cause=''):
        s['steps'][step['id']].update(status='blocked', ask=dict(kind=kind, text=str(text)[:3000], cause=str(cause)[:1500], time=now()))
        s['steps'][step['id']].pop('job', None)
        event(s, f'{step["title"]} 需要你{"决定" if kind == "question" else "处理"}：{str(text)[:300]}', step['id'])

    def loop(self):
        """Returns when nothing can go on without Phil."""
        while True:
            busy = self.busy()
            s = load_run(self.id)
            before = json.dumps(s, sort_keys=True)
            self.act(s, busy)
            if json.dumps(s, sort_keys=True) != before:
                with edit_run(self.id) as s:
                    launch = self.act(s, busy)
                for step, job, token in launch:
                    t = threading.Thread(target=self.work, args=(step['id'], job, token), daemon=True)
                    self.workers[step['id']] = t
                    t.start()
            if 'heartbeat' not in s['runner']:
                return s['status']
            time.sleep(TICK)

    # ------------------------------------------------ one job

    def gone(self, sid, token):
        return load_run(self.id)['steps'].get(sid, {}).get('token') != token

    def work(self, sid, job, token):
        s = load_run(self.id)
        step = by_id(s, self.cfg)[sid]
        stop = lambda: self.gone(sid, token)
        res, err = None, None
        try:
            if job == 'make':
                res = self.unchanged(s, step) or {'fetch': self.fetch, 'package': self.package, 'auto': self.auto}.get(step['kind'], self.agent)(s, step, token, stop)
            else:
                res = self.diagnose(s, step, job, token, stop)
        except cli.Swapped:
            return
        except Exception as e:
            err = e
        for n in range(5):
            try:
                with edit_run(self.id) as s:
                    r = s['steps'].get(sid)
                    if not r or r.get('token') != token:
                        return
                    r.pop('token')
                    r.pop('acting', None)
                    self.failed(s, step, job, err) if err else self.done(s, step, res) if job == 'make' else self.arranged(s, step, job, res)
                return
            except (TimeoutError, OSError):  # the record is busy for a moment
                time.sleep(2)

    def failed(self, s, step, job, e):
        r = s['steps'][step['id']]
        r.update(status='pending')
        if job == 'make':
            r['attempts'] = max(r['attempts'] - 1, 0)
        if isinstance(e, cli.Need):
            r.update(status='need', need=e.items)
            event(s, str(e)[:300], step['id'])
        elif isinstance(e, cli.Later) and s.get('pause'):
            pass
        elif isinstance(e, (cli.Limit, cli.Later)):
            self.hold(r, e)
            event(s, f'{step["title"]}：{e}，{r["hold"]["until"][5:16].replace("T", " ")} 自动继续', step['id'])
        elif isinstance(e, cli.ServiceError) and e.category in RETRY and r.get('faults', 0) < 3:
            r['faults'] = r.get('faults', 0) + 1
            self.hold(r, cli.Later(str(e), 5 * r['faults']))
            if e.category == 'timeout':
                say(s, step['id'], '程序', '上次执行超时。原路径上已完成的部分保留，从检查点接着做。')
            event(s, f'{step["title"]}：{e}，{5 * r["faults"]} 分钟后自动重试', step['id'])
        else:
            job != 'make' and r.update(rejob=job)
            self.block(s, step, str(e) if isinstance(e, cli.Paused) else f'程序异常：{type(e).__name__}: {e}'[:600], 'error')

    def call(self, s, step, role, provider, model, prompt, name, token, stop):
        """One model call with quota limits and usage records."""
        reg = registry()
        reg['budget']['per_run_calls']['R'] = self.cfg['limits']['calls_per_run']
        try:
            base.budget_gate(load_run(self.id), provider, reg)
            log = safe(ROOT / s['project'] / '12_Logs' / self.id / 'agents' / f'{name}.log')
            log.parent.mkdir(parents=True, exist_ok=True)
            log.with_suffix('.prompt.md').write_text(prompt, encoding='utf-8')
            with edit_run(self.id) as live:
                if (r := live['steps'].get(step['id'])) and r.get('token') == token:
                    r['acting'] = dict(role=role['id'], provider=provider, model=model, since=now())
            out = self.invoke(provider, prompt, safe(ROOT / s['project']), network=bool(role.get('network')), timeout=role.get('timeout', self.cfg['limits']['timeout']), log=log,
                              **(dict(model=model) if model else {}), **(dict(stop=stop) if self.invoke is cli.invoke else {}))
        except cli.Limit as e:
            with edit_run(self.id) as live:
                live['limited'][provider] = now()
                live['limited_until'][provider] = e.resets.isoformat(timespec='seconds') if e.resets else None
                event(live, f'{label(provider)} 额度不足：{e}', step['id'])
            raise Again() from None
        except cli.Paused as e:
            if '达到预算上限' in str(e):
                raise cli.Paused(f'本任务已用 {self.cfg["limits"]["calls_per_run"]} 次调用，达到上限。可在 06_AI_Paper/config/paper.json → limits.calls_per_run 提高后继续') from None
            raise
        u = out.get('usage') or {}
        entry = dict(time=now(), run=self.id, line='R', step=step['id'], role=role['id'], provider=provider, seconds=out.get('seconds', 0),
                     **{k: u.get(k, 0) for k in ('input_tokens', 'output_tokens', 'cached_tokens', 'cost_usd')}, model=u.get('model', ''), effort=u.get('effort', ''))
        append_usage(entry)
        with edit_run(self.id) as live:
            us = live['usage']
            us.update(calls=us['calls'] + 1, seconds=round(us['seconds'] + entry['seconds'], 1), tokens=us['tokens'] + entry['input_tokens'] + entry['output_tokens'])
            us[provider] = us.get(provider, 0) + 1
            live['usage_log'] = (live['usage_log'] + [entry])[-300:]
            if step['id'] in live['steps']:
                live['steps'][step['id']]['calls'] = live['steps'][step['id']].get('calls', 0) + 1
        return out

    def ask(self, s, step, job, prompt_of, name, token, stop):
        """Choose a platform, call it, and change to the other one when its quota has just run out."""
        for _ in range(3):
            live = load_run(self.id)
            role, p, model = choose(live, step, settings(), job)
            try:
                return p, self.call(live, step, role, p, model, prompt_of(live, role), name, token, stop)
            except Again:
                continue
        raise cli.Limit('额度用尽')

    # ------------------------------------------------ making

    def basis(self, s, step):
        """Fingerprint of everything this step was made from."""
        h, root, steps = hashlib.sha256(), ROOT / s['project'], by_id(s, self.cfg)
        for d in requires(step):
            for o in steps[d]['outputs']:
                p = safe(root / path_of(o['path'], s['id']))
                for f in sorted(p.rglob('*')) if p.is_dir() else [p]:
                    if f.is_file() and '__pycache__' not in f.parts:
                        z = f.stat()
                        h.update(f'{f.relative_to(root).as_posix()}|{common.sha(f) if z.st_size < 1 << 20 and not p.is_dir() else (z.st_size, z.st_mtime_ns)}\n'.encode())
        return h.hexdigest()

    def unchanged(self, s, step):
        """After a correction upstream, results whose inputs did not change are kept instead of being made again."""
        if step['kind'] not in ('work', 'review'):
            return None
        prev, mark = s['steps'][step['id']].get('previous') or {}, self.basis(s, step)
        with edit_run(self.id) as live:
            if step['id'] in live['steps']:
                live['steps'][step['id']]['basis'] = mark
        if not prev.get('done') or prev.get('basis') != mark or s['feedback'].get(step['id']) or s['steps'][step['id']]['attempts'] > 1:
            return None
        files, bad = self.files(s, step)
        return None if bad else dict(prev, kept=True, problems=[], outputs=files, report=prev.get('verdict') or {})

    def files(self, s, step):
        found, problems, root = [], [], safe(ROOT / s['project'])
        for o in step['outputs']:
            prob, f = checks.check_output(s['project'], s['id'], o)
            found += f
            p = root / path_of(o['path'], s['id'])
            if not prob and o.get('check') == 'downloads':
                prob = downloader.validate(root, path_of(o['path'], s['id'])) or paper_auto.parts_of(read_json(p), self.cfg['limits']['parts'])[1]
            elif not prob and o.get('check') == 'plan':
                prob = paper_auto.plan_problems(p)
            elif not prob and o.get('check') == 'reproduce':
                prob = paper_auto.reproduce_problems(root, s['id'], p)
            elif not prob and o.get('check') == 'bib':
                try:
                    prob, _ = paper_auto.bib_problems(p, safe(root / f'10_Quality_Control/{s["id"]}/doi_cache.json'))
                    prob = [f'参考文献 {x}' for x in prob[:20]]
                except paper_auto.Offline:
                    pass  # checked again with the finished paper
            problems += prob
        return found, problems

    def agent(self, s, step, token, stop):
        review = step['kind'] == 'review'
        res = s['steps'][step['id']].get('unchecked')  # finished before a pause, only the check is missing
        if not res:
            folder, n = safe(ROOT / s['project'] / '10_Quality_Control' / s['id']), s['steps'][step['id']].get('calls', 0)
            for sub in ('steps', 'verdicts'):
                p = folder / sub / f'{step["id"]}.json'
                if p.exists():
                    p.replace(p.with_name(f'{step["id"]}.a{n}.json'))
            name = f'{step["id"]}.{n + 1:02d}'
            go = lambda: self.ask(s, step, 'make', lambda live, role: make_prompt(live, step, role, self.cfg, settings()), name, token, stop)
            p, out = self.with_gpu(go, stop) if step.get('gpu') else go()
            report, problems = checks.read_report(s['project'], s['id'], step['id'], review=review)
            if report and not review and report['status'] == 'blocked':
                return dict(provider=p, stuck=str(report.get('question') or report.get('summary') or ''), problems=[f'智能体报告无法完成：{str(report.get("summary") or "")[:800]}'] + ([f'它想问 Phil：{str(report["question"])[:1500]}'] if report.get('question') else []), outputs=[], summary=str(report.get('summary') or '')[:600])
            files, bad = self.files(s, step)
            problems += bad
            if step['id'] == 'site' and not problems:
                import publisher
                problems += publisher.site_problems(s)
            before = {o['path']: o['sha256'] for o in (s['steps'][step['id']].get('previous') or {}).get('outputs') or []}
            if before and files and any(str(f['from']).startswith('Phil') for f in s['feedback'].get(step['id'], [])) and all(before.get(o['path']) == o['sha256'] for o in files):
                why = str((report or {}).get('no_change') or '').strip()
                if why and not problems:  # nothing had to change here; the reason is shown to Phil
                    report['open_issues'] = [*(x if isinstance(x := report.get('open_issues'), list) else []), f'按意见核对后没有改动：{why[:400]}']
                elif not why:
                    problems.append('Phil 要求修改，但产物与上一版完全相同。确实不需要改动时，在步骤报告的 no_change 写明原因；否则按意见修改')
            u = out.get('usage') or {}
            res = dict(provider=p, report=report, problems=problems, outputs=files, seconds=out.get('seconds'), model=u.get('model'), effort=u.get('effort'), summary=str((report or {}).get('summary') or out.get('text', ''))[:600])
        return self.check(s, step, res, token, stop) if not review and not res['problems'] and self.needs_check(s, step, res['provider']) else res

    def with_gpu(self, go, stop):
        while True:  # the graphics card is shared with the other platform
            if stop():
                raise cli.Swapped()
            lock = file_lock(base.GPU_LOCK, timeout=5)
            try:
                lock.__enter__()
            except TimeoutError:
                continue
            try:
                return go()
            finally:
                lock.__exit__(None, None, None)

    def needs_check(self, s, step, provider):
        """Codex work, and work Phil wants checked, gets a check of its own unless a review looks at it anyway."""
        covered = any(step['id'] in x['reviews'] or step.get('part') and 'data' in x['reviews'] for x in by_id(s, self.cfg).values() if x['kind'] == 'review')
        return not covered and cross_policy(settings(), role_of(step['role'], self.cfg), provider) == 'check'

    def check(self, s, step, res, token, stop):
        with edit_run(self.id) as live:
            if live['steps'][step['id']].get('token') != token:
                raise cli.Swapped()
            live['steps'][step['id']]['unchecked'] = res
        st, checker = settings(), cli.peer(res['provider'])
        if not st.get(checker):
            raise cli.Paused(f'「{step["title"]}」由 {label(res["provider"])} 完成，需由 {label(checker)} 复核，该平台已停用')
        role, name = role_of('R6', self.cfg), f'{step["id"]}.{s["steps"][step["id"]].get("calls", 0) + 1:02d}.check'
        for n in (1, 2):
            live = load_run(self.id)
            if dry(live, checker):
                until = live['limited_until'].get(checker)
                raise cli.Limit(f'等 {label(checker)} 额度恢复后复核', datetime.fromisoformat(until) if until else None)
            try:
                self.call(live, step, role, checker, None, check_prompt(live, step, res, self.cfg), f'{name}{n}', token, stop)
            except Again:
                continue
            v, bad = checks.read_report(s['project'], s['id'], step['id'], review=True)
            if not bad:
                break
        else:
            raise cli.Later(f'「{step["title"]}」的复核没有得到有效结论', 10)
        out = dict(res, check=dict(provider=checker, verdict=v['verdict'], summary=str(v.get('summary', ''))[:400]))
        if v['verdict'] == 'revise':
            out['problems'] = [f'{label(checker)} 复核：[{i.get("severity", "major")}] {i.get("detail", "")}' for i in v.get('issues') or [] if isinstance(i, dict)][:12] or [f'{label(checker)} 复核要求修改：{v.get("summary", "")}']
        return out

    # ------------------------------------------------ local programs

    def fetch(self, s, step, token, stop):
        """Download the list. Groups are fetched one after the other, and each group can be processed as soon as it is complete."""
        root, src = safe(ROOT / s['project']), by_id(s, self.cfg)['sources']
        rel = path_of(src['outputs'][0]['path'], s['id'])
        bad = lambda p: dict(provider='local', problems=p, outputs=[], summary='下载清单需要修改')
        if problems := downloader.validate(root, rel) if (root / rel).is_file() else [f'{rel}：缺少下载清单']:
            return bad(problems)
        data, skip = downloader.load(root, rel), s.get('skip_data') or []
        parts = s.get('parts') or []
        rest = [f for f in data['files'] if not any(paper_auto.in_part(f['path'], p) for p in parts)]
        jobs = [(p, [f for f in data['files'] if paper_auto.in_part(f['path'], p)], [m for m in data.get('manual') or [] if paper_auto.in_part(m['path'], p)]) for p in parts]
        jobs.append((None, rest, [m for m in data.get('manual') or [] if not any(paper_auto.in_part(m['path'], p) for p in parts)]))
        need, failed, wrong, records, skipped, seen = [], [], [], {}, [], 0
        for part, files, manual in jobs:
            some = dict(data, files=files, manual=manual, note=data.get('note') or '-')
            missing = downloader.needs(root, some, skip)
            need += [n for n in missing if n['id'] not in [m['id'] for m in need]]
            if missing:
                with edit_run(self.id) as live:
                    live['download'] = dict(live.get('download') or {}, need=need)
                continue  # the other groups go on

            def progress(p, done=seen):
                with edit_run(self.id) as live:
                    old = {n['id'] for n in (live.get('download') or {}).get('need') or []}
                    for n in p['need']:
                        if n['id'] not in old:
                            event(live, f'{n["name"]}：{n["why"]}。其余数据继续下载', step['id'])
                    live['download'] = dict(p, done=done + p['done'], total=len(data['files']), part=part and part['title'], need=need + p['need'])
            out = downloader.fetch(root, some, skip=skip, stop=lambda: stop() or bool(load_run(self.id).get('pause')), progress=progress)
            if out['reason'] == 'stopped':
                if stop():
                    raise cli.Swapped()
                raise cli.Later('下载已按要求暂停', 0)
            if out['reason']:
                raise cli.Paused(out['reason'] + '。处理后点「重试」，已下载的部分会保留。上限在 agents.json → downloads')
            known = downloader.accounts()
            need += [downloader.need_account(known[a], sum(f.get('account') == a for f in files), why) for a, why in out['refused'].items() if a not in [n['id'] for n in need]]
            records.update(out['records'])
            skipped += out['skipped']
            wrong += [f for f in out['failed'] if f['kind'] == 'bad']
            failed += [f for f in out['failed'] if f['kind'] != 'bad']
            seen += len(out['records'])
            if part and not out['failed'] and not out['refused']:
                with edit_run(self.id) as live:
                    if part['id'] not in live.setdefault('fetched', []):
                        live['fetched'].append(part['id'])
                        event(live, f'「{part["title"]}」已下载完，开始处理', step['id'])
        if wrong:
            return bad([f'{f["path"]}（{f["url"][:160]}）：{f["error"]}' for f in wrong[:15]] + ([f'另有 {len(wrong) - 15} 个文件同样失败'] if len(wrong) > 15 else []))
        if need:
            raise cli.Need('需要你处理：' + '；'.join(f'{n["name"]}（{n["why"]}）' for n in need), need)
        if failed:
            with edit_run(self.id) as live:
                last = live.get('fetch_retry') or {}
                live['fetch_retry'] = dict(done=len(records), times=last.get('times', 0) + 1 if last.get('done') == len(records) else 1)
                times = live['fetch_retry']['times']
            text = f'{len(failed)} 个文件暂时下载失败（{failed[0]["error"]}），已完成 {len(records)}/{len(data["files"])}'
            raise cli.Later(text) if times < 8 else cli.Paused(text + '。连续 8 次没有进展，请检查网络或网站')
        done = [dict(path=p, **{k: r.get(k) for k in ('url', 'account', 'bbox', 'bytes', 'sha256', 'time', 'status')}) for p, r in sorted(records.items())]
        log = safe(root / path_of(step['outputs'][0]['path'], s['id']))
        write_json(log, dict(run=s['id'], created=now(), files=done, skipped=skipped, not_used=skip, manual=data.get('manual') or [], total_bytes=sum(f['bytes'] for f in done)))
        text = f'下载 {len(done)} 个文件，共 {sum(f["bytes"] for f in done) / 1e9:.2f} GB' + (f'；按你的决定跳过 {len(skipped)} 个' if skipped else '')
        return dict(provider='local', problems=[], outputs=[checks._entry(log)], summary=text)

    def auto(self, s, step, token, stop):
        root = safe(ROOT / s['project'])
        report = safe(root / path_of(step['outputs'][0]['path'], s['id']))
        report.parent.mkdir(parents=True, exist_ok=True)
        if step['auto'] == 'factcheck':
            try:
                issues, notes, text = paper_auto.factcheck(root, s['id'])
            except paper_auto.Offline:
                raise cli.Later('暂时连不上 DOI 核验服务', 30) from None
            report.write_text(text, encoding='utf-8')
            verdict = dict(verdict='revise' if issues else 'pass', summary=f'发现 {len(issues)} 项需要修改' if issues else '引文和数字全部一致', issues=[dict(severity='major', step='manuscript', detail=i) for i in issues[:30]])
            return dict(provider='local', problems=[], report=verdict, outputs=[checks._entry(report)], summary=verdict['summary'])
        job = lambda: paper_auto.reproduce(root, s['id'], self.cfg['limits']['reproduce_minutes'], stop)
        gpu = (read_json(root / f'04_Code/{s["id"]}/reproduce.json') or {}).get('gpu')
        out = self.with_gpu(job, stop) if gpu else job()
        if out is None:
            raise cli.Swapped()
        wrong, text = out
        report.write_text(text, encoding='utf-8')
        if not wrong:
            return dict(provider='local', problems=[], report=dict(verdict='pass', summary='重跑结果与原结果一致'), outputs=[checks._entry(report)], summary='重跑结果与原结果一致')
        p = safe(root / f'10_Quality_Control/{s["id"]}/verdicts/{step["id"]}.json')
        p.unlink(missing_ok=True)
        who, _ = self.ask(s, step, 'judge', lambda live, role: judge_prompt(live, step, wrong, self.cfg), f'{step["id"]}.{s["steps"][step["id"]].get("calls", 0) + 1:02d}', token, stop)
        v, bad = checks.read_report(s['project'], s['id'], step['id'], review=True)
        return dict(provider=who, problems=bad, report=v, outputs=[checks._entry(report)], summary=str((v or {}).get('summary') or '')[:400])

    def package(self, s, step, token, stop):
        import publisher
        root, files, seen, left = ROOT / s['project'], [], set(), []

        def add(p, sid):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_file() and rel not in seen and not {'_cache', '__pycache__', '.git'} & set(p.relative_to(root).parts):
                seen.add(rel)
                files.append(dict(checks._entry(p), step=sid))
        for x in by_id(s, self.cfg).values():
            if x['id'] == step['id']:
                continue
            for rel in (s.get('legacy') or {}).get(x['id']) or [path_of(o['path'], s['id']) for o in x['outputs']]:
                p = safe(root / rel)
                if rel.startswith('02_Processed_Data'):
                    left.append(p.relative_to(ROOT).as_posix())  # may be many GB: stays in place
                elif p.is_dir():
                    for f in sorted(p.rglob('*')):
                        add(f, x['id'])
                else:
                    add(p, x['id'])
        for sub in ('steps', 'verdicts', 'diagnosis'):
            for f in sorted((root / '10_Quality_Control' / s['id'] / sub).glob('*.json')):
                if not re.search(r'\.a\d+$', f.stem):
                    add(f, sub)
        for f in sorted((root / '09_Documents' / s['id'] / 'publish').rglob('*')):
            add(f, 'site')
        for ch in publisher.preview(s).values():  # everything that may be made public is part of the archived version
            for f in ch['files']:
                add(safe(root / f['path']), 'site')
        target = safe(root / path_of(step['outputs'][0]['path'], s['id']))
        write_json(target, dict(run=s['id'], line='R', project=s['project'], direction=s['direction'], created=now(), open_issues=s['open_issues'], usage=s['usage'], referenced=sorted(set(left)), files=files))
        return dict(provider='local', problems=[] if files else ['没有可打包的成品'], outputs=[checks._entry(target)], summary=f'汇总 {len(files)} 个文件并记录 SHA-256')

    # ------------------------------------------------ results

    def done(self, s, step, res):
        sid, r = step['id'], s['steps'][step['id']]
        s['revived'] = 0
        for k in ('unchecked', 'check', 'hold', 'faults', 'ask', 'rejob', 'verdict'):
            r.pop(k, None)
        r.update(provider=res.get('provider'), model=res.get('model'), effort=res.get('effort'), ended=now(), seconds=res.get('seconds'), summary=res.get('summary') or '', outputs=res['outputs'], problems=res['problems'])
        if res.get('check'):
            r['check'] = res['check']
        who = label(res['provider']) if res.get('provider') in cli.PROVIDERS else '本机程序'
        if res['problems']:
            text = '；'.join(map(str, res['problems']))
            if step['kind'] == 'fetch' and s['rounds'].get(sid, 0) < 2:
                n = s['rounds'].get(sid, 0) + 1
                say(s, 'sources', '本机下载', '这些文件无法下载，请核对后修正：' + text[:3000])
                reset(s, ['sources'])
                other_next(s, 'sources')
                s['rounds'][sid] = n
                event(s, f'下载清单有误，退回修改：{text[:300]}', sid)
            elif step['kind'] in ('fetch', 'package'):
                self.block(s, step, text, 'error')
            elif res.get('stuck') is not None or r['attempts'] >= self.cfg['limits']['attempts']:
                r.update(status='pending', job='diagnosis')
                event(s, f'{step["title"]} {"停下" if res.get("stuck") is not None else "两次未通过"}，由 R6 诊断：{text[:300]}', sid)
            else:
                r['status'] = 'pending'
                say(s, sid, f'自动检查（上一版由 {who} 完成）', '未通过：' + text)
                if step['kind'] == 'work':
                    other_next(s, sid)
                event(s, f'{step["title"]} 未通过检查，继续修改：{text[:300]}', sid)
            return
        r.pop('next', None)
        if step['kind'] in ('review', 'auto'):
            v = res['report'] or {}
            r['verdict'] = dict(verdict=v.get('verdict'), score=v.get('score'), summary=str(v.get('summary', ''))[:400], issues=[i for i in v.get('issues') or [] if isinstance(i, dict)][:40])
            r['status'] = 'done' if v.get('verdict') == 'pass' or res.get('kept') else 'revise'
        else:
            r['status'] = 'done'
            for i in (res.get('report') or {}).get('open_issues') or []:
                s['open_issues'].append(dict(step=sid, severity='minor', detail=str(i)[:500]))
        s['feedback'].pop(sid, None)
        if sid == 'sources':
            root = safe(ROOT / s['project'])
            s['parts'] = paper_auto.parts_of(read_json(root / path_of(step['outputs'][0]['path'], s['id'])) or {}, self.cfg['limits']['parts'])[0]
            s['fetched'] = []
            for p in s['parts']:
                s['steps'].setdefault('data-' + p['id'], fresh())
        event(s, f'{step["title"]} ' + ('沿用上一版（上游没有变化）' if res.get('kept') else '要求修改' if r['status'] == 'revise' else '完成') + f' · {who} · {r["summary"][:160]}', sid)

    def diagnose(self, s, step, job, token, stop):
        answer = s['steps'][step['id']].get('answer') if job == 'answer' else None
        root, n = safe(ROOT / s['project']), s['steps'][step['id']].get('calls', 0) + 1
        path = safe(root / '10_Quality_Control' / s['id'] / 'diagnosis' / f'{step["id"]}.json')
        if path.exists():
            path.replace(path.with_name(f'{step["id"]}.a{n}.json'))
        p, out = self.ask(s, step, job, lambda live, role: diagnosis_prompt(live, step, self.cfg, answer), f'{step["id"]}.{n:02d}.{job}', token, stop)
        d = None
        try:
            d = read_json(path)
        except ValueError:
            pass
        return dict(d, provider=p) if isinstance(d, dict) else dict(provider=p, invalid=True, root_cause='诊断没有写出结论：' + out.get('text', '')[:300])

    def arranged(self, s, step, job, d):
        """R6 has said where to go on."""
        sid, r, steps = step['id'], s['steps'][step['id']], by_id(s, self.cfg)
        r.pop('job', None)
        r.pop('faults', None)
        ask = d.get('phil_question') if d.get('needs_phil') else None
        s['diagnosis'][sid] = {k: d.get(k) for k in ('root_cause', 'restart_step', 'fix_instructions', 'needs_phil', 'phil_question', 'provider')}
        target = d.get('restart_step') if d.get('restart_step') in makers(steps, sid) else None
        if job == 'answer':
            note = r.pop('answer', '')
            if ask:
                return self.block(s, step, ask, 'question', d.get('root_cause'))
            if d.get('accept_as_is') is True and step['kind'] in ('work', 'review') and not lacking(s, step):
                n = as_is(s, step)
                s['diagnosed'].pop(sid, None)
                return event(s, f'R6 已读你的意见 → 「{step["title"]}」按现状接受（带着 {n} 项问题），继续后面的步骤', sid)
            target = target or (sid if step['kind'] == 'work' else makers(steps, sid)[-1])
            say(s, target, 'Phil（经 R6 转达）', f'Phil 的原话：{note}\n已完成且不受影响的部分保留。' + (f'\nR6 的安排：{d["fix_instructions"]}' if d.get('fix_instructions') else ''))
            s['diagnosed'].pop(sid, None)
            s['rounds'].pop(step.get('group'), None)
        elif ask or not target or s['diagnosed'].get(sid, 0) >= self.cfg['limits']['diagnoses']:
            return self.block(s, step, ask or f'{d.get("root_cause", "")}\n自动修改没有解决。请写下你的意见，或选择带着问题继续。', 'question', d.get('root_cause') if ask else '')
        else:
            s['diagnosed'][sid] = s['diagnosed'].get(sid, 0) + 1
            say(s, target, 'R6 诊断', f'根因：{d.get("root_cause", "")}。修改指令：{d.get("fix_instructions", "")}')
        reset(s, [target])
        if job != 'answer':
            other_next(s, target)
        event(s, f'R6 {"已读你的意见" if job == "answer" else "诊断：" + str(d.get("root_cause", ""))[:160]} → 从「{steps[target]["title"]}」继续', sid)


class Again(Exception):
    """The platform's quota ended during the call; choose again."""


def run(run_id, invoke=None):
    handle = open(run_path(run_id).with_suffix('.runner'), 'a+b')
    for n in range(20):  # a process that is just ending releases the lock within moments
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            time.sleep(0.5)
    else:
        handle.close()
        return 'already-running'
    ended = threading.Event()

    def beat():
        while not ended.wait(30):
            try:
                with edit_run(run_id) as s:
                    if 'heartbeat' in s['runner']:
                        s['runner']['heartbeat'] = now()
            except Exception:
                pass
    try:
        with edit_run(run_id) as s:
            if s['status'] in FINAL or s.get('paused'):
                return s['status']
            s.update(runner=dict(pid=os.getpid(), heartbeat=now(), started=now()))
        threading.Thread(target=beat, daemon=True).start()
        engine = Engine(run_id, invoke)
        if engine.invoke is cli.invoke:  # every start looks up the strongest model again
            try:
                found = {p: cli.select(p, refresh=True) for p in cli.PROVIDERS if settings()[p]}
                with edit_run(run_id) as s:
                    s['models'] = {p: {k: u[k] for k in ('model', 'effort', 'version')} for p, u in found.items()}
            except cli.Paused:
                pass  # the step that needs this platform reports it
        return engine.loop()
    except Exception as e:
        with edit_run(run_id) as s:
            s.update(status='PAUSED', paused=True, error=f'程序异常：{type(e).__name__}: {e}'[:600])
            event(s, s['error'])
        raise
    finally:
        ended.set()
        try:
            with edit_run(run_id) as s:
                s['runner'].pop('heartbeat', None)
        except Exception:
            pass
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        handle.close()
        kick()


# ---------------------------------------------------------------- Phil

def wake(run_id):
    kick()
    return load_run(run_id)


def redo_choices(s):
    """Steps Phil may send back or change: before H1 the plan and its groundwork, later everything after H1."""
    steps = by_id(s)
    early = s['gates'].get('H1', {}).get('state') != 'approved'
    out = [x for x in steps.values() if x['kind'] == 'work' and (x['phase'] == 1) == early and (s['steps'].get(x['id'], {}).get('status') != 'pending' or s['steps'][x['id']].get('previous'))]
    return [dict(id=x['id'], title=x['title'], role=x['role']) for x in (reversed(out) if early else out)]


def open_decisions(s):
    return (read_json(ROOT / s['project'] / '00_Requirements' / s['id'] / 'plan.json') or {}).get('decisions') or []


def approve(run_id, gate, note='', choices=None, publish=None):
    note = base.decision_note(note)
    s, plan, carried = load_run(run_id), None, None
    if s['steps'].get(gate, {}).get('status') != 'waiting':
        raise ValueError('现在不需要确认，请刷新')
    if gate == 'H1':
        picked = []
        for d in open_decisions(s):
            o = next((o for o in d['options'] if str(o['id']) == str((choices or {}).get(str(d['id'])))), None)
            if not o:
                raise ValueError(f'请先选择待定事项 {d["id"]}')
            picked.append(f'{d["id"]} {d["question"]} → 选 {o["id"]}：{o["text"]}')
        note = '\n'.join(picked + ([note] if note else []))
    elif publish and publish.get('channels'):
        import publisher
        plan = publisher.selection(s, publish)
    with edit_run(run_id) as s:
        if s['steps'].get(gate, {}).get('status') != 'waiting':
            raise ValueError('现在不需要确认，请刷新')
        if gate == 'H2':
            base.archive(s, list(by_id(s).values()))
            if base.revising(s):
                s['revisions'][-1].pop('before')
                import publisher
                carried = publisher.carry(s, plan)
        s['gates'][gate] = dict(state='approved', time=now(), note=note, by='Phil')
        base.record_decision(s, gate, 'approve', note)
        s['steps'][gate].update(status='done', ended=now())
        if gate == 'H2':
            s.update(status='ACCEPTED', error=None)
            event(s, 'Phil 验收通过，已归档到 11_Products/' + product_dir(s).name, gate)
            if carried or plan:
                s['publish'] = carried or plan
            if plan:
                event(s, 'Phil 批准发布到：' + '、'.join(plan['channels'][c]['name'] for c in plan['channels']), gate)
        else:
            s['status'] = 'QUEUED'
            event(s, 'Phil 批准方案' + ('：' + note[:300] if note else ''), gate)
    if plan:
        spawn('publish', run_id)
    return wake(run_id)


def reject(run_id, gate, note, restart=None):
    note = base.decision_note(note)
    if len(note) < 2:
        raise ValueError('请写明修改意见')
    with edit_run(run_id) as s:
        if s['steps'].get(gate, {}).get('status') != 'waiting':
            raise ValueError('现在不需要确认，请刷新')
        allowed = [c['id'] for c in redo_choices(s)]
        restart = restart or allowed[0]
        if restart not in allowed:
            raise ValueError('请选择从哪一步修改')
        send_back(s, restart, note, gate, 'reject')
        event(s, f'Phil 退回，从「{by_id(s)[restart]["title"]}」修改：{note[:300]}', gate)
    return wake(run_id)


def send_back(s, target, note, gate, action):
    base.record_decision(s, gate, action, note)
    say(s, target, 'Phil', note)
    steps = by_id(s)
    s['rounds'] = {}
    for x in below(steps, [target]):
        s['diagnosed'].pop(x, None)
    reset(s, [target])
    other_next(s, target)
    s.update(status='QUEUED', error=None, paused=False)


def comment(run_id, note, restart=None):
    """Phil's remark at any time. It reaches every step that starts later; with a step chosen, that step is redone now."""
    note = base.decision_note(note)
    if len(note) < 2:
        raise ValueError('请先写下你的意见')
    with edit_run(run_id) as s:
        if s['status'] in FINAL:
            raise ValueError('任务已结束')
        if restart:
            if restart not in [c['id'] for c in redo_choices(s)]:
                raise ValueError('这一步还没有开始，不需要重做')
            send_back(s, restart, note, '过程中', 'comment')
            event(s, f'Phil 的意见，从「{by_id(s)[restart]["title"]}」修改：{note[:300]}', restart)
        else:
            base.record_decision(s, '过程中', 'comment', note)
            event(s, f'Phil 的意见（之后开始的步骤都会看到）：{note[:300]}')
    return wake(run_id)


def blocked_step(s, sid):
    if s['steps'].get(sid, {}).get('status') != 'blocked':
        raise ValueError('该项已处理，请刷新')
    return by_id(s)[sid], s['steps'][sid]


def decide(run_id, sid, note):
    note = base.decision_note(note)
    if len(note) < 2:
        raise ValueError('请先写下你的意见')
    with edit_run(run_id) as s:
        step, r = blocked_step(s, sid)
        base.record_decision(s, step['title'], 'answer', note)
        r.update(status='pending', job='answer', answer=note)
        r.pop('hold', None)
        s.update(status='QUEUED', paused=False)
        event(s, f'Phil 的意见：{note[:300]}', sid)
    return wake(run_id)


def retry(run_id, sid):
    with edit_run(run_id) as s:
        step, r = blocked_step(s, sid)
        for k in ('hold', 'faults', 'ask'):
            r.pop(k, None)
        job = r.pop('rejob', None)
        r.update(status='pending', attempts=0, **({'job': job} if job else {}))
        s['diagnosed'].pop(sid, None)
        s['rounds'].pop(step['id'], None)
        s.pop('fetch_retry', None)
        s.update(status='QUEUED', paused=False)
        event(s, f'Phil 要求重新执行「{step["title"]}」', sid)
    return wake(run_id)


def accept_issues(run_id, sid, note=''):
    note = base.decision_note(note)
    with edit_run(run_id) as s:
        step, r = blocked_step(s, sid)
        if missing := lacking(s, step):
            raise ValueError('这一步还缺少后面要用的文件，不能跳过：' + '、'.join(missing[:3]))
        base.record_decision(s, step['title'], 'answer', note)
        n = as_is(s, step)
        s.update(status='QUEUED', paused=False)
        event(s, f'Phil 同意「{step["title"]}」带着 {n} 项问题继续', sid)
    return wake(run_id)


def skip_data(run_id, item):
    with edit_run(run_id) as s:
        found = [(r, n) for r in s['steps'].values() for n in r.get('need') or [] if n['id'] == item]
        if not found:
            raise ValueError('该项已处理，请刷新')
        r, n = found[0]
        s.setdefault('skip_data', []).append(item)
        base.record_decision(s, '数据', 'approve', f'不使用「{n["name"]}」对应的数据，其余照常。受影响的分析相应缩小范围，并在论文的数据与局限部分如实说明。')
        s['open_issues'].append(dict(step='sources', severity='major', detail=f'按 Phil 的决定，未使用「{n["name"]}」的数据'))
        event(s, f'Phil 决定不使用「{n["name"]}」的数据')
        r['need'] = [x for x in r['need'] if x['id'] != item]
        if not r['need']:
            r.pop('need')
            r['status'] = 'pending'
            s['status'] = 'QUEUED'
    return wake(run_id)


def pause(run_id, at_once=False):
    with edit_run(run_id) as s:
        if s['status'] in FINAL:
            raise ValueError('任务已结束')
        if beating(s):
            s['pause'] = 'now' if at_once else True
            event(s, '正在停止' if at_once else '进行中的步骤完成后暂停')
        else:
            s.update(status='PAUSED', paused=True, error='已按你的要求暂停')
            s.pop('resume_at', None)
            event(s, '已暂停')
    return load_run(run_id)


def resume(run_id):
    with edit_run(run_id) as s:
        if s['status'] in FINAL:
            raise ValueError('任务已结束')
        s.update(pause=False, paused=False, revived=0)
        s.pop('fetch_retry', None)
        for r in s['steps'].values():
            r.pop('hold', None)
            if r['status'] == 'need':
                r.pop('need', None)
                r['status'] = 'pending'
        s['limited'], s['limited_until'] = {}, {}
        s.update(status='QUEUED', error=None)
        event(s, 'Phil 要求继续')
    return wake(run_id)


def cancel(run_id):
    with edit_run(run_id) as s:
        if s['status'] in FINAL:
            raise ValueError('任务已结束')
        if beating(s):
            s['cancel'] = True
            event(s, '正在终止')
        else:
            base.end(s)
    return load_run(run_id)


def revise(run_id, note, restart):
    """Correct an accepted paper. The public version stays until Phil accepts the new one."""
    note = base.decision_note(note)
    if len(note) < 2:
        raise ValueError('请写明要更正什么')
    with edit_run(run_id) as s:
        if s['status'] != 'ACCEPTED':
            raise ValueError('只有已验收的论文可以修订')
        if restart not in [c['id'] for c in redo_choices(s)]:
            raise ValueError('请选择从哪一步开始修订')
        for c in (s.get('publish') or {}).get('channels', {}).values():
            if c['state'] in ('PENDING', 'SENDING', 'UNKNOWN'):
                raise ValueError(f'{c["name"]} 的发布还没有结果，请先处理完再修订')
        before = copy.deepcopy({k: s[k] for k in ('steps', 'gates', 'rounds', 'open_issues', 'feedback', 'diagnosed', 'parts', 'fetched') if k in s})
        s.setdefault('revisions', []).append(dict(time=now(), note=note, restart=restart, publish=s.pop('publish', None), before=before))
        send_back(s, restart, note, 'H2', 'revise')
        event(s, f'Phil 要求修订（第 {len(s["revisions"]) + 1} 版），从「{by_id(s)[restart]["title"]}」开始：{note[:200]}', restart)
    return wake(run_id)


def roles_changed(ids):
    """Phil picked another model: steps of this role that are working now are stopped and continued by the new one."""
    st, count = settings(), 0
    for r in papers():
        if r['status'] in FINAL:
            continue
        with edit_run(r['id']) as s:
            steps = by_id(s)
            for sid, rec in s['steps'].items():
                step = steps.get(sid)
                role = (rec.get('acting') or {}).get('role') or (step or {}).get('role')
                if not step or role not in ids:
                    continue
                if rec['status'] == 'pending':
                    rec.pop('next', None)  # his choice counts more than the engine's
                    if (rec.get('hold') or {}).get('kind') == 'quota':
                        rec.pop('hold')
                elif rec['status'] == 'running' and rec.get('acting'):
                    a, job = rec['acting'], rec.get('job') or 'make'
                    probe = dict(s, steps={**s['steps'], sid: {k: v for k, v in rec.items() if k != 'next'}})
                    try:
                        _, p, model = choose(probe, step, st, job)
                    except cli.Paused:
                        continue
                    if (p, model) == (a['provider'], a.get('model')) or rec.get('unchecked'):
                        continue
                    rec.update(status='pending', attempts=max(rec.get('attempts', 1) - (job == 'make'), 0))
                    for k in ('token', 'acting', 'next'):
                        rec.pop(k, None)
                    if job == 'make':
                        say(s, sid, '程序', 'Phil 中途更换了模型。原路径上可能有没写完的文件，先核对，可用的保留，接着完成。')
                    event(s, f'Phil 更换了 {role} 的模型：{label(a["provider"])} 停止，由 {label(p)} 接着做', sid)
                    count += 1
    kick()
    return count


# ---------------------------------------------------------------- discussion (read-only)

def discuss(run_id, text, to=None):
    text = str(text or '').strip()
    if not 2 <= len(text) <= base.NOTE_MAX:
        raise ValueError(f'请写 2–{base.NOTE_MAX} 字')
    if to and not settings().get(to):
        raise ValueError(f'{label(to)} 已停用')
    with edit_run(run_id) as s:
        if s['status'] in FINAL:
            raise ValueError('任务已结束')
        if base.talking(s):
            raise ValueError('AI 正在回答上一个问题，请稍候')
        s.setdefault('discussion', []).append({'by': 'phil', 'text': text, 'time': now()})
        s['talk'] = dict(started=now(), to=to or '')
    spawn('answer', run_id)
    return load_run(run_id)


def talk_prompt(s, cfg):
    steps, talk = by_id(s, cfg), s['discussion']
    names = {'phil': 'Phil', **cli.LABEL}
    past = '\n\n'.join(f'【{names[m["by"]]}】{m["text"]}' + (f'\n{base.PROPOSAL}\n{m["proposal"]}' if m.get('proposal') else '') for m in talk[-13:-1] if m['by'] in names)
    done = [x for x in steps.values() if s['steps'].get(x['id'], {}).get('status') == 'done' and x['outputs']]
    return '\n\n'.join(header(s, role_of('R1', cfg), cfg) + [
        '# 当前任务：和 Phil 讨论\n你只有读取权限：不修改、不创建任何文件，也不写步骤报告。',
        '## 已完成的内容（按需打开）\n' + ('\n'.join(f'- {x["title"]}：\n{outputs_text(s, x)}' for x in done) or '（还没有）')] + (['## 之前的讨论\n' + past] if past else []) + [
        f'## Phil 现在说\n{talk[-1]["text"]}',
        '# 回答方式\n用中文直接回答，先结论后依据，通常不超过 500 字。界面只显示纯文本，不用表格和加粗。不确定的事实先核实或写明“未核实”。方案有错就直说，Phil 的想法有问题也说明理由并给建议。\n'
        f'如果讨论到现在需要修改，在最后另起一行写“{base.PROPOSAL}”，下面用编号列出截至目前全部修改要求，写清改哪一步的哪一处、改成什么，不超过 1500 字。不需要修改时不写这个标题。'])


def answer(run_id, invoke=None):
    s, cfg, msg = load_run(run_id), paper(), {}
    talk = s.get('discussion') or []
    if not s.get('talk') or not talk or talk[-1]['by'] != 'phil':
        return 'nothing-to-answer'
    engine = Engine(run_id, invoke)
    try:
        p = s['talk'].get('to') or 'claude'
        role = dict(role_of('R1', cfg), timeout=base.TALK_TIMEOUT)
        real = engine.invoke
        engine.invoke = lambda provider, text, folder, **kw: real(provider, text, folder, read=ROOT / '01_Research', **kw)
        try:
            out = engine.call(s, dict(id='讨论', title='讨论'), role, p, None, talk_prompt(s, cfg), f'talk.{sum(m["by"] == "phil" for m in talk):02d}', None, None)
        except Again:
            raise cli.Paused(f'{label(p)} 额度用尽，请换一个平台或稍后再问') from None
        text, _, proposal = re.sub(r'(?m)^#*\s*\**修改意见清单\**\s*[:：]?\s*$', base.PROPOSAL, out.get('text', '')).partition(base.PROPOSAL)
        if not (text.strip() or proposal.strip()):
            raise cli.Paused(f'{label(p)} 没有返回内容')
        msg = dict(by=p, text=re.sub(r'[\s-]+\Z', '', text)[:12000].strip(), proposal=proposal.strip())
    except Exception as e:
        msg = dict(by='error', text=str(e)[:400] if isinstance(e, cli.Paused) else f'{type(e).__name__}: {e}'[:400])
    finally:
        with edit_run(run_id) as live:
            live['discussion'].append(dict(msg, time=now()))
            live.pop('talk', None)
    return msg['by']


# ---------------------------------------------------------------- publishing and the daily job

def publish(run_id):
    import publisher
    return publisher.publish_run(run_id)


def daily():
    import gitsync, publisher
    out = dict(started=kick())
    try:
        out['metrics'] = publisher.sync_metrics(papers=True)
    except Exception as e:
        out['metrics'] = str(e)[:200]
    out['others'] = gitsync.kick('app', 'course')  # the updates of AI App and AI Course, each in its own process; this Windows task only starts them when no window has done it
    out['sync'] = gitsync.run() if gitsync.ready() and gitsync.due() else 'not due'
    return out


# ---------------------------------------------------------------- runs of the former platform

OLD = {'protocol': 'plan', 'literature': 'literature', 'sources': 'sources', 'download': 'download', 'data': 'data'}


def convert(old):
    """The same run in this flow. What is finished stays finished; experiments and everything later start here."""
    s = blank(old['id'], old['project'], old['project_name'], old['direction'])
    for k in ('created', 'decisions', 'references', 'discussion', 'usage', 'usage_log', 'history', 'models', 'limited', 'limited_until', 'skip_data', 'download', 'gates'):
        if k in old:
            s[k] = copy.deepcopy(old[k])
    if s['gates'].get('H1', {}).get('state') != 'approved' or old['steps']['protocol']['status'] != 'done':
        raise ValueError('只能接管方案已批准、实验协议已完成的任务')
    run = old['id']
    s['legacy'] = dict(scan=[], check_data=[f'08_Results/{run}/data/data_sources.md'],
                       plan=[f'00_Requirements/{run}/{n}' for n in ('brief.md', 'research_direction.md', 'protocol.md', 'protocol.json', 'brief.json')])
    keep = ('provider', 'model', 'effort', 'started', 'ended', 'seconds', 'summary', 'outputs', 'calls', 'check')
    for a, b in OLD.items():
        r = old['steps'][a]
        if r['status'] == 'done':
            s['steps'][b] = dict(status='done', attempts=r.get('attempts', 1), problems=[], **{k: r[k] for k in keep if k in r})
        else:
            s['steps'][b] = fresh(r)
            for f in old.get('feedback', {}).get(a, []):
                say(s, b, f['from'], f['text'])
            if old['status'] == 'BLOCKED' and old.get('current') == a:
                d = (old.get('diagnosis') or {}).get(a) or {}
                s['steps'][b].update(status='blocked', ask=dict(kind='question', text=d.get('phil_question') or old.get('error') or '', cause=d.get('root_cause') or '', time=now()))
    for x in ('scan', 'check_data'):
        s['steps'][x] = dict(status='done', attempts=0, calls=0, summary='接管前已由立项书、研究方向书和实验协议完成')
    s['steps']['H1'] = dict(status='done', attempts=0, calls=0, ended=s['gates']['H1'].get('time'))
    if old['steps']['experiment']['status'] == 'done':
        # the experiment already ran there: keep code and results, this flow adds statistics, figures and the reproduction list
        s['steps']['method'] = dict(status='done', attempts=0, calls=0, summary='接管前已完成：实验代码在 04_Code/' + run + '/experiments')
        s['legacy']['method'] = [f'04_Code/{run}/experiments', f'08_Results/{run}/experiments/run_log.md']
        s['steps']['experiment'] = fresh(old['steps']['experiment'])
        s['steps']['experiment']['previous'].pop('done', None)
        say(s, 'experiment', '程序', '旧流程已经运行过实验，代码、results.json 和 run_log.md 在原路径。先核对它们是否符合方案，可用的结果直接保留，不要重跑；只补做缺少的部分：统计分析、图表、analysis.md 和 reproduce.json。')
    elif old['steps']['experiment'].get('attempts'):
        say(s, 'method', '程序', '旧流程的正式实验没有做完，代码、检查点和部分结果可能在 04_Code/' + run + '/experiments 和 08_Results/' + run + '/experiments。先核对，可用的保留，接着完成。')
    names = {'brief': 'plan', 'direction': 'plan', 'protocol': 'plan', 'analysis': 'experiment'}
    s['open_issues'] = [dict(i, step=names.get(i.get('step'), i.get('step'))) for i in old.get('open_issues', []) if names.get(i.get('step'), i.get('step')) in s['steps']]
    s['fetched'], s['parts'] = [], []
    event(s, '任务已转入 AI Paper，已完成的内容和数据继续使用')
    return s


def moving():
    """Papers of the former platform that Phil has decided to continue here, still busy with their last step there."""
    out = []
    for p in RUNS.glob('R-*.json'):
        s = read_json(p) or {}
        if s.get('to_paper') and s.get('status') not in FINAL:
            out.append(s)
    return out


def takeover(run_id, wait=time.sleep):
    """Ask the former platform to stop after its present step, then continue here. Safe to call again."""
    with file_lock(PAPER_RUNS / f'{run_id}.takeover', timeout=0.5):
        while True:
            if (PAPER_RUNS / f'{run_id}.json').exists():
                return 'done'
            with edit_run(run_id) as old:
                if old['status'] in FINAL:
                    return 'finished'
                old['to_paper'] = True
                live = beating(old)
                if live and not old.get('pause'):
                    old['pause'] = True
                    event(old, '当前步骤完成后转入 AI Paper')
                if not live:
                    s = convert(old)
                    old.update(status='PAUSED', pause=False)  # the former platform does not start it again
                    old.pop('resume_at', None)
                    old.pop('need', None)
            if not live:
                write_json(PAPER_RUNS / f'{run_id}.json', s)
                moved = RUNS / 'moved' / f'{run_id}.json'
                moved.parent.mkdir(exist_ok=True)
                (RUNS / f'{run_id}.json').replace(moved)
                kick()
                return 'done'
            wait(15)


def setup(language=None, research_python=None, project=None):
    """First start on another computer: make the folders, note the settings, say in plain English what is missing."""
    import importlib.util
    change = {}
    if language:
        change['language'] = language
    if research_python:
        if not Path(research_python).is_file():
            raise SystemExit(f'Not found: {research_python}')
        change['research_python'] = str(Path(research_python).resolve())
    if change:
        common.save_settings(change)
    pid = common.add_project('R', project) if project else None
    for p in projects()['R']:
        for d in PROJECT_DIRS:
            (ROOT / p['id'] / d).mkdir(parents=True, exist_ok=True)
    missing = [n for m, n in (('requests', 'requests'), ('markdown_it', 'markdown-it-py'), ('win32cred', 'pywin32'), ('fitz', 'PyMuPDF'), ('numpy', 'numpy'), ('scipy', 'scipy'), ('pandas', 'pandas'),
                              ('matplotlib', 'matplotlib'), ('docx', 'python-docx'), ('rasterio', 'rasterio')) if not importlib.util.find_spec(m)]
    print('OK   ' if not missing else 'MISS ', 'Python packages', '' if not missing else '- run: python -m pip install ' + ' '.join(missing))
    box, ready = cli.toolbox(), []
    for k, why in (('git', 'Claude Code needs Git Bash'), ('soffice', 'LibreOffice turns the paper into a PDF')):
        print('OK   ' if box.get(k) else 'MISS ', k, '' if box.get(k) else '- ' + why)
    for p in cli.PROVIDERS:
        ok = cli.auth_status(p)[0]
        ready += [p] if ok else []
        print('OK   ' if ok else 'no   ', cli.LABEL[p], '- installed and signed in' if ok else '- not installed, or not signed in with a subscription')
    if ready and len(ready) < 2:
        common.save_settings({p: p in ready for p in cli.PROVIDERS})
        print('      Only one AI platform: it also does the reviews, always in a new session.')
    print('Research projects:', *(f'\n      {p["id"]}  {p["name"]}' for p in projects()['R']))
    good = not missing and bool(ready) and bool(box.get('git')) and bool(box.get('soffice'))
    print('Ready.' if good else 'Not ready yet: see the lines that begin with MISS, and sign in to at least one AI platform.')
    return dict(ready=good, missing=missing, platforms=ready, project=pid)


def show(run_id):
    """What the window shows, in short: what is waiting for a person."""
    s = load_run(run_id)
    steps, base_ = by_id(s), ROOT / s['project']
    print(run_id, s['status'], s.get('error') or '')
    print('folder:', base_)
    for x in steps.values():
        r = s['steps'].get(x['id'], {})
        if r.get('status') == 'waiting':
            print(f'\n{x["id"]} waits for your decision.')
            if x['id'] == 'H1':
                print('Read:', path_of('00_Requirements/{run}/plan.md', run_id))
                for d in open_decisions(s):
                    print(f'  {d["id"]}: {d["question"]}', *(f'\n     {o["id"]}) {o["text"]}' + ('   (recommended)' if str(o['id']) == str(d.get('recommend')) else '') for o in d['options']))
            else:
                print('Read:', *('\n  ' + path_of(f, run_id) for f in ('09_Documents/{run}/manuscript/manuscript.pdf', '10_Quality_Control/{run}/results_review.md', '10_Quality_Control/{run}/reproduction.md',
                                                                    '10_Quality_Control/{run}/paper_review.md', '10_Quality_Control/{run}/factcheck.md')))
        elif r.get('status') == 'blocked':
            print(f'\n{x["id"]} is blocked. Answer with: decide {run_id} {x["id"]} --note "..."\n  ' + str((r.get('ask') or {}).get('text') or r.get('summary') or ''))
    need = {n['id']: n for n in [*((s.get('download') or {}).get('need') or []), *(n for r in s['steps'].values() for n in r.get('need') or [])]}
    for n in need.values():
        print(f'\nData needed: {n["name"]}: {n["why"]}\n  then: resume {run_id}     or go on without it: skip-data {run_id} {n["id"]}')
        if n['id'] in downloader.accounts():
            print(f'  store the key: python 00_Platform/06_Python_Workers/keys.py data:{n["id"]}')


def main(argv=None):
    if sys.stdout is None:  # pythonw, started by the Windows task scheduler
        sys.stdout = open(os.devnull, 'w', encoding='utf-8')
    else:
        sys.stdout.reconfigure(encoding='utf-8')
    ap = argparse.ArgumentParser(description='AI Paper')
    sub = ap.add_subparsers(dest='cmd', required=True)
    a = sub.add_parser('new'); a.add_argument('direction'); a.add_argument('--project')
    for c in ('run', 'answer', 'publish', 'status', 'pause', 'resume', 'takeover'):
        sub.add_parser(c).add_argument('run_id')
    for c in ('kick', 'daily', 'validate'):
        sub.add_parser(c)
    a = sub.add_parser('setup'); a.add_argument('--language', choices=('en', 'zh')); a.add_argument('--research-python'); a.add_argument('--project')
    sub.add_parser('show').add_argument('run_id')
    a = sub.add_parser('approve'); a.add_argument('run_id'); a.add_argument('gate', choices=('H1', 'H2')); a.add_argument('--choose', nargs='*', default=[]); a.add_argument('--note', default='')
    a = sub.add_parser('reject'); a.add_argument('run_id'); a.add_argument('gate', choices=('H1', 'H2')); a.add_argument('--note', required=True); a.add_argument('--restart')
    a = sub.add_parser('comment'); a.add_argument('run_id'); a.add_argument('--note', required=True); a.add_argument('--restart')
    a = sub.add_parser('decide'); a.add_argument('run_id'); a.add_argument('step'); a.add_argument('--note', required=True)
    a = sub.add_parser('retry'); a.add_argument('run_id'); a.add_argument('step')
    a = sub.add_parser('skip-data'); a.add_argument('run_id'); a.add_argument('item')
    o = ap.parse_args(argv)
    if o.cmd == 'new':
        print(new_run(o.direction, o.project)['id'])
        kick()
    elif o.cmd == 'status':
        s = load_run(o.run_id)
        print(s['status'], s.get('error') or '')
        for x in by_id(s).values():
            r = s['steps'].get(x['id'], {})
            print(f'  {x["id"]:16} {r.get("status", ""):8} {r.get("provider") or "":7} {(r.get("summary") or "")[:80]}')
    elif o.cmd in ('pause', 'resume'):
        print(globals()[o.cmd](o.run_id)['status'])
    elif o.cmd == 'setup':
        return 0 if setup(o.language, o.research_python, o.project)['ready'] else 1
    elif o.cmd == 'show':
        show(o.run_id)
    elif o.cmd in ('approve', 'reject', 'comment', 'decide', 'retry', 'skip-data'):
        try:
            if o.cmd == 'approve':
                approve(o.run_id, o.gate, o.note, dict(x.split('=', 1) for x in o.choose if '=' in x))
            elif o.cmd == 'reject':
                reject(o.run_id, o.gate, o.note, o.restart)
            elif o.cmd == 'comment':
                comment(o.run_id, o.note, o.restart)
            elif o.cmd == 'decide':
                decide(o.run_id, o.step, o.note)
            elif o.cmd == 'retry':
                retry(o.run_id, o.step)
            else:
                skip_data(o.run_id, o.item)
        except ValueError as e:
            print(e)
            return 1
        print(o.run_id, load_run(o.run_id)['status'])
    elif o.cmd == 'validate':
        validate()
        print('paper.json OK')
    else:
        print(json.dumps(globals()[o.cmd](*([o.run_id] if hasattr(o, 'run_id') else [])), ensure_ascii=False, default=str))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except ValueError as e:  # a wrong run number or question: one line instead of a traceback
        sys.exit(str(e))
