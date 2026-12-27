"""AI Workflow 4 · workbench backend. The desktop host sends one JSON request on stdin per call."""
import sys, os, json, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not add the script folder
from common import ROOT, LINES, REGISTRY, CROSS, usage_summary, read_json, registry, expand, projects, add_project, settings, save_settings, list_runs, load_run, safe, path_of
import pipeline
import services, integrations, publisher, keys, downloader, gitsync
import subprocess

TEXT_LIMIT = 60000
DOC_SUFFIX = ('.md', '.json', '.csv', '.txt', '.bib', '.srt', '.py', '.cs', '.xaml')


def reg_repo():
    return registry()['publishing']['app']['repo']


def guess_line(text):
    t = text.lower()
    if re.search(r'课程|视频|教学|讲解|微课|系列课|教程|lesson|course|video', t):
        return 'E'
    if re.search(r'软件|应用|桌面|工具|windows|app|程序|客户端', t):
        return 'S'
    if re.search(r'论文|研究|科研|实验|假设|数据|遥感|模型|paper|research', t):
        return 'R'
    raise ValueError('请用左侧的 AI Paper（论文）、AI App（软件）或 AI Course（课程）新建')


def summary(s, steps_by_line):
    steps = steps_by_line[s['line']]
    done = sum(1 for x in steps if s['steps'].get(x['id'], {}).get('status') == 'done')
    cur = steps[min(s['cursor'], len(steps) - 1)]
    return dict(id=s['id'], line=s['line'], project=s['project'], project_name=s['project_name'],
                direction=s['direction'][:160], status=s['status'], alive=pipeline.alive(s),
                step=cur['id'], step_title=cur['title'], role=cur.get('role'), done=done, total=len(steps),
                resume_at=s.get('resume_at') if s['status'] == 'PAUSED' else None, waiting_for=s.get('waiting_for'),
                need=len(s.get('need') or []) if s['status'] == 'PAUSED' else 0, download=s.get('download') if s.get('current') == 'download' and s['status'] == 'RUNNING' else None, updated=s.get('updated'), created=s['created'], error=s.get('error'),
                issues=len(s.get('open_issues', [])), pause=s.get('pause', False), acting=s.get('acting') if pipeline.alive(s) else None)


def read_text(project, rel, limit=TEXT_LIMIT):
    p = safe(ROOT / project / rel)
    if not p.is_file():
        return None
    return p.read_text(encoding='utf-8-sig', errors='replace')[:limit]


def gate_docs(s, steps):
    run, docs = s['id'], []
    status = s['status']
    if status == 'WAITING_H1':
        h1 = next(x for x in steps if x.get('gate') == 'H1')['index']
        for st in steps[:h1]:
            for o in st['outputs']:
                if o['path'].endswith('.md'):
                    docs.append(dict(step=st['id'], title=st['title'], path=path_of(o['path'], run),
                                     text=read_text(s['project'], path_of(o['path'], run))))
    elif status == 'WAITING_H2':
        for sid in ('acceptance', 'launch', 'copy'):
            st = next(x for x in steps if x['id'] == sid)
            for o in [o for o in st['outputs'] if o['path'].endswith('.md')]:
                docs.append(dict(step=sid, title=st['title'], path=path_of(o['path'], run),
                                 text=read_text(s['project'], path_of(o['path'], run))))
    return docs


def pick_files():
    """Native file dialog on Phil's screen; returns the chosen paths."""
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes('-topmost', True)
    chosen = filedialog.askopenfilenames(parent=root, title='选择参考资料（内容会发送给订阅模型，请勿选含密码或隐私的文件）')
    root.destroy()
    return list(chosen)


def detail(run_id):
    s = load_run(run_id)
    steps = expand(s['line'])
    reg = registry()
    names = {r['id']: r['name'] for r in reg['roles']}
    view, picked = [], settings()
    for st in steps:
        rec = dict(s['steps'].get(st['id'], {}))
        if rec.get('status') != 'done' and st['kind'] in ('work', 'review'):
            rec['plan'] = dict(zip(('provider', 'model'), pipeline.planned(s, st, picked)))
        prefix = s['project'] + '/'
        files = [o['path'][len(prefix):] if o['path'].startswith(prefix) else o['path'] for o in rec.pop('outputs', [])]
        view.append(dict(rec, id=st['id'], title=st['title'], kind=st['kind'], role=st.get('role'), gate=st.get('gate'),
                         role_name=names.get(st.get('role'), 'Phil' if st['kind'] == 'gate' else ''),
                         declared=[path_of(o['path'], s['id']) for o in st['outputs']], outputs=files[:30],
                         more=max(len(files) - 30, 0)))
    product = None
    manifest = read_text(s['project'], f'08_Results/{s["id"]}/candidate/manifest.json')
    if manifest:
        try:
            m = json.loads(manifest)
            product = dict(files=len(m['files']), sample=[f['path'] for f in m['files'][:60]])
        except ValueError:
            pass
    choices = {g: pipeline.gate_choices(s, g) for g in ('H1', 'H2')}
    choices['revise'] = pipeline.revise_choices(s) if s['status'] == 'ACCEPTED' else []
    sync = read_json(REGISTRY / 'sync' / f'{run_id}.status.json', {}) or {}
    preview = publisher.preview(s) if s['status'] == 'WAITING_H2' else None
    s = {k: v for k, v in s.items() if k != 'usage_log'}
    return dict(sync=sync, board=integrations.link(run_id), preview=preview, run=dict(s, alive=pipeline.alive(s), revising=pipeline.revising(s), online=list(publisher.online(s)), talking=pipeline.talking(s)), steps=view, docs=gate_docs(s, steps), product=product,
                choices=choices)


def swap_text(result):
    swapped, resumed = result
    return '，正在执行的步骤马上由新选择接着做' if swapped else '，等待额度的任务已改用新选择并继续' if resumed else '，运行中的任务从下一次执行起使用'


def handle(q):
    cmd = q.get('cmd')
    if cmd == 'state':
        try:
            pipeline.kick()
        except Exception:
            pass
        reg = registry()
        steps_by_line = {k: expand(k, reg) for k in LINES}
        if not (read_json(pipeline.cli.MODELS, {}) or {}).get('codex', {}).get('catalog'):
            try:
                pipeline.cli.select('codex', refresh=True)  # fills the model list once
            except Exception:
                pass
        runs = list_runs()
        try:
            gitsync.kick()
        except Exception:
            pass
        lines = {k: dict(name=v['name'], product=v['product'], chief=v['chief'], department=v['department'],
                         steps=[dict(id=x['id'], title=x['title'], role=x.get('role'), kind=x['kind'], gate=x.get('gate'))
                                for x in steps_by_line[k]])
                 for k, v in reg['lines'].items()}
        return dict(version=reg['version'], lines=lines, roles=reg['roles'], groups=reg['groups'],
                    references=reg['references'], gates=reg['human_gates'], limits=reg['limits'],
                    projects=projects(), settings=settings(), services=services.status(), usage=usage_summary(reg),
                    budget=dict(reg['budget'], plan=pipeline.budget_plan(reg)), publishing=reg['publishing'], integrations=reg['integrations'],
                    keys=dict(social=keys.bound('social'), github=keys.bound('github'), research=keys.bound('research')),
                    gitSync=gitsync.view(), dataAccounts=downloader.account_views(), downloads=reg['downloads'], modelOptions=pipeline.cli.model_options(), roleViews=pipeline.role_views(reg, settings()), models=read_json(pipeline.cli.MODELS, {}) or {}, providers={k: dict(effort=v['effort']) for k, v in reg['providers'].items()},
                    runs=[summary(s, steps_by_line) for s in runs if s['status'] != 'CANCELLED' or q.get('all')])
    if cmd == 'run':
        return detail(q['id'])
    if cmd == 'create':
        direction = str(q.get('direction', '')).strip()
        line = q.get('line') or 'auto'
        line = guess_line(direction) if line == 'auto' else line
        if line == 'R':
            raise ValueError('科研论文请在 AI Paper 中新建：点左侧「AI Paper」打开')
        if line == 'S':
            raise ValueError('Windows 软件请在 AI App 中新建：点左侧「AI App」打开')
        if line == 'E':
            raise ValueError('课程请在 AI Course 中新建：点左侧「AI Course」打开')
        if line not in LINES:
            raise ValueError('未知流程')
        project = q.get('project') or None
        if q.get('newProject'):
            project = add_project(line, q['newProject'])
        refs = pipeline.check_references(q.get('refs'))  # before anything is created
        s = pipeline.new_run(line, direction, project)
        if refs:
            pipeline.add_references(s['id'], refs)
        pipeline.kick()
        return dict(ok=True, id=s['id'], message=f'已创建 {s["id"]}，AI 正在撰写立项书')
    if cmd == 'pickFiles':
        return dict(files=pick_files())
    if cmd == 'addRefs':
        n = pipeline.add_references(q['id'], q.get('files'))
        return dict(ok=True, message=f'已添加 {n} 份参考资料，后面的步骤都会读取' if n else '这些资料已经添加过')
    if cmd == 'approve':
        s = pipeline.approve(q['id'], q['gate'], q.get('note', ''), q.get('publish'))
        return dict(ok=True, message='已批准，AI 继续制作' if q['gate'] == 'H1' else '已归档，' + s['publish']['dispatch']['note'] if (s.get('publish') or {}).get('dispatch') else '已验收归档到 11_Products', status=s['status'])
    if cmd == 'reject':
        s = pipeline.reject(q['id'], q['gate'], q.get('note', ''), q.get('restart'))
        return dict(ok=True, message='已退回，AI 将按意见返工', status=s['status'])
    if cmd == 'revise':
        s = pipeline.revise(q['id'], q.get('note', ''), q.get('restart'))
        return dict(ok=True, message='已开始修订，完成后会再请你验收', status=s['status'])
    if cmd == 'ask':
        pipeline.ask(q['id'], q.get('text', ''), q.get('to') or None)
        return dict(ok=True, message='已发送，AI 正在阅读方案并回答')
    if cmd in ('pause', 'resume', 'cancel'):
        s = getattr(pipeline, cmd)(q['id'])
        return dict(ok=True, status=s['status'], message={'pause': '已取消自动继续' if s['status'] == 'PAUSED' else '已请求暂停', 'resume': '已继续', 'cancel': '已放弃修订，恢复为已验收的版本' if s['status'] == 'ACCEPTED' else '已终止'}[cmd])
    if cmd == 'decide':
        s = pipeline.decide(q['id'], q.get('note', ''))
        return dict(ok=True, status=s['status'], message='已收到你的意见，AI 读取后继续')
    if cmd == 'continueIssues':
        s = pipeline.accept_issues(q['id'], q.get('note', ''))
        return dict(ok=True, status=s['status'], message='已带遗留问题继续')
    if cmd == 'addProject':
        pid = add_project(q['line'], q['name'])
        return dict(ok=True, id=pid, message='已新建项目 ' + pid)
    if cmd == 'settings':
        change = {k: bool(q[k]) for k in ('claude', 'codex', 'switch', 'github_sync', 'software_sync', 'course_sync') if k in q}
        if q.get('effort') in ('', *pipeline.cli.EFFORTS):
            change['effort'] = q['effort']
        return dict(ok=True, settings=save_settings(change), message='设置已保存')
    if cmd == 'role':
        rid = q['role']
        if rid not in {r['id'] for r in registry()['roles']}:
            raise ValueError('角色不存在')
        st = settings()
        notes = dict(st['role_notes'])
        note = str(q.get('note', '')).strip()[:1500]
        notes.pop(rid, None) if not note else notes.__setitem__(rid, note)
        return dict(ok=True, settings=save_settings(dict(role_notes=notes)), message='长期要求已保存')
    if cmd == 'rolePick':  # one of the two drop-down lists on a role card
        rid, key, value = q['role'], q['key'], str(q.get('value') or '')
        role = next((r for r in registry()['roles'] if r['id'] == rid and r['executor'] != 'local'), None)
        allowed = {'role_provider': [o['value'] for o in pipeline.cli.model_options()], 'role_cross': list(CROSS)}
        if not role or key not in allowed or value and value not in allowed[key]:
            raise ValueError('该选项不可用，请刷新后重选')
        old = settings()
        picked = dict(old[key])
        picked.pop(rid, None) if not value else picked.__setitem__(rid, value)
        save_settings({key: picked})
        return dict(ok=True, message=f'{rid} 已更换' + swap_text(pipeline.roles_changed([rid], old)))
    if cmd == 'rolesDefault':
        old, mine = settings(), {r['id'] for r in registry()['roles']}  # the choices for AI Paper stay
        save_settings({k: {a: b for a, b in old[k].items() if a not in mine} for k in ('role_provider', 'role_cross')})
        return dict(ok=True, message='全部角色已恢复默认' + swap_text(pipeline.roles_changed({*old['role_provider'], *old['role_cross']} & mine, old)))
    if cmd == 'open':
        if q.get('id'):
            s = load_run(q['id'])
            target = safe(ROOT / s['project'] / (q.get('path') or ''))
        else:
            target = safe(ROOT / (q.get('path') or ''))
        if not target.exists():
            target = target.parent
        os.startfile(str(target))
        return dict(ok=True, message='已打开 ' + target.relative_to(ROOT).as_posix())
    if cmd == 'file':
        s = load_run(q['id'])
        rel = str(q['path'])
        if not rel.lower().endswith(DOC_SUFFIX):
            raise ValueError('只能预览文本文件')
        return dict(path=rel, text=read_text(s['project'], rel))
    if cmd == 'services':
        out = services.start() if q['action'] == 'start' else services.stop()
        return dict(ok=True, message='服务状态：' + '、'.join(f'{k} {"在线" if v else "离线"}' for k, v in out.items()))
    if cmd == 'board':
        services.start(only=['paperclip'])
        r = integrations.setup()
        return dict(ok=True, message=f'Paperclip 组织已同步：{r["agents"]} 个角色、{r["projects"]} 个项目')
    if cmd in ('flows', 'installFlows'):
        sys.path.insert(0, str(ROOT / '00_Platform/07_System_Configuration'))
        import n8n_flows
        if cmd == 'flows':
            return dict(flows=n8n_flows.status())
        if any(pipeline.alive(r) for r in list_runs()):
            raise ValueError('有流水线正在运行，请在到达 H1/H2 或暂停后再安装')
        try:
            r = n8n_flows.install()
        except RuntimeError as e:
            raise ValueError(str(e)) from None
        return dict(ok=True, flows=r['flows'], message=f'n8n 流程已启用 {sum(r["flows"].values())}/4')
    if cmd == 'openPaper':
        os.startfile(str(ROOT / '06_AI_Paper/app/AI_Paper.exe'))
        return dict(ok=True, message='正在打开 AI Paper')
    if cmd == 'openSoftware':
        os.startfile(str(ROOT / '07_AI_App/app/AI_App.exe'))
        return dict(ok=True, message='正在打开 AI App')
    if cmd == 'openCourse':
        os.startfile(str(ROOT / '08_AI_Course/app/AI_Course.exe'))
        return dict(ok=True, message='正在打开 AI Course')
    if cmd == 'openApp':
        url = {'paperclip': 'http://127.0.0.1:3100', 'n8n': 'http://127.0.0.1:5678/home/workflows'}[q['app']]
        if q.get('id'):
            url = integrations.link(q['id']) or url
        os.startfile(url)
        return dict(ok=True, message='已在浏览器打开')
    if cmd == 'bindKey':
        if q['service'] not in keys.NAMES and str(q['service'])[5:] not in downloader.accounts():
            raise ValueError('未知账号')
        p = subprocess.Popen([services.PYTHON, '-I', '-B', str(Path(keys.__file__).resolve()), q['service']], close_fds=True,
                             creationflags=services.NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        try:  # a program that cannot start ends at once
            wrong = p.communicate(timeout=2)[1].decode('utf-8', 'replace').strip().splitlines()
        except subprocess.TimeoutExpired:
            wrong = []
        if p.returncode:
            raise ValueError('输入窗口没有打开：' + (wrong[-1][:200] if wrong else f'程序退出 {p.returncode}'))
        return dict(ok=True, message='已弹出本机输入窗口，请在窗口里填写密钥')
    if cmd == 'addAccount':
        run = None
        if q.get('id'):  # suggested by the AI for this run
            run = next((n for n in load_run(q['id']).get('need') or [] if n['id'] == q['need'] and n.get('new')), None)
            if not run:
                raise ValueError('该项已处理，请刷新')
            q = dict(q, **{k: run[k] for k in ('name', 'host', 'auth', 'param', 'register')})
        aid = downloader.add_account(q)
        if run:
            with pipeline.edit_run(q['id']) as s:
                for i, n in enumerate(s.get('need') or []):
                    if n['id'] == run['id']:
                        s['need'][i] = downloader.need_account(downloader.accounts()[aid], n['files'], '尚未绑定', n['reason'])
        return dict(ok=True, account=aid, message='已添加网站，请继续绑定密钥')
    if cmd == 'removeAccount':
        downloader.remove_account(q['account'])
        return dict(ok=True, message='已删除该网站和它的密钥')
    if cmd == 'forgetKey':
        if q['account'] not in downloader.accounts():
            raise ValueError('未知账号')
        keys.forget('data:' + q['account'])
        return dict(ok=True, message='已从 Windows 凭据管理器删除该密钥')
    if cmd == 'accountPage':
        a = downloader.accounts().get(q.get('account')) or next((n for n in load_run(q['id']).get('need') or [] if n['id'] == q.get('account')), None) if q.get('id') else downloader.accounts().get(q.get('account'))
        url = (a or {}).get('key_url' if q.get('key') else 'register') or ''
        if not re.fullmatch(r'https://[^\s<>"]{4,300}', url):
            raise ValueError('没有可打开的网址')
        os.startfile(url)
        return dict(ok=True, message='已在浏览器打开 ' + url)
    if cmd == 'skipData':
        s = pipeline.skip_data(q['id'], q['need'])
        return dict(ok=True, status=s['status'], message='已记录，不使用这部分数据')
    if cmd == 'connections':
        return dict(connections=publisher.connections())
    if cmd == 'repo':
        repo = str(q.get('repo', '')).strip().removeprefix('https://github.com/').strip('/').removesuffix('.git')
        if repo and not publisher.REPO.fullmatch(repo):
            raise ValueError('请按 用户名/仓库名 填写')
        if repo.lower() == reg_repo().lower():
            raise ValueError(f'{repo} 是软件代码库，位置已经固定，不用在这里填写。这一栏只用于科研论文和每日更新')
        return dict(ok=True, settings=save_settings(dict(research_repo=repo)), message='科研代码库已保存')
    if cmd == 'gitSync':
        if not gitsync.ready():
            raise ValueError('请先打开自动同步、填写科研代码库并绑定 GitHub 科研令牌')
        gitsync.trigger('paper')
        if q.get('all'):  # the workbench: its courses are listed in the Tools section
            gitsync.trigger('app')
        return dict(ok=True, message='已开始同步，约一分钟后显示结果')
    if cmd == 'openSync':
        url = ((gitsync.view().get('site' if q.get('to') == 'site' else 'repo')) or {}).get('url') or ''
        if not url.startswith(('https://github.com/', registry()['publishing']['site'])):
            raise ValueError('还没有同步过')
        os.startfile(url)
        return dict(ok=True, message='已在浏览器打开')
    if cmd == 'publishAgain':
        if q.get('start'):
            publisher.reschedule(q['id'], q['start'], q.get('interval_hours'))
        return dict(ok=True, message=integrations.dispatch_publish(q['id']))
    if cmd == 'resolve':
        publisher.resolve_unknown(q['id'], q['channel'], bool(q['published']))
        return dict(ok=True, message='已记录核对结果')
    if cmd == 'metrics':
        r = publisher.sync_metrics()
        return dict(ok=True, message=f'已同步 {len(r)} 个已发布的运行')
    if cmd == 'doctor':
        return dict(ok=True, doctor=pipeline.doctor(bool(q.get('live'))))
    raise ValueError('未知命令')


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    raw = sys.stdin.buffer.read().decode('utf-8')
    q = json.loads(raw or '{}')
    try:
        out = handle(q)
    except (ValueError, KeyError, TimeoutError, OSError) as e:
        out = dict(error=str(e) or type(e).__name__)
    out['req'] = q.get('req')
    out['cmd'] = q.get('cmd')
    sys.stdout.write(json.dumps(out))  # ASCII-only: the host reads stdout with the system code page


if __name__ == '__main__':
    main()
