"""Publishing connectors: Socialync (YouTube, X, Facebook, Instagram, TikTok), GitHub code repository,
GitHub Release and the OzAtlas website.

Nothing is sent unless Phil ticked the channel at H2. The approval freezes the exact text and SHA-256 of every file;
publish_run() re-checks them against the archived copy in 11_Products. Only new paths are added, nothing is overwritten.

States: PENDING → SENDING → SCHEDULED | SUBMITTED | ONLINE, or FAILED (safe to retry) / UNKNOWN (check remotely first)."""
import sys, os, re, json, base64, hashlib
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit, quote
from common import ROOT, registry, settings, load_run, edit_run, list_runs, now, safe, sha, read_json, file_lock, RUNS, REGISTRY
import keys

PLATFORM = {'youtube': 'youtube', 'x': 'twitter', 'facebook': 'facebook', 'instagram': 'instagram', 'tiktok': 'tiktok'}
SOCIAL = tuple(PLATFORM)
ORDER = ('github', 'release', 'website') + SOCIAL
PRIVACY = ('PUBLIC_TO_EVERYONE', 'MUTUAL_FOLLOW_FRIENDS', 'FOLLOWER_OF_CREATOR', 'SELF_ONLY')
PUBLIC_DIRS = ('04_Code', '05_Images', '08_Results', '09_Documents')
DONE = ('SCHEDULED', 'SUBMITTED', 'ONLINE', 'DRYRUN')
SECRET = re.compile(r'sk-[A-Za-z0-9_-]{16,}|sk_(?:live|test)_\w{8,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY')
TEXT = ('.md', '.txt', '.py', '.json', '.csv', '.html', '.css', '.js', '.yml', '.yaml', '.toml', '.cs', '.xaml', '.bib', '.ps1', '.ipynb')
GIT_LOCK = REGISTRY / 'sync/github.lock'  # one writer at a time: approved publishing and gitsync.py share the repositories
REPO = re.compile(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}')


def github_key(repo):
    """A fine-grained token covers one owner, so the site organisation and Phil's research account use separate ones."""
    return 'github' if repo.split('/')[0].lower() == registry()['publishing']['site_repo'].split('/')[0].lower() else 'research'


class Unknown(ValueError):
    """The request may have reached the platform. Never resend automatically."""


def need(ok, message):
    if not ok:
        raise ValueError(message)


def dry():
    return bool(os.environ.get('AIWF_PUBLISH_DRYRUN'))


# ---------------------------------------------------------------- HTTP (replaceable in tests)

def _transport(method, url, body, data, headers):
    import requests
    with requests.Session() as c:
        c.trust_env = False
        r = c.request(method, url, json=body, data=data, headers=headers, allow_redirects=False, timeout=(15, 900 if data else 60))
        return r.status_code, r.content


TRANSPORT = _transport


def call(service, method, url, body=None, data=None, content=None, idem=None, missing_ok=False):
    u = urlsplit(url)
    base = registry()['publishing']['socialync']
    need(u.scheme == 'https' and not u.username, '目标地址无效')
    headers = {'User-Agent': 'AI-Workflow/4', 'Accept': 'application/json'}
    if service == 'social':
        need(url.startswith(base + '/'), '目标不是 Socialync')
        headers['Authorization'] = 'Bearer ' + keys.secret('social')
    elif service == 'github':
        need(u.hostname in ('api.github.com', 'uploads.github.com'), '目标不是 GitHub')
        headers.update(Authorization='Bearer ' + keys.secret(github_key(u.path.split('/repos/', 1)[1])), Accept='application/vnd.github+json')
    if content:
        headers['Content-Type'] = content
    if idem:
        headers['Idempotency-Key'] = idem
    try:
        status, raw = TRANSPORT(method, url, body, data, headers)
    except Exception as e:
        raise (ValueError if method == 'GET' else Unknown)(f'连接中断（{type(e).__name__}），结果未知，请先到平台核对') from None
    if status == 404 and missing_ok:
        return None
    try:
        obj = json.loads(raw) if raw[:1] in (b'{', b'[') else {}
    except ValueError:
        obj = {}
    if not 200 <= status < 300:
        err = obj.get('error') if isinstance(obj, dict) else None
        detail = (err.get('message') or err.get('code')) if isinstance(err, dict) else obj.get('message') if isinstance(obj, dict) else ''
        raise (Unknown if status in (500, 502, 504) and method != 'GET' else ValueError)(f'平台返回 HTTP {status}：{str(detail or "")[:200]}')
    return obj


# ---------------------------------------------------------------- what would be published

def _file(s, rel, roots):
    rel = str(rel).replace('\\', '/').lstrip('/')
    need('..' not in rel.split('/') and rel.startswith(tuple(roots)), f'不允许公开的路径：{rel}')
    p = safe(ROOT / s['project'] / rel)
    need(p.is_file(), f'缺少待发布文件：{rel}')
    return rel, p


def _expand(s, entries, roots):
    out = []
    for e in entries:
        rel = str(e).replace('\\', '/').strip('/')
        need('..' not in rel.split('/') and (rel + '/').startswith(tuple(roots)), f'不允许公开的路径：{rel}')
        p = safe(ROOT / s['project'] / rel)
        if p.is_dir():
            out += [f.relative_to(ROOT / s['project']).as_posix() for f in sorted(p.rglob('*')) if f.is_file()]
        else:
            out.append(rel)
    return list(dict.fromkeys(out))


def _scan(p):
    if p.suffix.lower() in TEXT and p.stat().st_size < 5_000_000:
        need(not SECRET.search(p.read_text(encoding='utf-8', errors='ignore')), f'{p.name} 疑似包含密钥，已阻止公开')


def preview(s):
    """Exact content per channel, built from posts.json and manifest.json. Problems are reported per channel."""
    reg = registry()
    pub, run, line = reg['publishing'], s['id'], s['line']
    base = ROOT / s['project'] / '09_Documents' / run
    posts = read_json(base / 'launch/posts.json', {}) or {}
    man = read_json(base / 'publish/manifest.json', {}) or {}
    repo = settings().get('research_repo') or pub['research_repo']
    slug = str(man.get('slug', ''))
    own = [f'{d}/{run}/' for d in PUBLIC_DIRS]
    result = {}
    for ch in pub['channels'][line]:
        item = dict(name=pub['channel_names'][ch], files=[], posts=[], problem=None)
        try:
            if ch in SOCIAL:
                for it in posts.get('items', []):
                    t = it.get(ch) or {}
                    if not t:
                        continue
                    text = str(t.get('description') if ch == 'youtube' else t.get('text') or t.get('caption') or '').strip()
                    videos = it.get('videos') or {}
                    rel, p = _file(s, videos.get('youtube' if ch == 'youtube' else 'short') or '', [f'07_Videos/{run}/'])
                    need(text, f'{it.get("key")} 缺少 {item["name"]} 文案')
                    need(ch != 'x' or len(text) <= 280, f'{it.get("key")} 的 X 文案超过 280 字符')
                    need(ch != 'youtube' or 1 <= len(str(t.get('title', ''))) <= 100, f'{it.get("key")} 的 YouTube 标题需 1–100 字符')
                    item['posts'].append(dict(key=str(it.get('key')), title=t.get('title'), text=text, file=rel, sha256=sha(p)))
                need(item['posts'], f'posts.json 中没有 {item["name"]} 的内容')
            else:
                need(re.fullmatch(r'[a-z0-9][a-z0-9-]{2,60}', slug), 'manifest.json 的 slug 无效')
                if ch == 'github':
                    need(repo, '尚未设置科研代码库（模型与环境 → 发布账号）')
                    rels = _expand(s, man.get('repo_files', []), own)
                    item.update(repo=repo, prefix=slug + '/', url=f'https://github.com/{repo}/tree/HEAD/{slug}')
                    readme = f'09_Documents/{run}/publish/repo/README.md'
                    pairs = [(readme, 'README.md')] + [(r, r.replace(f'/{run}/', '/', 1)) for r in rels if r != readme]
                elif ch == 'website':
                    folder = f'09_Documents/{run}/publish/site/'
                    rels = _expand(s, [folder], [folder])
                    need(folder + 'index.html' in rels, '缺少网站页面 index.html')
                    prefix = pub['site_paths'][line] + slug + '/'
                    item.update(repo=pub['site_repo'], prefix=prefix, url=pub['site'] + prefix)
                    pairs = [(r, r[len(folder):]) for r in rels]
                else:
                    rels = [r for r in _expand(s, [f'08_Results/{run}/release/'], own) if r.endswith(('.zip', 'SHA256SUMS.txt'))]
                    need(any(r.endswith('.zip') for r in rels), '缺少软件 zip')
                    tag = f'{slug}-{run.lower()}'
                    item.update(repo=pub['software_release_repo'], tag=tag, title=str(man.get('title') or slug)[:120],
                                url=f'https://github.com/{pub["software_release_repo"]}/releases/tag/{tag}')
                    pairs = [(r, r.split('/')[-1]) for r in rels]
                total = 0
                for rel, dest in pairs:
                    rel, p = _file(s, rel, own)
                    _scan(p)
                    size = p.stat().st_size
                    need(ch == 'release' or size <= pub['limits']['repo_file_mb'] * 1e6, f'{rel} 超过 {pub["limits"]["repo_file_mb"]} MB，不适合放进代码库')
                    total += size
                    item['files'].append(dict(path=rel, dest=dest, sha256=sha(p), bytes=size))
                need(ch == 'release' or total <= pub['limits']['repo_total_mb'] * 1e6, f'公开文件合计超过 {pub["limits"]["repo_total_mb"]} MB')
        except (ValueError, OSError) as e:
            item['problem'] = str(e)
        result[ch] = item
    return result


def selection(s, q):
    """Turn Phil's H2 choices into a frozen publishing plan, or raise with the first problem."""
    pub = registry()['publishing']
    chosen = list(dict.fromkeys(q.get('channels') or []))
    need(chosen and set(chosen) <= set(pub['channels'][s['line']]), '发布渠道无效')
    items = preview(s)
    for ch in chosen:
        need(not items[ch]['problem'], f'{items[ch]["name"]}：{items[ch]["problem"]}')
    if not dry():
        if set(chosen) & set(SOCIAL):
            keys.secret('social')
        for ch in set(chosen) - set(SOCIAL):
            keys.secret(github_key(items[ch]['repo']))
    if 'website' in chosen:
        page = next(f for f in items['website']['files'] if f['dest'] == 'index.html')
        if '{{DOWNLOAD_URL}}' in (ROOT / s['project'] / page['path']).read_text(encoding='utf-8', errors='ignore'):
            need('release' in chosen, '网站页面含下载按钮，需要同时勾选 GitHub Release 下载包')
    plan = dict(approved=now(), by='Phil', channels={}, checkpoints={}, metrics=[])
    social = [c for c in chosen if c in SOCIAL]
    if social:
        profile = str(q.get('profile') or '')
        need(re.fullmatch(r'[A-Za-z0-9_-]{1,128}', profile), '请选择 Socialync 资料组')
        try:
            start = datetime.fromisoformat(str(q.get('start')).replace('Z', '+00:00'))
            need(start.tzinfo, '')
        except ValueError:
            raise ValueError('请选择首次发布时间') from None
        need(start > datetime.now(timezone.utc) + timedelta(minutes=20), '首次发布时间至少在 20 分钟之后，留出上传时间')
        gap = float(q.get('interval_hours') or 24)
        need(1 <= gap <= 720, '每集间隔需在 1–720 小时之间')
        need('tiktok' not in social or q.get('tiktok_privacy') in PRIVACY, '请选择 TikTok 可见范围')
        plan.update(profile=profile, tiktok_privacy=q.get('tiktok_privacy'), accounts=q.get('accounts') or {})
    for ch in [c for c in ORDER if c in chosen]:
        it = items[ch]
        it.pop('problem')
        for n, p in enumerate(it['posts']):
            p['when'] = (start + timedelta(hours=gap * n)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        plan['channels'][ch] = dict(it, state='PENDING')
    return plan


# ---------------------------------------------------------------- connectors

def frozen(s, f):
    """Read an approved file from the archive and prove it is the approved version."""
    data = safe(ROOT / s['project'] / '11_Products' / s['id'] / f['path' if 'path' in f else 'file']).read_bytes()
    need(hashlib.sha256(data).hexdigest() == f['sha256'], f'{f.get("path") or f.get("file")} 与批准版本不一致')
    return data


def social_base():
    return registry()['publishing']['socialync']


def send_social(s, ch, c, save):
    b = social_base()
    plan = s['publish']
    accounts = {x['platform']: x for x in call('social', 'GET', f'{b}/connections?profileId={plan["profile"]}')['data']}
    acc = accounts.get(PLATFORM[ch])
    need(acc and acc['status'] == 'connected', f'{c["name"]} 账号未连接或需要重新授权')
    expected = (plan.get('accounts') or {}).get(ch)
    need(not expected or expected == acc.get('profileId'), f'{c["name"]} 绑定的账号与批准时不同，请重新确认')
    for p in c['posts']:
        if p.get('post'):
            continue
        idem = f'{s["id"]}.{ch}.{re.sub("[^A-Za-z0-9_-]", "-", p["key"])}'
        body = dict(platforms=[PLATFORM[ch]], caption=p['text'], profileId=plan['profile'], scheduledAt=p['when'])
        if ch == 'youtube':
            body['title'] = p['title']
        if ch == 'tiktok':
            body['tiktokPrivacyLevel'] = plan['tiktok_privacy']
        need(datetime.fromisoformat(p['when'].replace('Z', '+00:00')) > datetime.now(timezone.utc) + timedelta(minutes=3),
             f'{p["key"]} 的发布时间已过，请在运行详情重新设置时间')
        media = plan.setdefault('uploads', {}).get(p['sha256'])
        if not media or datetime.fromisoformat(media['time']) < datetime.now().astimezone() - timedelta(hours=10):
            data = frozen(s, p)
            up = call('social', 'POST', b + '/media', dict(files=[dict(fileName=p['file'].split('/')[-1], contentType='video/mp4', sizeBytes=len(data))]))
            f = up['files'][0]
            call('upload', 'PUT', f['uploadUrl'], data=data, content=f.get('contentType', 'video/mp4'))
            media = dict(id=call('social', 'POST', f'{b}/media/{up["id"]}/finalize', {})['mediaId'], time=now())
            plan['uploads'][p['sha256']] = media
            save()
        body['mediaId'] = media['id']
        r = call('social', 'POST', b + '/posts', body, idem=idem)
        p.update(post=r['id'], status=r.get('status'))
        save()
    c['state'] = 'SCHEDULED'


def gh(path, host='api'):
    return f'https://{host}.github.com/repos/{path}'


def commit_files(*args):
    with file_lock(GIT_LOCK, timeout=600):
        return _commit_files(*args)


def _commit_files(repo, branch, prefix, files, message, marker):
    """One atomic commit that only adds a new folder. Re-running after success is a no-op."""
    info = call('github', 'GET', gh(repo))
    need((info.get('permissions') or {}).get('push'), f'令牌没有写入 {repo} 的权限')
    branch = branch or info['default_branch']
    mark = call('github', 'GET', gh(f'{repo}/contents/{quote(prefix)}aiwf.json?ref={quote(branch)}'), missing_ok=True)
    if mark:
        old = json.loads(base64.b64decode(mark['content']))
        need(old.get('digest') == marker['digest'], f'{repo} 中已存在 {prefix}，不会覆盖')
        return dict(commit=None, already=True)
    need(call('github', 'GET', gh(f'{repo}/contents/{quote(prefix.rstrip("/"))}?ref={quote(branch)}'), missing_ok=True) is None,
         f'{repo} 中已存在 {prefix}，不会覆盖')
    head = call('github', 'GET', gh(f'{repo}/git/ref/heads/{quote(branch)}'), missing_ok=True)
    need(head, f'{repo} 还没有首个提交，请先在 GitHub 初始化仓库')
    parent = head['object']['sha']
    tree_sha = call('github', 'GET', gh(f'{repo}/git/commits/{parent}'))['tree']['sha']
    tree = []
    for dest, data in files + [('aiwf.json', json.dumps(marker, ensure_ascii=False, indent=2).encode())]:
        blob = call('github', 'POST', gh(f'{repo}/git/blobs'), dict(content=base64.b64encode(data).decode(), encoding='base64'))
        tree.append(dict(path=prefix + dest, mode='100644', type='blob', sha=blob['sha']))
    new_tree = call('github', 'POST', gh(f'{repo}/git/trees'), dict(base_tree=tree_sha, tree=tree))['sha']
    commit = call('github', 'POST', gh(f'{repo}/git/commits'), dict(message=message, tree=new_tree, parents=[parent]))['sha']
    call('github', 'PATCH', gh(f'{repo}/git/refs/heads/{quote(branch)}'), dict(sha=commit, force=False))
    return dict(commit=commit)


def digest(c):
    return hashlib.sha256(json.dumps([[f['dest'], f['sha256']] for f in c['files']]).encode()).hexdigest()


def send_files(s, ch, c, save):
    files = []
    for f in c['files']:
        data = frozen(s, f)
        if ch == 'website' and f['dest'].endswith('.html') and b'{{DOWNLOAD_URL}}' in data:
            rel = s['publish']['channels'].get('release', {})
            need(rel.get('download'), '下载包尚未发布成功，网站页面稍后再发')
            data = data.replace(b'{{DOWNLOAD_URL}}', rel['download'].encode())
        files.append((f['dest'], data))
    branch = registry()['publishing']['site_branch'] if ch == 'website' else None
    r = commit_files(c['repo'], branch, c['prefix'], files, f'Publish {c["prefix"].rstrip("/")} ({s["id"]})', dict(run=s['id'], digest=digest(c)))
    c.update(commit=r['commit'] or c.get('commit'), state='SUBMITTED' if ch == 'website' else 'ONLINE')


def send_release(s, ch, c, save):
    repo, tag = c['repo'], c['tag']
    rel = next((r for r in call('github', 'GET', gh(f'{repo}/releases?per_page=50')) if r['tag_name'] == tag), None)
    sums = '\n'.join(f'{f["sha256"]}  {f["dest"]}' for f in c['files'])
    rel = rel or call('github', 'POST', gh(f'{repo}/releases'), dict(tag_name=tag, name=c['title'], draft=True, body=f'SHA-256\n```\n{sums}\n```', make_latest='false'))
    c['release'] = rel['id']
    save()
    have = {a['name']: a for a in rel.get('assets', [])}
    for f in c['files']:
        if f['dest'] in have:
            need(have[f['dest']].get('size') == f['bytes'], f'Release 中已有不同的 {f["dest"]}')
            continue
        call('github', 'POST', gh(f'{repo}/releases/{rel["id"]}/assets?name={quote(f["dest"])}', 'uploads'), data=frozen(s, f), content='application/octet-stream')
    if rel.get('draft', True):
        call('github', 'PATCH', gh(f'{repo}/releases/{rel["id"]}'), dict(draft=False))
    z = next(f['dest'] for f in c['files'] if f['dest'].endswith('.zip'))
    c.update(state='ONLINE', download=f'https://github.com/{repo}/releases/download/{tag}/{quote(z)}')


def publish_run(run_id):
    """Publish every approved channel that is still PENDING or FAILED. Called by n8n through the bridge."""
    with file_lock(RUNS / f'{run_id}.publish', timeout=5):
        s = load_run(run_id)
        need(s['status'] == 'ACCEPTED' and s.get('publish'), '该运行没有获批的发布计划')

        def save():
            with edit_run(run_id) as live:
                live['publish'] = s['publish']

        for ch in [c for c in ORDER if c in s['publish']['channels']]:
            c = s['publish']['channels'][ch]
            if c['state'] == 'SENDING':
                c.update(state='UNKNOWN', error='上次发布中断，结果未知，请先到平台核对')
            if c['state'] not in ('PENDING', 'FAILED'):
                continue
            c.update(state='SENDING', started=now(), error=None)
            save()
            try:
                if dry() and TRANSPORT is _transport:
                    for f in c['files'] + c['posts']:
                        frozen(s, f)
                    c['state'] = 'DRYRUN'
                else:
                    (send_social if ch in SOCIAL else send_release if ch == 'release' else send_files)(s, ch, c, save)
                c['finished'] = now()
            except Unknown as e:
                c.update(state='UNKNOWN', error=str(e)[:400])
            except Exception as e:
                c.update(state='FAILED', error=(str(e) or type(e).__name__)[:400])
            with edit_run(run_id) as live:
                live['publish'] = s['publish']
                live.setdefault('history', []).append(dict(time=now(), step='H2', text=f'发布 {c["name"]}：{c["state"]}' + (f'（{c["error"]}）' if c.get('error') else '')))
        return {ch: c['state'] for ch, c in s['publish']['channels'].items()}


def resolve_unknown(run_id, channel, published):
    """Phil checked the platform: either it is online, or nothing arrived and it may be sent again."""
    with edit_run(run_id) as s:
        c = s['publish']['channels'][channel]
        need(c['state'] == 'UNKNOWN', '只有结果未知的渠道需要核对')
        c.update(state='SUBMITTED' if published else 'FAILED', error=None if published else 'Phil 确认未发布，可重试')


def reschedule(run_id, start, interval_hours):
    """New times for posts that were never accepted by Socialync."""
    when = datetime.fromisoformat(str(start).replace('Z', '+00:00'))
    need(when.tzinfo and when > datetime.now(timezone.utc) + timedelta(minutes=20), '首次发布时间至少在 20 分钟之后')
    with edit_run(run_id) as s:
        for ch, c in s['publish']['channels'].items():
            if c['state'] in ('PENDING', 'FAILED'):
                for n, p in enumerate(p for p in c['posts'] if not p.get('post')):
                    p['when'] = (when + timedelta(hours=float(interval_hours or 24) * n)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


# ---------------------------------------------------------------- follow-up

def sync_metrics():
    """Daily job: confirm what is really online and read the numbers the platforms return. Missing stays missing."""
    report = {}
    for s in list_runs():
        plan = s.get('publish')
        if not plan or s['status'] != 'ACCEPTED':
            continue
        age = (datetime.now().astimezone() - datetime.fromisoformat(plan['approved'])).days
        if age > 100:
            continue
        row, errors = dict(time=now(), day=age), []
        for ch, c in plan['channels'].items():
            if c['state'] not in ('SCHEDULED', 'SUBMITTED', 'ONLINE'):
                continue
            try:
                if ch in SOCIAL:
                    states = []
                    for p in c['posts']:
                        if p.get('post'):
                            r = call('social', 'GET', f'{social_base()}/posts/{p["post"]}')
                            p['status'] = r.get('overallStatus') or r.get('status') or p.get('status')
                            states.append(str(p['status']))
                    if states and all(x in ('published', 'success', 'completed') for x in states):
                        c['state'] = 'ONLINE'
                elif ch == 'release':
                    r = call('github', 'GET', gh(f'{c["repo"]}/releases/{c["release"]}'))
                    row['downloads'] = sum(a['download_count'] for a in r.get('assets', []) if a['name'].endswith('.zip'))
                elif ch == 'website':
                    status, _ = TRANSPORT('GET', c['url'], None, None, {'User-Agent': 'AI-Workflow/4'})
                    c['state'] = 'ONLINE' if status == 200 else c['state']
                elif ch == 'github':
                    r = call('github', 'GET', gh(f'{c["repo"]}/traffic/views'))
                    row['repo_views_14d'] = r.get('count')
            except Exception as e:
                errors.append(f'{c["name"]}：{str(e)[:160]}')
        if plan.get('profile') and any(plan['channels'][c]['state'] in ('SCHEDULED', 'ONLINE') for c in SOCIAL if c in plan['channels']):
            try:
                row['social_account_30d'] = call('social', 'GET', f'{social_base()}/analytics?profileId={plan["profile"]}&days=30&breakdown=by_platform')
            except Exception as e:
                errors.append('Socialync 统计：' + str(e)[:160])
        row['errors'] = errors
        plan['metrics'] = (plan.get('metrics') or [])[-120:] + [row]
        with edit_run(s['id']) as live:
            live['publish'] = plan
        report[s['id']] = dict(day=age, errors=errors)
        due = [d for d in registry()['publishing']['limits']['checkpoints_days'] if d <= age and str(d) not in plan.get('checkpoints', {})]
        if due and not dry():
            import pipeline
            report[s['id']]['review'] = pipeline.checkpoint_review(s['id'], due[-1])
    return report


def connections():
    """Non-secret account information for the workbench."""
    out = dict(social=dict(bound=keys.bound('social')), github=dict(bound=keys.bound('github') or keys.bound('research')))
    pub = registry()['publishing']
    if out['social']['bound']:
        try:
            me = call('social', 'GET', social_base() + '/me')
            out['social'].update(ok=True, plan=me['plan'], canPost=me['canPost'], remaining=me.get('postsRemaining'), reason=me.get('reason'), profiles=[])
            for p in me['profiles']:
                acc = call('social', 'GET', f'{social_base()}/connections?profileId={p["id"]}')['data']
                names = {v: k for k, v in PLATFORM.items()}
                out['social']['profiles'].append(dict(id=p['id'], name=p.get('name'), accounts={
                    names[a['platform']]: dict(id=a.get('profileId'), name=a.get('profileName'), ok=a['status'] == 'connected') for a in acc if a['platform'] in names}))
        except Exception as e:
            out['social'].update(ok=False, error=str(e)[:300])
    if out['github']['bound']:
        out['github']['repos'] = {}
        for repo in dict.fromkeys(filter(None, [settings().get('research_repo') or pub['research_repo'], pub['site_repo'], pub['software_release_repo']])):
            try:
                r = call('github', 'GET', gh(repo))
                out['github']['repos'][repo] = '可写入' if (r.get('permissions') or {}).get('push') else '没有写入权限'
            except Exception as e:
                out['github']['repos'][repo] = str(e)[:160]
    return out
