"""Offline tests for AI Paper: fake agents write small, well-formed files; nothing is sent anywhere.

Run:  C:\\ProgramData\\miniconda3\\python.exe -I -B 06_AI_Paper/engine/test_paper.py"""
import sys, os, re, json, time, threading, unittest
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / '00_Platform/06_Python_Workers')]
import test_pipeline as tp  # temporary root, no network, no real agents
from test_pipeline import common, cli, fake_file, DIR_FILES
import paper, paper_auto, paper_ui, downloader, publisher, gitsync, pipeline
paper.TICK = 0.02
paper_auto.WAITS = (0,)
FETCHED = []


def fake_http(url):
    if 'handles' in url:
        return (404, {}) if 'bad' in url else (200, dict(responseCode=1))
    return 200, dict(message=dict(title=['Vegetation cover and soil erosion']))


def fake_fetch(root, data, *, skip=(), stop=lambda: False, progress=lambda p: None):
    FETCHED.append([f['path'] for f in data['files']])
    time.sleep(0.05)
    rec = {f['path']: dict(url=f['url'], bytes=5, sha256='0' * 64, time=common.now(), status='done') for f in data['files']}
    progress(dict(need=[], error=None, done=len(rec), total=len(rec), gb=0, mb_s=0, failed=0, time=common.now()))
    return dict(records=rec, failed=[], refused={}, reason=None, skipped=[], total=len(rec))


paper_auto.http_json = fake_http
downloader.fetch = fake_fetch
KEYS = [f'k{i}' for i in range(16)]
BIB = '\n'.join(f'@article{{{k}, title={{Vegetation cover and soil erosion {k}}}, doi={{10.1000/{k}}}}}' for k in KEYS)
FILES = [dict(url='https://example.org/a.tif', path='01_Raw_Data/a/a.tif', account=None, bbox=None, sha256=None), dict(url='https://example.org/b.tif', path='01_Raw_Data/b/b.tif', account=None, bbox=None, sha256=None)]
TASKS = [dict(id='aa', title='甲数据', paths=['01_Raw_Data/a/'], todo='质检'), dict(id='bb', title='乙数据', paths=['01_Raw_Data/b/'], todo='质检')]
SCRIPT = 'import os, json\nout = os.environ.get("AIP_OUT")\nopen(os.path.join(out, "results.json"), "w").write(json.dumps({"bias": %s}))\n'


class Agent:
    """Writes what the prompt asks for. say[step] = list of things to do differently, one per call."""
    def __init__(self, **k):
        self.calls, self.say, self.prompts, self.now, self.peak, self.pairs = [], {}, {}, set(), 0, set()
        self.lock, self.wait, self.files, self.tasks, self.rerun, self.decisions = threading.Lock(), 0.03, FILES, TASKS, '0.83', []
        self.__dict__.update(k)

    def __call__(self, provider, prompt, cwd, network=False, timeout=0, log=None, model=None, read=None):
        if read:
            self.calls.append(('talk', provider, 'talk'))
            return dict(text='结论。\n## 修改意见清单\n1. 改', seconds=0.1)
        run, kind, sid = re.findall(r'写到 10_Quality_Control/([^/]+)/(steps|verdicts|diagnosis)/([\w-]+)\.json', prompt)[-1]
        job = 'check' if '# 复核：' in prompt else 'judge' if '# 判断自动复现' in prompt else 'answer' if '# 读取 Phil' in prompt else 'diagnosis' if kind == 'diagnosis' else 'make'
        with self.lock:
            self.calls.append((sid, provider, job))
            self.prompts.setdefault((sid, job), []).append(prompt)
            self.pairs |= {frozenset((sid, x)) for x in self.now}
            self.now.add(sid)
            self.peak = max(self.peak, len(self.now))
            todo = self.say.get((sid, job)) or []
            do = todo.pop(0) if todo else {}
        try:
            time.sleep(do.get('sleep', self.wait))
            if do.get('raise'):
                raise do['raise']
            return self.write(run, kind, sid, prompt, Path(cwd), do)
        finally:
            with self.lock:
                self.now.discard(sid)

    def write(self, run, kind, sid, prompt, cwd, do):
        out = cwd / '10_Quality_Control' / run / kind / f'{sid}.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        if '## 必须产出' in prompt and not do.get('nothing'):
            for line in prompt.split('## 必须产出')[1].split('\n\n')[0].strip().splitlines():
                rel, k, extra = re.match(r'- (\S+)（(\w+)(?:；(.*))?）$', line).groups()
                self.one(cwd / rel, rel, k, extra or '', run, do)
        say = dict(steps=dict(status='done', summary=sid + ' 完成', open_issues=[]), verdicts=dict(verdict='pass', score=8, summary='可以', issues=[]),
                   diagnosis=dict(root_cause='原因', restart_step=None, fix_instructions='改', needs_phil=False))[kind]
        out.write_text(json.dumps({**say, **do.get('report', {})}, ensure_ascii=False), encoding='utf-8')
        return dict(text='好', seconds=0.1, usage=dict(model='m'))

    def one(self, p, rel, k, extra, run, do):
        p.parent.mkdir(parents=True, exist_ok=True)
        n = int(m.group(1)) if (m := re.search(r'至少 (\d+)', extra)) else 1
        name, J = p.name, lambda d: p.write_text(json.dumps(d, ensure_ascii=False), encoding='utf-8')
        if name == 'source_check.json':
            J(dict(sources=[], decisions=[]))
        elif name == 'plan.json':
            J(dict(title='题', title_en='T', question='问', acceptance=[], decisions=self.decisions))
        elif name == 'plan.md':
            p.write_text('# 覆盖度研究\n\n' + '\n\n'.join(f'## {i} 节\n\n' + '内容说明。' * 40 for i in range(1, 7)), encoding='utf-8')
        elif name == 'downloads.json':
            J(dict(files=self.files, accounts=[], manual=[], tasks=self.tasks, note='x'))
        elif name == 'references.bib':
            p.write_text(do.get('bib', BIB), encoding='utf-8')
        elif name == 'results.json':
            J(dict(bias=0.8312))
        elif name == 'reproduce.json':
            (p.parent / 'experiments').mkdir(exist_ok=True)
            (p.parent / 'experiments/run.py').write_text(SCRIPT % self.rerun, encoding='utf-8')
            J(dict(commands=[dict(script='experiments/run.py')], metrics=[dict(name='偏差', file='results.json', key='bias', tolerance=0.01)]))
        elif name == 'manuscript.md':
            p.write_text('# T\n\n## Abstract\n\nBias was ' + do.get('number', '0.83') + '.\n\n## Introduction\n\n' + 'Text here. ' * 1200 + ' '.join(f'[@{x}]' for x in KEYS) + '\n\n## Results\n\nBias 0.83 (Table 1.2).\n' + os.urandom(4).hex(), encoding='utf-8')
        elif name == 'numbers.json':
            J([dict(text='0.83', file=f'08_Results/{run}/experiments/results.json', key='bias')])
        elif rel.endswith('publish/manifest.json'):
            J(dict(slug='cover-study', title='T', title_en='Cover study', title_zh='覆盖度', summary_en='Found.', summary_zh='发现。', site_files=['index.html'], repo_files=[f'04_Code/{run}']))
        elif k == 'dir':
            fname, data = DIR_FILES.get(m.group(1) if (m := re.search(r'文件匹配 (\S+?)(?:，|$)', extra)) else '*', ('item.txt', b'x' * 20))
            p.mkdir(parents=True, exist_ok=True)
            for i in range(n):
                f = p / (fname.replace('.', f'{i}.', 1) if i else fname)
                f.exists() or f.write_bytes(data)
        else:
            fake_file(p, k, n)



cli.toolbox = lambda: {'python': sys.executable, 'bash': None}


class PaperTest(unittest.TestCase):
    def setUp(self):
        common.save_settings(dict(role_provider={}, role_cross={}, claude=True, codex=True, switch=True, role_notes={}, research_repo='phil/research'))
        for r in paper.papers():
            common.run_path(r['id']).unlink()

    def new(self, agent=None, h1=True):
        a = agent or Agent()
        rid = paper.new_run('研究一个问题')['id']
        self.assertEqual(paper.run(rid, a), 'WAITING_H1')
        if h1:
            paper.approve(rid, 'H1', '同意')
        return rid, a

    def steps(self, rid):
        return {k: v['status'] for k, v in common.load_run(rid)['steps'].items()}

    def order(self, a):
        return [c[0] for c in a.calls]

    def test_whole_paper_in_parallel(self):
        rid, a = self.new(Agent(wait=0.8))
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        s = common.load_run(rid)
        self.assertEqual({k for k, v in self.steps(rid).items() if v != 'done'}, {'H2'})
        for x, y in (('scan', 'check_data'), ('literature', 'sources'), ('data-aa', 'data-bb'), ('experiment', 'draft'), ('submission', 'site')):
            self.assertIn(frozenset((x, y)), a.pairs)
        self.assertLessEqual(a.peak, 3)
        self.assertEqual(a.peak, 3)
        self.assertEqual(len(a.calls), 16)  # 14 steps and two data groups
        self.assertEqual({p for sid, p, _ in a.calls if sid.startswith('review')}, {'codex'})  # not the platform that wrote it
        self.assertEqual({p for sid, p, _ in a.calls if not sid.startswith('review')}, {'claude'})
        self.assertTrue(any('同意' in p for p in a.prompts[('literature', 'make')]))
        pv = publisher.preview(s)
        self.assertEqual([v['problem'] for v in pv.values()], [None, None])
        paper.approve(rid, 'H2', publish=dict(channels=['website']))
        s = common.load_run(rid)
        self.assertEqual(s['status'], 'ACCEPTED')
        self.assertTrue((common.ROOT / s['project'] / '11_Products' / rid / 'ACCEPTED.json').is_file())
        self.assertEqual(paper.publish(rid)['website'], 'DRYRUN')
        self.assertFalse('heartbeat' in s['runner'])

    def test_decisions_are_chosen_one_by_one(self):
        rid, a = self.new(Agent(decisions=[dict(id='D1', question='许可？', options=[dict(id='A', text='先用'), dict(id='B', text='不用')], recommend='A')]), h1=False)
        with self.assertRaisesRegex(ValueError, 'D1'):
            paper.approve(rid, 'H1')
        paper.approve(rid, 'H1', '补充', dict(D1='B'))
        self.assertIn('选 B：不用\n补充', common.load_run(rid)['decisions'][-1]['note'])

    def test_plan_with_a_bad_decision_is_corrected(self):
        a = Agent(decisions=[dict(id='D1', question='？', options=[], recommend='A')])
        rid = paper.new_run('研究一个问题')['id']
        a.say[('plan', 'diagnosis')] = [dict(report=dict(needs_phil=True, phil_question='怎么办'))]
        self.assertEqual(paper.run(rid, a), 'BLOCKED')
        self.assertIn('怎么办', common.load_run(rid)['error'])

    def test_reviews_are_collected_before_the_author_is_called(self):
        a = Agent()
        a.say[('review_paper', 'make')] = [dict(report=dict(verdict='revise', issues=[dict(severity='major', step='manuscript', detail='讨论太短')]))]
        a.say[('manuscript', 'make')] = [dict(number='0.95')]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        text = a.prompts[('manuscript', 'make')][1]
        self.assertIn('讨论太短', text)
        self.assertIn('0.95', text)
        self.assertEqual(self.order(a).count('manuscript'), 2)
        self.assertEqual(self.order(a).count('experiment'), 1)

    def test_only_affected_steps_are_redone(self):
        a = Agent()
        a.say[('review_results', 'make')] = [dict(report=dict(verdict='revise', issues=[dict(severity='major', step='experiment', detail='缺基线')]))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        o = self.order(a)
        self.assertEqual((o.count('experiment'), o.count('data'), o.count('draft'), o.count('literature'), o.count('review_results')), (2, 1, 1, 1, 2))

    def test_unchanged_results_are_kept(self):
        rid, a = self.new()
        paper.run(rid, a)
        with common.edit_run(rid) as s:
            paper.reset(s, ['submission'])
            s['status'] = 'QUEUED'
        n = len(a.calls)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertEqual(len(a.calls), n)

    def test_review_rounds_end(self):
        a, bad = Agent(), dict(report=dict(verdict='revise', issues=[dict(severity='major', step='manuscript', detail='不足')]))
        a.say[('review_paper', 'make')] = [bad] * 5
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertEqual(self.order(a).count('review_paper'), 3)
        self.assertTrue(any(i['detail'] == '不足' for i in common.load_run(rid)['open_issues']))

    def test_blocker_goes_to_phil_and_his_answer_restarts(self):
        a, bad = Agent(), dict(report=dict(verdict='revise', issues=[dict(severity='blocker', step='experiment', detail='无法成立')]))
        a.say[('review_results', 'make')] = [bad] * 3
        a.say[('review_results', 'diagnosis')] = [dict(report=dict(needs_phil=True, phil_question='换基线吗？A 换 B 不换', restart_step=None))]
        a.say[('review_results', 'answer')] = [dict(report=dict(restart_step='experiment', fix_instructions='换'))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'BLOCKED')
        self.assertEqual(self.steps(rid)['draft'], 'done')  # the other branch went on
        paper.decide(rid, 'review_results', '选 A')
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertIn('选 A', a.prompts[('experiment', 'make')][-1])

    def test_phil_accepts_a_step_as_it_is(self):
        a = Agent()
        a.say[('method', 'make')] = [dict(report=dict(status='blocked', summary='不确定', question='可以吗'))]
        a.say[('method', 'diagnosis')] = [dict(report=dict(needs_phil=True, phil_question='可以吗？'))]
        a.say[('method', 'answer')] = [dict(report=dict(accept_as_is=True))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'BLOCKED')
        count = lambda job: sum(x == 'method' and j == job for x, _, j in a.calls)
        n = count('make')
        paper.decide(rid, 'method', '按现状接受')
        self.assertEqual(paper.run(rid, a), 'WAITING_H2', common.load_run(rid).get('error'))
        self.assertEqual((count('make'), count('answer')), (n, 1))

    def test_blocked_step_waits_alone(self):
        a = Agent()
        a.say[('data-aa', 'make')] = [dict(nothing=True, report=dict(status='blocked', summary='许可不明', question='能用吗'))]
        a.say[('data-aa', 'diagnosis')] = [dict(report=dict(needs_phil=True, phil_question='许可不明，能用吗？'))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'BLOCKED')
        st = self.steps(rid)
        self.assertEqual((st['data-aa'], st['data-bb'], st['literature'], st['method'], st['data']), ('blocked', 'done', 'done', 'done', 'pending'))
        self.assertEqual(self.order(a).count('data-aa'), 2)  # no second attempt when only Phil can help
        self.assertIn('能用吗', a.prompts[('data-aa', 'diagnosis')][0])
        a.say[('data-aa', 'answer')] = [dict(report=dict(restart_step='data-aa'))]
        paper.decide(rid, 'data-aa', '可以内部使用')
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')

    def test_failed_output_changes_platform_then_diagnosis(self):
        a = Agent()
        a.say[('method', 'make')] = [dict(nothing=True), dict(nothing=True)]
        a.say[('method', 'diagnosis')] = [dict(report=dict(restart_step='method'))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertEqual([p for x, p, j in a.calls if x == 'method' and j == 'make'][:2], ['claude', 'codex'])

    def test_correction_does_not_wait_for_the_other_platform(self):
        a = Agent()
        a.say[('method', 'make')] = [dict(nothing=True), dict()]
        rid, _ = self.new(a)
        with common.edit_run(rid) as s:
            s['limited']['codex'], s['limited_until']['codex'] = common.now(), '2099-01-01T00:00:00+00:00'
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertEqual({p for _, p, _ in a.calls}, {'claude'})  # also the reviews go on, in a new session

    def test_quota_wait_holds_only_what_needs_it(self):
        a = Agent()
        common.save_settings(dict(role_provider={'R2': 'codex'}, role_cross={'R2': 'off'}))
        with common.edit_run(rid := paper.new_run('研究一个问题')['id']) as s:
            s['limited']['codex'], s['limited_until']['codex'] = common.now(), '2099-01-01T00:00:00+00:00'
        t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
        t.start()
        self.wait(lambda: common.load_run(rid)['status'] == 'PAUSED')
        s = common.load_run(rid)
        self.assertEqual((s['steps']['check_data']['status'], s['steps']['scan']['status'], s['waiting_for']), ('done', 'pending', 'quota'))
        common.save_settings(dict(role_provider={'R2': 'claude'}))
        paper.roles_changed({'R2'})
        t.join(10)
        self.assertEqual(common.load_run(rid)['status'], 'WAITING_H1')

    def wait(self, ok, seconds=30):
        end = time.monotonic() + seconds
        while not ok():
            self.assertLess(time.monotonic(), end, '等待超时')
            time.sleep(0.02)

    def test_quota_used_up_during_a_call_changes_platform(self):
        a = Agent()
        a.say[('method', 'make')] = [dict(**{'raise': cli.Limit('用尽')})]
        rid, _ = self.new(a)
        t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
        t.start()
        self.wait(lambda: common.load_run(rid)['steps']['method']['status'] == 'done')
        self.assertEqual([p for x, p, j in a.calls if x == 'method'], ['claude', 'codex'])
        self.wait(lambda: common.load_run(rid)['status'] == 'PAUSED')
        self.assertTrue(common.load_run(rid)['resume_at'])  # what must be done by Claude Code waits for its quota
        paper.resume(rid)
        t.join(20)
        self.assertEqual(common.load_run(rid)['status'], 'WAITING_H2')

    def test_codex_work_is_checked_by_claude(self):
        common.save_settings(dict(role_provider={'R2': 'codex', 'R4': 'codex'}))
        rid, a = self.new()
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertIn(('scan', 'claude', 'check'), a.calls)
        self.assertIn(('review_results', 'claude', 'make'), a.calls)
        self.assertFalse([c for c in a.calls if c[0] == 'experiment' and c[2] == 'check'])  # the review does it

    def test_reproduction_difference_is_judged(self):
        a = Agent(rerun='0.5')
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertIn(('reproduce', 'codex', 'judge'), a.calls)
        self.assertIn('0.8312', a.prompts[('reproduce', 'judge')][0])

    def test_reproduction_must_not_touch_the_results(self):
        a = Agent(rerun='0.83}))\nopen(os.path.join("08_Results", os.environ["AIP_OUT"].split("12_Logs")[1].replace(chr(92), "/").split("/")[1], "experiments", "x.txt"), "w").write("1")\nprint(({"a":1')
        rid, _ = self.new(a)
        paper.run(rid, a)
        self.assertIn('重跑时改动了', (a.prompts.get(('reproduce', 'judge')) or [''])[0])

    def test_wrong_doi_is_found_at_once(self):
        a = Agent()
        a.say[('literature', 'make')] = [dict(bib=BIB.replace('10.1000/k3}', '10.1000/bad3}'))]
        rid, _ = self.new(a)
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertIn('10.1000/bad3 不存在', a.prompts[('literature', 'make')][1])
        self.assertEqual([p for x, p, _ in a.calls if x == 'literature'], ['claude', 'claude'])  # this role does without cross-validation

    def test_remark_while_running_redoes_a_step(self):
        a = Agent()
        a.say[('experiment', 'make')] = [dict(sleep=1.0)]
        rid, _ = self.new(a)
        t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
        t.start()
        self.wait(lambda: ('experiment', 'claude', 'make') in a.calls)
        paper.comment(rid, '网格改用 500 米', 'data')
        paper.comment(rid, '图用色盲友好配色')
        t.join(30)
        self.assertEqual(common.load_run(rid)['status'], 'WAITING_H2')
        self.assertIn('网格改用 500 米', a.prompts[('data', 'make')][1])
        self.assertEqual(self.order(a).count('experiment'), 2)
        self.assertIn('色盲友好', a.prompts[('manuscript', 'make')][0])

    def test_model_change_replaces_the_working_agent(self):
        a = Agent()
        a.say[('experiment', 'make')] = [dict(sleep=1.0)]
        rid, _ = self.new(a)
        t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
        t.start()
        self.wait(lambda: common.load_run(rid)['steps']['experiment'].get('acting'))
        common.save_settings(dict(role_provider={'R4': 'codex'}))
        self.assertEqual(paper.roles_changed({'R4'}), 1)
        t.join(30)
        self.assertEqual(common.load_run(rid)['steps']['experiment']['provider'], 'codex')
        self.assertEqual(common.load_run(rid)['status'], 'WAITING_H2')

    def test_pause_resume_cancel(self):
        a = Agent()
        a.say[('method', 'make')] = [dict(sleep=0.5)]
        rid, _ = self.new(a)
        t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
        t.start()
        self.wait(lambda: ('method', 'claude', 'make') in a.calls)
        paper.pause(rid)
        t.join(20)
        s = common.load_run(rid)
        self.assertEqual((s['status'], s['steps']['method']['status']), ('PAUSED', 'done'))
        os.environ.pop('AIWF_NOSPAWN')
        spawned, old = [], paper.spawn
        paper.spawn = lambda *x: spawned.append(x) or True
        try:
            self.assertEqual(paper.kick(), [])  # Phil paused it, so nothing starts it again
            paper.resume(rid)
            self.assertEqual(spawned, [('run', rid)])
        finally:
            paper.spawn = old
            os.environ['AIWF_NOSPAWN'] = '1'
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        paper.cancel(rid)
        self.assertEqual(common.load_run(rid)['status'], 'CANCELLED')

    def test_account_needed_for_one_group_only(self):
        known = dict(id='site', name='站', hosts=['login.example.org'], auth='bearer')
        common.save_settings(dict(data_accounts=[known]))
        files = [FILES[0], dict(FILES[1], url='https://login.example.org/b.tif', account='site')]
        old, bound = downloader.account_state, []
        downloader.account_state = lambda x: dict(bound=bool(bound), stamp=len(bound), expires=None, expired=False, problem='')
        try:
            a = Agent(files=files)
            rid, _ = self.new(a)
            t = threading.Thread(target=paper.run, args=(rid, a), daemon=True)
            t.start()
            self.wait(lambda: common.load_run(rid)['status'] == 'PAUSED')
            s = common.load_run(rid)
            self.assertEqual((s['need'][0]['id'], s['steps']['data-aa']['status'], s['steps']['data-bb']['status']), ('site', 'done', 'pending'))
            bound.append(1)
            t.join(30)
            self.assertEqual(common.load_run(rid)['status'], 'WAITING_H2')
        finally:
            downloader.account_state = old
            common.save_settings(dict(data_accounts=[]))

    def test_revision_and_giving_it_up(self):
        rid, a = self.new()
        paper.run(rid, a)
        paper.approve(rid, 'H2')
        paper.revise(rid, '图 2 单位错误', 'experiment')
        self.assertEqual(self.steps(rid)['experiment'], 'pending')
        paper.cancel(rid)
        self.assertEqual(common.load_run(rid)['status'], 'ACCEPTED')
        self.assertEqual(self.steps(rid)['experiment'], 'done')
        paper.revise(rid, '图 2 单位错误', 'experiment')
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        paper.approve(rid, 'H2')
        self.assertTrue((common.ROOT / common.load_run(rid)['project'] / '11_Products' / (rid + '_v2')).is_dir())

    def test_takeover_of_a_former_run(self):
        f = tp.FakeAgent()
        rid = pipeline.new_run('R', '旧流程的研究问题')['id']
        pipeline.run(rid, f)
        pipeline.approve(rid, 'H1', '批准')
        f.skip['experiment'] = 99
        pipeline.run(rid, f)
        self.assertEqual(paper.takeover(rid), 'done')
        s = common.load_run(rid)
        self.assertEqual((s['flow'], s['steps']['data']['status'], s['steps']['method']['status']), ('paper', 'done', 'pending'))
        self.assertNotIn(rid, [r['id'] for r in common.list_runs()])
        self.assertIn(rid, [r['id'] for r in common.list_runs(True)])
        a = Agent()
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertFalse({'scan', 'plan', 'literature', 'sources', 'data'} & set(self.order(a)))
        self.assertIn('research_direction.md', a.prompts[('experiment', 'make')][0])
        self.assertTrue(any('brief.md' in x['path'] for x in json.loads((common.ROOT / s['project'] / f'08_Results/{rid}/candidate/manifest.json').read_text(encoding='utf-8'))['files']))
        self.assertIn('AI Paper', gitsync.record(common.load_run(rid)))

    def test_takeover_waits_for_the_last_step_and_survives_a_restart(self):
        rid = pipeline.new_run('R', '旧流程的研究问题')['id']
        f = tp.FakeAgent()
        pipeline.run(rid, f)
        pipeline.approve(rid, 'H1', '批准')
        f.skip['experiment'] = 99
        pipeline.run(rid, f)
        with common.edit_run(rid) as s:
            s.update(status='RUNNING', runner=dict(heartbeat=common.now()))

        class Off(Exception):
            pass

        def off(n):
            raise Off
        with self.assertRaises(Off):
            paper.takeover(rid, wait=off)
        self.assertTrue(common.load_run(rid)['pause'])
        self.assertEqual([m['id'] for m in paper_ui.handle(dict(cmd='state'))['moving']], [rid])
        spawned, old = [], paper.spawn
        paper.spawn = lambda *x: spawned.append(x) or True
        try:
            paper.kick()
        finally:
            paper.spawn = old
        self.assertIn(('takeover', rid), spawned)

        def done(n):
            with common.edit_run(rid) as s:
                s.update(status='PAUSED', runner={})
        self.assertEqual(paper.takeover(rid, wait=done), 'done')
        self.assertEqual((common.load_run(rid)['flow'], paper.moving()), ('paper', []))

    def test_takeover_keeps_a_finished_experiment(self):
        f = tp.FakeAgent()
        rid = pipeline.new_run('R', '旧流程的研究问题')['id']
        pipeline.run(rid, f)
        pipeline.approve(rid, 'H1', '批准')
        f.skip['analysis'] = 99
        pipeline.run(rid, f)
        self.assertEqual(paper.takeover(rid), 'done')
        a = Agent()
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertNotIn('method', self.order(a))
        self.assertIn('不要重跑', a.prompts[('experiment', 'make')][0])

    def test_window_shows_and_changes_a_paper(self):
        ui = paper_ui.handle
        rid, a = self.new(Agent(decisions=[dict(id='D1', question='许可？', options=[dict(id='A', text='先用'), dict(id='B', text='不用')], recommend='A')]), h1=False)
        s = ui(dict(cmd='state'))
        self.assertEqual((len(s['roles']), s['runs'][0]['todo'], s['roleViews']['R6']['auto']), (7, ['Phil 确认方案'], True))
        d = ui(dict(cmd='run', id=rid))
        self.assertEqual((d['decisions'][0]['id'], d['docs'][0]['title'], {c['id'] for c in d['redo']}), ('D1', '研究方案', {'plan', 'check_data', 'scan'}))
        self.assertEqual(d['redo'][0]['id'], 'plan')
        self.assertEqual(next(x for x in d['steps'] if x['id'] == 'literature')['waits'], ['Phil 确认方案'])
        ui(dict(cmd='approve', id=rid, gate='H1', note='', choices=dict(D1='A')))
        paper.run(rid, a)
        import fitz
        run = common.ROOT / common.load_run(rid)['project']
        figure = f'05_Images/{rid}/figures/f.png'
        with fitz.open() as doc:
            doc.new_page().insert_text((72, 72), 'x')
            doc.save(run / f'09_Documents/{rid}/manuscript/manuscript.pdf')
            doc[0].get_pixmap().save(run / figure)
        d = ui(dict(cmd='run', id=rid))
        where = {x['id']: [(f['name'], f['path'], f['ready']) for f in x['folders']] for x in d['steps']}
        self.assertTrue(all(where.values()))  # every step names a folder
        self.assertEqual(where['site'], [('网页和代码库', f'09_Documents/{rid}/publish', True)])
        self.assertEqual(where['H2'], [('验收成品', f'11_Products/{rid}', False)])
        self.assertIn(('原始数据', '01_Raw_Data'), [w[:2] for w in where['download']])
        self.assertIn(('处理后数据', f'02_Processed_Data/{rid}/aa', True), where['data-aa'])
        self.assertIn(('图表', f'05_Images/{rid}/figures', True), where['experiment'])
        self.assertEqual((d['pdf']['pages'], set(d['preview']), d['run']['status']), (1, {'website', 'github'}, 'WAITING_H2'))
        self.assertIn(figure, d['figures'])
        for q in (dict(path=d['pdf']['path'], page=0), dict(path=figure)):
            self.assertTrue(ui(dict(cmd='picture', id=rid, **q))['data'].startswith('data:image/png;base64,iVBOR'))
        outside = '/'.join(['..'] * 3 + ['00_Platform', 'x.png'])
        for bad in (outside, f'09_Documents/{rid}/manuscript/manuscript.md'):
            with self.assertRaises(ValueError):
                ui(dict(cmd='picture', id=rid, path=bad))
        ui(dict(cmd='rolePick', role='R4', key='role_provider', value='codex'))
        common.save_settings(dict(role_provider=dict(common.settings()['role_provider'], S05='claude')))
        with self.assertRaises(ValueError):
            ui(dict(cmd='rolePick', role='R6', key='role_cross', value='off'))
        ui(dict(cmd='rolesDefault'))
        self.assertEqual(common.settings()['role_provider'], {'S05': 'claude'})
        import studio
        common.save_settings(dict(role_provider=dict(S05='claude', R4='codex')))
        studio.handle(dict(cmd='rolesDefault'))
        self.assertEqual(common.settings()['role_provider'], {'R4': 'codex'})
        with self.assertRaisesRegex(ValueError, 'AI Paper'):
            studio.handle(dict(cmd='create', line='R', direction='研究一个问题'))

    def test_website_pages_use_the_plan(self):
        rid, a = self.new()
        s = common.load_run(rid)
        title, body = gitsync.merged(s)
        self.assertEqual(title, '覆盖度研究')
        self.assertIn('## 7 方案批准意见\n\n同意', body)
        self.assertIn('R2 文献研究员', gitsync.record(s))
        self.assertIn('/20 步', gitsync.progress(s))
        self.assertIn(rid, [r['id'] for _, _, rs in gitsync.research() for r in rs])

    def test_discussion_only_reads(self):
        rid, a = self.new(h1=False)
        paper.discuss(rid, '为什么？')
        self.assertEqual(paper.answer(rid, a), 'claude')
        m = common.load_run(rid)['discussion'][-1]
        self.assertEqual((m['text'], m['proposal']), ('结论。', '1. 改'))

    def test_dead_process_is_continued(self):
        rid, a = self.new()
        with common.edit_run(rid) as s:
            s.update(status='RUNNING', runner=dict(heartbeat='2020-01-01T00:00:00+00:00'))
            s['steps']['literature'].update(status='running', token='x', attempts=1)
        spawned, old = [], paper.spawn
        paper.spawn = lambda *x: spawned.append(x) or True
        try:
            paper.kick()
        finally:
            paper.spawn = old
        self.assertEqual(spawned, [('run', rid)])
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertIn('上次执行中断', a.prompts[('literature', 'make')][0])


class CommandLineTest(unittest.TestCase):
    """Without the window, on a computer that is not Phil's."""
    def call(self, *args):
        import io, contextlib
        class Out(io.StringIO):
            reconfigure = lambda self, **k: None
        with contextlib.redirect_stdout(Out()) as out:
            code = paper.main(list(args))
        return code, out.getvalue()

    def tearDown(self):
        common.save_settings(dict(language='zh', claude=True, codex=True, research_python=''))

    def test_first_start_and_both_decisions(self):
        old = cli.auth_status
        cli.auth_status = lambda p: (p == 'claude', '')
        try:
            text = self.call('setup', '--language', 'en', '--project', 'Hot days')[1]
        finally:
            cli.auth_status = old
        self.assertIn('Only one AI platform', text)
        self.assertEqual((common.settings()['language'], common.settings()['codex']), ('en', False))
        pid = next(p['id'] for p in common.projects()['R'] if p['name'] == 'Hot days')
        self.assertTrue((common.ROOT / pid / '01_Raw_Data').is_dir())
        a = Agent(decisions=[dict(id='D1', question='Which station?', options=[dict(id='A', text='North'), dict(id='B', text='South')], recommend='B', why='longer')])
        rid = paper.new_run('Did hot days increase?', pid)['id']
        self.assertEqual(paper.run(rid, a), 'WAITING_H1')
        text = self.call('show', rid)[1]
        self.assertTrue('D1: Which station?' in text and 'B) South   (recommended)' in text and f'00_Requirements/{rid}/plan.md' in text)
        self.assertEqual(self.call('approve', rid, 'H1')[0], 1)  # an open decision
        self.assertFalse(self.call('approve', rid, 'H1', '--choose', 'D1=B')[0])
        self.assertEqual(paper.run(rid, a), 'WAITING_H2')
        self.assertEqual({p for _, p, _ in a.calls}, {'claude'})  # one platform is enough
        self.assertTrue(all('# Language' in x for v in a.prompts.values() for x in v))
        self.assertIn('manuscript.pdf', self.call('show', rid)[1])
        self.assertFalse(self.call('approve', rid, 'H2')[0])
        s = common.load_run(rid)
        self.assertEqual((s['status'], s.get('publish')), ('ACCEPTED', None))

    def test_language_is_off_by_default(self):
        s = paper.new_run('植被覆盖与侵蚀')
        self.assertNotIn('# Language', '\n'.join(paper.header(s, paper.role_of('R1'), paper.paper())))

    def test_templates_match_the_steps(self):
        folder = HERE.parent / 'templates'
        for step in paper.paper()['steps']:
            if step['kind'] not in ('work', 'review'):
                continue
            files = list(folder.glob(f'[0-9][0-9]_{step["id"]}.md'))
            self.assertEqual(len(files), 1, step['id'])
            text = files[0].read_text(encoding='utf-8')
            self.assertFalse(re.search('[\u4e00-\u9fff]', text), step['id'])
            for o in step['outputs']:
                if '/site/zh/' not in o['path']:
                    self.assertIn(o['path'], text, step['id'])


class AutoTest(unittest.TestCase):
    def test_numbers(self):
        m = paper_auto.matches
        self.assertTrue(m('0.83', 0.8312) and m('−1.5%', -1.52) and m('1,234.6', 1234.56))
        self.assertFalse(m('0.84', 0.8312) or m('0.830', 0.8312))

    def test_bib(self):
        e = paper_auto.bib_entries('@article{a_1,\n title = {The {NSW} C-factor},\n year = 2014,\n doi = "10.1/x"\n}\n@misc{b, url={https://a.b}}')
        self.assertEqual((e['a_1']['title'], e['a_1']['doi'], e['b']['url']), ('The NSW C-factor', '10.1/x', 'https://a.b'))

    def test_parts(self):
        ok, bad = paper_auto.parts_of(dict(tasks=TASKS), 4)
        self.assertEqual((len(ok), bad), (2, []))
        self.assertEqual(paper_auto.parts_of(dict(tasks=TASKS[:1]), 4), ([], []))
        self.assertTrue(paper_auto.parts_of(dict(tasks=[TASKS[0], dict(TASKS[1], paths=['01_Raw_Data/a/x'])]), 4)[1])


if __name__ == '__main__':
    unittest.main()
