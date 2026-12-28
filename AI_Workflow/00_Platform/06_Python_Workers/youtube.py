"""Uploads the full episodes of AI Course to Phil's own YouTube channel, through the official YouTube Data API.

Phil makes an OAuth client in his own Google Cloud project and signs in himself:
    python youtube.py bind      # opened by the button in the window; asks for the client, then opens the browser
The client and the refresh token stay in the Windows Credential Manager. Three permissions are asked for: upload videos, read the
account (to show which channel is connected) and edit videos. The last one is used for one thing only: release() makes a video that
Phil already approved public before its time. Nothing here deletes a video or changes its text."""
import sys, os, re, json, time, base64, hashlib, secrets
from pathlib import Path
from urllib.parse import urlencode, urlsplit, parse_qs
sys.path.insert(0, str(Path(__file__).resolve().parent))
import keys

EDIT = 'https://www.googleapis.com/auth/youtube.force-ssl'
SCOPES = ('https://www.googleapis.com/auth/youtube.upload', 'https://www.googleapis.com/auth/youtube.readonly', EDIT)
HOSTS = ('oauth2.googleapis.com', 'www.googleapis.com')
API = 'https://www.googleapis.com/youtube/v3/'
PART = 16 * 1024 * 1024  # YouTube takes parts in multiples of 256 KB
CLIENT = re.compile(r'\d+-[a-z0-9]+\.apps\.googleusercontent\.com')


class Unknown(ValueError):
    """YouTube may have the video although no answer came."""


def _send(method, url, headers, data=None):
    """(status, headers, bytes). Replaceable in tests."""
    from common import ROOT
    if ROOT != Path(__file__).resolve().parents[2]:
        raise RuntimeError('测试环境不能连接真实平台')
    import requests
    with requests.Session() as c:
        c.trust_env = False
        r = c.request(method, url, headers=headers, data=data, allow_redirects=False, timeout=(15, 600))
        return r.status_code, {k.lower(): v for k, v in r.headers.items()}, r.content


SEND = _send
WAIT = time.sleep


def send(method, url, headers=None, data=None):
    u = urlsplit(url)
    if u.scheme != 'https' or u.hostname not in HOSTS or u.username:
        raise ValueError('目标不是 YouTube')
    return SEND(method, url, {'User-Agent': 'AI-Workflow/4', **(headers or {})}, data)


def problem(status, raw):
    try:
        e = json.loads(raw).get('error')
    except (ValueError, AttributeError):
        e = None
    reason = ((e.get('errors') or [{}])[0].get('reason') if isinstance(e, dict) else e) or ''
    known = dict(invalid_grant='登录已失效，请在「设置」重新绑定 YouTube', invalid_client='客户端 ID 或密钥不对，请重新绑定 YouTube', quotaExceeded='今天的 YouTube 接口配额已用完，明天再试', uploadLimitExceeded='这个频道今天的上传数量已到上限，明天再试',
                 youtubeSignupRequired='这个 Google 账号还没有 YouTube 频道', accessNotConfigured='Google Cloud 项目还没有启用 YouTube Data API v3', forbidden='YouTube 拒绝了这个操作，请检查频道状态')
    return known.get(reason) or f'YouTube 返回 HTTP {status}：{str(e.get("message") if isinstance(e, dict) else e or "")[:200]}'


def account():
    try:
        return json.loads(keys.secret('youtube'))
    except ValueError:
        raise ValueError('尚未绑定 YouTube，请在「设置 → 发布账号」中绑定') from None


def channel():
    """What may be shown: the id and name of the connected channel, or None."""
    try:
        return account()['channel']
    except (ValueError, KeyError):
        return None


def token(a):
    status, _, raw = send('POST', 'https://oauth2.googleapis.com/token', {'Content-Type': 'application/x-www-form-urlencoded'},
                          urlencode(dict(client_id=a['id'], client_secret=a['secret'], refresh_token=a['refresh'], grant_type='refresh_token')).encode())
    if status != 200:
        raise ValueError(problem(status, raw))
    return json.loads(raw)['access_token']


def ask(path, access, **query):
    status, _, raw = send('GET', API + path + '?' + urlencode(query), {'Authorization': 'Bearer ' + access})
    if status != 200:
        raise ValueError(problem(status, raw))
    return json.loads(raw)


def whose(access):
    items = ask('channels', access, part='snippet', mine='true').get('items') or []
    if not items:
        raise ValueError('这个 Google 账号还没有 YouTube 频道')
    return dict(id=items[0]['id'], title=items[0]['snippet']['title'])


def check():
    """Really ask YouTube which channel is connected."""
    return whose(token(account()))


def upload(data, title, text, tags, when, expected=None, note=lambda n: None):
    """One video, private until `when` (UTC, …Z), or public at once without it. Returns its id. A broken connection continues where YouTube says it stopped."""
    a = account()
    access = token(a)
    if expected and whose(access)['id'] != expected:
        raise ValueError('绑定的 YouTube 频道与批准时不同，请重新确认')
    body = json.dumps(dict(snippet=dict(title=title, description=text, tags=tags or [], categoryId='27', defaultLanguage='en', defaultAudioLanguage='en'),
                           status=dict(**(dict(privacyStatus='private', publishAt=when) if when else dict(privacyStatus='public')), selfDeclaredMadeForKids=False, containsSyntheticMedia=True, embeddable=True)), ensure_ascii=False).encode()
    status, head, raw = send('POST', 'https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status', {
        'Authorization': 'Bearer ' + access, 'Content-Type': 'application/json; charset=UTF-8', 'X-Upload-Content-Length': str(len(data)), 'X-Upload-Content-Type': 'video/mp4'}, body)
    if status != 200 or not head.get('location'):
        raise ValueError(problem(status, raw))
    place, at, failed, total = head['location'], 0, 0, len(data)
    while True:
        try:
            if failed:  # ask how much arrived
                status, head, raw = send('PUT', place, {'Content-Range': f'bytes */{total}', 'Content-Length': '0'}, b'')
            else:
                part = data[at:at + PART]
                status, head, raw = send('PUT', place, {'Content-Type': 'video/mp4', 'Content-Range': f'bytes {at}-{at + len(part) - 1}/{total}'}, part)
        except (RuntimeError, ValueError):
            raise
        except Exception:
            status, raw = 0, b''
        if status in (200, 201):
            return json.loads(raw)['id']
        if status == 308:
            at, failed = int(head['range'].split('-')[1]) + 1 if head.get('range') else 0, 0
            note(at / total)
            continue
        if status and status < 500:
            raise ValueError(problem(status, raw))
        failed += 1
        if failed > 8:
            raise Unknown('上传多次中断，结果未知，请先到 YouTube Studio 核对')
        WAIT(min(2 ** failed, 60))


def look(ids):
    """{id: {privacy, state, views}} for videos of the connected channel."""
    access, out = token(account()), {}
    for i in range(0, len(ids), 50):
        for v in ask('videos', access, part='status,statistics', id=','.join(ids[i:i + 50])).get('items') or []:
            out[v['id']] = dict(privacy=v['status'].get('privacyStatus'), state=v['status'].get('uploadStatus'), why=v['status'].get('rejectionReason') or v['status'].get('failureReason'), views=int((v.get('statistics') or {}).get('viewCount') or 0))
    return out


def may_edit():
    """Sign-ins made before this permission was asked for cannot make a waiting video public."""
    return EDIT in (account().get('scopes') or [])


def release(video, expected=None):
    """Make a private, waiting video public now. Its other settings stay as they are."""
    access = token(account())
    if expected and whose(access)['id'] != expected:
        raise ValueError('绑定的 YouTube 频道与批准时不同，请重新确认')
    found = next((v for v in ask('videos', access, part='status', id=video).get('items') or [] if v['id'] == video), None)
    if not found:
        raise ValueError('在 YouTube 上找不到这个视频')
    now = found['status']
    if now.get('privacyStatus') == 'public':
        return
    keep = {k: now[k] for k in ('embeddable', 'license', 'publicStatsViewable', 'selfDeclaredMadeForKids', 'containsSyntheticMedia') if k in now}
    status, _, raw = send('PUT', API + 'videos?part=status', {'Authorization': 'Bearer ' + access, 'Content-Type': 'application/json; charset=UTF-8'},
                          json.dumps(dict(id=video, status=dict(keep, privacyStatus='public'))).encode())
    if status != 200:
        raise ValueError(problem(status, raw))
    if json.loads(raw)['status'].get('privacyStatus') != 'public':
        raise ValueError('YouTube 没有把视频改为公开，请到 YouTube Studio 查看')


# ---------------------------------------------------------------- Phil signs in

def sign_in(client, secret, browse, seconds=300):
    """The browser asks Phil; Google answers to this computer only. PKCE and state make sure that the answer belongs to this question."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    verifier, state, got = secrets.token_urlsafe(64), secrets.token_urlsafe(24), {}

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            q = parse_qs(urlsplit(self.path).query)
            good = q.get('state') == [state]
            if good:
                got.update(code=(q.get('code') or [None])[0], error=(q.get('error') or [None])[0])
            self.send_response(200 if good else 400)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.end_headers()
            self.wfile.write('<p style="font:18px sans-serif;margin:3em">可以关闭这个页面，回到 AI Course。</p>'.encode() if good else b'')

        def log_message(self, *_):
            pass
    server = HTTPServer(('127.0.0.1', 0), Answer)
    server.timeout = 1
    back = f'http://127.0.0.1:{server.server_port}'
    try:
        browse('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(dict(client_id=client, redirect_uri=back, response_type='code', scope=' '.join(SCOPES), state=state, access_type='offline', prompt='consent',
               code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode(), code_challenge_method='S256')))
        until = time.monotonic() + seconds
        while not got and time.monotonic() < until:
            server.handle_request()
    finally:
        server.server_close()
    if not got.get('code'):
        raise ValueError('你没有同意授权' if got.get('error') else '等待超过 5 分钟，没有收到登录结果')
    status, _, raw = send('POST', 'https://oauth2.googleapis.com/token', {'Content-Type': 'application/x-www-form-urlencoded'},
                          urlencode(dict(client_id=client, client_secret=secret, code=got['code'], code_verifier=verifier, grant_type='authorization_code', redirect_uri=back)).encode())
    if status != 200:
        raise ValueError(problem(status, raw))
    t = json.loads(raw)
    if not set(SCOPES) <= set(str(t.get('scope') or '').split()):
        raise ValueError('授权页面上的三项权限都要勾选，请重新绑定')
    if not t.get('refresh_token'):
        raise ValueError('Google 没有给出长期授权，请重新绑定')
    return dict(id=client, secret=secret, refresh=t['refresh_token'], scopes=str(t['scope']).split(), channel=whose(t['access_token']))


def bind():
    import tkinter as tk
    import webbrowser
    from tkinter import simpledialog, messagebox
    root = tk.Tk()
    keys.front(root)
    name, hint = 'AI Course · 绑定 YouTube', '\n\n只保存到当前 Windows 用户的凭据管理器。取消则不做改变。'
    try:
        try:
            old = account()
        except ValueError:
            old = None
        again = old and messagebox.askyesno(name, '沿用已保存的 OAuth 客户端，只重新登录并授权？\n\n选“否”则重新粘贴客户端 ID 和密钥。', parent=root)
        client = old['id'] if again else simpledialog.askstring(name, '第 1 步，共 3 步\n粘贴 Google Cloud 的 OAuth 客户端 ID\n（以 .apps.googleusercontent.com 结尾，类型为“桌面应用”）' + hint, parent=root)
        if not client:
            return
        client = client.strip()
        if not CLIENT.fullmatch(client):
            raise ValueError('客户端 ID 的格式不对，应以 .apps.googleusercontent.com 结尾')
        secret = old['secret'] if again else simpledialog.askstring(name, '第 2 步，共 3 步\n粘贴 OAuth 客户端密钥' + hint, show='*', parent=root)
        if not secret:
            return
        messagebox.showinfo(name, '第 3 步，共 3 步\n点“确定”后浏览器会打开 Google 登录页。\n\n请选择拥有 YouTube 频道的账号，勾选全部三项权限并同意。如果提示“应用未经验证”，因为这是你自己的应用，可以点“高级”继续。', parent=root)
        a = sign_in(client, secret.strip(), webbrowser.open)
        keys.store('youtube', json.dumps(a))
        messagebox.showinfo(name, f'已绑定频道：{a["channel"]["title"]}\n\n请回到 AI Course 点「检查连接」。', parent=root)
    except Exception as e:
        messagebox.showerror(name, f'没有绑定：{e if isinstance(e, ValueError) else type(e).__name__}', parent=root)
    finally:
        root.destroy()


if __name__ == '__main__' and sys.argv[1:] == ['bind']:
    bind()
