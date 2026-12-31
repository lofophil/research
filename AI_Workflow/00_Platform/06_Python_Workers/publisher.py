"""Publishing connectors: Socialync (YouTube, X, Facebook, Instagram, TikTok), GitHub code repository,
GitHub Release and the OzAtlas website. AI Course sends its full episodes to YouTube directly (youtube.py), because Socialync
only takes videos up to three minutes, and its short videos to YouTube Shorts and the other platforms through Socialync.

Nothing is sent unless Phil ticked the channel at H2. The approval freezes the exact text and SHA-256 of every file;
publish_run() re-checks them against the archived copy in 11_Products. New products only add new paths. A revision that
Phil approved at H2 replaces the pages of its own earlier version, never anything else and never a file edited on GitHub.

States: PENDING → SENDING → SCHEDULED | SUBMITTED | ONLINE, or FAILED (safe to retry) / UNKNOWN (check remotely first)."""
import sys, os, re, json, base64, copy, hashlib, posixpath
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlsplit, quote
from common import ROOT, registry, settings, load_run, edit_run, list_runs, projects, product_dir, OWN, now, safe, sha, read_json, file_lock, RUNS, REGISTRY
import keys
import youtube

PLATFORM = {'youtube': 'youtube', 'shorts': 'youtube', 'x': 'twitter', 'facebook': 'facebook', 'instagram': 'instagram', 'tiktok': 'tiktok'}
SOCIAL = tuple(PLATFORM)
ORDER = ('github', 'release', 'website') + SOCIAL
PRIVACY = ('PUBLIC_TO_EVERYONE', 'MUTUAL_FOLLOW_FRIENDS', 'FOLLOWER_OF_CREATOR', 'SELF_ONLY')
PUBLIC_DIRS = ('04_Code', '05_Images', '08_Results', '09_Documents')
DONE = ('SCHEDULED', 'SUBMITTED', 'ONLINE', 'DRYRUN')
SECRET = re.compile(r'sk-[A-Za-z0-9_-]{16,}|sk_(?:live|test)_\w{8,}|GOCSPX-[\w-]{20,}|1//[\w-]{40,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_\w{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY')
TEXT = ('.md', '.txt', '.py', '.json', '.csv', '.html', '.css', '.js', '.yml', '.yaml', '.toml', '.cs', '.xaml', '.bib', '.ps1', '.ipynb')
GIT_LOCK = REGISTRY / 'sync/github.lock'  # one writer at a time: approved publishing and gitsync.py share the repositories
REPO = re.compile(r'[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}')


def github_key(repo):
    """A fine-grained token covers one owner, so the site organisation and Phil's research account use separate ones."""
    return 'github' if repo.split('/')[0].lower() == registry()['publishing']['site_repo'].split('/')[0].lower() else 'research'


def app_publishing():
    """Where AI App publishes software: source and downloads in Phil's software repository, pages on the website."""
    pub = registry()['publishing']
    return dict(pub['app'], site=pub['site'])


def places(s):
    """(channels, their names) for this run."""
    pub = registry()['publishing']
    own = pub.get(s.get('flow')) if s.get('flow') in ('app', 'course') else None
    return (own['channels'], {**pub['channel_names'], **own['channel_names']}) if own else (pub['channels'][s['line']], pub['channel_names'])


def direct(s, ch):
    """Full episodes go to YouTube itself; everything else that is social goes through Socialync."""
    return ch == 'youtube' and s.get('flow') == 'course'


def order(s):
    """The page of a course links to its videos, so they come first."""
    return ('youtube', 'github', 'website', *(c for c in SOCIAL if c != 'youtube')) if s.get('flow') == 'course' else ORDER


def software_before(s, slug=None):
    """Published runs of the same software: an upgrade is a run of its own but keeps the folder and the page."""
    out = []
    for r in list_runs(True):
        if r.get('flow') == 'app' and r['id'] != s['id'] and r['status'] == 'ACCEPTED':
            mine = {c['prefix'].rstrip('/').split('/')[-1] for ch, c in online(r).items() if c.get('prefix')}
            source = str((s.get('source') or {}).get('from') or '')
            if slug in mine or slug is None and mine and f'/04_Code/{r["id"]}/' in source + '/':
                out.append((r, next(iter(mine))))
    return out


def software_slug(s):
    """The public name this software already has, or None."""
    c = next((c for c in online(s).values() if c.get('prefix')), None)
    return c['prefix'].rstrip('/').split('/')[-1] if c else next((slug for _, slug in software_before(s)), None) or adopted(s)


def adopted(s):
    """The name of a page made by hand on the website that this software continues (agents.json → publishing.app.adopt), or None."""
    source = str((s.get('source') or {}).get('from') or '')
    return next((slug for slug, a in (registry()['publishing']['app'].get('adopt') or {}).items() if source and a['source'] == source), None)


class DayFull(ValueError):
    """Socialync takes no more posts for that day."""


class Unknown(ValueError):
    """The request may have reached the platform. Never resend automatically."""


def need(ok, message):
    if not ok:
        raise ValueError(message)


def dry():
    return bool(os.environ.get('AIWF_PUBLISH_DRYRUN'))


# ---------------------------------------------------------------- HTTP (replaceable in tests)

def _transport(method, url, body, data, headers):
    if ROOT != Path(__file__).resolve().parents[2]:  # a test or demonstration folder never reaches the real accounts, whatever else is set
        raise RuntimeError('测试环境不能连接真实平台')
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
        if status == 403 and 'personal access token' in str(detail):
            raise ValueError(f'令牌没有写入 {"/".join(u.path.split("/repos/", 1)[-1].split("/")[:2])} 的权限。请在 GitHub → Settings → Developer settings → Fine-grained tokens 中打开现在绑定的令牌，在 Repository access 中加入这个库，Contents 选 Read and write')
        if status == 429 and service == 'social' and ('daily' in str(err).lower() and 'cap' in str(err).lower()):
            raise DayFull('Socialync 当天的 10 条名额已用完，请改到另一天')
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


def online(s):
    """Channels that are public now. While a revision is being made this is still the earlier version."""
    plan = s.get('publish') or next((r['publish'] for r in reversed(s.get('revisions') or []) if r.get('publish')), None) or {}
    out = {}
    for ch, c in plan.get('channels', {}).items():
        if c['state'] in ('PENDING', 'FAILED'):  # the new version is not public yet, the earlier one still is
            c = next((o for r in reversed(s.get('revisions') or []) if (o := ((r.get('publish') or {}).get('channels') or {}).get(ch)) and o['state'] not in ('PENDING', 'FAILED')), c)
        if c['state'] in ('SCHEDULED', 'SUBMITTED', 'ONLINE'):
            out[ch] = c
    return out


def site_path(prefix, dest):
    """publish/site/zh/… is the Chinese page and goes to zh/<prefix>, like every other page of the site."""
    return 'zh/' + prefix + dest[3:] if dest.startswith('zh/') else prefix + dest


def _links(prefix, pairs, base):
    """Relative links into the new folders must point to a file that is uploaded with the page."""
    have = {site_path(prefix, d) for _, d in pairs}
    for rel, dest in pairs:
        if not dest.endswith('.html'):
            continue
        here = posixpath.dirname(site_path(prefix, dest))
        for ref in re.findall(r'(?:src|href)\s*=\s*["\']([^"\']+)', (base / rel).read_text(encoding='utf-8', errors='ignore')):
            if re.match(r'[a-z][a-z0-9+.-]*:|//|#|\{\{', ref, re.I):
                continue
            ref = ref.split('#')[0].split('?')[0]
            full = posixpath.normpath(ref.lstrip('/') if ref.startswith('/') else posixpath.join(here, ref))
            need(not full.startswith('..'), f'{dest} 的链接超出网站范围：{ref}')
            if (full + '/').startswith((prefix, 'zh/' + prefix)):
                need(full in have or full + '/index.html' in have, f'{dest} 链接的文件不存在：{ref}')


def _card(man, line):
    """Title and summary in both languages for the lists on the website."""
    card = {}
    for k, size in (('title_en', 120), ('title_zh', 60), ('summary_en', 300), ('summary_zh', 150)):
        v = card[k] = re.sub(r'\s+', ' ', str(man.get(k) or '')).strip()
        need(1 <= len(v) <= size, f'manifest.json 的 {k} 需为 1–{size} 字符')
        need(not k.endswith('_en') or not re.search(r'[\u4e00-\u9fff]', v), f'manifest.json 的 {k} 必须是英文')
    need(not SECRET.search(' '.join(card.values())), 'manifest.json 疑似包含密钥')
    if line == 'E' and (man.get('category_en') or man.get('category_zh')):  # the name of its category, for a project that has none yet
        for k, size in (('category_en', 40), ('category_zh', 16)):
            v = card[k] = re.sub(r'\s+', ' ', str(man.get(k) or '')).strip()
            need(1 <= len(v) <= size and not (k.endswith('_en') and re.search(r'[\u4e00-\u9fff]', v)) and not SECRET.search(v), f'manifest.json 的 {k} 需为 1–{size} 字符' + ('的英文' if k.endswith('_en') else ''))
    if line == 'S':
        card['version'] = str(man.get('version') or '')
        need(re.fullmatch(r'\d+(\.\d+){1,3}', card['version']), 'manifest.json 的 version 需为软件版本号，如 1.0.0')
    return card


def short_of(s, it):
    """Title and text of a YouTube Short. Courses made before this channel existed take them from their other short texts."""
    if it.get('shorts'):
        return it['shorts']
    titles = {x.get('episode'): x.get('title') for x in read_json(ROOT / s['project'] / f'09_Documents/{s["id"]}/publish/shorts.json', []) or [] if isinstance(x, dict)}
    text = str((it.get('tiktok') or {}).get('caption') or '')
    return dict(title=titles.get(it.get('key')), text=re.sub(r'\b(on|to) the YouTube channel (?:OzAtlas|PL&RS)', r'\1 this channel', text)) if text else {}


def preview(s, only=None):
    """Exact content per channel, built from posts.json and manifest.json. Problems are reported per channel."""
    reg = registry()
    pub, run, line = reg['publishing'], s['id'], s['line']
    base = ROOT / s['project'] / '09_Documents' / run
    posts = read_json(base / 'launch/posts.json', {}) or {}
    man = read_json(base / 'publish/manifest.json', {}) or {}
    repo = settings().get('research_repo') or pub['research_repo']
    slug = str(man.get('slug', ''))
    live, version = online(s) if s.get('revisions') else {}, len(s.get('revisions') or []) + 1
    own = [f'{d}/{run}/' for d in PUBLIC_DIRS]
    result, app = {}, s.get('flow') == 'app'
    channels, names = places(s)
    for ch in [c for c in channels if only is None or c in only]:
        item = dict(name=names[ch], files=[], posts=[], problem=None)
        try:
            if ch in SOCIAL:
                need(ch not in live, '已经发布过。平台不支持替换视频，需要更正时请在平台上处理')
                for it in posts.get('items', []):
                    t = short_of(s, it) if ch == 'shorts' else it.get(ch) or {}
                    if not t:
                        continue
                    text = str(t.get('description') if ch == 'youtube' else t.get('text') or t.get('caption') or '').strip()
                    videos = it.get('videos') or {}
                    rel, p = _file(s, videos.get('youtube' if ch == 'youtube' else 'short') or '', [f'07_Videos/{run}/'])
                    need(text, f'{it.get("key")} 缺少 {item["name"]} 文案')
                    need(ch != 'x' or len(text) <= 280, f'{it.get("key")} 的 X 文案超过 280 字符')
                    need(PLATFORM[ch] != 'youtube' or 1 <= len(str(t.get('title') or '')) <= 100, f'{it.get("key")} 的 YouTube 标题需 1–100 字符')
                    item['posts'].append(dict(key=str(it.get('key')), title=t.get('title'), text=text, file=rel, sha256=sha(p), **(dict(tags=[str(x) for x in t.get('tags') or []]) if direct(s, ch) else {})))
                need(item['posts'], f'posts.json 中没有 {item["name"]} 的内容')
            else:
                need(re.fullmatch(r'[a-z0-9][a-z0-9-]{2,60}', slug), 'manifest.json 的 slug 无效')
                if ch in live:
                    old = (live[ch].get('prefix') or '').rstrip('/').split('/')[-1]
                    need(ch == 'release' or slug == old, f'修订时 manifest.json 的 slug 必须保持 {old}')
                    item['replaces'] = ch != 'release'
                if app and ch != 'release' and (before := software_before(s, slug)):
                    item.update(replaces=True, supersedes=[r['id'] for r, _ in before])
                elif app and ch not in live:
                    mine = adopted(s)
                    need(not mine or slug == mine, f'这个软件在网站上已有页面，manifest.json 的 slug 必须写 {mine}')
                    need(slug == mine or slug not in (pub['app'].get('adopt') or {}), f'slug「{slug}」属于网站上的另一个软件，请换一个')
                    if mine and ch == 'website':
                        item.update(replaces=True, adopt=True)
                if app and ch == 'github':
                    folder = f'08_Results/{run}/public/'
                    rels = _expand(s, [folder], [folder])
                    for name in ('README.md', 'README.zh-CN.md', 'CHANGELOG.md', 'LICENSE'):
                        need(folder + name in rels, f'公开的源代码缺少 {name}')
                    item.update(repo=pub['app']['repo'], prefix=slug + '/', url=f'https://github.com/{pub["app"]["repo"]}/tree/HEAD/{slug}')
                    pairs = [(r, r[len(folder):]) for r in rels]
                elif app and ch == 'release':
                    rels = _expand(s, [f'08_Results/{run}/release/'], own)
                    need(all(r.endswith(('.zip', '.exe', '/SHA256SUMS.txt')) for r in rels), 'release 文件夹中有不应发布的文件')
                    need(any(r.endswith('.zip') for r in rels), '缺少便携版 zip')
                    repo_, ver = pub['app']['repo'], _card(man, line)['version']
                    tag = f'{slug}-v{ver}'
                    used = [c['tag'] for r in [s, *(r for r, _ in software_before(s, slug))] for p in [r.get('publish'), *(v.get('publish') for v in r.get('revisions') or [])] for k, c in ((p or {}).get('channels') or {}).items()
                            if k == 'release' and c['state'] in ('ONLINE', 'SUBMITTED', 'UNKNOWN')]
                    need(tag not in used, f'版本 {ver} 已经发布过。改动后请提高版本号')
                    item.update(repo=repo_, tag=tag, title=f'{str(man.get("title_en") or slug)[:100]} {ver}', url=f'https://github.com/{repo_}/releases/tag/{tag}')
                    pairs = [(r, r.split('/')[-1]) for r in rels]
                elif ch == 'github' and s.get('flow') == 'course':
                    folder = f'09_Documents/{run}/course/github/'
                    rels = _expand(s, [folder], [folder])
                    need(folder + 'README.md' in rels, '缺少 course 库的 README.md')
                    home = pub['course']['repo']
                    item.update(repo=home, prefix=f'courses/{slug}/', url=f'https://github.com/{home}/tree/HEAD/courses/{slug}')
                    pairs = [(r, r[len(folder):]) for r in rels]
                elif ch == 'github':
                    need(repo, '尚未设置科研代码库（模型与环境 → 发布账号）')
                    rels = _expand(s, man.get('repo_files', []), own)
                    item.update(repo=repo, prefix=slug + '/', url=f'https://github.com/{repo}/tree/HEAD/{slug}')
                    readme = f'09_Documents/{run}/publish/repo/README.md'
                    pairs = [(readme, 'README.md')] + [(r, r.replace(f'/{run}/', '/', 1)) for r in rels if r != readme]
                elif ch == 'website':
                    folder = f'09_Documents/{run}/publish/site/'
                    rels = _expand(s, [folder], [folder])
                    need(folder + 'index.html' in rels, '缺少网站英文页 index.html')
                    need(folder + 'zh/index.html' in rels, '缺少网站中文页 zh/index.html')
                    need(line != 'R' or slug not in {p['id'].split('/')[1].lower().replace('_', '-') for p in projects()['R']},
                         f'slug「{slug}」与网站的项目进度页重名，请换一个')
                    prefix = pub['site_paths'][line] + slug + '/'
                    item.update(repo=pub['site_repo'], prefix=prefix, url=pub['site'] + prefix, card=_card(man, line))
                    pairs = [(r, r[len(folder):]) for r in rels]
                    _links(prefix, pairs, ROOT / s['project'])
                    need(not app or slug not in (pub['app'].get('adopt') or {}) or 'icon.png' in [d for _, d in pairs], 'publish/site 缺少 icon.png，网站的工具列表要用它')
                else:
                    rels = [r for r in _expand(s, [f'08_Results/{run}/release/'], own) if r.endswith(('.zip', 'SHA256SUMS.txt'))]
                    need(any(r.endswith('.zip') for r in rels), '缺少软件 zip')
                    tag = f'{slug}-{run.lower()}' + (f'-v{version}' if version > 1 else '')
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


def site_problems(s):
    """What B06 has to correct itself, before anything reaches Phil."""
    items = preview(s)
    mine = [items[c]['problem'] for c in ('website', 'github') + (('release',) if s.get('flow') == 'app' else ()) if c in items and items[c]['problem']]
    return [f'发布内容：{p}' for p in dict.fromkeys(mine) if '尚未设置科研代码库' not in p]


def carry(s, plan):
    """After a revision, channels that were not published again keep their earlier public version."""
    old = next((r['publish'] for r in reversed(s.get('revisions') or []) if r.get('publish')), None)
    if not old:
        return plan
    kept = {ch: c for ch, c in old['channels'].items() if c['state'] not in ('PENDING', 'FAILED')}
    if not plan:
        return {k: v for k, v in dict(copy.deepcopy(old), channels=kept).items() if k != 'dispatch'} if kept else None
    channels = {**copy.deepcopy(kept), **plan['channels']}
    return dict({k: old[k] for k in ('profile', 'tiktok_privacy', 'accounts') if k in old}, **dict(
        plan, metrics=copy.deepcopy(old.get('metrics') or []), channels={c: channels[c] for c in order(s) if c in channels}))


def mornings(count, together=False, hour=9):
    """The next mornings at 9:00 of this computer's clock, one per episode, or the first one for all. It leaves time for the upload."""
    first = datetime.now() + timedelta(minutes=22)
    day = first.date() + timedelta(days=first.time() > time(hour))
    return [datetime.combine(day + timedelta(days=0 if together else n), time(hour)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ') for n in range(count)]


def selection(s, q):
    """Turn Phil's H2 choices into a frozen publishing plan, or raise with the first problem."""
    pub = registry()['publishing']
    chosen = list(dict.fromkeys(q.get('channels') or []))
    need(chosen and set(chosen) <= set(places(s)[0]), '发布渠道无效')
    items = preview(s)
    for ch in chosen:
        need(not items[ch]['problem'], f'{items[ch]["name"]}：{items[ch]["problem"]}')
    if not dry():
        if any(c in SOCIAL and not direct(s, c) for c in chosen):
            keys.secret('social')
        if any(direct(s, c) for c in chosen):
            youtube.account()
        for ch in set(chosen) - set(SOCIAL):
            keys.secret(github_key(items[ch]['repo']))
    if 'website' in chosen:
        pages = [ROOT / s['project'] / f['path'] for f in items['website']['files'] if f['dest'].endswith('.html')]
        if any('{{DOWNLOAD_URL}}' in p.read_text(encoding='utf-8', errors='ignore') for p in pages):
            need('release' in chosen, '网站页面含下载按钮，需要同时勾选 GitHub Release 下载包')
    plan = dict(approved=now(), by='Phil', channels={}, checkpoints={}, metrics=[])
    social = [c for c in chosen if c in SOCIAL]
    daily = s.get('flow') == 'course'  # one episode every morning at 9:00
    if social:
        profile = str(q.get('profile') or '')
        need(all(direct(s, c) for c in social) or re.fullmatch(r'[A-Za-z0-9_-]{1,128}', profile), '请选择 Socialync 资料组')
        try:
            start = datetime.fromisoformat(mornings(1)[0] if daily else str(q.get('start')).replace('Z', '+00:00'))
            need(start.tzinfo, '')
        except ValueError:
            raise ValueError('请选择首次发布时间') from None
        need(start > datetime.now(timezone.utc) + timedelta(minutes=20), '首次发布时间至少在 20 分钟之后，留出上传时间')
        gap = 24 if daily else float(q.get('interval_hours') or 24)
        need(1 <= gap <= 720, '每集间隔需在 1–720 小时之间')
        need('tiktok' not in social or q.get('tiktok_privacy') in PRIVACY, '请选择 TikTok 可见范围')
        if daily:
            plan['together'] = bool(q.get('together'))
        plan.update(profile=profile, tiktok_privacy=q.get('tiktok_privacy'), accounts=q.get('accounts') or {})
        if any(direct(s, c) for c in social):
            plan['youtube'] = youtube.channel()
    for ch in [c for c in order(s) if c in chosen]:
        it = items[ch]
        it.pop('problem')
        days = mornings(len(it['posts']), q.get('together')) if daily else []
        for n, p in enumerate(it['posts']):
            p['when'] = days[n] if daily else (start + timedelta(hours=gap * n)).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        plan['channels'][ch] = dict(it, state='PENDING')
    return plan


# ---------------------------------------------------------------- connectors

def frozen(s, f):
    """Read an approved file from the archive and prove it is the approved version."""
    data = safe(product_dir(s) / f['path' if 'path' in f else 'file']).read_bytes()
    need(hashlib.sha256(data).hexdigest() == f['sha256'], f'{f.get("path") or f.get("file")} 与批准版本不一致')
    return data


def social_base():
    return registry()['publishing']['socialync']


def next_day(when, clock):
    """The day limit of Socialync is full: the same time one day later, once that day has begun for it (its days change at 0:00 UTC)."""
    day = datetime.fromisoformat(when.replace('Z', '+00:00')).date() + timedelta(days=1)
    return f'{day}T{clock}'


def social_media(s, p, save):
    """The id of the video at Socialync. Its uploads are used again for ten hours."""
    b, plan = social_base(), s['publish']
    media = plan.setdefault('uploads', {}).get(p['sha256'])
    if not media or datetime.fromisoformat(media['time']) < datetime.now().astimezone() - timedelta(hours=10):
        data = frozen(s, p)
        up = call('social', 'POST', b + '/media', dict(files=[dict(fileName=p['file'].split('/')[-1], contentType='video/mp4', sizeBytes=len(data))]))
        f = up['files'][0]
        call('upload', 'PUT', f['uploadUrl'], data=data, content=f.get('contentType', 'video/mp4'))
        media = dict(id=call('social', 'POST', f'{b}/media/{up["id"]}/finalize', {})['mediaId'], time=now())
        plan['uploads'][p['sha256']] = media
        save()
    return media['id']


def own_texts(group, save):
    """One post holds one text. Every platform gets the text that Phil approved for it, before the post goes out."""
    due_ = {PLATFORM[ch]: p for ch, p in group.items() if p.get('text_due')}
    if due_ and next(iter(due_.values()))['when'] > soon(0):
        r = call('social', 'PATCH', f'{social_base()}/posts/{next(iter(due_.values()))["post"]}', dict(platformCaptions={k: p['text'] for k, p in due_.items()}))
        refused = [x for x in (r.get('failed') or []) + (r.get('skipped') or []) if x.get('platform') in (None, *due_)]  # platforms that keep their text are listed as skipped
        need(not refused, 'Socialync 没有接受各平台自己的文案，请重试')
    for p in due_.values():
        p.pop('text_due')
    if due_:
        save()


def send_social(s, chs, save):
    """The short videos of all these channels. Socialync takes ten posts per profile and day, and a post to several platforms counts
    once, so the same video at the same time is one post. What does not fit in a day moves to the next. Returns {channel: problem}."""
    b, plan, bad, groups = social_base(), s['publish'], {}, {}
    accounts = {x['platform']: x for x in call('social', 'GET', f'{b}/connections?profileId={plan["profile"]}')['data']}
    for ch in chs:
        c, acc = plan['channels'][ch], accounts.get(PLATFORM[ch])
        expected = (plan.get('accounts') or {}).get('youtube' if ch == 'shorts' else ch)
        if not acc or acc['status'] != 'connected':
            bad[ch] = f'{c["name"]} 账号未连接或需要重新授权'
        elif expected and expected != acc.get('profileId'):
            bad[ch] = f'{c["name"]} 绑定的账号与批准时不同，请重新确认'
        else:
            for p in c['posts']:
                if p.get('post') and not p.get('text_due'):
                    continue
                g = groups.setdefault((p.get('post') or '', p['key'], p['sha256'], bool(c.get('now')), '' if c.get('now') else p['when']), {})
                g[ch] = p
    full = None  # the last day that Socialync refused
    for (sent, key, _, at_once, _), group in groups.items():
        try:
            if not sent:
                first = next(iter(group.values()))
                when = soon() if at_once else first['when']
                clock = '00:10:00Z' if at_once else when[11:]  # at once = as soon as the next day of Socialync begins
                need(datetime.fromisoformat(when.replace('Z', '+00:00')) > datetime.now(timezone.utc) + timedelta(minutes=3), f'{key} 的发布时间已过，请在运行详情重新设置时间')
                body = dict(platforms=[PLATFORM[ch] for ch in group], caption=min((p['text'] for p in group.values()), key=len), profileId=plan['profile'], mediaId=social_media(s, first, save))
                for ch, p in group.items():
                    if PLATFORM[ch] == 'youtube':
                        body['title'] = p['title']
                    if ch == 'tiktok':
                        body['tiktokPrivacyLevel'] = plan['tiktok_privacy']
                idem = f'{s["id"]}.{".".join(group)}.{re.sub("[^A-Za-z0-9_-]", "-", key)}' + (f'.v{len(s["revisions"]) + 1}' if s.get('revisions') else '')
                for _ in range(30):
                    while full and when[:10] <= full:
                        when = next_day(when, clock)
                    try:
                        r = call('social', 'POST', b + '/posts', dict(body, scheduledAt=when), idem=idem)
                        break
                    except DayFull:
                        full = when[:10]
                else:
                    raise ValueError('Socialync 之后 30 天的每日名额都已用完')
                for ch, p in group.items():
                    p.update(post=r['id'], status=r.get('status'), when=when, **(dict(now=True) if at_once and not full else {}), **(dict(text_due=True) if p['text'] != body['caption'] else {}))
                save()
            own_texts(group, save)
        except Unknown as e:
            bad.update({ch: e for ch in group})
            break
        except Exception as e:
            bad.update({ch: f'{key}：{str(e) or type(e).__name__}' for ch, p in group.items() if ch not in bad and (p.get('text_due') or not p.get('post'))})
    return bad


def send_youtube(s, ch, c, save):
    """Episodes that are already there are never sent again, also when a later one failed."""
    account = s['publish'].get('youtube') or {}
    for p in c['posts']:
        if p.get('post'):
            continue
        need(c.get('now') or datetime.fromisoformat(p['when'].replace('Z', '+00:00')) > datetime.now(timezone.utc) + timedelta(minutes=15), f'{p["key"]} 的发布时间已过或太近，请重新设置时间')
        try:
            video = youtube.upload(frozen(s, p), p['title'], p['text'], p.get('tags'), None if c.get('now') else p['when'], account.get('id'))
        except youtube.Unknown as e:
            raise Unknown(str(e)) from None
        p.update(post=video, url=f'https://www.youtube.com/watch?v={video}', status='scheduled')
        if c.get('now'):
            p.update(when=soon(0), now=True, status='已公开')
        save()
    c['state'] = 'SCHEDULED'


def video_list(s, chinese):
    """The links that replace <!-- VIDEOS --> on the page of a course."""
    import html
    plan, before = s['publish']['channels'].get('youtube'), online(s).get('youtube')
    need(not plan or all(p.get('post') for p in plan['posts']), '视频尚未发布成功，网站页面稍后再发')
    c = plan or before
    if not c:
        name = html.escape(registry()['publishing']['course']['youtube_channel'])
        return f'<p>视频即将在 YouTube 频道 {name} 发布。</p>' if chinese else f'<p>The videos will be published on the YouTube channel {name}.</p>'
    rows = []
    for p in c['posts']:
        t = datetime.fromisoformat(p['when'].replace('Z', '+00:00'))
        soon = '' if t < datetime.now(timezone.utc) else f'（{t.year} 年 {t.month} 月 {t.day} 日起）' if chinese else f' (from {t.day} {t:%B %Y})'
        rows.append(f'<li><a href="{html.escape(p["url"])}">{html.escape(str(p["title"]))}</a>{soon}</li>')
    return '<ul class="videos">' + ''.join(rows) + '</ul>'


def gh(path, host='api'):
    return f'https://{host}.github.com/repos/{path}'


def blob_sha(data):
    return hashlib.sha1(b'blob %d\0' % len(data) + data).hexdigest()


def author(repo):
    """Commits never carry Phil's real address."""
    owner = (settings().get('research_repo') or repo).split('/')[0]
    return dict(name='AI Workflow', email=f'{owner}@users.noreply.github.com')


def writable(repo):
    """Whether the token itself may write. For a public repository GitHub shows the rights of the account, not of the token, so an
    empty request is sent that can never create anything: refused as forbidden, or refused as incomplete."""
    try:
        call('github', 'POST', gh(f'{repo}/git/blobs'), {})
    except ValueError as e:
        return any(x in str(e) for x in ('HTTP 422', 'HTTP 409'))
    return True


def newest(repo, branch):
    """The last commit of the branch. A repository that Phil has just made without a README has none and takes no tree; it gets
    a one-line README first, which the first update then replaces."""
    where = gh(f'{repo}/git/ref/heads/{quote(branch)}')
    try:
        head = call('github', 'GET', where, missing_ok=True)
    except ValueError as e:
        if 'HTTP 409' not in str(e):
            raise
        who = author(repo)
        call('github', 'PUT', gh(f'{repo}/contents/README.md'), dict(message='First commit', content=base64.b64encode(f'# {repo.split("/")[1]}\n'.encode()).decode(), branch=branch, author=who, committer=who))
        head = call('github', 'GET', where, missing_ok=True)
    need(head, f'{repo} 没有分支 {branch}，请在 GitHub 上检查')
    return head['object']['sha']


def commit_files(*args):
    with file_lock(GIT_LOCK, timeout=600):
        return _commit_files(*args)


def _commit_files(repo, branch, folders, files, message, marker):
    """One atomic commit. files = {path: data}, all inside folders. A new product only adds paths. A later version of the same
    run replaces exactly the files of its earlier version, and only while they are unchanged on GitHub. Repeating is a no-op."""
    info = call('github', 'GET', gh(repo), missing_ok=True)
    need(info, f'GitHub 上没有 {repo}，或令牌看不到它。请先新建这个库，或把它加进令牌的库列表')
    need((info.get('permissions') or {}).get('push'), f'令牌没有写入 {repo} 的权限')
    branch = branch or info['default_branch']
    parent = newest(repo, branch)
    base = call('github', 'GET', gh(f'{repo}/git/commits/{parent}'))['tree']['sha']
    listing = call('github', 'GET', gh(f'{repo}/git/trees/{base}?recursive=1'))
    need(not listing.get('truncated'), f'{repo} 文件太多，无法核对')
    there = {x['path']: x['sha'] for x in listing['tree'] if x['type'] == 'blob' and x['path'].startswith(tuple(folders))}
    mark, take = folders[0] + 'aiwf.json', marker.pop('adopt', False)
    fresh = marker.pop('refresh', False)  # the same version with other times on its page
    marker = dict(marker, files={p: blob_sha(d) for p, d in files.items()})
    old = {}
    if there and take and mark not in there:  # Phil approved replacing this page made by hand; it stays in the history of the repository
        old = there
    elif there:
        found = json.loads(base64.b64decode(call('github', 'GET', gh(f'{repo}/git/blobs/{there[mark]}'))['content'])) if mark in there else {}
        later = found.get('run') in (marker.get('supersedes') or [])  # an earlier version of the same software, made in another run
        need(later or found.get('run') == marker['run'] and found.get('version', 1) <= marker['version'], f'{repo} 中已存在 {folders[0]}，不会覆盖')
        old = found.get('files') or {}
        if old == marker['files'] and found.get('version') == marker['version'] and not later:
            return dict(commit=None, already=True)
        need(later or fresh or found.get('version', 1) < marker['version'], f'{repo} 中已存在 {folders[0]}，不会覆盖')
        touched = [p for p in {*there, *old} - {mark} if there.get(p) != old.get(p)]
        need(not touched, f'{sorted(touched)[0] if touched else ""} 已在 GitHub 上改动，未覆盖')
    tree = [dict(path=p, mode='100644', type='blob', sha=None) for p in old if p not in files]
    for path, data in [*files.items(), (mark, json.dumps(marker, ensure_ascii=False, indent=2).encode())]:
        blob = call('github', 'POST', gh(f'{repo}/git/blobs'), dict(content=base64.b64encode(data).decode(), encoding='base64'))
        tree.append(dict(path=path, mode='100644', type='blob', sha=blob['sha']))
    new_tree = call('github', 'POST', gh(f'{repo}/git/trees'), dict(base_tree=base, tree=tree))['sha']
    who = author(repo)
    commit = call('github', 'POST', gh(f'{repo}/git/commits'), dict(message=message, tree=new_tree, parents=[parent], author=who, committer=who))['sha']
    call('github', 'PATCH', gh(f'{repo}/git/refs/heads/{quote(branch)}'), dict(sha=commit, force=False))
    return dict(commit=commit)


def send_files(s, ch, c, save):
    files, site = {}, ch == 'website'
    for f in c['files']:
        data = frozen(s, f)
        if site and f['dest'].endswith('.html') and b'{{DOWNLOAD_URL}}' in data:
            rel = s['publish']['channels'].get('release', {})
            need(rel.get('download'), '下载包尚未发布成功，网站页面稍后再发')
            data = data.replace(b'{{DOWNLOAD_URL}}', rel['download'].encode())
        if site and f['dest'].endswith('.html') and b'<!-- VIDEOS -->' in data:
            data = data.replace(b'<!-- VIDEOS -->', video_list(s, f['dest'].startswith('zh/')).encode())
        files[site_path(c['prefix'], f['dest']) if site else c['prefix'] + f['dest']] = data
    version = len(s.get('revisions') or []) + 1
    r = commit_files(c['repo'], registry()['publishing']['site_branch'] if site else None, [c['prefix']] + (['zh/' + c['prefix']] if site else []), files,
                     f'{"Publish" if version == 1 else "Revise"} {c["prefix"].rstrip("/")} ({s["id"]}{f" v{version}" if version > 1 else ""})', dict(run=s['id'], version=version, **{k: c[k] for k in ('supersedes', 'adopt', 'refresh') if c.get(k)}))
    c.update(commit=r['commit'] or c.get('commit'), state='SUBMITTED' if site else 'ONLINE')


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
    names = [f['dest'] for f in c['files']]
    z = next(n for end in (('.exe', '.zip') if s.get('flow') == 'app' else ('.zip',)) for n in sorted(names, key=lambda n: ('x86' in n.lower(), n)) if n.endswith(end))
    c.update(state='ONLINE', download=f'https://github.com/{repo}/releases/download/{tag}/{quote(z)}')


def publish_run(run_id):
    """Publish every approved channel that is still PENDING or FAILED. Called by n8n through the bridge."""
    with file_lock(RUNS / f'{run_id}.publish', timeout=5):
        s = load_run(run_id)
        need(s['status'] == 'ACCEPTED' and s.get('publish'), '该运行没有获批的发布计划')

        def save():
            with edit_run(run_id) as live:
                live['publish'] = s['publish']

        def record(*done):
            with edit_run(run_id) as live:
                live['publish'] = s['publish']
                for c in done:
                    live.setdefault('history', []).append(dict(time=now(), step='H2', text=f'发布 {c["name"]}：{c["state"]}' + (f'（{c["error"]}）' if c.get('error') else '')))

        late = {}  # the channels that go through Socialync, sent together at the end
        for ch in [c for c in order(s) if c in s['publish']['channels']]:
            c = s['publish']['channels'][ch]
            if c['state'] == 'SENDING':
                c.update(state='UNKNOWN', error='上次发布中断，结果未知，请先到平台核对')
            if c['state'] not in ('PENDING', 'FAILED'):
                continue
            c.update(state='SENDING', started=now(), error=None)
            save()
            if ch in SOCIAL and not direct(s, ch) and not (dry() and TRANSPORT is _transport):
                late[ch] = c
                continue
            try:
                if dry() and TRANSPORT is _transport:
                    for f in c['files'] + c['posts']:
                        frozen(s, f)
                    c['state'] = 'DRYRUN'
                else:
                    (send_youtube if direct(s, ch) else send_release if ch == 'release' else send_files)(s, ch, c, save)
                c['finished'] = now()
            except Unknown as e:
                c.update(state='UNKNOWN', error=str(e)[:400])
            except Exception as e:
                c.update(state='FAILED', error=(str(e) or type(e).__name__)[:400])
            record(c)
        if late:
            try:
                bad = send_social(s, list(late), save)
            except Exception as e:
                bad = dict.fromkeys(late, e if isinstance(e, Unknown) else str(e) or type(e).__name__)
            for ch, c in late.items():
                e = bad.get(ch)
                c.update(state='UNKNOWN' if isinstance(e, Unknown) else 'FAILED' if e or not all(p.get('post') for p in c['posts']) else 'SCHEDULED',
                         error=str(e)[:400] if e else None if all(p.get('post') for p in c['posts']) else '前一条视频没有结果，其余的还没有发送')
                c['finished'] = now()
            record(*late.values())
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


def soon(minutes=5):
    """Socialync takes videos only with a time, at least a few minutes ahead."""
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')


def waiting(s):
    """{channel: posts} that Phil approved and that are not public yet."""
    late, out = soon(0), {}
    for ch in [c for c in order(s) if c in SOCIAL and c in ((s.get('publish') or {}).get('channels') or {})]:
        c = s['publish']['channels'][ch]
        posts = [p for p in c['posts'] if not p.get('now') and (p['when'] > late if p.get('post') else c['state'] in ('PENDING', 'FAILED'))]
        if posts and c['state'] in ('PENDING', 'FAILED', 'SCHEDULED'):
            out[ch] = posts
    return out


def check_now(run_id):
    """What stands in the way of publishing at once, asked before anything is changed."""
    s = load_run(run_id)
    need(s['status'] == 'ACCEPTED' and s.get('publish'), '该运行没有获批的发布计划')
    todo = waiting(s)
    need(todo, '没有等待发布的视频')
    there = [p['post'] for ch, posts in todo.items() if direct(s, ch) for p in posts if p.get('post')]
    if there and not youtube.may_edit():
        seen = youtube.look(there)
        need(all((seen.get(v) or {}).get('privacy') == 'public' for v in there), '现在的 YouTube 授权只能上传，不能把已排期的视频提前公开。请到「设置 → 发布账号」点「重新绑定频道」并勾选全部权限，再点「立刻发布」。也可以先在 YouTube Studio 把视频改为公开，再点「立刻发布」。目前没有改动任何排期')
    return todo


def publish_now(run_id):
    """Phil pressed the button: every approved video that still waits becomes public now. Nothing is uploaded twice; a video that
    is already on a platform only gets another time. Short videos follow their episode: if that fails, they keep their time."""
    with file_lock(RUNS / f'{run_id}.publish', timeout=5):
        s, todo = load_run(run_id), check_now(run_id)
        plan, stuck, opened, moved = s['publish'], set(), False, {}

        def save(text=None):
            with edit_run(run_id) as live:
                live['publish'] = plan
                if text:
                    live.setdefault('history', []).append(dict(time=now(), step='H2', text=text))
        for ch in todo:
            c, bad, n = plan['channels'][ch], [], 0
            if c['state'] != 'SCHEDULED':
                c['now'] = True  # publish_run() below sends them without waiting
                continue
            for p in c['posts']:
                if p.get('now') or not p.get('post') or p['when'] <= soon(0):
                    continue
                try:
                    if direct(s, ch):
                        youtube.release(p['post'], (plan.get('youtube') or {}).get('id'))
                        p.update(when=soon(0), status='已公开', now=True)
                        opened = True
                    else:
                        need(p['key'] not in stuck, '整集视频还没有公开，短视频保留原来的时间')
                        if p['post'] not in moved:  # one post for several platforms moves once
                            when = soon()
                            r = call('social', 'PATCH', f'{social_base()}/posts/{p["post"]}', dict(scheduledAt=when))
                            need(not r.get('failed') and not r.get('skipped'), 'Socialync 没有修改这条视频的时间')
                            moved[p['post']] = when
                        p.update(when=moved[p['post']], now=True)
                    n += 1
                except Exception as e:
                    bad.append(f'{p["key"]}：{(str(e) or type(e).__name__)[:200]}')
                    if direct(s, ch):
                        stuck.add(p['key'])
                save()
            c['error'] = '；'.join(bad)[:400] or None
            save(f'立刻发布 {c["name"]}：{n} 条' + ('已公开' if direct(s, ch) else '已改为几分钟后发布') + (f'，{len(bad)} 条没有成功（{c["error"]}）' if bad else ''))
        page = plan['channels'].get('website')
        if opened and page and page['state'] in ('SUBMITTED', 'ONLINE') and not (dry() and TRANSPORT is _transport):  # the page names the dates of the videos
            state = page['state']
            try:
                send_files(s, 'website', copy_ := dict(page, refresh=True), save)
                page.update(commit=copy_['commit'], error=None)
            except Exception as e:
                page['error'] = f'视频已公开，但网页上的日期没有更新：{str(e)[:200]}'
            page['state'] = state
        save()
    if any(c['state'] in ('PENDING', 'FAILED') for c in plan['channels'].values()):
        return publish_run(run_id)
    return {ch: c['state'] for ch, c in plan['channels'].items()}


def missed(s):
    """Social channels of a published course that Phil can still add: {channel: what would be published}."""
    plan = s.get('publish') or {}
    if s['status'] != 'ACCEPTED' or not plan.get('profile'):
        return {}
    return preview(s, [c for c in places(s)[0] if c in SOCIAL and not direct(s, c) and c not in plan['channels'] and (c != 'tiktok' or plan.get('tiktok_privacy'))])


def add_channel(run_id, ch):
    """Phil adds a channel to a course that is already published. Episodes that are public go out at once, the others with their episode."""
    with file_lock(RUNS / f'{run_id}.publish', timeout=5):
        s = load_run(run_id)
        item = missed(s).get(ch)
        need(item, '这个渠道已经发布过，或不能补发')
        need(not item['problem'], f'{item["name"]}：{item["problem"]}')
        item.pop('problem')
        public = {p['key']: p['when'] for p in (s['publish']['channels'].get('youtube') or {}).get('posts') or []}
        if all(public.get(p['key'], '') <= soon(20) for p in item['posts']):
            item['now'] = True
        for p in item['posts']:
            p['when'] = soon() if item.get('now') else max(public.get(p['key'], ''), mornings(1)[0])
        with edit_run(run_id) as live:
            channels = {**live['publish']['channels'], ch: dict(item, state='PENDING')}
            live['publish']['channels'] = {c: channels[c] for c in order(s) if c in channels}
            live.setdefault('history', []).append(dict(time=now(), step='H2', text=f'Phil 批准补发：{item["name"]}'))
        return item


def next_mornings(run_id):
    """Posts of a course that were never sent and whose time has passed get the next mornings; the others keep theirs."""
    with edit_run(run_id) as s:
        late, posts = soon(20), [p for c in s['publish']['channels'].values() if c['state'] in ('PENDING', 'FAILED') for p in c['posts'] if not p.get('post')]
        keys_ = sorted({p['key'] for p in posts if p['when'] < late})
        days = dict(zip(keys_, mornings(len(keys_), s['publish'].get('together'))))
        for p in posts:
            if p['key'] in days:
                p['when'] = days[p['key']]


# ---------------------------------------------------------------- follow-up

SENT = ('published', 'success', 'completed', 'posted', 'all_success')


def due(s):
    """Channels whose time has come but that are not yet known to be public. After three days only the daily check goes on."""
    now_, old = soon(0), soon(-3 * 24 * 60)
    return [ch for ch, c in ((s.get('publish') or {}).get('channels') or {}).items() if s['status'] == 'ACCEPTED' and (
        c['state'] == 'SCHEDULED' and any(p.get('post') and not p.get('seen') and old < p['when'] <= now_ for p in c['posts'])
        or ch == 'website' and c['state'] == 'SUBMITTED' and s['publish']['approved'] > (datetime.now().astimezone() - timedelta(days=3)).isoformat())]


def look_social(ch, c, only=None):
    """Ask Socialync about the posts of one channel. 'seen' = it has confirmed that the post is public."""
    bad, mine = [], PLATFORM[ch]
    for p in c['posts']:
        if not p.get('post') or p.get('seen') or only and p['when'] > only:
            continue
        r = call('social', 'GET', f'{social_base()}/posts/{p["post"]}')
        if r.get('posts'):  # one post for several platforms: only the entry of this one counts
            r = next((x for x in r['posts'] if x.get('platform') == mine), dict(status='failed', error='Socialync 的记录里没有这个平台'))
        word = str(r.get('overallStatus') or r.get('status') or '')
        if word in SENT:
            p.update(status='已发布', seen=True)
        elif 'fail' in word or word in ('partial_success', 'cancelled', 'held'):
            e = r.get('error')
            why = (e.get('message') if isinstance(e, dict) else e) or word
            p['status'] = '没有发出'
            bad.append(f'{p["key"]} 没有发出：{str(why)[:160]}。请到 Socialync 查看')
        else:
            p['status'] = '等待发布' if p['when'] > soon(0) else '正在发出'
    c['error'] = '；'.join(bad)[:400] or None
    if c['posts'] and all(p.get('seen') for p in c['posts']):
        c['state'] = 'ONLINE'


def find_shorts(run_id):
    """Socialync does not say where a Short went. The public feed of Phil's channel does: same title, published at that time.
    Returns how many public Shorts still have no address."""
    c = ((load_run(run_id).get('publish') or {}).get('channels') or {}).get('shorts') or {}
    missing = [p for p in c.get('posts') or [] if p.get('seen') and not p.get('url')]
    channel = missing and youtube.channel()
    if not channel:
        return len(missing)
    import xml.etree.ElementTree as ET
    code, raw = TRANSPORT('GET', f'https://www.youtube.com/feeds/videos.xml?channel_id={quote(channel["id"])}', None, None, {'User-Agent': 'AI-Workflow/4'})[:2]
    need(code == 200, 'YouTube 频道列表暂时读不到')
    ns, found = {'a': 'http://www.w3.org/2005/Atom', 'y': 'http://www.youtube.com/xml/schemas/2015'}, {}
    for x in ET.fromstring(raw).findall('a:entry', ns):
        link = x.find('a:link', ns)
        if '/shorts/' in (link.get('href') if link is not None else ''):
            found.setdefault(x.findtext('a:title', '', ns).strip(), []).append((x.findtext('a:published', '', ns)[:16], x.findtext('y:videoId', '', ns)))
    with edit_run(run_id) as live:
        for p in live['publish']['channels']['shorts']['posts']:
            hit = [v for when, v in found.get(str(p.get('title')).strip(), []) if when >= p['when'][:16] and re.fullmatch(r'[\w-]{11}', v)]
            if p.get('seen') and not p.get('url') and len(hit) == 1:
                p['url'] = f'https://www.youtube.com/shorts/{hit[0]}'
                missing = [m for m in missing if m['key'] != p['key']]
    return len(missing)


def look_youtube(c):
    seen = youtube.look([p['post'] for p in c['posts'] if p.get('post')])
    for p in c['posts']:
        v = seen.get(p.get('post')) or {}
        p['status'] = '已公开' if v.get('privacy') == 'public' else v.get('why') or ('等待公开' if v else '在 YouTube 上找不到')
        p['seen'] = v.get('privacy') == 'public'
    if c['posts'] and all(p['seen'] for p in c['posts']):
        c['state'] = 'ONLINE'
    return seen


def refresh(run_id, every=50):
    """While the page is open: what the platforms say about posts whose time has come. Only reads from them."""
    with file_lock(RUNS / f'{run_id}.publish', timeout=1):
        s = load_run(run_id)
        plan, last = s.get('publish') or {}, (s.get('publish') or {}).get('checked')
        if last and datetime.fromisoformat(last) > datetime.now().astimezone() - timedelta(seconds=every) or dry() and TRANSPORT is _transport:
            return {}
        for ch in due(s):
            c = plan['channels'][ch]
            before = c['state']
            try:
                if direct(s, ch):
                    look_youtube(c)
                elif ch in SOCIAL:
                    look_social(ch, c, soon(0))
                elif TRANSPORT('GET', c['url'], None, None, {'User-Agent': 'AI-Workflow/4'})[0] == 200:
                    c['state'] = 'ONLINE'
            except Exception:  # no answer now; asked again in a minute
                continue
            if c['state'] != before:
                with edit_run(run_id) as live:
                    live.setdefault('history', []).append(dict(time=now(), step='H2', text=f'{c["name"]}：已在平台上确认上线'))
        plan['checked'] = now()
        with edit_run(run_id) as live:
            live['publish'] = plan
        return {ch: c['state'] for ch, c in plan['channels'].items()}


def sync_metrics(papers=False):
    """Daily job: confirm what is really online and read the numbers the platforms return. Missing stays missing.
    papers: False = runs of the old workbench, True = AI Paper, 'app' = AI App."""
    report, own = {}, 'paper' if papers is True else papers or None
    for s in (list_runs(True) if papers else list_runs()):
        if own != (s.get('flow') if s.get('flow') in OWN else None):
            continue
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
                if direct(s, ch):
                    row['youtube_views'] = sum(v['views'] for v in look_youtube(c).values())
                elif ch in SOCIAL:
                    look_social(ch, c)
                elif ch == 'release':
                    r = call('github', 'GET', gh(f'{c["repo"]}/releases/{c["release"]}'))
                    row['downloads'] = sum(a['download_count'] for a in r.get('assets', []) if a['name'].endswith(('.zip', '.exe') if own == 'app' else '.zip'))
                elif ch == 'website':
                    status, _ = TRANSPORT('GET', c['url'], None, None, {'User-Agent': 'AI-Workflow/4'})
                    c['state'] = 'ONLINE' if status == 200 else c['state']
                elif ch == 'github':
                    r = call('github', 'GET', gh(f'{c["repo"]}/traffic/views'))
                    row['repo_views_14d'] = r.get('count')
            except Exception as e:
                errors.append(f'{c["name"]}：{str(e)[:160]}')
        if plan.get('profile') and any(plan['channels'][c]['state'] in ('SCHEDULED', 'ONLINE') for c in SOCIAL if c in plan['channels'] and not direct(s, c)):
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
        if due and not dry() and not papers:
            import pipeline
            report[s['id']]['review'] = pipeline.checkpoint_review(s['id'], due[-1])
    return report


def connections():
    """Non-secret account information for the workbench."""
    out = dict(social=dict(bound=keys.bound('social')), github=dict(bound=keys.bound('github') or keys.bound('research')))
    pub = registry()['publishing']
    out['youtube'] = dict(bound=keys.bound('youtube'))
    if out['youtube']['bound']:
        try:
            out['youtube'].update(ok=True, channel=youtube.check()['title'])
        except Exception as e:
            out['youtube'].update(ok=False, error=(str(e) if isinstance(e, ValueError) else type(e).__name__)[:300])
    if out['social']['bound']:
        try:
            me = call('social', 'GET', social_base() + '/me')
            out['social'].update(ok=True, plan=me['plan'], canPost=me['canPost'], remaining=me.get('postsRemaining'), reason=me.get('reason'), profiles=[])
            for p in me['profiles']:
                acc = call('social', 'GET', f'{social_base()}/connections?profileId={p["id"]}')['data']
                names = {v: k for k, v in PLATFORM.items() if k != 'shorts'}
                out['social']['profiles'].append(dict(id=p['id'], name=p.get('name'), accounts={
                    names[a['platform']]: dict(id=a.get('profileId'), name=a.get('profileName'), ok=a['status'] == 'connected') for a in acc if a['platform'] in names}))
        except Exception as e:
            out['social'].update(ok=False, error=str(e)[:300])
    if out['github']['bound']:
        out['github']['repos'] = {}
        for repo in dict.fromkeys(filter(None, [settings().get('research_repo') or pub['research_repo'], pub['site_repo'], pub['software_release_repo'], pub['app']['repo'], pub['course']['repo']])):
            try:
                r = call('github', 'GET', gh(repo), missing_ok=True)
                if not r:
                    out['github']['repos'][repo] = '还没有这个库，或令牌看不到它'
                    continue
                out['github']['repos'][repo] = '可写入' if (r.get('permissions') or {}).get('push') and writable(repo) else '没有写入权限：请在 GitHub 的令牌设置中把这个库加入 Repository access'
            except Exception as e:
                out['github']['repos'][repo] = str(e)[:160]
    return out
