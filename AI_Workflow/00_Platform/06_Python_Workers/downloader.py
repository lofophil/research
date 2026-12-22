"""Local data downloader. The AI only writes a list (downloads.json); this program logs in and downloads.

- Keys come from the Windows Credential Manager and are sent only over HTTPS to the hosts of that account.
- Files go only into 01_Raw_Data of the project. Interrupted files continue where they stopped.
- GeoTIFF files with a "bbox" are read in part, so a national mosaic does not have to be downloaded whole."""
import sys, os, re, json, time, socket, ipaddress, shutil, subprocess, threading
from pathlib import Path
from urllib.parse import urlsplit, urljoin, urlunsplit
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, now, sha, safe, write_json, read_json, registry, settings, save_settings
import keys

RAW = '01_Raw_Data'
INDEX = RAW + '/download_index.json'
AUTH = ('bearer', 'basic', 'header', 'query')
BLOCKED_SUFFIX = {'.exe', '.dll', '.bat', '.cmd', '.ps1', '.msi', '.vbs', '.js', '.scr', '.com', '.lnk', '.hta', '.reg', '.sys', '.py', '.pyd', '.pkl', '.pickle', '.jar', '.sh'}
MAGIC = {'.tif': (b'II*\0', b'MM\0*', b'II+\0', b'MM\0+'), '.h5': (b'\x89HDF',), '.hdf5': (b'\x89HDF',), '.nc': (b'\x89HDF', b'CDF'), '.hdf': (b'\x0e\x03\x13\x01', b'\x89HDF'),
         '.zip': (b'PK',), '.gz': (b'\x1f\x8b',), '.pdf': (b'%PDF',)}
MAGIC['.tiff'] = MAGIC['.tif']
MAX_FILES = 60000
TRIES = 5
CHUNK = 1 << 20
LOCAL = set()  # host:port of the test server; empty in real use
_dns = {}


class Auth(Exception):
    """The site refused the key (missing, expired, wrong, or its licence not accepted)."""


class Bad(Exception):
    """This entry of the list cannot work and must be corrected."""


class Stop(Exception):
    pass


# ---------------------------------------------------------------- accounts

def accounts(reg=None, st=None):
    """Built-in accounts of agents.json plus the ones Phil added on the workbench."""
    reg, st = reg or registry(), settings() if st is None else st
    return {a['id']: a for a in list(reg.get('data_accounts', [])) + list(st.get('data_accounts') or [])}


def covers(account, host):
    return any(host == h or host.endswith('.' + h) for h in account['hosts'])


def account_state(a):
    """bound / expired / wrong format / expiry date, without ever returning the key."""
    info = keys.info('data:' + a['id'], a)
    expired = bool(info.get('expires')) and info['expires'] <= now()
    return dict(bound=info['bound'], stamp=info.get('stamp'), expires=info.get('expires'), expired=expired, problem=info.get('problem') or '')


def usable(st):
    return st['bound'] and not st['expired'] and not st['problem']


def account_views():
    out = []
    for a in accounts().values():
        out.append(dict({k: a.get(k) for k in ('id', 'name', 'hosts', 'auth', 'param', 'register', 'key_url', 'hint', 'use', 'custom')}, **account_state(a)))
    return out


def add_account(q):
    """Phil adds a site that is not built in."""
    name = re.sub(r'\s+', ' ', str(q.get('name') or '')).strip()[:60]
    host = str(q.get('host') or '').strip().lower()
    host = (urlsplit(host).hostname or '') if '://' in host else host.split('/')[0]
    auth, param = str(q.get('auth') or 'bearer'), str(q.get('param') or '').strip()
    register = str(q.get('register') or '').strip()
    if not name:
        raise ValueError('请填写网站名称')
    if not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}', host) or re.fullmatch(r'(com|gov|edu|org|net|co|ac)\.[a-z]{2}', host):
        raise ValueError('请填写数据下载网站的域名，例如 data.example.org')
    if auth not in AUTH:
        raise ValueError('登录方式无效')
    if auth in ('header', 'query') and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,40}', param):
        raise ValueError('请填写密钥的参数名，例如 X-Api-Key 或 API_Key')
    if register and not re.fullmatch(r'https://[^\s<>"]{4,300}', register):
        raise ValueError('注册网址必须以 https:// 开头')
    known = accounts()
    same = next((a for a in known.values() if covers(a, host)), None)
    if same:
        raise ValueError(f'{host} 已经包含在「{same["name"]}」账号中，直接绑定即可')
    aid = 'x-' + re.sub(r'[^a-z0-9]+', '-', host).strip('-')[:40]
    mine = list(settings().get('data_accounts') or [])
    mine.append(dict(id=aid, name=name, hosts=[host], auth=auth, param=param if auth in ('header', 'query') else '', register=register, key_url=register, custom=True))
    save_settings(dict(data_accounts=mine))
    return aid


def remove_account(aid):
    mine = list(settings().get('data_accounts') or [])
    if aid not in [a['id'] for a in mine]:
        raise ValueError('只能删除自己添加的网站')
    keys.forget('data:' + aid)
    save_settings(dict(data_accounts=[a for a in mine if a['id'] != aid]))


def prompt_text():
    rows = '\n'.join(f'- `{a["id"]}`：{a["name"]}，适用网站 {"、".join(a["hosts"])}' + (f'。{a["use"]}' if a.get('use') else '') for a in accounts().values())
    return ('## 可用的登录账号（只能写编号，看不到也不需要密钥；尚未绑定的由 C00 请 Phil 绑定）\n' + rows)


# ---------------------------------------------------------------- the list written by the AI

def load(base, rel):
    data = read_json(safe(base / rel))
    return data if isinstance(data, dict) else None


def declared(data):
    return {str(a.get('id')): a for a in data.get('accounts') or [] if isinstance(a, dict) and a.get('id')}


def resolve(item, data, known):
    """Account of one file: a known one, one declared for the same host, or None. Raises Bad for an unknown name."""
    name = item.get('account')
    if not name:
        return None
    host = urlsplit(item['url']).hostname or ''
    if name in known:
        if not covers(known[name], host):
            raise Bad(f'账号 {name} 不适用于网站 {host}')
        return name
    new = declared(data).get(name)
    if not new:
        raise Bad(f'账号 {name} 不在可用账号中，也没有在 accounts 里声明')
    same = next((a['id'] for a in known.values() if covers(a, host)), None)
    return same or 'new:' + name


def raw_path(base, rel):
    rel = str(rel or '').replace('\\', '/')
    if not rel.startswith(RAW + '/') or rel == INDEX or len(rel) > 220 or re.search(r'[<>:"|?*\x00-\x1f]', rel) or any(p.endswith((' ', '.')) or not p for p in rel.split('/')):
        raise Bad(f'保存位置必须是 {RAW}/ 下的有效文件名')
    try:
        return safe(Path(base) / rel)
    except ValueError as e:
        raise Bad(str(e)) from None


def check_url(url):
    u = urlsplit(str(url))
    if u.netloc in LOCAL:
        return u
    if u.scheme != 'https' or not u.hostname or u.username or u.port not in (None, 443):
        raise Bad('链接必须是 https:// 公开网址，不能带用户名或端口')
    return u


def validate(base, rel):
    """Problems of a download list, in words the AI can act on."""
    data = read_json(safe(Path(base) / rel))
    if not isinstance(data, dict) or not isinstance(data.get('files'), list):
        return ['downloads.json 必须是对象，files 必须是数组']
    known, out, seen = accounts(), [], set()
    if len(data['files']) > MAX_FILES:
        out.append(f'文件超过 {MAX_FILES} 个，请改用月度产品或缩小范围')
    for i, f in enumerate(data['files']):
        if len(out) >= 12:
            break
        try:
            if not isinstance(f, dict):
                raise Bad('每一项必须是对象')
            u = check_url(f.get('url'))
            p = raw_path(base, f.get('path'))
            if p.suffix.lower() in BLOCKED_SUFFIX:
                raise Bad(f'不下载程序或脚本文件（{p.suffix}）')
            if str(p).lower() in seen:
                raise Bad('保存位置重复')
            seen.add(str(p).lower())
            acc = resolve(f, data, known)
            if re.search(r'(?i)[?&](api_?key|token|access_token|key|password|secret)=', '?' + u.query):
                raise Bad('链接里不能写密钥，请用 account 指定账号')
            box = f.get('bbox')
            if box is not None:
                if acc:
                    raise Bad('需要登录的文件不能用 bbox，请去掉 bbox 并只列研究区内的文件')
                if not (isinstance(box, list) and len(box) == 4 and all(isinstance(v, (int, float)) for v in box) and -180 <= box[0] < box[2] <= 180 and -90 <= box[1] < box[3] <= 90):
                    raise Bad('bbox 应为 [西经度, 南纬度, 东经度, 北纬度]')
                if not re.search(r'\.tiff?$', u.path, re.I):
                    raise Bad('bbox 只能用于 GeoTIFF')
            if f.get('sha256') and not re.fullmatch(r'[0-9a-fA-F]{64}', str(f['sha256'])):
                raise Bad('sha256 格式无效')
        except Bad as e:
            out.append(f'files[{i}]（{str((f or {}).get("path") if isinstance(f, dict) else f)[:90]}）：{e}')
    for m in data.get('manual') or []:
        try:
            if not isinstance(m, dict) or not m.get('what') or not m.get('how'):
                raise Bad('manual 每项要有 what、how、path')
            raw_path(base, m.get('path'))
        except Bad as e:
            out.append(f'manual：{e}')
    for a in declared(data).values():
        if not a.get('name') or not a.get('host') or not str(a.get('register_url', '')).startswith('https://'):
            out.append(f'accounts 中的 {a.get("id")} 要有 name、host、register_url（https）和 reason')
    if not data['files'] and not data.get('manual') and not str(data.get('note') or '').strip():
        out.append('没有要下载的数据时，请在 note 中说明数据来自哪里')
    return out


def needs(base, data, skip=()):
    """What only Phil can provide before the download can start: accounts and files he must fetch himself."""
    known, out, count, names = accounts(), [], {}, declared(data)
    for f in data['files']:
        a = resolve(f, data, known)
        if a and a not in skip:
            count[a] = count.get(a, 0) + 1
    for a, n in count.items():
        if a.startswith('new:'):
            d = names[a[4:]]
            out.append(dict(kind='account', id=a, new=True, name=str(d['name'])[:60], host=str(d['host'])[:120], auth=str(d.get('auth') or 'bearer'), param=str(d.get('param') or ''),
                            register=str(d['register_url'])[:300], reason=str(d.get('reason') or '')[:300], files=n, why='尚未添加'))
            continue
        st = account_state(known[a])
        if not usable(st):
            out.append(need_account(known[a], n, '尚未绑定' if not st['bound'] else '密钥已过期' if st['expired'] else st['problem'], str(names.get(a, {}).get('reason') or '')))
    for i, m in enumerate(data.get('manual') or []):
        p, mid = raw_path(base, m['path']), 'manual:' + str(m['path'])
        if m.get('required', True) and mid not in skip and not (p.is_file() or p.is_dir() and any(p.iterdir())):
            out.append(dict(kind='manual', id=mid, name=str(m['what'])[:200], reason=str(m['how'])[:600], path=str(m['path']), why='需要你提供'))
    return out


def need_account(a, files, why, reason=''):
    return dict(kind='account', id=a['id'], name=a['name'], host='、'.join(a['hosts']), register=a.get('register'), key_url=a.get('key_url'), hint=a.get('hint'),
                reason=reason[:300], files=files, why=why, stamp=account_state(a)['stamp'])


def ready(need):
    """True when Phil has bound every missing account since the run stopped. Files he fetches himself need his click."""
    known = accounts()
    for n in need:
        if n['kind'] != 'account' or n['id'] not in known:
            return False
        st = account_state(known[n['id']])
        if not usable(st) or st['stamp'] == n.get('stamp'):
            return False
    return bool(need)


# ---------------------------------------------------------------- HTTP

def public_host(host, netloc):
    if netloc in LOCAL:
        return
    if host not in _dns:
        try:
            _dns[host] = all(ipaddress.ip_address(x[4][0].split('%')[0]).is_global for x in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP))
        except socket.gaierror:
            raise ConnectionError('无法解析网站地址 ' + host) from None
    if not _dns[host]:
        raise Bad('链接指向本机或内网地址')


def signed(url, account):
    """(url, headers, auth) with the key added only if this host belongs to the account."""
    u = urlsplit(url)
    if not account or not covers(account, u.hostname):
        return url, {}, None
    try:
        key = keys.secret('data:' + account['id'])
    except ValueError:
        raise Auth('尚未绑定') from None
    wrong = keys.problem(key, account)
    if wrong:
        raise Auth(wrong)  # would fail before any connection and look like a network fault
    if account['auth'] == 'bearer':
        return url, {'Authorization': 'Bearer ' + key}, None
    if account['auth'] == 'header':
        return url, {account['param']: key}, None
    if account['auth'] == 'basic':
        user, _, word = key.partition(':')
        return url, {}, (user, word)
    from urllib.parse import quote
    return urlunsplit(u._replace(query=(u.query + '&' if u.query else '') + account['param'] + '=' + quote(key, safe=''))), {}, None


def open_url(session, url, account, headers):
    """GET with redirects followed by hand, so that a key never travels to another site."""
    for _ in range(10):
        u = check_url(url)
        public_host(u.hostname, u.netloc)
        target, extra, basic = signed(url, account)
        r = session.get(target, headers={**headers, **extra}, auth=basic, stream=True, allow_redirects=False, timeout=(20, 90))
        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get('Location'):
            url = urljoin(url, r.headers['Location'])
            r.close()
            continue
        r.at = u.hostname
        return r
    raise Bad('重定向次数过多')


def new_session():
    import requests
    s = requests.Session()
    s.trust_env = False  # no .netrc, no proxy variables: only the keys Phil bound here
    s.headers.update({'User-Agent': 'python-requests', 'Accept-Encoding': 'identity'})
    return s


def head_ok(p):
    want = MAGIC.get(p.suffixes[-2].lower() if p.suffix == '.part' and len(p.suffixes) > 1 else p.suffix.lower())
    with open(p, 'rb') as f:
        head = f.read(512)
    if want and not head.startswith(want):
        return False
    return want is not None or not re.match(rb'\s*<(!doctype html|html)', head, re.I)


def whole(session, item, target, account, tick):
    """Download one complete file, continuing a partial one if the server still has the same version."""
    import requests
    part, meta = target.with_name(target.name + '.part'), target.with_name(target.name + '.part.json')
    error = ''
    for attempt in range(TRIES):
        if attempt:
            for _ in range(int(min(2 ** attempt * PAUSE, 60) * 5) or 1):
                tick(0)
                time.sleep(0.2)
        old = read_json(meta, {}) or {}
        have = part.stat().st_size if part.exists() and old.get('url') == item['url'] and old.get('mark') else 0
        try:
            r = open_url(session, item['url'], account, {'Range': f'bytes={have}-', 'If-Range': old['mark']} if have else {})
            with r:
                code, login = r.status_code, bool(account) and r.at.startswith('urs.')
                if code == 416:
                    part.unlink(missing_ok=True)
                    meta.unlink(missing_ok=True)
                    error = '服务器上的文件已变化，重新下载'
                    continue
                if account and (code in (401, 403) or login):
                    raise Auth('网站拒绝了密钥：可能已过期、填写有误，或需要先在网站上接受该数据的许可')
                if code in (401, 407):
                    raise Bad('该链接需要登录，请在清单中写明 account')
                if code == 429 or code >= 500:
                    error = f'网站返回 {code}'
                    continue
                if code not in (200, 206):
                    raise Bad(f'网站返回 {code}，链接可能不存在')
                size = int(r.headers['Content-Length']) if r.headers.get('Content-Length', '').isdigit() else None
                if code == 206 and have:
                    m = re.match(r'bytes (\d+)-\d+/(\d+)', r.headers.get('Content-Range', ''))
                    if not m or int(m[1]) != have:
                        part.unlink(missing_ok=True)
                        error = '断点续传位置不一致，重新下载'
                        continue
                    total = int(m[2])
                else:
                    have, total = 0, size
                if have == 0 and target.is_file() and total == target.stat().st_size:
                    return 'existing'  # Phil or an earlier run already has this file
                if have == 0 and target.exists():
                    raise Bad('保存位置已有大小不同的文件，不会覆盖，请换一个文件名')
                tag = r.headers.get('ETag', '')
                mark = tag if tag and not tag.startswith('W/') else r.headers.get('Last-Modified', '')
                write_json(meta, dict(url=item['url'], mark=mark, total=total))
                with open(part, 'ab' if have else 'wb') as f:
                    for block in r.iter_content(CHUNK):
                        f.write(block)
                        tick(len(block))
            if total is not None and part.stat().st_size != total:
                error = '下载不完整'
                continue
            if not head_ok(part):
                part.unlink()
                meta.unlink(missing_ok=True)
                if account:
                    raise Auth('网站返回了登录页而不是数据文件')
                raise Bad('下载内容不是所声明的文件类型（可能是网页）')
            if item.get('sha256') and sha(part) != item['sha256'].lower():
                part.unlink()
                meta.unlink(missing_ok=True)
                raise Bad('SHA-256 与清单不一致')
            os.replace(part, target)
            meta.unlink(missing_ok=True)
            return 'done'
        except (requests.RequestException, ConnectionError, TimeoutError) as e:
            error = type(e).__name__  # the message may contain the address with a key
    raise ConnectionError(error or '网络中断')


PAUSE = 1.0


def area(item, target, tick):
    """Download only the bbox of a GeoTIFF through clip.py."""
    part = target.with_name(target.stem + '.part.tif')
    u = check_url(item['url'])
    public_host(u.hostname, u.netloc)
    if target.exists():
        raise Bad('保存位置已有其他文件，不会覆盖，请换一个文件名')
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('GDAL_', 'CPL_', 'AWS_', 'VSI', 'HTTP_PROXY', 'HTTPS_PROXY', 'PYTHON'))}
    error, flags = '', getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    for attempt in range(2):
        part.unlink(missing_ok=True)
        p = subprocess.Popen([sys.executable, '-I', '-B', '-X', 'utf8', str(Path(__file__).with_name('clip.py')), item['url'], json.dumps(item['bbox']), str(part)],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, creationflags=flags, env=env)
        lines, last, size = [], time.monotonic(), 0

        def read():
            for line in p.stdout:
                lines.append(line)
        t = threading.Thread(target=read, daemon=True)
        t.start()
        done = None
        try:
            while done is None:
                time.sleep(0.2)
                now_size = part.stat().st_size if part.exists() else 0
                tick(max(now_size - size, 0))
                size = max(now_size, size)
                ended = p.poll() is not None
                if ended:
                    t.join(2)
                while lines:
                    last = time.monotonic()
                    try:
                        m = json.loads(lines.pop(0))
                    except ValueError:
                        continue
                    done = m if 'DONE' in m or 'ERROR' in m else done
                if done is None and ended:
                    done = dict(ERROR='裁剪进程意外结束')
                if done is None and time.monotonic() - last > 900:
                    done = dict(ERROR='超过 15 分钟没有进展')
        finally:
            p.kill()
            p.wait(20)
        if 'DONE' in done:
            os.replace(part, target)
            return done['DONE']
        error = done['ERROR']
        part.unlink(missing_ok=True)
        if 'ValueError' in error or re.search(r'404|not recognized|does not exist|403', error):
            raise Bad('无法按范围读取：' + error)
    raise ConnectionError(error)


# ---------------------------------------------------------------- the whole list

def same(item, rec, target):
    return bool(rec) and rec.get('url') == item['url'] and rec.get('bbox') == item.get('bbox') and target.is_file() and target.stat().st_size == rec.get('bytes')


def fetch(base, data, *, skip=(), stop=lambda: False, progress=lambda p: None):
    """Download everything that is not here yet. Never raises for single files; returns what is missing and why.
    If a key is refused, its files wait while the others go on. Progress names the account at once, and a new key starts them again."""
    base, limits, known = Path(base), registry()['downloads'], accounts()
    index = read_json(safe(base / INDEX), {}) or {}
    work, records, skipped = [], {}, []
    for f in data['files']:
        a = resolve(f, data, known)
        if a and a in skip:
            skipped.append(f['path'])
            continue
        target = raw_path(base, f['path'])
        if same(f, index.get(f['path']), target):
            records[f['path']] = index[f['path']]
        else:
            if index.get(f['path']) and target.is_file() and target.stat().st_size == index[f['path']].get('bytes') and index[f['path']]['status'] == 'done':
                target.unlink()  # our own earlier download, replaced by a corrected list
            work.append((f, a, target))
    first = {a: i for i, (f, a, t) in reversed(list(enumerate(work))) if a}
    work = [work[i] for i in first.values()] + [w for i, w in enumerate(work) if i not in first.values()]  # try each account early
    total, started, lock = len(work) + len(records), time.monotonic(), threading.Lock()
    state = dict(bytes=0, reason=None, checked=0.0)
    failed, refused, local = [], {}, threading.local()
    stamps, held_back = {}, {}  # account -> key that was refused, files waiting for a new one
    held = sum(r.get('bytes', 0) for r in records.values())

    def tick(n):
        with lock:
            state['bytes'] += n
            if time.monotonic() - state['checked'] > 2:
                state['checked'] = time.monotonic()
                free = shutil.disk_usage(base).free
                if free < limits['min_free_gb'] * 1e9:
                    state['reason'] = state['reason'] or f'硬盘剩余空间低于 {limits["min_free_gb"]} GB，已停止下载'
                if held + state['bytes'] > limits['max_total_gb'] * 1e9:
                    state['reason'] = state['reason'] or f'本次下载超过 {limits["max_total_gb"]} GB 上限'
        if state['reason']:
            raise Stop()

    def one(job):
        f, a, target = job
        with lock:
            if a in refused:
                held_back[a].append(job)
                return
            if state['reason'] or sum(x['kind'] == 'bad' for x in failed) >= 30:
                return
        stamp = None
        try:
            stamp = account_state(known[a])['stamp'] if a else None
            tick(0)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not hasattr(local, 'session'):
                local.session = new_session()
            extra = {}
            if f.get('bbox'):
                extra = dict(area=area(f, target, tick))
                status = 'done'
            else:
                status = whole(local.session, f, target, known.get(a), tick)
            rec = dict(url=f['url'], bbox=f.get('bbox'), account=a, bytes=target.stat().st_size, sha256=sha(target), time=now(), status=status, **extra)
            with lock:
                index[f['path']] = records[f['path']] = rec
        except Stop:
            pass
        except Auth as e:
            with lock:
                refused[a], stamps[a] = str(e), stamp
                held_back.setdefault(a, []).append(job)
        except Bad as e:
            with lock:
                failed.append(dict(path=f['path'], url=f['url'], kind='bad', error=str(e)))
        except Exception as e:
            with lock:
                failed.append(dict(path=f['path'], url=f['url'], kind='network', error=str(e)[:200] if isinstance(e, ConnectionError) else type(e).__name__))

    def report():
        gone = max(time.monotonic() - started, 0.1)
        with lock:
            why = dict(refused)
        need = [need_account(known[a], sum(w[1] == a and w[0]['path'] not in records for w in work), text) for a, text in why.items()]
        with lock:
            progress(dict(need=need, error=failed[-1]['error'] if failed else None, done=len(records), total=total, gb=round((held + state['bytes']) / 1e9, 2), mb_s=round(state['bytes'] / gone / 1e6, 1), failed=len(failed), time=now()))

    def save():
        with lock:
            write_json(safe(base / INDEX), index)

    def rebound():
        """Files of an account go on as soon as Phil has bound another key."""
        for a in list(refused):
            st = account_state(known[a])
            if usable(st) and st['stamp'] != stamps[a]:
                with lock:
                    del refused[a]
                    todo.extendleft(reversed(held_back.pop(a)))

    saved = shown = time.monotonic()
    report()
    with ThreadPoolExecutor(limits['parallel']) as pool:
        todo, running = deque(work), set()
        while True:
            if not running and not state['reason']:
                rebound()
            while len(running) < limits['parallel'] * 2 and not state['reason']:
                if not todo:
                    break
                running.add(pool.submit(one, todo.popleft()))
            if not running:
                break
            _, running = wait(running, timeout=1, return_when=FIRST_COMPLETED)
            if time.monotonic() - shown > POLL:
                shown = time.monotonic()
                if stop():
                    state['reason'] = state['reason'] or 'stopped'
                rebound()
                report()
            if time.monotonic() - saved > 30:
                saved = time.monotonic()
                save()
    save()
    report()
    return dict(records=records, failed=failed, refused=refused, reason=state['reason'], skipped=skipped, total=total)


POLL = 4.0
