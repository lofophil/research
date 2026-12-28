"""Subscription agent gateway: runs Claude Code or Codex as a working agent inside one project folder.

No API keys and no paid endpoints: both CLIs use the existing logged-in subscriptions."""
import os, re, json, glob, shutil, subprocess, tempfile, threading, time
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from common import ROOT, LOGS, PYTHON, CONDA, registry, settings, read_json, write_json, file_lock

PROVIDERS = ('claude', 'codex')
LABEL = {'claude': 'Claude Code', 'codex': 'Codex'}
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


STOP_POLL = 3.0


def peer(p):
    return PROVIDERS[1 - PROVIDERS.index(p)]


class Paused(Exception):
    """Stop this step without blaming the content (quota, login, service)."""


class Swapped(Exception):
    """Phil gave this role to another model while it was working; the engine starts the work again with the new one."""


class Later(Paused):
    """Try again by itself after some minutes, e.g. when a data site is unreachable."""
    def __init__(self, text, minutes=30):
        super().__init__(text)
        self.minutes = minutes


class Need(Paused):
    """Only Phil can provide something: a data account or a file."""
    def __init__(self, text, items):
        super().__init__(text)
        self.items = items


class Limit(Paused):
    """Quota used up. resets = when the vendor says it is available again (None = not stated)."""
    def __init__(self, text, resets=None):
        self.resets = resets
        super().__init__(text)


MONTHS = 'jan feb mar apr may jun jul aug sep oct nov dec'.split()
CLOCK = re.compile(r'(?:resets?|try again)\s+(?:at\s+|on\s+)?(?:(?P<mon>[a-z]{3,9})\.?\s+(?P<day>\d{1,2})(?:st|nd|rd|th)?,?\s+(?:(?P<year>20\d\d),?\s+)?(?:at\s+)?)?'
                   r'(?P<h>\d{1,2})(?::(?P<m>\d\d))?\s*(?P<ap>am|pm)(?:\s*\((?P<tz>[\w/+-]+)\))?', re.I)


def reset_time(text, at=None):
    """'resets 3pm (Australia/Sydney)' (Claude Code), 'try again at Dec 20th, 2026 3:15 PM' (Codex), 'try again in 2 hours', epoch seconds."""
    at = at or datetime.now().astimezone()
    out = None
    m = re.search(r'(?:resets_at"?\s*:\s*|limit reached\|)(\d{10})\b', text)
    n = re.search(r'(?:resets?|try again)\s+in\s+((?:\d+\s*(?:days?|hours?|hrs?|minutes?|mins?|[dhm])\b[\s,]*(?:and\s+)?)+)', text, re.I)
    c = CLOCK.search(text)
    try:
        if m:
            out = datetime.fromtimestamp(int(m.group(1))).astimezone()
        elif c:
            zone = at.tzinfo
            if c['tz']:
                try:
                    from zoneinfo import ZoneInfo
                    zone = ZoneInfo(c['tz'])
                except Exception:  # Windows without tzdata: the CLI prints this computer's own zone
                    zone = None
            here = at.astimezone(zone)
            out = here.replace(hour=int(c['h']) % 12 + (12 if c['ap'].lower() == 'pm' else 0), minute=int(c['m'] or 0), second=0, microsecond=0)
            if c['mon']:
                out = out.replace(year=int(c['year'] or here.year), month=MONTHS.index(c['mon'][:3].lower()) + 1, day=int(c['day']))
                if not c['year'] and out < here - timedelta(days=2):
                    out = out.replace(year=here.year + 1)
            elif out < here - timedelta(minutes=10):
                out += timedelta(days=1)
        elif n:
            unit = dict(d=86400, h=3600, m=60)
            out = at + timedelta(seconds=sum(int(x) * unit[u[0].lower()] for x, u in re.findall(r'(\d+)\s*([a-z]+)', n.group(1), re.I)))
    except (ValueError, OSError, OverflowError):
        return None
    return out if out and at - timedelta(days=2) < out < at + timedelta(days=32) else None


class ServiceError(Paused):
    def __init__(self, provider, category, detail, code=None):
        self.provider, self.category, self.code = provider, category, code
        super().__init__(f'{LABEL.get(provider, provider)} · {detail}' + (f'（退出码 {code}）' if code is not None else ''))


def classify(provider, code, text):
    def m(p):
        return re.search(p, text, re.I)
    if m(r'does not support this model|model_not_found|model is not supported|issue with the selected model|uses usage credits|requires a newer version of codex'):
        return ServiceError(provider, 'model', '当前账号或 CLI 版本不能使用所选模型，请更新对应的桌面应用，或在「角色团队」改选模型后继续（不会自动改用较弱的模型）', code)
    if m(r'\b401\b|authentication_error|not logged in|please (?:log|sign) in|invalid_grant|refresh_token'):
        return ServiceError(provider, 'auth', '登录失效，请重新登录该 CLI', code)
    if m(r'usage[_ -]?limit|hit your .{0,24}limit|(?:hour|weekly|session|opus|sonnet) limit reached|limit reached\||reached your .{0,24}limit|quota.exceeded|insufficient_quota|out of .{0,20}usage'):
        when = reset_time(text)
        return Limit(f'{LABEL[provider]} · 订阅额度用尽' + (when.astimezone().strftime('，预计 %m-%d %H:%M 恢复') if when else '，未给出恢复时间'), when)
    for pattern, cat, detail in [
            (r'429\b|rate[_ -]?limit|too many requests', 'throttle', '请求过于频繁，稍后继续'),
            (r'\b(?:500|502|503|504)\b|overloaded|temporarily unavailable', 'unavailable', '服务暂不可用'),
            (r'context_length_exceeded|context window|prompt is too long', 'context', '上下文过长'),
            (r'unrecognized|unexpected argument|unknown option|unknown flag', 'cli', 'CLI 参数与当前版本不兼容'),
            (r'ENOENT|cannot find module|not recognized as', 'install', '本机 CLI 组件缺失'),
            (r'network|timed? out|ECONN|dns|certificate|socket', 'network', '网络中断')]:
        if m(pattern):
            return ServiceError(provider, cat, detail, code)
    return ServiceError(provider, 'unknown', 'CLI 异常退出，原因未识别', code)


# ---------------------------------------------------------------- newest CLI and strongest model

MODELS = ROOT / '05_Management/03_Resource_Scheduling/models.json'
EFFORTS = ('low', 'medium', 'high', 'xhigh', 'max')
WEAKER = re.compile(r'fast|affordable|efficient|balanced|legacy|previous|easier|simpler|mini\b|review model', re.I)


def version_key(text):
    m = re.search(r'(\d+)\.(\d+)\.(\d+)(?:-([\w.]+))?', text or '')
    if not m:
        return (0, 0, 0, 0, ())
    return (*map(int, m.group(1, 2, 3)), 0 if m.group(4) else 1, tuple(int(x) for x in re.findall(r'\d+', m.group(4) or '')))


def strongest(catalog):
    """The vendor lists models by priority; skip those it describes itself as fast, cheap or superseded."""
    shown = sorted((m for m in catalog if m.get('visibility') == 'list'), key=lambda m: m.get('priority', 999))
    best = [m for m in shown if not WEAKER.search(m.get('description') or '')] or shown
    return best[0] if best else None


def _ask_cli(args, timeout=60):
    return subprocess.run(args, capture_output=True, timeout=timeout, env=_env(), creationflags=NO_WINDOW).stdout.decode('utf-8', 'replace')


def locate(provider):
    """Newest installed CLI. The copies inside the desktop apps update with those apps, so new models arrive by themselves."""
    seen, found = (read_json(MODELS, {}) or {}).get('versions', {}), []
    for pattern in registry()['providers'][provider]['exe']:
        for path in glob.glob(_expand(pattern)):
            key = f'{path}|{int(os.path.getmtime(path))}'
            try:
                ver = seen.get(key) or _ask_cli([path, '--version']).strip()
            except (OSError, subprocess.TimeoutExpired):
                continue
            if version_key(ver)[:3] != (0, 0, 0):
                seen[key] = ver
                found.append((version_key(ver), path, ver))
    if not found:
        raise ServiceError(provider, 'install', '找不到可用的 CLI，请安装或打开对应的桌面应用')
    _, path, ver = max(found)
    return path, ver, {k: v for k, v in seen.items() if os.path.exists(k.split('|')[0])}


def _effort(want, levels):
    return ([e for e in EFFORTS[:EFFORTS.index(want) + 1] if e in levels] or levels[:1] or ['high'])[-1]


def pick(provider, model=None):
    """Strongest model, or the one Phil chose for a role. A chosen model that is gone stops the step instead of being replaced."""
    use = select(provider)
    if not model:
        return use
    known = {c['model']: c.get('levels') or list(EFFORTS) for c in (use['catalog'] if provider == 'codex' else registry()['providers']['claude']['choices'])}
    if model not in known:
        raise ServiceError(provider, 'model', f'所选模型 {model} 已不可用，请在「角色团队」重新选择')
    return dict(use, model=model, effort=_effort(settings().get('effort') or registry()['providers'][provider]['effort'], known[model]))


def model_options():
    """Entries of the model drop-down list on the role cards."""
    data = read_json(MODELS, {}) or {}
    a, b, reg = data.get('claude') or {}, data.get('codex') or {}, registry()['providers']
    real = a.get('resolved') or {}
    now_ = lambda m: f'，当前 {m}' if m else ''
    return [dict(value='claude', platform='claude', label='最强（自动更新' + now_(real.get('opus') or a.get('last_used')) + '）')] + \
           [dict(value='claude:' + c['model'], platform='claude', label=f'{c["name"]}（自动更新' + now_(real.get(c['model'])) + '）') for c in reg['claude']['choices']] + \
           [dict(value='codex', platform='codex', label='最强（自动更新' + now_(b.get('model')) + '）')] + \
           [dict(value='codex:' + c['model'], platform='codex', label=c['name']) for c in b.get('catalog') or []]


def select(provider, refresh=False):
    """{'exe','version','model','effort'} for the strongest model this machine can use. Checked again every 6 hours or after an update."""
    cfg = registry()['providers'][provider]
    exe, ver, seen = locate(provider)
    old = (read_json(MODELS, {}) or {}).get(provider) or {}
    want = settings().get('effort') or cfg['effort']
    known = not refresh and (provider == 'claude' or old.get('catalog')) and old.get('exe') == exe and old.get('version') == ver and time.time() - old.get('checked', 0) < 6 * 3600
    if known:
        model, levels, catalog = old['model'], old.get('levels') or list(EFFORTS), old.get('catalog') or []
    elif provider == 'claude':
        catalog, levels = [], list(EFFORTS)  # an old CLI maps the alias to an old Opus, so name the model there
        model = cfg['model'] if version_key(ver) >= version_key(cfg['alias_from']) else cfg['model_id']
    else:
        try:
            listed = json.loads(_ask_cli([exe, 'debug', 'models']))['models']
            top = strongest(listed)
        except (ValueError, KeyError, OSError, subprocess.TimeoutExpired):
            top = None
        if not top:
            raise ServiceError(provider, 'model', '读不到 Codex 模型目录，无法确定最强模型，请打开 Codex 应用后重试')
        catalog = [dict(model=m['slug'], name=m.get('display_name') or m['slug'], levels=[x['effort'] for x in m.get('supported_reasoning_levels', []) if x.get('effort') in EFFORTS])
                   for m in sorted(listed, key=lambda m: m.get('priority', 999)) if m.get('visibility') == 'list']
        model, levels = top['slug'], next((m['levels'] for m in catalog if m['model'] == top['slug']), [])
    out = dict(exe=exe, version=ver, model=model, effort=_effort(want, levels), levels=levels, catalog=catalog,
               checked=old['checked'] if known else time.time())
    if out != {k: old.get(k) for k in out}:
        with file_lock(MODELS.with_suffix('.lock')):
            data = read_json(MODELS, {}) or {}
            data['versions'] = seen
            data[provider] = {**{k: v for k, v in old.items() if k in ('last_used', 'resolved')}, **out}
            write_json(MODELS, data)
    return out


def remember(provider, model, asked=None):
    """What the vendor reported for the last call; asked = the name that was requested, e.g. an alias."""
    if model:
        with file_lock(MODELS.with_suffix('.lock')):
            data = read_json(MODELS, {}) or {}
            mine = data.setdefault(provider, {})
            if asked in (None, mine.get('model')):
                mine['last_used'] = model
            if asked:
                mine.setdefault('resolved', {})[asked] = model
            write_json(MODELS, data)


# ---------------------------------------------------------------- local toolbox

def toolbox():
    """Tools the agents may call, detected on this machine (no installs)."""
    media = CONDA / 'envs/podcast-video'
    own = settings().get('research_python')  # another computer: python paper.py setup --research-python ...

    def place(usual, name):
        return Path(usual) if Path(usual).exists() else Path(shutil.which(name) or usual)
    found = {
        'python': Path(PYTHON),
        'python_research': Path(own) if own else CONDA / 'envs/sierraleone/python.exe',
        'python_media': media / 'python.exe',
        'ffmpeg': media / 'Library/bin/ffmpeg.exe',
        'ffprobe': media / 'Library/bin/ffprobe.exe',
        'dotnet': Path(r'C:\Program Files\dotnet\dotnet.exe'),
        'soffice': place(r'C:\Program Files\LibreOffice\program\soffice.exe', 'soffice'),
        'git': place(r'C:\Program Files\Git\cmd\git.exe', 'git'),
        'bash': Path(r'C:\Program Files\Git\bin\bash.exe'),
        'node': place(r'C:\Program Files\nodejs\node.exe', 'node'),
    }
    return {k: (str(v) if v.exists() else None) for k, v in found.items()}


TOOL_NOTES = {
    'python': '通用 Python',
    'python_research': '科研环境（遥感/GDAL/rasterio）',
    'python_media': '媒体环境（manim 0.21、faster-whisper；无 LaTeX，Manim 请用 Text 而非 MathTex）',
    'ffmpeg': '视频合成与转码', 'ffprobe': '读取音视频时长',
    'dotnet': '.NET SDK 8/9（WPF/WinForms 桌面应用，dotnet build/test/publish）',
    'soffice': 'LibreOffice：soffice --headless --convert-to pdf 把 DOCX 转为 PDF',
    'git': '本地版本控制（不得推送远程）', 'bash': 'Git Bash', 'node': 'Node.js'}


PACKAGES = {'numpy': 'numpy', 'scipy': 'scipy', 'pandas': 'pandas', 'matplotlib': 'matplotlib', 'docx': 'python-docx', 'win32com': 'pywin32/SAPI 语音', 'rasterio': 'rasterio', 'torch': 'torch'}


def toolbox_text():
    lines = []
    have = '、'.join(v for k, v in PACKAGES.items() if importlib.util.find_spec(k))
    for k, v in toolbox().items():
        if v:
            lines.append(f'- {k}: "{v}" — {TOOL_NOTES.get(k, "")}{f"（{have}）" if k == "python" and have else ""}')
        else:
            lines.append(f'- {k}: 未安装（不要假设可用，需要时在报告中列为阻塞项）')
    lines.append('- TTS：Windows SAPI（中文 Microsoft Huihui、英文 Microsoft Zira），在通用 Python 中用 win32com.client.Dispatch("SAPI.SpVoice") 输出 WAV')
    lines.append('- 未安装：LaTeX/TeX、Pandoc、Inno Setup、代码签名证书')
    return '\n'.join(lines)


def _env():
    keep = 'WINDIR SYSTEMROOT SYSTEMDRIVE TEMP TMP USERPROFILE USERNAME USERDOMAIN APPDATA LOCALAPPDATA PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) COMSPEC PROCESSOR_ARCHITECTURE NUMBER_OF_PROCESSORS PATHEXT HOMEDRIVE HOMEPATH'.split()
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    tools = toolbox()
    dirs = [str(Path(v).parent) for k, v in tools.items() if v and k not in ('python_research', 'python_media')]
    dirs += [str(CONDA / 'Scripts'), str(Path(os.environ.get('SYSTEMROOT', r'C:\Windows')) / 'System32'),
             str(Path(os.environ.get('SYSTEMROOT', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0')]
    env.update(PATH=os.pathsep.join(dict.fromkeys(dirs)), NO_COLOR='1', DISABLE_AUTOUPDATER='1',
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1', PYTHONUTF8='1', DOTNET_CLI_TELEMETRY_OPTOUT='1',
               DOTNET_NOLOGO='1')
    if tools['bash']:
        env['CLAUDE_CODE_GIT_BASH_PATH'] = tools['bash']
    return env


def _expand(p):
    return os.path.expandvars(p)


def _kill(proc):
    subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)], capture_output=True, creationflags=NO_WINDOW)


def auth_status(provider):
    """Cheap login check, no model request."""
    try:
        exe = locate(provider)[0]
        if provider == 'claude':
            out = subprocess.run([exe, 'auth', 'status', '--json'], capture_output=True, timeout=30,
                                 env=_env(), creationflags=NO_WINDOW)
            data = json.loads(out.stdout or b'{}')
            ok = data.get('loggedIn') and data.get('authMethod') == 'claude.ai'
            return bool(ok), ('已登录 claude.ai 订阅' if ok else '未登录 claude.ai 订阅')
        out = subprocess.run([exe, 'login', 'status'], capture_output=True, timeout=30,
                             env=_env(), creationflags=NO_WINDOW)
        ok = b'Logged in using ChatGPT' in out.stdout + out.stderr
        return ok, ('已登录 ChatGPT 订阅' if ok else '未登录 ChatGPT 订阅')
    except ServiceError as e:
        return False, str(e)
    except (OSError, ValueError, subprocess.TimeoutExpired) as e:
        return False, '无法检查：' + type(e).__name__


def command(provider, cwd, network, use, read=None):
    """read = folder the agent may read without any write or shell permission (discussion with Phil)."""
    cfg = registry()['providers'][provider]
    if read and provider == 'claude':
        tools = ','.join(['Read', 'Glob', 'Grep'] + (['WebSearch', 'WebFetch'] if network else []))
        return [use['exe'], '-p', '--model', use['model'], '--effort', use['effort'], '--output-format', 'json', '--permission-mode', 'default', '--add-dir', str(read),
                '--strict-mcp-config', '--disable-slash-commands', '--no-session-persistence',
                '--tools', tools, '--allowedTools', tools]
    if provider == 'claude':
        tools = ['Read', 'Write', 'Edit', 'Glob', 'Grep', 'Bash', 'TodoWrite'] + (['WebSearch', 'WebFetch'] if network else [])
        allowed = [t for t in tools if t != 'Bash'] + [f'Bash({c}:*)' for c in cfg['allowed_bash']]
        cmd = [use['exe'], '-p', '--model', use['model'], '--effort', use['effort'], '--output-format', 'json', '--permission-mode', 'acceptEdits',
               '--strict-mcp-config', '--disable-slash-commands', '--no-session-persistence',
               '--tools', ','.join(tools), '--allowedTools', ','.join(allowed)]
        return cmd
    cmd = [use['exe'], 'exec', '--model', use['model'], '--ignore-user-config', '--sandbox', 'read-only' if read else 'workspace-write',
           '--skip-git-repo-check', '--ephemeral', '--cd', str(cwd), '-c', f'model_reasoning_effort="{use["effort"]}"',
           '-c', f'windows.sandbox="{cfg.get("windows_sandbox", "elevated")}"']  # without it Windows falls back to read-only
    if network:
        cmd += ([] if read else ['-c', 'sandbox_workspace_write.network_access=true']) + ['-c', 'web_search="live"']
    return cmd


def invoke(provider, prompt, cwd, *, network=False, timeout=1800, log=None, read=None, model=None, stop=None):
    """Run one agent step. Returns {'text','seconds'}; raises Limit / ServiceError, or Swapped once stop() is true."""
    if provider not in PROVIDERS:
        raise ServiceError(provider, 'cli', '未知平台')
    if re.search(r'sk-[\w-]{10,}|sk_(?:live|test)_\w{8,}|gh[pousr]_\w{20,}|github_pat_\w{20,}|bearer\s+\w|(?:password|api[_ ]?key)\s*[:=]\s*\S', prompt, re.I):
        raise Paused('提示中疑似包含凭证，已停止发送')
    ok, why = auth_status(provider)
    if not ok:
        raise ServiceError(provider, 'auth', why)
    use = pick(provider, model)
    cwd = Path(cwd)
    with tempfile.TemporaryDirectory(prefix='aiwf_') as tmp:
        last = Path(tmp) / 'last.txt'
        cmd = command(provider, cwd, network, use, read)
        if provider == 'codex':
            cmd += ['--json', '-o', str(last), '-']
        start = time.monotonic()
        env = _env()
        cache = cwd / '12_Logs' / '_cache'  # keep tool caches inside the sandboxed project folder
        env.update(NUGET_PACKAGES=str(cache / 'nuget'), DOTNET_CLI_HOME=str(cache / 'dotnet'),
                   PIP_CACHE_DIR=str(cache / 'pip'), MPLCONFIGDIR=str(cache / 'matplotlib'))
        proc = subprocess.Popen(cmd, cwd=str(cwd), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, creationflags=NO_WINDOW)
        ended, swapped = threading.Event(), []

        def watch():
            while not ended.wait(STOP_POLL):
                if stop():
                    swapped.append(True)
                    return _kill(proc)
        if stop:
            threading.Thread(target=watch, daemon=True).start()
        try:
            out, err = proc.communicate(prompt.encode('utf-8'), timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(proc)
            proc.communicate()
            raise ServiceError(provider, 'timeout', f'超过 {timeout} 秒未完成，已停止该步骤')
        finally:
            ended.set()
        if swapped:
            raise Swapped()
        seconds = round(time.monotonic() - start, 1)
        out_t, err_t = out.decode('utf-8', 'replace'), err.decode('utf-8', 'replace')
        text, usage = '', dict(input_tokens=0, output_tokens=0, cached_tokens=0, cost_usd=0.0, model=use['model'], effort=use['effort'])
        if provider == 'claude':
            try:
                data = json.loads(out_t.strip().splitlines()[-1]) if out_t.strip() else {}
            except ValueError:
                data = {}
            text = str(data.get('result', ''))
            u = data.get('usage') or {}
            usage.update(input_tokens=int(u.get('input_tokens') or 0), output_tokens=int(u.get('output_tokens') or 0),
                         cached_tokens=int(u.get('cache_read_input_tokens') or 0),
                         cost_usd=float(data.get('total_cost_usd') or 0))
            by_model = data.get('modelUsage') or {}  # helper models may appear too; the main one writes the most
            if by_model:
                usage['model'] = max(by_model, key=lambda k: (by_model[k] or {}).get('outputTokens') or 0)
            if proc.returncode or data.get('is_error') or re.match(r"You've hit your .{0,24}limit", text):
                raise classify(provider, proc.returncode, (text + '\n' + err_t)[-6000:])
        else:
            text = last.read_text(encoding='utf-8', errors='replace') if last.exists() else ''
            for line in out_t.splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                u = e.get('usage') if isinstance(e, dict) else None
                if isinstance(u, dict):
                    usage.update(input_tokens=usage['input_tokens'] + int(u.get('input_tokens') or 0),
                                 output_tokens=usage['output_tokens'] + int(u.get('output_tokens') or 0),
                                 cached_tokens=usage['cached_tokens'] + int(u.get('cached_input_tokens') or 0))
            if proc.returncode:
                raise classify(provider, proc.returncode, (err_t + '\n' + out_t[-4000:] + '\n' + text)[-8000:].replace(prompt, ''))
        remember(provider, usage['model'], use['model'])
        if log:
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            Path(log).write_text(f'# {LABEL[provider]} · {usage["model"]} · {usage["effort"]} · {seconds}s · exit {proc.returncode}\n\n{text[-8000:]}\n',
                                 encoding='utf-8')
        return dict(text=text.strip(), seconds=seconds, usage=usage)


def live_check(provider):
    """Smallest real agent task: write one file in a scratch folder under 05_Management."""
    folder = LOGS / 'doctor' / provider
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / 'ok.txt'
    if target.exists():
        target.unlink()
    invoke(provider, '在当前目录创建文件 ok.txt，文件内容为 AIWF-OK，不要做别的事。完成后只回复 done。',
           folder, timeout=300)
    return target.exists() and 'AIWF-OK' in target.read_text(encoding='utf-8', errors='replace')
