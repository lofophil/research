"""AI Paper · backend of the window. The desktop program sends one JSON request on stdin per call.
Accounts, keys, files, website and platform checks are the shared programs of 00_Platform."""
import sys, os, re, json, base64
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2] / '00_Platform/06_Python_Workers')]
from common import ROOT, CROSS, usage_summary, read_json, registry, projects, add_project, settings, save_settings, load_run, edit_run, safe, path_of, product_dir, role_choice, cross_policy
import paper
import pipeline as base
import studio, publisher, keys, downloader, gitsync
from paper import cli

SHARED = ('pickFiles', 'addRefs', 'settings', 'open', 'file', 'bindKey', 'removeAccount', 'forgetKey', 'accountPage', 'connections', 'repo', 'gitSync', 'openSync', 'resolve', 'doctor')
PICTURES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif', '.webp': 'image/webp'}


def role_views(cfg, st):
    """What the role cards show next to the drop-down lists. R6 always works on the platform that did not make the product."""
    out = {}
    for r in cfg['roles']:
        auto = r['executor'] == 'auto'
        p = role_choice(st, r)[0] or (None if auto else r['executor'])
        out[r['id']] = dict(auto=auto, platform=p, default=None if auto else r['executor'], cross=None if auto else cross_policy(dict(st, role_cross={}), r, p))
    return out


def summary(s, cfg):
    steps, recs = paper.by_id(s, cfg), s['steps']
    of = lambda x: recs.get(x, {}).get('status')
    now = [x for x in steps if of(x) == 'running']
    todo = [x for x in steps if of(x) in ('waiting', 'blocked', 'need')]
    return dict(id=s['id'], project=s['project'], project_name=s['project_name'], direction=s['direction'][:160], status=s['status'], alive=paper.beating(s), paused=bool(s.get('paused')), pause=s.get('pause', False),
                now=[steps[x]['title'] for x in now], todo=[steps[x]['title'] for x in todo], done=sum(of(x) == 'done' for x in steps), total=len(steps),
                need=len(s.get('need') or []), key_alert=len((s.get('download') or {}).get('need') or []) if of('download') == 'running' else 0,
                acting=[dict(role=recs[x]['acting']['role'], step=steps[x]['title'], provider=recs[x]['acting']['provider']) for x in now if recs[x].get('acting')],
                resume_at=s.get('resume_at'), waiting_for=s.get('waiting_for'), error=s.get('error'), created=s['created'], updated=s.get('updated'), version=len(s.get('revisions') or []) + 1)


def figures(s):
    folder = ROOT / s['project'] / '05_Images' / s['id'] / 'figures'
    return [f.relative_to(ROOT / s['project']).as_posix() for f in sorted(folder.glob('*')) if f.suffix.lower() in PICTURES][:40] if folder.is_dir() else []


def pdf(s):
    p = ROOT / s['project'] / '09_Documents' / s['id'] / 'manuscript/manuscript.pdf'
    if not p.is_file():
        return None
    try:
        import fitz
        with fitz.open(p) as d:
            return dict(path=p.relative_to(ROOT / s['project']).as_posix(), pages=d.page_count, mark=int(p.stat().st_mtime))
    except Exception:
        return dict(path=p.relative_to(ROOT / s['project']).as_posix(), pages=0, mark=0)


def picture(s, rel, page=None):
    """A figure, or one page of a PDF, as a data URL for the page."""
    p = safe(ROOT / s['project'] / rel)
    kind = PICTURES.get(p.suffix.lower())
    if not p.is_file() or not (kind or p.suffix.lower() == '.pdf'):
        raise ValueError('没有可显示的图片')
    if kind and p.stat().st_size < 4 << 20:
        data = p.read_bytes()
    else:
        import fitz
        with fitz.open(p) as d:  # also makes large pictures smaller
            sheet = d[max(0, min(int(page or 0), d.page_count - 1))]
            data, kind = sheet.get_pixmap(matrix=fitz.Matrix(1100 / sheet.rect.width, 1100 / sheet.rect.width)).tobytes('png'), 'image/png'
    return f'data:{kind};base64,' + base64.b64encode(data).decode()


FOLDERS = {'00_Requirements': '方案', '01_Raw_Data': '原始数据', '02_Processed_Data': '处理后数据', '04_Code': '代码', '04_Code/data': '数据代码', '04_Code/experiments': '方法代码',
           '05_Images/figures': '图表', '08_Results/data': '数据记录', '08_Results/data/parts': '分组说明', '08_Results/pilot': '试跑结果', '08_Results/experiments': '实验结果', '08_Results/analysis': '分析',
           '08_Results/candidate': '成品清单', '09_Documents/literature': '文献', '09_Documents/manuscript': '论文', '09_Documents/submission': '投稿材料', '09_Documents/publish': '网页和代码库',
           '10_Quality_Control': '审查记录', '11_Products': '验收成品'}


def folders(s, step, status):
    """The folders that hold the results of a step, as [{name, path, ready}]. ready = the step has started and something is there."""
    run, root = s['id'], ROOT / s['project']
    if step['id'] == 'H1':
        found = [f'00_Requirements/{run}']
    elif step['id'] == 'H2':
        found = [product_dir(s).relative_to(root).as_posix()]
    else:
        found = [p if o['kind'] == 'dir' else p.rsplit('/', 1)[0] for o in step['outputs'] for p in [path_of(o['path'], run).rstrip('/')]]
        found += ['01_Raw_Data'] if step['kind'] == 'fetch' else []
    out = []
    for p in dict.fromkeys(found):
        if any(p.startswith(q + '/') for q in found):  # inside a folder that is listed anyway
            continue
        key = '/'.join(x for i, x in enumerate(p.split('/')) if i != 1)  # without the run number
        name = next((FOLDERS[k] for k in ('/'.join(key.split('/')[:n]) for n in range(key.count('/') + 1, 0, -1)) if k in FOLDERS), p.split('/')[-1])
        out.append(dict(name=name, path=p, ready=status not in (None, 'pending') and (root / p).is_dir() and any((root / p).iterdir())))
    return out


def documents(s, *items):
    return [dict(title=t, path=rel, text=studio.read_text(s['project'], rel)) for t, rel in items if (ROOT / s['project'] / rel).is_file()]


def detail(run_id):
    s, cfg = load_run(run_id), paper.paper()
    steps, recs, st = paper.by_id(s, cfg), s['steps'], settings()
    names = {r['id']: r['name'] for r in cfg['roles']}
    view, prefix = [], s['project'] + '/'
    for x in steps.values():
        r = recs.get(x['id'], {})
        files = [o['path'].removeprefix(prefix) for o in r.get('outputs') or []]
        v = dict({k: r.get(k) for k in ('status', 'provider', 'model', 'started', 'ended', 'seconds', 'summary', 'attempts', 'acting', 'hold', 'ask', 'check', 'verdict', 'problems', 'job', 'need')},
                 id=x['id'], title=x['title'], phase=x['phase'], kind=x['kind'], role=x.get('role'), role_name=names.get(x.get('role'), 'Phil' if x['kind'] == 'gate' else '本机程序'),
                 after=[steps[d]['title'] for d in paper.requires(x)], waits=[steps[d]['title'] for d in paper.requires(x) if recs.get(d, {}).get('status') != 'done'] + (['这组数据下载完'] if x.get('part') and x['part'] not in (s.get('fetched') or []) else []),
                 files=files[:30], more=max(len(files) - 30, 0), folders=folders(s, x, r.get('status')), before=(r.get('previous') or {}).get('summary'))
        if v['status'] == 'pending' and (x['kind'] in ('work', 'review') or r.get('job')):
            try:
                _, v['will'], v['will_model'] = paper.choose(s, x, st, r.get('job') or 'make')
            except cli.Paused:
                pass
        view.append(v)
    run, out = s['id'], dict(phases=cfg['phases'], steps=view, redo=[] if s['status'] == 'CANCELLED' else paper.redo_choices(s))
    if recs.get('H1', {}).get('status') == 'waiting':
        out.update(docs=documents(s, ('研究方案', f'00_Requirements/{run}/plan.md'), ('文献初查', f'09_Documents/{run}/literature/scan.md'), ('数据源核查', f'08_Results/{run}/data/source_check.md')), decisions=paper.open_decisions(s))
    elif s['status'] in ('WAITING_H2', 'ACCEPTED'):
        out.update(pdf=pdf(s), figures=figures(s), docs=documents(s, ('论文审查', f'10_Quality_Control/{run}/paper_review.md'), ('结果审查', f'10_Quality_Control/{run}/results_review.md'),
                   ('自动复现', f'10_Quality_Control/{run}/reproduction.md'), ('引文和数字核对', f'10_Quality_Control/{run}/factcheck.md'), ('研究方案', f'00_Requirements/{run}/plan.md')),
                   manifest=len((read_json(ROOT / s['project'] / f'08_Results/{run}/candidate/manifest.json') or {}).get('files', [])))
        if s['status'] == 'WAITING_H2':
            out['preview'] = publisher.preview(s)
    keep = ('id', 'project', 'project_name', 'direction', 'created', 'status', 'error', 'paused', 'pause', 'resume_at', 'waiting_for', 'need', 'usage', 'models', 'references', 'decisions', 'open_issues', 'discussion', 'publish', 'gates')
    return dict(out, run=dict({k: s.get(k) for k in keep}, history=s['history'][-120:], download=s.get('download') if recs.get('download', {}).get('status') == 'running' else None, alive=paper.beating(s), revising=base.revising(s),
                              version=len(s.get('revisions') or []) + 1, online=list(publisher.online(s)), talking=base.talking(s), cap=cfg['limits']['calls_per_run'] * (1 + len(s.get('revisions') or []))))


def state():
    try:
        paper.kick()
    except Exception:
        pass
    try:
        gitsync.kick('paper')
    except Exception:
        pass
    reg, cfg, st = registry(), paper.paper(), settings()
    return dict(version=cfg['version'], roles=cfg['roles'], phases=cfg['phases'], limits=cfg['limits'], projects=projects()['R'], settings=st, usage=usage_summary(reg), window=reg['budget']['window_hours'],
                publishing=reg['publishing'], keys={k: keys.bound(k) for k in ('github', 'research')}, gitSync=gitsync.view(), dataAccounts=downloader.account_views(), downloads=reg['downloads'],
                modelOptions=cli.model_options(), roleViews=role_views(cfg, st), models=read_json(cli.MODELS, {}) or {}, moving=[dict(id=s['id'], direction=s['direction'][:160], step=((s.get('acting') or {}).get('step') or '')) for s in paper.moving()], runs=[summary(s, cfg) for s in paper.papers() if s['status'] != 'CANCELLED'])


def swap(ids):
    n = paper.roles_changed(ids)
    return '，正在执行的步骤马上由新选择接着做' if n else '，之后开始的步骤使用新选择'


def handle(q):
    cmd, rid, note = q.get('cmd'), q.get('id'), q.get('note', '')
    if cmd == 'state':
        return state()
    if cmd == 'run':
        return detail(rid)
    if cmd == 'picture':
        return dict(data=picture(load_run(rid), str(q['path']), q.get('page')))
    if cmd in SHARED:
        return studio.handle(q)
    if cmd == 'create':
        refs = base.check_references(q.get('refs'))  # before anything is created
        text = str(q.get('direction', '')).strip()
        if not 4 <= len(text) <= 3000:
            raise ValueError('请用 4–3000 字写清研究问题')
        project = add_project('R', q['newProject']) if q.get('newProject') else q.get('project') or None
        s = paper.new_run(text, project)
        if refs:
            base.add_references(s['id'], refs)
        paper.kick()
        return dict(ok=True, id=s['id'], message='已创建任务，文献初查和数据源核查同时开始')
    if cmd == 'approve':
        s = paper.approve(rid, q['gate'], note, q.get('choices'), q.get('publish'))
        return dict(ok=True, message='已批准，开始执行' if q['gate'] == 'H1' else '已归档，正在发布' if s.get('publish') else '已验收归档到 11_Products')
    simple = dict(reject=lambda: (paper.reject(rid, q['gate'], note, q.get('restart')), '已退回，AI 按你的意见修改'),
                  comment=lambda: (paper.comment(rid, note, q.get('restart') or None), '已收到，从所选步骤重做' if q.get('restart') else '已收到，之后开始的步骤都会看到'),
                  decide=lambda: (paper.decide(rid, q['step'], note), '已收到你的意见，R6 读取后安排继续'),
                  retry=lambda: (paper.retry(rid, q['step']), '已重新执行'),
                  accept=lambda: (paper.accept_issues(rid, q['step'], note), '已带遗留问题继续'),
                  revise=lambda: (paper.revise(rid, note, q.get('restart')), '已开始修订，完成后再请你验收'),
                  ask=lambda: (paper.discuss(rid, q.get('text', ''), q.get('to') or None), '已发送，AI 正在阅读并回答'),
                  pause=lambda: (paper.pause(rid, bool(q.get('now'))), '正在停止' if q.get('now') else '进行中的步骤完成后暂停'),
                  resume=lambda: (paper.resume(rid), '已继续'), cancel=lambda: (paper.cancel(rid), '正在处理'),
                  skipData=lambda: (paper.skip_data(rid, q['need']), '已记录，不使用这部分数据'))
    if cmd in simple:
        s, text = simple[cmd]()
        return dict(ok=True, status=s['status'], message=text)
    if cmd == 'role':
        if q['role'] not in {r['id'] for r in paper.paper()['roles']}:
            raise ValueError('角色不存在')
        notes, text = dict(settings()['role_notes']), str(note).strip()[:1500]
        notes.pop(q['role'], None) if not text else notes.__setitem__(q['role'], text)
        save_settings(dict(role_notes=notes))
        return dict(ok=True, message='长期要求已保存')
    if cmd == 'rolePick':  # one of the drop-down lists on a role card
        r, key, value = q['role'], q['key'], str(q.get('value') or '')
        role = next((x for x in paper.paper()['roles'] if x['id'] == r), None)
        allowed = {'role_provider': [o['value'] for o in cli.model_options()], 'role_cross': list(CROSS) if role and role['executor'] != 'auto' else []}
        if not role or key not in allowed or value and value not in allowed[key]:
            raise ValueError('该选项不可用，请刷新后重选')
        picked = dict(settings()[key])
        picked.pop(r, None) if not value else picked.__setitem__(r, value)
        save_settings({key: picked})
        return dict(ok=True, message=f'{r} 已更换' + swap({r}))
    if cmd == 'rolesDefault':
        ids, st = {r['id'] for r in paper.paper()['roles']}, settings()
        save_settings({k: {a: b for a, b in st[k].items() if a not in ids} for k in ('role_provider', 'role_cross')})
        return dict(ok=True, message='7 个角色已恢复默认' + swap(ids))
    if cmd == 'addAccount':
        n = None
        if rid:  # suggested by the AI for this paper
            n = next((n for n in load_run(rid).get('need') or [] if n['id'] == q['need'] and n.get('new')), None)
            if not n:
                raise ValueError('该项已处理，请刷新')
            q = dict(q, **{k: n[k] for k in ('name', 'host', 'auth', 'param', 'register')})
        aid = downloader.add_account(q)
        if n:
            with edit_run(rid) as s:
                for need in [s.get('need') or []] + [r['need'] for r in s['steps'].values() if r.get('need')]:
                    need[:] = [downloader.need_account(downloader.accounts()[aid], x['files'], '尚未绑定', x['reason']) if x['id'] == n['id'] else x for x in need]
        return dict(ok=True, account=aid, message='已添加网站，请继续绑定密钥')
    if cmd == 'publishAgain':
        paper.spawn('publish', rid)
        return dict(ok=True, message='已开始执行未完成的发布')
    raise ValueError('未知命令')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    q = json.loads(sys.stdin.buffer.read().decode('utf-8') or '{}')
    try:
        out = handle(q)
    except (ValueError, KeyError, TimeoutError, OSError) as e:
        out = dict(error=str(e) or type(e).__name__)
    out.update(req=q.get('req'), cmd=q.get('cmd'))
    sys.stdout.write(json.dumps(out))  # ASCII-only: the host reads stdout with the system code page


if __name__ == '__main__':
    main()
