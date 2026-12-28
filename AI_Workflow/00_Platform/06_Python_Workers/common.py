"""AI Workflow 4 · shared paths, registry loading, run storage and file locking.

Single source of truth: 00_Platform/07_System_Configuration/agents.json.
AIWF_ROOT may point to another root (used by the tests)."""
import json, os, re, sys, hashlib, msvcrt, time, contextlib, copy
from pathlib import Path
from datetime import datetime

ROOT = Path(os.environ.get('AIWF_ROOT') or Path(__file__).resolve().parents[2]).resolve()
PYTHON = str(Path(sys.executable).with_name('python.exe')) if Path(sys.executable).with_name('python.exe').is_file() else sys.executable  # the Python that runs this program, also when pythonw started it
CONDA = Path(os.environ.get('AIWF_CONDA') or sys.base_prefix)  # its installation, where other environments are looked for
CONFIG = ROOT / '00_Platform/07_System_Configuration/agents.json'
REGISTRY = ROOT / '05_Management/02_Task_Registry'
RUNS = REGISTRY / 'runs'
PROJECTS = REGISTRY / 'projects.json'
SETTINGS = REGISTRY / 'settings.json'
LOGS = ROOT / '05_Management/07_System_Logs'
PAPER = ROOT / '06_AI_Paper'  # the research flow has its own engine, roles and run records
PAPER_RUNS = PAPER / 'runs'
APP = ROOT / '07_AI_App'  # so has the software flow
APP_RUNS = APP / 'runs'
COURSE = ROOT / '08_AI_Course'  # and the course flow
COURSE_RUNS = COURSE / 'runs'
OWN = ('paper', 'app', 'course')  # value of run['flow'] for runs that do not belong to this platform's own scheduler
USAGE = ROOT / '05_Management/03_Resource_Scheduling/usage.jsonl'
LINES = ('R', 'S', 'E')
DEFAULT_SETTINGS = {'claude': True, 'codex': True, 'switch': True, 'role_notes': {}, 'role_provider': {}, 'role_cross': {}, 'data_accounts': [], 'research_repo': '', 'github_sync': True, 'course_sync': True, 'software_sync': True, 'effort': '', 'language': 'zh', 'research_python': ''}
SEED_PROJECTS = {
    'R': [('01_Remote_Sensing_Comparison', '遥感影像对比'), ('02_Soil_Erosion', '土壤侵蚀'),
          ('03_Ecological_Assessment', '生态评估'), ('04_Mineral_Exploration', '矿产勘查')],
    'S': [('01_Translation', '实时翻译'), ('02_Subtitle', '字幕工具'),
          ('03_Supermarket_Comparison', '超市比价'), ('04_Utility_Tools', '实用工具')],
    'E': [('01_Remote_Sensing_Courses', '遥感课程'), ('02_Python_Courses', 'Python 课程'),
          ('03_Deep_Learning_Courses', '深度学习课程'), ('04_Scientific_Research_Courses', '科研方法课程')]}
PROJECT_DIRS = ('00_Requirements', '01_Raw_Data', '02_Processed_Data', '03_Models', '04_Code', '05_Images',
                '06_Audio', '07_Videos', '08_Results', '09_Documents', '10_Quality_Control', '11_Products', '12_Logs')


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def safe(path):
    """Resolve a path and refuse anything outside ROOT or crossing a link/junction."""
    path = Path(path)
    if not path.is_absolute():
        path = ROOT / path
    if '..' in path.parts:
        raise ValueError('路径不能包含 ..')
    path = Path(os.path.abspath(path))
    if not path.is_relative_to(ROOT):
        raise ValueError('路径超出 AI_Workflow 根目录')
    cur = ROOT
    for part in path.relative_to(ROOT).parts:
        cur = cur / part
        if cur.is_symlink() or (hasattr(cur, 'is_junction') and cur.is_junction()):
            raise ValueError('不支持链接或 junction 路径')
    return path


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    for _ in range(20):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, path)


def read_json(path, default=None):
    for n in range(40):
        try:
            return json.loads(Path(path).read_text(encoding='utf-8-sig'))
        except FileNotFoundError:
            return copy.deepcopy(default)
        except PermissionError:  # another thread or process is replacing the file at this moment
            if n == 39:
                raise
            time.sleep(0.05)


@contextlib.contextmanager
def file_lock(path, timeout=30.0):
    """Exclusive cross-process lock held only for short read-modify-write sections."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, 'a+b')
    deadline = time.monotonic() + timeout
    while True:
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            break
        except OSError:
            if time.monotonic() > deadline:
                f.close()
                raise TimeoutError('等待文件锁超时：' + path.name)
            time.sleep(0.05)
    try:
        yield
    finally:
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        f.close()


# ---------------------------------------------------------------- registry

def registry():
    return json.loads(CONFIG.read_text(encoding='utf-8'))


def roles(reg=None):
    reg = reg or registry()
    return {r['id']: r for r in reg['roles']}


PLATFORMS = ('claude', 'codex')
CROSS = ('off', 'fix', 'check')  # not at all / the other platform corrects after an error / the other platform always checks


def role_choice(st, role):
    """(platform, model) Phil picked for a role on the workbench; (None, None) = default, model None = strongest."""
    platform, _, model = str(st.get('role_provider', {}).get(role['id']) or '').partition(':')
    return (platform, model or None) if platform in PLATFORMS else (None, None)


def cross_policy(st, role, platform):
    """How work made by this role on this platform is cross-validated. Unless Phil picks otherwise, Codex work is always checked."""
    mine = st.get('role_cross', {}).get(role['id'])
    return mine if mine in CROSS else 'check' if platform == 'codex' else role.get('cross', 'fix')


def expand(line, reg=None, st=None):
    """Return the fully expanded, ordered step list for a line. 'solo' = only this platform makes and corrects the step."""
    reg = reg or registry()
    st = settings() if st is None else st
    spec = reg['lines'][line]
    steps = []
    for raw in spec['steps']:
        if 'use' in raw:
            step = dict(copy.deepcopy(reg['templates'][raw['use']]), id=raw['use'])
            step.update({k: v for k, v in raw.items() if k != 'use'})
        else:
            step = copy.deepcopy(raw)
        step.setdefault('inputs', [])
        step.setdefault('outputs', [])
        step.setdefault('task', '')
        steps.append(step)
    ids = [s['id'] for s in steps]
    all_roles = roles(reg or registry())
    h1 = next((i for i, s in enumerate(steps) if s.get('gate') == 'H1'), -1)
    line_work = [s['id'] for i, s in enumerate(steps)
                 if i > h1 and s['kind'] == 'work' and s.get('role', '')[:1] == line]

    def resolve(value):
        if value == '@product':
            return list(spec['product_steps'])
        if value == '@line':
            return line_work
        out = []
        for v in value or []:
            out.extend(resolve(v) if isinstance(v, str) and v.startswith('@') else [v])
        return out

    for i, s in enumerate(steps):
        s['index'] = i
        role = all_roles.get(s.get('role'))
        if s['kind'] == 'work' and role:
            p = role_choice(st, role)[0] or role['executor']
            if p in PLATFORMS and cross_policy(st, role, p) == 'off':
                s['solo'] = p
        s['inputs'] = resolve(s['inputs'])
        if s['kind'] == 'review':
            s['reviews'] = resolve(s.get('reviews'))
            s['rework'] = resolve(s.get('rework'))
            s.setdefault('max_rounds', 1)
        for ref in s['inputs'] + s.get('reviews', []) + s.get('rework', []):
            if ref not in ids or ids.index(ref) >= i:
                raise ValueError(f'{line}.{s["id"]} 引用了不存在或位于其后的步骤 {ref}')
    if len(set(ids)) != len(ids):
        raise ValueError(line + ' 步骤编号重复')
    return steps


def validate_registry(reg=None):
    reg = reg or registry()
    known = roles(reg)
    for line in LINES:
        steps = expand(line, reg)
        gates = [s['gate'] for s in steps if s['kind'] == 'gate']
        if gates != ['H1', 'H2'] or steps[-1].get('gate') != 'H2':
            raise ValueError(line + ' 必须且只能有 H1、H2 两个人工关卡，H2 在最后')
        for s in steps:
            if s.get('platform') not in (None, *PLATFORMS):
                raise ValueError(f'{line}.{s["id"]} platform 无效')
            if s['kind'] in ('work', 'review', 'package', 'fetch') and s['role'] not in known:
                raise ValueError(f'{line}.{s["id"]} 角色 {s.get("role")} 未登记')
            if s['kind'] == 'review' and known[s['role']]['executor'] not in ('cross', 'claude', 'codex'):
                raise ValueError(f'{s["role"]} 审查角色执行方无效')
        for p in reg['lines'][line]['product_steps']:
            if p not in [s['id'] for s in steps]:
                raise ValueError(line + ' 成品步骤不存在：' + p)
    return True


def path_of(template, run):
    return template.replace('{run}', run)


# ---------------------------------------------------------------- projects and settings

def product_dir(s):
    """Archive of the version being made: 11_Products/<run>, later versions <run>_v2, _v3 …"""
    n = len(s.get('revisions') or []) + 1
    return safe(ROOT / s['project'] / '11_Products' / (s['id'] + (f'_v{n}' if n > 1 else '')))


def projects():
    data = read_json(PROJECTS)
    if data is None:
        data = {k: [dict(id=f'{dept}/{d}', name=n) for d, n in SEED_PROJECTS[k]]
                for k, dept in zip(LINES, ('01_Research', '02_Software', '03_Education'))}
        write_json(PROJECTS, data)
    return data


def add_project(line, name):
    name = re.sub(r'\s+', ' ', str(name)).strip()
    if not 1 <= len(name) <= 60:
        raise ValueError('项目名称需 1–60 个字符')
    reg = registry()
    dept = reg['lines'][line]['department']
    with file_lock(REGISTRY / 'projects.lock'):
        data = projects()
        for p in data[line]:
            if p['name'].casefold() == name.casefold():
                return p['id']
        numbers = [int(m.group(1)) for p in data[line] if (m := re.match(r'.+/(\d{2})_', p['id']))]
        n = max(numbers + [0]) + 1
        slug = re.sub(r'[^A-Za-z0-9]+', '_', name).strip('_')[:40] or 'Project'
        pid = f'{dept}/{n:02d}_{slug}'
        base = safe(ROOT / pid)
        base.mkdir(parents=True, exist_ok=True)
        for d in PROJECT_DIRS:
            (base / d).mkdir(exist_ok=True)
        data[line].append(dict(id=pid, name=name))
        write_json(PROJECTS, data)
    return pid


def settings():
    s = read_json(SETTINGS, {})
    return {**DEFAULT_SETTINGS, **s}


def save_settings(change):
    with file_lock(REGISTRY / 'settings.lock'):
        s = settings()
        s.update(change)
        write_json(SETTINGS, s)
        return s


# ---------------------------------------------------------------- runs

def run_path(run_id):
    if not re.fullmatch(r'[RSE]-\d{8}-\d{6}(-\d+)?', run_id or ''):
        raise ValueError('运行编号无效')
    folder = dict(R=PAPER_RUNS, S=APP_RUNS, E=COURSE_RUNS).get(run_id[0])
    mine = folder / (run_id + '.json') if folder else None
    return mine if mine and mine.exists() else RUNS / (run_id + '.json')


_ids = {}


def step_ids(line):
    mark = CONFIG.stat().st_mtime_ns
    if _ids.get('mark') != mark:
        reg = registry()
        _ids.update({k: [x.get('id') or x['use'] for x in reg['lines'][k]['steps']] for k in LINES}, mark=mark)
    return _ids[line]


def adopt(s):
    """A run started before a flow change gets the new steps; ones it has already passed are marked as not used."""
    if s.get('flow') in OWN:
        return s
    ids = step_ids(s['line'])
    if s.get('order') == ids or not s.get('order'):
        return s
    old, cur = s['order'], s.get('cursor', 0)
    at = next((ids.index(x) for x in old[cur:] if x in ids), len(ids)) if cur < len(old) else len(ids)
    for i, x in enumerate(ids):
        if x not in s['steps']:
            s['steps'][x] = dict(status='done', attempts=0, calls=0, summary='本次运行经过这里时还没有这一步') if i < at else dict(status='pending', attempts=0, calls=0)
    s.update(order=ids, cursor=at)
    return s


def load_run(run_id):
    data = read_json(run_path(run_id))
    if data is None:
        raise ValueError('运行不存在：' + run_id)
    return adopt(data)


@contextlib.contextmanager
def edit_run(run_id):
    path = run_path(run_id)
    with file_lock(path.with_suffix('.lock')):
        data = load_run(run_id)
        yield data
        data['updated'] = now()
        write_json(path, data)


def paper():
    """Roles, steps and limits of AI Paper."""
    return json.loads((PAPER / 'config/paper.json').read_text(encoding='utf-8'))


def paper_steps(s, cfg=None):
    """Steps of an AI Paper run. Data sources that can be processed independently get a step each."""
    out = []
    for x in (cfg or paper())['steps']:
        x = copy.deepcopy(x)
        if x['id'] == 'data':
            for p in s.get('parts') or []:
                here = '{run}/' + p['id']
                out.append(dict(id='data-' + p['id'], phase=x['phase'], kind='work', role=x['role'], title='数据处理：' + p['title'], needs=['plan', 'sources'], part=p['id'], minutes=x.get('minutes', 40),
                                task=f'只处理这一组数据：{"、".join(p["paths"])}。要做的事：{p["todo"]}\n完成质检和预处理，不改动原始文件。其他组由别人同时处理，不要碰它们的目录；统一网格和样本划分由后面的「{x["title"]}」完成。'
                                     '说明文件写清：来源、版本、时段、网格、单位、NoData、缺失情况、处理方法、输出文件和已知问题。',
                                outputs=[dict(path=f'08_Results/{{run}}/data/parts/{p["id"]}.md', kind='md', min=300), dict(path='02_Processed_Data/' + here, kind='dir', min=1),
                                         dict(path='04_Code/{run}/data/' + p['id'], kind='dir', pattern='*.py', min=1)]))
                x['needs'].append('data-' + p['id'])
        out.append(x)
    for i, x in enumerate(out):
        x.update(index=i, inputs=x.get('needs', []))
        for k, v in (('outputs', []), ('reviews', []), ('rework', []), ('task', '')):
            x.setdefault(k, v)
    return out


def app():
    """Roles, steps and limits of AI App."""
    return json.loads((APP / 'config/app.json').read_text(encoding='utf-8'))


def app_steps(s, cfg=None):
    """Steps of an AI App run. New software has no code to copy, a small change has no design, and modules that Phil approved
    with the plan get a step each before the developer puts them together."""
    size, out = s.get('size') or '', []
    drop = {'copy'} if size not in ('upgrade', 'small') else set()
    if size == 'small':
        drop.add('design')
    for x in (cfg or app())['steps']:
        if x['id'] in drop:
            continue
        x = copy.deepcopy(x)
        x['needs'] = [n for n in x.get('needs', []) if n not in drop]
        if x['id'] == 'develop' and s.get('modules'):
            first, apart = list(x['needs']), []
            for m in s['modules']:
                sid, folder = 'develop-' + m['id'], '04_Code/{run}'
                before = [] if m.get('parallel') else list(apart)
                out.append(dict(id=sid, phase=x['phase'], kind='work', role=x['role'], title='开发：' + m['title'], needs=first + before, part=m['id'], minutes=x.get('minutes', 60),
                                task=f'这个软件分模块开发，你只写「{m["title"]}」：{m["todo"]}\n只新建或修改这些文件（相对 04_Code/{{run}}/ 下的代码文件夹）：{"、".join(m["files"])}。'
                                     '其他模块可能由别人同时编写，不要碰它们的文件，也不要写解决方案文件和 build.json；接口以技术设计为准。写好本模块的单元测试。整个软件的合并、编译和 build.json 由后面的「开发」完成。',
                                outputs=[dict(path=folder, kind='dir', min=1, check='code')]))
                apart.append(sid)
            x['needs'] += apart
            x['task'] = '各模块已经写好。把它们合并成完整的软件，解决接口不一致，补齐还没写的部分和整体测试。\n' + x['task']
        out.append(x)
    for i, x in enumerate(out):
        x.update(index=i, inputs=x.get('needs', []))
        for k, v in (('outputs', []), ('reviews', []), ('rework', []), ('task', '')):
            x.setdefault(k, v)
    return out


def course():
    """Roles, steps, voices and limits of AI Course."""
    return json.loads((COURSE / 'config/course.json').read_text(encoding='utf-8'))


def course_steps(s, cfg=None):
    """Steps of an AI Course run. A step marked 'each' exists once per episode; episodes only meet where a step needs all of them."""
    raw = (cfg or course())['steps']
    eps = s.get('episodes') or [dict(id='ep01', title='')]  # before the plan is written nobody knows how many there are
    many, out = {x['id'] for x in raw if x.get('each')}, []

    def names(ids, ep):
        return [i for n in ids for i in ([n] if n not in many else [f'{n}-{ep["id"]}'] if ep else [f'{n}-{e["id"]}' for e in eps])]

    def make(x, ep=None):
        x = copy.deepcopy(x)
        if ep:
            x = json.loads(json.dumps(x).replace('{ep}', ep['id']))
            x.update(id=f'{x["id"]}-{ep["id"]}', part=ep['id'], title=f'{x["title"]}：第 {int(ep["id"][2:])} 集')
            if x.get('group'):
                x['group'] += '-' + ep['id']
        for k in ('needs', 'reviews', 'rework'):
            x[k] = names(x.get(k, []), ep)
        return x

    done = set()
    for i, x in enumerate(raw):
        if x['id'] in done:
            continue
        if not x.get('each'):
            out.append(make(x))
            continue
        block = []  # neighbouring steps of one episode stay together
        for y in raw[i:]:
            if not y.get('each') or y['phase'] != x['phase']:
                break
            block.append(y)
        out += [make(y, ep) for ep in eps for y in block]
        done |= {y['id'] for y in block}
    for i, x in enumerate(out):
        x.update(index=i, inputs=x.get('needs', []))
        for k, v in (('outputs', []), ('task', '')):
            x.setdefault(k, v)
    return out


def steps_of(s):
    own = dict(paper=paper_steps, app=app_steps, course=course_steps).get(s.get('flow'))
    return own(s) if own else expand(s['line'])


def list_runs(papers=False):
    """Runs of this platform; with papers=True also the ones of AI Paper, AI App and AI Course."""
    RUNS.mkdir(parents=True, exist_ok=True)
    out = []
    for p in sorted([*RUNS.glob('*.json'), *(PAPER_RUNS.glob('*.json') if papers else []), *(APP_RUNS.glob('*.json') if papers else []), *(COURSE_RUNS.glob('*.json') if papers else [])], key=lambda p: p.name, reverse=True):
        try:
            out.append(adopt(json.loads(p.read_text(encoding='utf-8'))))
        except (ValueError, OSError):
            continue
    return out


# ---------------------------------------------------------------- usage ledger (额度规划)

def append_usage(entry):
    USAGE.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(USAGE.with_suffix('.lock')):
        with open(USAGE, 'a', encoding='utf-8') as f:
            f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def usage_entries(hours=None):
    if not USAGE.exists():
        return []
    cut = None
    if hours:
        from datetime import timedelta
        cut = datetime.now().astimezone() - timedelta(hours=hours)
    out = []
    for line in USAGE.read_text(encoding='utf-8').splitlines()[-20000:]:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if cut is None or datetime.fromisoformat(e['time']) >= cut:
            out.append(e)
    return out


def usage_summary(reg=None):
    reg = reg or registry()
    b = reg['budget']
    out = {}
    for p, caps in b['providers'].items():
        win = [e for e in usage_entries(b['window_hours']) if e['provider'] == p]
        day = [e for e in usage_entries(24) if e['provider'] == p]
        out[p] = dict(window=len(win), window_cap=caps['calls_per_window'], day=len(day), day_cap=caps['calls_per_day'],
                      tokens_day=sum(e.get('input_tokens', 0) + e.get('output_tokens', 0) for e in day),
                      cost_equiv_day=round(sum(e.get('cost_usd', 0) for e in day), 2))
    return out
