"""Local Paperclip and n8n services: start on demand, loopback only, no Windows service registration.

    python services.py status | start | stop | run paperclip|n8n|bridge

Private state (databases, encryption keys, n8n credentials) lives in %LOCALAPPDATA%\\AI_Workflow, never in D:\\AI_Workflow."""
import os, sys, json, time, socket, subprocess, http.client, re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import file_lock
PLATFORM = Path(__file__).resolve().parents[1]
LOCAL = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'AI_Workflow'
NODE = Path(r'C:\Program Files\nodejs\node.exe')
PYTHON = r'C:\ProgramData\miniconda3\python.exe'
APPS = {'paperclip': (3100, '/api/health'), 'n8n': (5678, '/healthz/readiness'), 'bridge': (8790, '/health')}
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)


def healthy(app):
    port, path = APPS[app]
    with socket.socket() as s:  # a closed loopback port takes 2 s to fail on Windows without this
        s.settimeout(0.3)
        if s.connect_ex(('127.0.0.1', port)):
            return False
    con = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
    try:
        con.request('GET', path)
        r = con.getresponse()
        return r.status == 200 and json.loads(r.read(16384) or b'{}').get('status') == 'ok'
    except Exception:
        return False
    finally:
        con.close()


def status():
    with ThreadPoolExecutor(len(APPS)) as pool:
        return dict(zip(APPS, pool.map(healthy, APPS)))


def args(app):
    loc = LOCAL / app
    loc.mkdir(parents=True, exist_ok=True)
    keep = 'SYSTEMROOT WINDIR TEMP TMP APPDATA LOCALAPPDATA SYSTEMDRIVE COMSPEC PROGRAMDATA PATHEXT PROGRAMFILES PROGRAMFILES(X86) NUMBER_OF_PROCESSORS PROCESSOR_ARCHITECTURE USERNAME USERDOMAIN'.split()
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(PATH=str(NODE.parent) + ';' + os.environ['SYSTEMROOT'] + r'\System32;' + os.environ['SYSTEMROOT'],
               HOME=str(loc), USERPROFILE=str(loc), NO_COLOR='1')
    if app == 'paperclip':
        work = PLATFORM / '01_Paperclip'
        env.update(PAPERCLIP_HOME=str(loc), PAPERCLIP_NO_BROWSER='1', PAPERCLIP_TELEMETRY_DISABLED='1',
                   PAPERCLIP_BIND='loopback', PAPERCLIP_UPDATE_CHECK='0', PAPERCLIP_DISABLE_CWD_ENV_FILE='1',
                   PAPERCLIP_DEPLOYMENT_MODE='local_trusted', HOST='127.0.0.1', PORT='3100',
                   PAPERCLIP_EMBEDDED_POSTGRES_PORT='54329', PAPERCLIP_DB_BACKUP_ENABLED='false',
                   PAPERCLIP_SERVER_HOST='127.0.0.1', PAPERCLIP_SERVER_PORT='3100')
        flags = ['run', '--no-repair'] if (loc / 'instances/default/config.json').is_file() else ['onboard', '--yes', '--no-install-service']
        cmd = [str(NODE), str(work / 'node_modules/paperclipai/dist/index.js'), *flags, '--data-dir', str(loc), '--bind', 'loopback']
    else:
        work = PLATFORM / '02_n8n'
        env.update(N8N_USER_FOLDER=str(loc), N8N_HOST='127.0.0.1', N8N_LISTEN_ADDRESS='127.0.0.1', N8N_PORT='5678',
                   N8N_PROTOCOL='http', N8N_RUNNERS_BROKER_LISTEN_ADDRESS='127.0.0.1', N8N_RUNNERS_BROKER_PORT='5679',
                   N8N_DIAGNOSTICS_ENABLED='false', N8N_VERSION_NOTIFICATIONS_ENABLED='false', N8N_TEMPLATES_ENABLED='false',
                   N8N_PERSONALIZATION_ENABLED='false', N8N_BLOCK_ENV_ACCESS_IN_NODE='true',
                   N8N_COMMUNITY_PACKAGES_ENABLED='false', GENERIC_TIMEZONE='Australia/Sydney',
                   N8N_ENFORCE_SETTINGS_FILE_PERMISSIONS='false', N8N_SECURE_COOKIE='false')
        cmd = [str(NODE), str(work / 'node_modules/n8n/bin/n8n'), 'start']
    return work, env, cmd


def _postgres(env):
    work = PLATFORM / '01_Paperclip'
    pg = work / 'node_modules/@embedded-postgres/windows-x64/native/bin/pg_ctl.exe'
    db = LOCAL / 'paperclip/instances/default/db'
    if pg.exists() and (db / 'PG_VERSION').is_file():
        if subprocess.run([str(pg), 'status', '-D', str(db)], env=env, capture_output=True, creationflags=NO_WINDOW).returncode:
            subprocess.run([str(pg), 'start', '-w', '-D', str(db), '-o', '-h 127.0.0.1 -p 54329', '-l', str(LOCAL / 'paperclip/postgres.log')],
                           env=env, check=True, timeout=65, creationflags=NO_WINDOW,  # no pipes: the database would inherit them and this call never return
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def run(app):
    """Foreground runner (spawned detached by start()). One per app: a second one ends at once."""
    try:
        with file_lock(LOCAL / f'{app}.runner.lock', timeout=0.2):
            _run(app)
    except TimeoutError:
        pass


def _run(app):
    """Filters secrets out of the log."""
    if healthy(app):
        return
    LOCAL.mkdir(parents=True, exist_ok=True)
    if app == 'bridge':
        import bridge
        return bridge.serve()
    work, env, cmd = args(app)
    if app == 'paperclip':
        _postgres(env)
    log = open(LOCAL / f'{app}.log', 'ab')
    p = subprocess.Popen(cmd, env=env, cwd=str(work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
    for line in p.stdout:
        s = line.decode('utf-8', 'replace')
        if re.search(r'key|secret|token|passw|credential|authorization|cookie|bearer|postgres://|JWT', s, re.I):
            continue
        log.write(s.encode('utf-8'))
        log.flush()
    p.wait()


def start(wait=90, only=None):
    """Two callers (the workbench and a run) may ask at the same moment: the second waits and finds everything running."""
    try:
        with file_lock(LOCAL / 'start.lock', timeout=wait + 15):
            return _start(wait, only)
    except TimeoutError:
        return status()


def _start(wait, only):
    for app in only or APPS:
        if healthy(app):
            continue
        port = APPS[app][0]
        with socket.socket() as s:
            if s.connect_ex(('127.0.0.1', port)) == 0:
                raise RuntimeError(f'{app} 的端口 {port} 已被其他程序占用')
        subprocess.Popen([PYTHON, '-I', '-B', str(Path(__file__).resolve()), 'run', app], cwd=str(PLATFORM),
                         creationflags=0x00000008 | 0x00000200 | NO_WINDOW, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and not all(healthy(a) for a in only or APPS):
        time.sleep(1)
    return status()


def _listener(port):
    """PID listening on a loopback port, or None."""
    out = subprocess.run(['netstat', '-ano', '-p', 'TCP'], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    m = re.search(rf'127\.0\.0\.1:{port}\s+\S+\s+LISTENING\s+(\d+)', out)
    return m.group(1) if m else None


def _ours(pid):
    """Only processes started from this platform folder may be stopped."""
    q = f'(Get-CimInstance Win32_Process -Filter "ProcessId={int(pid)}").CommandLine'
    line = subprocess.run(['powershell', '-NoProfile', '-Command', q], capture_output=True, text=True, creationflags=NO_WINDOW).stdout
    return str(PLATFORM).lower() in line.lower()


def _processes(app):
    """Runners and programs of one app that belong to this platform folder, also those that lost their port."""
    q = 'Get-CimInstance Win32_Process -Filter "Name=\'python.exe\' or Name=\'node.exe\'" | ForEach-Object { "$($_.ProcessId)|$($_.CommandLine)" }'
    out = subprocess.run(['powershell', '-NoProfile', '-Command', q], capture_output=True, text=True, errors='replace', creationflags=NO_WINDOW).stdout
    marks = [f'{Path(__file__).resolve()} run {app}'.lower(), *{'paperclip': [f'{PLATFORM}\\01_Paperclip\\'.lower()], 'n8n': [f'{PLATFORM}\\02_n8n\\'.lower()]}.get(app, [])]
    rows = [x.split('|', 1) for x in out.splitlines() if '|' in x]
    return [pid for pid, line in rows if pid != str(os.getpid()) and any(m in line.lower().replace('/', '\\') for m in marks)]


def stop(only=None):
    """Called when Phil presses stop/install in the workbench."""
    for app in only or APPS:
        pid = _listener(APPS[app][0])
        if pid and _ours(pid):
            subprocess.run(['taskkill', '/T', '/F', '/PID', pid], capture_output=True, creationflags=NO_WINDOW)
        for pid in _processes(app):
            subprocess.run(['taskkill', '/T', '/F', '/PID', pid], capture_output=True, creationflags=NO_WINDOW)
        for _ in range(20):
            if not _listener(APPS[app][0]):
                break
            time.sleep(0.5)
    if not only or 'paperclip' in only:
        pg = PLATFORM / '01_Paperclip/node_modules/@embedded-postgres/windows-x64/native/bin/pg_ctl.exe'
        db = LOCAL / 'paperclip/instances/default/db'
        if pg.exists() and (db / 'PG_VERSION').is_file():
            subprocess.run([str(pg), 'stop', '-m', 'fast', '-D', str(db)], capture_output=True, creationflags=NO_WINDOW)
    return status()


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if cmd == 'run':
        run(sys.argv[2])
    else:
        print(json.dumps({'status': status, 'start': start, 'stop': stop}[cmd](), ensure_ascii=False))
