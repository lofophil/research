"""Generate and install the four AI Workflow flows in the local n8n.

    python n8n_flows.py            # write 00_Platform/02_n8n/workflows/*.json (no secrets)
    python n8n_flows.py install    # back up the n8n database, import, publish, restart n8n
    python n8n_flows.py status

Phil starts `install` from the workbench because it restarts n8n. The old v3 flows are unpublished, not deleted."""
import sys, json, uuid, subprocess, sqlite3, time, os
from pathlib import Path
from contextlib import closing
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / '06_Python_Workers'))
import services, bridge  # noqa: E402
from common import registry  # noqa: E402

OUT = HERE.parent / '02_n8n/workflows'
MARK = '{{BRIDGE_TOKEN}}'
V3 = ['WorkflowLocal00R', 'WorkflowLocal00S', 'WorkflowLocal00E', 'AIStudioAutoV01R', 'AIStudioAutoV01S', 'AIStudioAutoV01E']


def flow(fid, name, nodes, notes):
    edges = {}
    for a, b in zip(nodes, nodes[1:]):
        edges[a['name']] = {'main': [[dict(node=b['name'], type='main', index=0)]]}
    for i, n in enumerate(nodes):
        n.update(id=str(uuid.uuid5(uuid.NAMESPACE_URL, fid + n['name'])), position=[260 * i, 240])
    sticky = dict(id=str(uuid.uuid5(uuid.NAMESPACE_URL, fid + 'note')), name='说明', type='n8n-nodes-base.stickyNote', typeVersion=1,
                  position=[0, 0], parameters=dict(content=notes, width=620, height=190))
    return dict(id=fid, name=name, active=False, nodes=nodes + [sticky], connections=edges,
                settings=dict(executionOrder='v1', timezone='Australia/Sydney', saveDataSuccessExecution='all', saveDataErrorExecution='all'))


def node(name, kind, version, params, **extra):
    return dict(name=name, type='n8n-nodes-base.' + kind, typeVersion=version, parameters=params, **extra)


def webhook(name, path):
    return node(name, 'webhook', 2, dict(httpMethod='POST', path=path, responseMode='onReceived', options={}),
                webhookId=str(uuid.uuid5(uuid.NAMESPACE_DNS, path)))


def fields(name, mapping):
    return node(name, 'set', 3.4, dict(assignments=dict(assignments=[
        dict(id=str(uuid.uuid5(uuid.NAMESPACE_DNS, name + k)), name=k, type='string', value=v) for k, v in mapping.items()]), options={}))


def call(name, action, body):
    port = registry()['integrations']['bridge']['port']
    return node(name, 'httpRequest', 4.2, dict(method='POST', url=f'http://127.0.0.1:{port}/{action}', sendHeaders=True,
                headerParameters=dict(parameters=[dict(name='X-AIWF-Token', value=MARK)]), sendBody=True, contentType='json',
                specifyBody='json', jsonBody=body, options=dict(timeout=7200000)))


def schedule(name, interval):
    return node(name, 'scheduleTrigger', 1.2, dict(rule=dict(interval=[interval])))


def build():
    return [
        flow('AIWF4Events', 'AIWF · 流水线事件', [
            webhook('引擎事件', 'aiwf-events'),
            fields('记录步骤', {k: '={{ $json.body.%s }}' % k for k in ('run', 'line', 'project', 'status', 'step', 'kind', 'message', 'time')})],
            '## 流水线事件\n引擎每完成一步就发来一条事件，在“执行记录”里可以按时间回看三条流水线。\n以后要加通知（邮件、Telegram 等），接在“记录步骤”后面即可。这里不能审批，也不能调用模型。'),
        flow('AIWF4Publish', 'AIWF · 发布执行', [
            webhook('H2 批准后触发', 'aiwf-publish'),
            call('执行获批的发布', 'publish', '={{ JSON.stringify({ run: $json.body.run }) }}')],
            '## 发布执行\nPhil 在 H2 勾选渠道并批准后触发。本机接口只发布运行记录里已冻结的内容：Socialync 五个平台、GitHub 代码库、Release、OzAtlas 网站。\n密钥在 Windows 凭据管理器中，不在 n8n。'),
        flow('AIWF4Metrics', 'AIWF · 每日发布效果', [
            schedule('每天 09:00', dict(field='days', triggerAtHour=9)),
            call('同步真实数据与复盘', 'metrics', '={{ "{}" }}')],
            '## 每日发布效果\n核对作品是否真正上线，读取 Socialync 与 GitHub 的数据，并在第 1/7/30/90 天请 B05 写复盘。'),
        flow('AIWF4Weekly', 'AIWF · 每周 GitHub 参考', [
            schedule('每周一 09:30', dict(field='weeks', triggerAtDay=[1], triggerAtHour=9, triggerAtMinute=30)),
            call('更新参考项目周报', 'weekly', '={{ "{}" }}')],
            '## 每周 GitHub 参考\n检查角色设计所参考的仓库，写入 05_Management/04_Quality_Standards/github_weekly。只生成报告，不改角色。')]


def generate():
    OUT.mkdir(parents=True, exist_ok=True)
    flows = build()
    for f in flows:
        (OUT / f'{f["id"]}.json').write_text(json.dumps(f, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return flows


def status():
    db = services.LOCAL / 'n8n/.n8n/database.sqlite'
    try:
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=2)) as c:
            rows = dict(c.execute('select id, active from workflow_entity'))
        return {f['name']: bool(rows.get(f['id'])) for f in build()}
    except sqlite3.Error:
        return {}


def cli(*args, env=None, folder=None):
    work, base_env, cmd = services.args('n8n')
    e = dict(base_env, **(env or {}))
    r = subprocess.run(cmd[:-1] + list(args), cwd=str(work), env=e, capture_output=True, timeout=240, creationflags=services.NO_WINDOW)
    text = (r.stdout + r.stderr).decode('utf-8', 'replace')
    if r.returncode:
        raise RuntimeError(args[0] + ' 失败：' + text[-400:])
    return text


def load(env=None):
    """Import and publish into an n8n database that is not currently being served."""
    tmp = services.LOCAL / 'aiwf4-import.json'
    try:
        tmp.write_text(json.dumps(generate(), ensure_ascii=False).replace(MARK, bridge.token()), encoding='utf-8')
        cli('import:workflow', '--input=' + str(tmp), env=env)
        for f in build():
            cli('publish:workflow', '--id=' + f['id'], env=env)
    finally:
        tmp.unlink(missing_ok=True)


def install():
    db = services.LOCAL / 'n8n/.n8n/database.sqlite'
    if db.exists():
        with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=5)) as c:
            if c.execute("select 1 from execution_entity where status in ('running','new','waiting') limit 1").fetchone():
                raise RuntimeError('n8n 有流程正在执行，请稍后再安装')
            backup = services.LOCAL / 'backups' / time.strftime('n8n-before-aiwf4-%Y%m%d-%H%M%S.sqlite')
            backup.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(backup)) as out:
                c.backup(out)
            old = [r[0] for r in c.execute('select id from workflow_entity where active=1') if r[0] in V3]
    else:
        old = []
    services.stop(['n8n'])
    if services.healthy('n8n'):
        raise RuntimeError('n8n 未能停止，未做任何改动')
    try:
        load()
        for w in old:
            cli('unpublish:workflow', '--id=' + w)
    finally:
        services.start(wait=120)
    return dict(flows=status(), unpublished=old, services=services.status())


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'generate'
    print(json.dumps(install() if cmd == 'install' else status() if cmd == 'status' else [f['name'] for f in generate()], ensure_ascii=False))
