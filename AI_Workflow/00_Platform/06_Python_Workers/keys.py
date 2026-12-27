"""Keys live only in the Windows Credential Manager of the current user.

`python keys.py social|github|research|youtube|data:<account>` opens a local prompt where Phil types the key. The key never passes
through the workbench page, n8n, Paperclip, a command line, a run record or an AI prompt."""
import os, sys, re, json, base64
from pathlib import Path
from datetime import datetime

NAMES = {'social': ('AIWF/Socialync', 'OzAtlas/Socialync', 'Socialync API 密钥'),
         'github': ('AIWF/GitHub', 'OzAtlas/GitHub', '网站 GitHub 令牌（ozatlas 组织，ozatlas.github.io 的 Contents 读写）'),
         'research': ('AIWF/GitHub-Research', 'AIWF/GitHub-Research', '科研 GitHub 令牌（科研代码库所在账号，Contents 读写）'),
         'youtube': ('AIWF/YouTube', 'AIWF/YouTube', 'YouTube 频道授权')}  # one JSON text: OAuth client, refresh token, channel (youtube.py)
DATA = re.compile(r'data:[a-z0-9][a-z0-9-]{0,60}')  # data accounts: agents.json → data_accounts, or added on the workbench


def targets(service):
    if service in NAMES:
        return NAMES[service][:2]
    if DATA.fullmatch(service):
        return ('AIWF/Data/' + service[5:],)
    raise ValueError('未知账号')


def _read(service):
    import win32cred
    for target in targets(service):
        try:
            c = win32cred.CredRead(target, win32cred.CRED_TYPE_GENERIC)
            blob = c['CredentialBlob']
            return (blob.decode('utf-16-le') if isinstance(blob, bytes) else blob), str(c['LastWritten'])
        except Exception:
            continue
    return None


def secret(service):
    found = _read(service)
    if not found:
        raise ValueError(f'尚未绑定{NAMES[service][2]}，请在「模型与环境 → 发布账号」中绑定' if service in NAMES else '尚未绑定该数据账号，请在「数据账号」中绑定')
    return found[0]


def bound(service):
    try:
        return bool(_read(service))
    except Exception:
        return False


def clean(value, account=None):
    """A pasted key without what the clipboard often adds. A bearer token never contains spaces or line breaks."""
    value = value.strip().strip('\ufeff\u200b').strip()
    if account and account['auth'] == 'bearer':
        value = ''.join(re.sub(r'^bearer\s+', '', value, flags=re.I).split())
    return value


def problem(value, account):
    """Why this key cannot work, or ''. Checked before any connection; the text never contains the key."""
    if not value:
        return '密钥是空的，请重新绑定'
    if re.search(r'[\x00-\x1f\x7f]' if account['auth'] in ('basic', 'query') else r'[\x00-\x20\x7f]', value):
        return '密钥格式不对：中间有空格或换行，请重新复制完整的一行并绑定'
    if account['auth'] != 'query' and re.search(r'[^\x00-\xff]' if account['auth'] == 'basic' else r'[^\x00-\x7f]', value):
        return '密钥格式不对：含有中文或全角字符，请重新复制并绑定'
    if account.get('format') == 'jwt':
        try:
            head, body, _ = value.split('.')
            good = all(isinstance(json.loads(base64.urlsafe_b64decode(x + '=' * (-len(x) % 4))), dict) for x in (head, body))
        except ValueError:
            good = False
        if not good:
            return '密钥格式不对：应是一整行，以 eyJ 开头，由两个点分成三段。请重新复制完整的令牌并绑定'
    return ''


def info(service, account=None):
    """What may be shown about a key: whether it is there, when it was saved and, for a JWT, when it expires."""
    found = _read(service)
    if not found:
        return dict(bound=False)
    out, parts = dict(bound=True, stamp=found[1]), found[0].split('.')
    if account:
        out['problem'] = problem(found[0], account)
    if len(parts) == 3:
        try:
            exp = json.loads(base64.urlsafe_b64decode(parts[1] + '=' * (-len(parts[1]) % 4))).get('exp')
            out['expires'] = datetime.fromtimestamp(exp).astimezone().isoformat(timespec='seconds') if exp else None
        except (ValueError, TypeError, OverflowError, OSError, AttributeError):
            pass
    return out


def store(service, value):
    import win32cred
    win32cred.CredWrite(dict(Type=win32cred.CRED_TYPE_GENERIC, TargetName=targets(service)[0], UserName='AIWF',
                             CredentialBlob=value, Persist=win32cred.CRED_PERSIST_LOCAL_MACHINE), 0)


def forget(service):
    import win32cred
    if not DATA.fullmatch(service):
        raise ValueError('只能在这里删除数据账号')
    try:
        win32cred.CredDelete(targets(service)[0], win32cred.CRED_TYPE_GENERIC, 0)
    except Exception:
        if bound(service):
            raise ValueError('删除失败，请在 Windows 凭据管理器中删除') from None


def title(service):
    if service in NAMES:
        return NAMES[service][2]
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import downloader
    a = downloader.accounts().get(service[5:])
    if not a:
        raise ValueError('未知账号')
    return f'{a["name"]} 的密钥\n只会发送给：{"、".join(a["hosts"])}' + (f'\n{a["hint"]}' if a.get('hint') else '') + ('\n需要用户名和密码的网站请填写 用户名:密码' if a.get('custom') and a['auth'] == 'basic' else '')


def front(root):
    """The questions belong to an invisible window in the middle of the screen that stays on top, so they open in front of the workbench."""
    root.title('AI Workflow')
    root.geometry(f'1x1+{root.winfo_screenwidth() // 2 - 200}+{root.winfo_screenheight() // 3}')
    root.attributes('-topmost', True, '-alpha', 0.0)
    root.update()
    root.lift()
    root.focus_force()


def prompt(service):
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # started with -I, Python does not look beside this file
    if service == 'youtube':  # Phil signs in at Google instead of typing a key
        import youtube
        return youtube.bind()
    account = None
    if service not in NAMES:
        import downloader
        account = downloader.accounts().get(service[5:])
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    text = title(service)
    root = tk.Tk()
    front(root)
    while True:
        value = simpledialog.askstring('AI Workflow · 绑定账号', text + '\n\n只保存到当前 Windows 用户的凭据管理器。取消则不做改变。', show='*', parent=root)
        value = clean(value or '', account)
        wrong = problem(value, account) if value and account else ''
        if not wrong:
            break
        messagebox.showerror('AI Workflow', wrong + '。\n\n没有保存，原来的密钥不变。', parent=root)
    if value:
        try:
            if len(value) > 1200:
                raise ValueError('too long')
            store(service, value)
            ok = secret(service) == value
        except Exception:
            ok = False
        done = '已保存。等待该账号的任务会自动继续。' if service not in NAMES else '已保存，请回到工作台点「检查连接」。'
        (messagebox.showinfo if ok else messagebox.showerror)('AI Workflow', done if ok else '保存失败：密钥过长，或无法写入 Windows 凭据管理器。', parent=root)
    root.destroy()


if __name__ == '__main__' and len(sys.argv) == 2 and (sys.argv[1] in NAMES or DATA.fullmatch(sys.argv[1])):
    prompt(sys.argv[1])
