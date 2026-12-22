"""Paperclip board and n8n events. Both are loopback services and only mirror or trigger: neither can
approve H1/H2, choose a model or change an artifact. A failed sync is recorded, never blocks the pipeline.

    python integrations.py setup      # create/refresh the Paperclip org chart and projects
    python integrations.py sync <run_id>
    python integrations.py status
"""
import sys, json, hashlib
from http.client import HTTPConnection
from urllib.parse import urlsplit
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, timezone
from common import ROOT, REGISTRY, LINES, registry, roles, expand, load_run, edit_run, read_json, write_json, now, projects, file_lock
import services

MAP = ROOT / '05_Management/01_Agent_Registry/paperclip.json'
SYNC = REGISTRY / 'sync'
STATUS = {'QUEUED': 'todo', 'RUNNING': 'in_progress', 'WAITING_H1': 'in_review', 'WAITING_H2': 'in_review',
          'PAUSED': 'backlog', 'BLOCKED': 'in_review', 'ACCEPTED': 'done', 'CANCELLED': 'cancelled'}
STEP = {'pending': 'todo', 'running': 'in_progress', 'done': 'done', 'failed': 'in_review', 'waiting': 'in_review'}  # 'blocked' is refused by Paperclip unless another ticket blocks it
SLEEP = {'heartbeat': {'enabled': False, 'wakeOnDemand': False, 'intervalSec': 0}}  # Paperclip must never run a role


def enabled(name):
    return bool(registry()['integrations'][name]['enabled'])


def _request(tcp, method, path, body=None, headers=None, timeout=10):
    con = HTTPConnection('127.0.0.1', tcp, timeout=timeout)
    try:
        con.request(method, path, json.dumps(body).encode() if body is not None else None,
                    {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{tcp}', **(headers or {})})
        r = con.getresponse()
        raw = r.read(8_000_000)
        if not 200 <= r.status < 300:
            raise ValueError(f'HTTP {r.status}: ' + raw[:200].decode('utf-8', 'replace'))
        return json.loads(raw) if raw[:1] in (b'{', b'[') else {}
    finally:
        con.close()


def port(name):
    return urlsplit(registry()['integrations'][name]['url']).port


def board(path, body=None, method=None):
    return _request(port('paperclip'), method or ('POST' if body is not None else 'GET'), '/api/' + path, body)


def ensure_services():
    if (enabled('paperclip') or enabled('n8n')) and not all(services.status().values()):
        services.start(wait=90)


# ---------------------------------------------------------------- Paperclip organisation

PAPER_ROLE = {'C00': 'ceo', 'C01': 'pm', 'C02': 'qa', 'C03': 'devops', 'C04': 'qa', 'S01': 'pm', 'S02': 'engineer',
              'S03': 'designer', 'S04': 'pm', 'S05': 'engineer', 'S06': 'qa', 'S07': 'qa', 'S08': 'devops', 'S09': 'general'}


def agent_body(r, reg):
    default = {'R': 'researcher', 'E': 'designer', 'business': 'cmo', 'shared': 'general', 'S': 'engineer'}[r['group']]
    executor = {'claude': 'Claude Code', 'codex': 'Codex', 'cross': '按制作方决定', 'local': '本机程序'}[r['executor']]
    return dict(name=f'{r["id"]} {r["name"]}', role=PAPER_ROLE.get(r['id'], default), title=r['en'],
                capabilities=f'{r["mission"]}\n默认执行平台：{executor}。由 AI Workflow 引擎调度，Paperclip 只显示状态与用量。')


def setup():
    """Idempotent. Creates paused, never-waking agents for every role and a project per workflow project."""
    reg = registry()
    with file_lock(SYNC / 'setup.lock'):
        wanted = reg['integrations']['paperclip']['company']
        company = next((c for c in board('companies') if c['name'] == wanted), None) or \
            board('companies', dict(name=wanted, description='科研 · 软件 · 课程 AI 智能体工作室', budgetMonthlyCents=0))
        cid = company['id']
        known = read_json(MAP, {}) or {}
        mapping = known.get('agents', {}) if known.get('company') == cid else {}
        live = {a['id']: a for a in board(f'companies/{cid}/agents') if a.get('status') != 'terminated'}
        chiefs = {v['chief'] for v in reg['lines'].values()}
        order = sorted(reg['roles'], key=lambda r: (r['id'] != 'C00', r['id'] not in chiefs))
        created = 0
        for r in order:
            body = agent_body(r, reg)
            boss = None if r['id'] == 'C00' else mapping.get('C00') if r['group'] in ('shared', 'business') or r['id'] in chiefs \
                else mapping.get(reg['lines'][r['group']]['chief'])
            current = live.get(mapping.get(r['id'])) or next((a for a in live.values() if a['name'].split(' ')[0] == r['id']), None)
            if current is None:
                current = board(f'companies/{cid}/agents', dict(body, reportsTo=boss, adapterType='process',
                                                                adapterConfig={'command': 'cmd', 'args': ['/c', 'exit', '0']},
                                                                runtimeConfig=SLEEP, budgetMonthlyCents=0))
                current = current.get('agent', current)
                created += 1
            elif any(current.get(k) != v for k, v in body.items()) or current.get('reportsTo') != boss:
                board('agents/' + current['id'], dict(body, reportsTo=boss, runtimeConfig=SLEEP), 'PATCH')
            mapping[r['id']] = current['id']
            if current.get('status') != 'paused':
                board(f'agents/{current["id"]}/pause', {})
        existing = {p['name']: p['id'] for p in board(f'companies/{cid}/projects')}
        pmap = known.get('projects', {}) if known.get('company') == cid else {}
        for line, rows in projects().items():
            for p in rows:
                key = f'{line}{p["id"].split("/")[1][:2]} · '
                found = next((i for n, i in existing.items() if n.startswith(key)), None)
                pmap[p['id']] = found or board(f'companies/{cid}/projects', dict(name=key + p['name'], description=p['id'], status='backlog'))['id']
        write_json(MAP, dict(company=cid, agents=mapping, projects=pmap, updated=now()))
    return dict(agents=len(mapping), created=created, projects=len(pmap))


def mapping():
    m = read_json(MAP)
    if not m or set(m['agents']) != set(roles()):
        setup()
        m = read_json(MAP)
    return m


# ---------------------------------------------------------------- Paperclip run board

def _utc(stamp):
    return datetime.fromisoformat(stamp).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def sync_run(run_id):
    with file_lock(SYNC / f'{run_id}.lock', timeout=60):
        s = load_run(run_id)
        m = mapping()
        if s['project'] not in m['projects']:
            setup()
            m = read_json(MAP)
        cid, project = m['company'], m['projects'][s['project']]
        path = SYNC / f'{run_id}.json'
        state = read_json(path, dict(issue=None, steps={}, seen={}, reported=[]))
        names = {'claude': 'Claude Code', 'codex': 'Codex', 'local': '本机'}

        def push(key, issue_id, body):
            mark = hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            if state['seen'].get(key) != mark:
                board('issues/' + issue_id, body, 'PATCH')
                state['seen'][key] = mark

        u = s.get('usage', {})
        pub = (s.get('publish') or {}).get('channels', {})
        text = (f'{s["direction"]}\n\n**项目** {s["project_name"]} · **状态** {s["status"]}\n'
                f'**用量** {u.get("calls", 0)} 次调用（Claude Code {u.get("claude", 0)} / Codex {u.get("codex", 0)}），{round(u.get("seconds", 0) / 60)} 分钟\n'
                + (f'**待处理** {s["error"]}\n' if s.get('error') else '')
                + ('**发布** ' + '；'.join(f'{k}: {v["state"]}' for k, v in pub.items()) + '\n' if pub else '')
                + '\nH1/H2 审批与继续、退回请在 AI Workflow 工作台操作，在这里改状态不会影响流水线。')
        top = dict(title=f'[{run_id}] {s["direction"][:90]}', description=text, status=STATUS[s['status']])
        if not state['issue']:
            made = next((i for i in board(f'companies/{cid}/issues?q={run_id}') if i['title'].startswith(f'[{run_id}]') and not i.get('parentId')), None)
            made = made or board(f'companies/{cid}/issues', dict(top, projectId=project, assigneeAgentId=m['agents']['C00']))
            state.update(issue=made['id'], number=made.get('identifier'))
            write_json(path, state)
        push('top', state['issue'], top)
        for st in expand(s['line']):
            if st['id'] not in s['steps']:
                continue
            rec = s['steps'][st['id']]
            lines = [x for x in (rec.get('summary'), f'执行平台 {names.get(rec.get("provider"), rec.get("provider"))}，调用 {rec.get("calls", 0)} 次' if rec.get('provider') else None,
                                 '产物：\n' + '\n'.join('- ' + o['path'] for o in rec.get('outputs', [])[:15]) if rec.get('outputs') else None,
                                 '问题：\n' + '\n'.join('- ' + str(p) for p in rec.get('problems', [])[:8]) if rec.get('problems') else None,
                                 '诊断：' + str(s.get('diagnosis', {})[st['id']].get('root_cause')) if st['id'] in s.get('diagnosis', {}) else None) if x]
            body = dict(title=f'{st["index"] + 1:02d} {st["title"]}', description='\n\n'.join(lines) or '尚未开始', status=STEP[rec['status']])
            if st['id'] not in state['steps']:
                extra = dict(projectId=project, parentId=state['issue'])
                if st.get('role'):
                    extra['assigneeAgentId'] = m['agents'][st['role']]
                made = board(f'companies/{cid}/issues', dict(body, status='todo', **extra))
                state['steps'][st['id']] = made['id']
                write_json(path, state)
            push(st['id'], state['steps'][st['id']], body)
        for i, e in enumerate(s.get('usage_log', [])):
            key = f'{run_id}:{e["time"]}:{e["step"]}:{e["provider"]}:{i}'
            if key in state['reported']:
                continue
            board(f'companies/{cid}/cost-events', dict(
                idempotencyKey=key, agentId=m['agents'][e['role']], issueId=state['steps'].get(e['step']), projectId=project,
                provider='anthropic' if e['provider'] == 'claude' else 'openai', billingType='subscription_included',
                costStatus='unpriced', model=e.get('model') or names[e['provider']],
                inputTokens=int(e.get('input_tokens', 0)), outputTokens=int(e.get('output_tokens', 0)),
                cachedInputTokens=int(e.get('cached_tokens', 0)), costCents=0, occurredAt=_utc(e['time'])))
            state['reported'].append(key)
        write_json(path, dict(state, synced=now(), error=None))
    return state


# ---------------------------------------------------------------- n8n

def post_event(run_id, kind):
    s = load_run(run_id)
    cur = s['order'][min(s['cursor'], len(s['order']) - 1)]
    last = s['history'][-1] if s.get('history') else {}
    _request(port('n8n'), 'POST', '/webhook/aiwf-events', dict(run=run_id, line=s['line'], project=s['project_name'], status=s['status'],
                                                        step=cur, kind=kind, message=last.get('text', '')[:300], time=now()), timeout=5)


def dispatch_publish(run_id):
    """Ask n8n to publish the channels Phil approved at H2. n8n calls back the bridge, which runs publisher.py."""
    try:
        ensure_services()
        _request(port('n8n'), 'POST', '/webhook/aiwf-publish', dict(run=run_id), timeout=15)
        note = '已交给 n8n 执行发布'
    except Exception as e:
        note = 'n8n 未接收发布任务，可在运行详情点「执行未完成的发布」重试（' + str(e)[:120] + '）'
    with edit_run(run_id) as s:
        s['publish']['dispatch'] = dict(time=now(), note=note)
        s.setdefault('history', []).append(dict(time=now(), step='H2', text=note))
    return note


def notify(run_id, kind='update'):
    health = services.status()
    errors = []
    if enabled('paperclip') and health['paperclip']:
        try:
            sync_run(run_id)
        except Exception as e:
            errors.append('Paperclip：' + str(e)[:200])
    if enabled('n8n') and health['n8n']:
        try:
            post_event(run_id, kind)
        except Exception as e:
            errors.append('n8n：' + str(e)[:200])
    path = SYNC / f'{run_id}.status.json'
    write_json(path, dict(time=now(), errors=errors, services=health))
    return errors


def link(run_id):
    st = read_json(SYNC / f'{run_id}.json', {}) or {}
    num = st.get('number')
    return f'http://127.0.0.1:3100/{num.split("-")[0]}/issues/{num}' if num else None


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'status'
    print(json.dumps(setup() if cmd == 'setup' else dict(errors=notify(sys.argv[2])) if cmd == 'sync' else services.status(), ensure_ascii=False))
