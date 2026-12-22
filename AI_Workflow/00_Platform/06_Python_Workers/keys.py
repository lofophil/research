"""Keys live only in the Windows Credential Manager of the current user.

`python keys.py social|github|research|data:<account>` opens a local prompt where Phil types the key. The key never passes
through the workbench page, n8n, Paperclip, a command line, a run record or an AI prompt."""
import os, sys, re, json, base64
from pathlib import Path
from datetime import datetime

NAMES = {'social': ('AIWF/Socialync', 'OzAtlas/Socialync', 'Socialync API 密钥'),
         'github': ('AIWF/GitHub', 'OzAtlas/GitHub', '网站 GitHub 令牌（ozatlas 组织，ozatlas.github.io 的 Contents 读写）'),
         'research': ('AIWF/GitHub-Research', 'AIWF/GitHub-Research', '科研 GitHub 令牌（科研代码库所在账号，Contents 读写）')}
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


def info(service):
    """What may be shown about a key: whether it is there, when it was saved and, for a JWT, when it expires."""
    found = _read(service)
    if not found:
        return dict(bound=False)
    out, parts = dict(bound=True, stamp=found[1]), found[0].split('.')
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


def prompt(service):
    import tkinter as tk
    from tkinter import simpledialog, messagebox
    text = title(service)
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    value = simpledialog.askstring('AI Workflow · 绑定账号', text + '\n\n只保存到当前 Windows 用户的凭据管理器。取消则不做改变。', show='*', parent=root)
    if value and value.strip():
        try:
            if len(value.strip()) > 1200:
                raise ValueError('too long')
            store(service, value.strip())
            ok = secret(service) == value.strip()
        except Exception:
            ok = False
        done = '已保存。等待该账号的任务会自动继续。' if service not in NAMES else '已保存，请回到工作台点「检查连接」。'
        (messagebox.showinfo if ok else messagebox.showerror)('AI Workflow', done if ok else '保存失败：密钥过长，或无法写入 Windows 凭据管理器。', parent=root)
    root.destroy()


if __name__ == '__main__' and len(sys.argv) == 2 and (sys.argv[1] in NAMES or DATA.fullmatch(sys.argv[1])):
    prompt(sys.argv[1])
