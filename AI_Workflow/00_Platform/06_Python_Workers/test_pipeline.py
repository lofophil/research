"""Offline tests for the AI Workflow 4 engine. A fake agent writes minimal well-formed artifacts.

Run:  C:\\ProgramData\\miniconda3\\python.exe -I -B 00_Platform/06_Python_Workers/test_pipeline.py"""
import os, sys, re, json, shutil, tempfile, zipfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
REAL_ROOT = HERE.parents[1]
TMP = Path(tempfile.mkdtemp(prefix='aiwf_test_'))
(TMP / '00_Platform/07_System_Configuration').mkdir(parents=True)
shutil.copy(REAL_ROOT / '00_Platform/07_System_Configuration/agents.json', TMP / '00_Platform/07_System_Configuration/agents.json')
(TMP / '06_AI_Paper/config').mkdir(parents=True)
shutil.copy(REAL_ROOT / '06_AI_Paper/config/paper.json', TMP / '06_AI_Paper/config/paper.json')
(TMP / '07_AI_App/config').mkdir(parents=True)
if (REAL_ROOT / '07_AI_App/config/app.json').is_file():  # the public research repository holds AI Paper only
    shutil.copy(REAL_ROOT / '07_AI_App/config/app.json', TMP / '07_AI_App/config/app.json')
(TMP / '08_AI_Course/config').mkdir(parents=True)
if (REAL_ROOT / '08_AI_Course/config/course.json').is_file():
    shutil.copy(REAL_ROOT / '08_AI_Course/config/course.json', TMP / '08_AI_Course/config/course.json')
os.environ['AIWF_ROOT'] = str(TMP)
os.environ['AIWF_NOSPAWN'] = '1'
os.environ['AIWF_NOSYNC'] = '1'
os.environ['AIWF_PUBLISH_DRYRUN'] = '1'
_cfg = TMP / '00_Platform/07_System_Configuration/agents.json'
_d = json.loads(_cfg.read_text(encoding='utf-8'))
for _p in _d['budget']['providers'].values():
    _p.update(calls_per_window=100000, calls_per_day=100000)  # tests share one ledger
_cfg.write_text(json.dumps(_d, ensure_ascii=False), encoding='utf-8')
sys.path.insert(0, str(HERE))

import common, checks, pipeline, agent_cli as cli  # noqa: E402

checks.MEDIA_BIN = TMP / 'no-ffprobe'
cli.toolbox = lambda: {'python': None}


def fake_file(path, kind, minimum, name_hint=''):
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind in ('md', 'text'):
        path.write_text('测试内容。' * ((minimum or 50) // 5 + 20) + os.urandom(4).hex(), encoding='utf-8')
    elif kind == 'json':
        path.write_text(json.dumps({k: ['x'] for k in ('title', 'product', 'acceptance', 'hypotheses', 'metrics',
                                                        'baselines', 'episodes', 'items', 'slug', 'site_files', 'repo_files')}), encoding='utf-8')
    elif kind == 'csv':
        path.write_text('a,b\n1,2\n', encoding='utf-8')
    elif kind == 'bib':
        path.write_text('\n'.join(f'@article{{k{i}, title={{T{i}}}, doi={{10.1/{i}}}}}' for i in range((minimum or 1) + 1)), encoding='utf-8')
    elif kind == 'docx':
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('word/document.xml', '<w:document/>')
    elif kind == 'pdf':
        path.write_bytes(b'%PDF-1.4\n' + b'0' * 2048)


DIR_FILES = {'*.py': ('a.py', b'print(1)\n'), '*.png': ('f.png', b'\x89PNG\r\n\x1a\n' + b'0' * 64),
             '*.mp4': ('c.mp4', b'\x00\x00\x00\x18ftypmp42' + b'0' * 64), '*.wav': ('n.wav', b'RIFF\x24\x00\x00\x00WAVEfmt ' + b'0' * 32),
             '*.srt': ('ep01.srt', '1\n00:00:00,000 --> 00:00:02,000\n你好\n'.encode()), '*.csproj': ('App.csproj', b'<Project/>'),
             'ep*.md': ('ep01.md', '剧本'.encode() * 50), 'ep*.json': ('ep01.json', b'{"shots":[]}'), '*.svg': ('w.svg', b'<svg/>'),
             '*.md': ('n1.md', '说明'.encode() * 50)}


def _zip_bytes():
    import io
    b = io.BytesIO()
    with zipfile.ZipFile(b, 'w') as z:
        z.writestr('App.exe', b'MZ' + b'0' * 64)
    return b.getvalue()


DIR_FILES['*.zip'] = ('App-1.0.0-win-x64.zip', _zip_bytes())


class FakeAgent:
    def __init__(self):
        self.calls, self.verdicts, self.limit_once, self.skip, self.diag, self.prompts, self.models, self.downloads = [], {}, set(), {}, {}, [], [], []

    def __call__(self, provider, prompt, cwd, network=False, timeout=0, log=None, model=None):
        self.models.append(model)
        m = re.findall(r'写到 10_Quality_Control/([^/]+)/(steps|verdicts|diagnosis)/(\w+)\.json', prompt)[-1]
        run, kind, step = m
        self.calls.append((('check:' if '# 复核 ' in prompt else 'diagnosis:' if kind == 'diagnosis' else '') + step, provider))
        self.prompts.append(prompt)
        if provider in self.limit_once:
            self.limit_once.discard(provider)
            raise cli.Limit('fake limit')
        if kind == 'diagnosis':
            out = Path(cwd) / '10_Quality_Control' / run / kind / f'{step}.json'
            out.parent.mkdir(parents=True, exist_ok=True)
            say = self.diag.get(step)
            out.write_text(json.dumps(dict(dict(root_cause='上游规格含糊', category='upstream', restart_step=None if isinstance(say, dict) else say,
                                                fix_instructions='补全规格后重做', needs_phil=False), **(say if isinstance(say, dict) else {}))), encoding='utf-8')
            return dict(text='diagnosed', seconds=0.1)
        block = prompt.split('## 必须产出')[1].split('#')[0] if '## 必须产出' in prompt else ''  # a check only writes its verdict
        for line in block.strip().splitlines():
            mm = re.match(r'- (\S+)（(\w+)(?:；(.*))?）', line.strip())
            if not mm:
                continue
            rel, k, extra = mm.group(1), mm.group(2), mm.group(3) or ''
            if self.skip.get(step, 0) > 0 and k != 'dir':
                continue
            target = Path(cwd) / rel
            nmin = int(re.search(r'至少 (\d+)', extra).group(1)) if '至少' in extra else 1
            if k == 'dir':
                pat = re.search(r'文件匹配 (\S+)', extra)
                pat = pat.group(1) if pat else '*'
                name, data = DIR_FILES.get(pat, ('item.txt', b'x' * 20))
                target.mkdir(parents=True, exist_ok=True)
                for i in range(nmin):
                    stem, dot, suf = name.partition('.')
                    (target / (f'{stem}{i}.{suf}' if i else name)).write_bytes(data + (os.urandom(4) if pat.endswith('.mp4') else b''))
            elif rel.endswith('.zip'):
                with zipfile.ZipFile(target, 'w') as z:
                    z.writestr('a.txt', 'x')
            elif rel.endswith('publish/manifest.json'):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(dict(slug='ndvi-study', title='NDVI study', title_en='NDVI study', title_zh='植被研究', summary_en='What we found.', summary_zh='主要发现。',
                                                  version='1.0.0', site_files=['index.html'],
                                                  repo_files=[f'04_Code/{run}', f'05_Images/{run}'])), encoding='utf-8')
            elif rel.endswith('data/downloads.json'):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(self.downloads.pop(0) if self.downloads else dict(files=[], accounts=[], manual=[], note='测试不下载')), encoding='utf-8')
            elif rel.endswith('launch/posts.json'):
                target.parent.mkdir(parents=True, exist_ok=True)
                vid = dict(youtube=f'07_Videos/{run}/episodes/c.mp4', short=f'07_Videos/{run}/shorts/c.mp4')
                one = dict(videos=vid, youtube=dict(title='第一集', description='简介'), x=dict(text='短'), facebook=dict(text='fb'),
                           instagram=dict(caption='ig'), tiktok=dict(caption='tt'))
                target.write_text(json.dumps(dict(items=[dict(one, key='ep01'), dict(one, key='ep02')])), encoding='utf-8')
            else:
                fake_file(target, k, nmin)
        if self.skip.get(step, 0) > 0:
            self.skip[step] -= 1
        out = Path(cwd) / '10_Quality_Control' / run / kind / f'{step}.json'
        out.parent.mkdir(parents=True, exist_ok=True)
        if kind == 'verdicts':
            seq = self.verdicts.get(self.calls[-1][0], [])
            v = seq.pop(0) if seq else ('pass', [])
            out.write_text(json.dumps(dict(verdict=v[0], score=8, summary='ok', issues=v[1], rework=None)), encoding='utf-8')
        else:
            out.write_text(json.dumps(dict(status='done', summary=f'{step} 完成', outputs=[], commands=[], open_issues=[])), encoding='utf-8')
        return dict(text='done', seconds=0.1)


class EngineTest(unittest.TestCase):
    def go(self, line, agent=None, direction='测试一个研究问题与产品目标'):
        agent = agent or FakeAgent()
        s = pipeline.new_run(line, direction)
        return s['id'], agent

    def test_registry(self):
        common.validate_registry()
        reg = common.registry()
        self.assertEqual(len(reg['roles']), 41)
        for k in common.LINES:
            steps = common.expand(k)
            self.assertEqual([x['gate'] for x in steps if x['kind'] == 'gate'], ['H1', 'H2'])

    def test_full_research_run_with_rework(self):
        rid, agent = self.go('R')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H1')
        s = common.load_run(rid)
        self.assertEqual(s['steps']['brief']['status'], 'done')
        self.assertEqual(s['steps']['direction']['status'], 'done')
        pipeline.approve(rid, 'H1', '方向可以')
        agent.verdicts['peer_review'] = [('revise', [dict(severity='major', step='manuscript', detail='讨论部分缺少局限性')])]
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        s = common.load_run(rid)
        self.assertEqual(s['rounds']['peer_review'], 1)
        steps_run = [c[0] for c in agent.calls]
        self.assertEqual(steps_run.count('manuscript'), 2)
        made = self.providers(agent, 'manuscript')
        self.assertEqual(made, ['claude', 'claude'])  # the paper stays with Claude Code
        self.assertEqual(steps_run.count('peer_review'), 2)
        self.assertNotEqual(s['steps']['reproduce']['provider'], s['steps']['experiment']['provider'])
        self.assertEqual({s['steps'][x]['provider'] for x in ('citations', 'peer_review', 'acceptance')}, {'claude'})
        pipeline.approve(rid, 'H2', '通过')
        s = common.load_run(rid)
        self.assertEqual(s['status'], 'ACCEPTED')
        product = common.ROOT / s['project'] / '11_Products' / rid
        self.assertTrue((product / 'ACCEPTED.json').is_file())
        self.assertTrue((product / f'09_Documents/{rid}/manuscript/manuscript.pdf').is_file())

    def test_limit_switches_provider(self):
        rid, agent = self.go('S')
        agent.limit_once.add('claude')
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')  # the brief waits for Claude, never moves to Codex
        self.assertEqual(agent.calls, [('brief', 'claude')])
        real = agent.__class__.__call__

        def limited_after_brief(provider, prompt, cwd, **kw):
            if '本步骤：架构设计' in prompt and provider == 'claude':
                raise cli.Limit('fake limit')
            return real(agent, provider, prompt, cwd, **kw)
        pipeline.resume(rid)
        self.assertEqual(pipeline.run(rid, limited_after_brief), 'WAITING_H1')
        pipeline.approve(rid, 'H1')
        self.assertEqual(pipeline.run(rid, limited_after_brief), 'WAITING_H2')
        s = common.load_run(rid)
        self.assertEqual(s['steps']['architecture']['provider'], 'codex')
        self.assertIn('claude', s['limited'])
        self.assertIn(('check:architecture', 'claude'), agent.calls)  # work that moved to Codex is checked by Claude Code

    def start(self, line):
        rid, agent = self.go(line)
        pipeline.run(rid, agent)
        pipeline.approve(rid, 'H1')
        return rid, agent

    def providers(self, agent, step):
        return [p for s, p in agent.calls if s == step]

    def test_failed_step_is_fixed_by_other_platform(self):
        rid, agent = self.start('S')
        agent.skip['architecture'] = 1
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'architecture'), ['claude', 'codex'])
        self.assertTrue(any('你是交叉校正者' in p for p in agent.prompts))
        self.assertFalse(any(s.startswith('diagnosis') for s, _ in agent.calls))

    def test_reviewer_never_reviews_its_own_platform(self):
        rid, agent = self.start('S')
        agent.verdicts['test'] = [('revise', [dict(severity='major', step='develop', detail='导出失败')])]
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        maker = None
        for step, provider in agent.calls:
            if step == 'develop':
                maker = provider
            elif step in ('test', 'code_review'):
                self.assertNotEqual(provider, maker)
        self.assertEqual(self.providers(agent, 'develop'), ['codex', 'claude'])
        self.assertEqual(self.providers(agent, 'test'), ['claude', 'codex'])

    def test_two_failures_trigger_cross_diagnosis_and_restart(self):
        rid, agent = self.start('S')
        agent.skip['develop'] = 2
        agent.diag['develop'] = 'architecture'
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'develop')[:2], ['codex', 'claude'])
        self.assertEqual(self.providers(agent, 'diagnosis:develop'), ['codex'])  # other than the last attempt
        arch = self.providers(agent, 'architecture')
        self.assertEqual(len(arch), 2)
        self.assertNotEqual(arch[0], arch[1])

    def test_unfixable_step_blocks_for_phil_then_resumes(self):
        rid, agent = self.start('S')
        agent.skip['architecture'] = 2
        self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')
        self.assertIn('C04', common.load_run(rid)['error'])
        pipeline.resume(rid)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')

    def blocked(self, step='architecture', line='S'):
        rid, agent = self.start(line)
        agent.skip[step] = 2
        self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')
        return rid, agent

    def test_phil_answers_and_the_run_goes_on(self):
        import studio
        rid, agent = self.blocked()
        with self.assertRaises(ValueError):
            pipeline.decide(rid, ' ')
        seen = len(agent.prompts)
        self.assertEqual(studio.handle(dict(cmd='decide', id=rid, note='选 A，先内部使用'))['status'], 'QUEUED')
        with self.assertRaises(ValueError):
            pipeline.decide(rid, '第二次点击')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        read, redo = agent.prompts[seen], agent.prompts[seen + 1]
        self.assertTrue('Phil 已经答复' in read and '选 A，先内部使用' in read)
        self.assertIn('Phil 的原话：选 A，先内部使用', redo)
        self.assertIn('C04 的安排：补全规格后重做', redo)
        self.assertEqual([c[0] for c in agent.calls[seen:seen + 2]], ['diagnosis:architecture', 'architecture'])
        s = common.load_run(rid)
        self.assertNotIn('answer', s)
        self.assertEqual([(d['action'], d['note']) for d in s['decisions'] if d['action'] == 'answer'], [('answer', '选 A，先内部使用')])
        self.assertIn('决定', '\n'.join(pipeline.decisions_text(s)))
        self.assertNotIn('Phil 已经答复', agent.prompts[-1])

    def test_answer_that_concerns_an_earlier_step(self):
        rid, agent = self.blocked('experiment', 'R')
        n = len(agent.calls)
        agent.diag['experiment'] = 'protocol'
        pipeline.decide(rid, '不用融合产品，改协议')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual([c[0] for c in agent.calls[n:n + 2]], ['diagnosis:experiment', 'protocol'])
        self.assertIn('不用融合产品，改协议', agent.prompts[n + 1])

    def test_unclear_answer_leads_to_one_more_question(self):
        rid, agent = self.blocked()
        agent.diag['architecture'] = dict(needs_phil=True, phil_question='你说的 A 是哪一个？')
        pipeline.decide(rid, '选 A')
        self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')
        self.assertIn('你说的 A 是哪一个？', common.load_run(rid)['error'])
        agent.diag.clear()
        pipeline.decide(rid, '第一个')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')

    def test_answer_is_kept_when_the_quota_is_used_up(self):
        rid, agent = self.blocked()
        common.save_settings(dict(switch=False))
        self.addCleanup(common.save_settings, dict(switch=True))
        pipeline.decide(rid, '选 B')
        agent.limit_once = {'claude', 'codex'}
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        s = common.load_run(rid)
        self.assertEqual((s['answer'], s['waiting_for']), ('选 B', 'quota'))
        agent.limit_once.clear()
        with common.edit_run(rid) as s:
            s['resume_at'] = '2020-01-01T00:00:00+00:00'
        pipeline.kick()
        n = len(agent.calls)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(agent.calls[n][0], 'diagnosis:architecture')

    def test_going_on_with_issues_keeps_the_note(self):
        rid, agent = self.blocked()
        pipeline.accept_issues(rid, '缺的图以后再补')
        self.assertEqual(common.load_run(rid)['decisions'][-1]['note'], '缺的图以后再补')

    def test_role_changed_while_it_is_working(self):
        import studio
        self.picks()
        rid, agent = self.start('S')
        done = []

        def invoke(provider, prompt, cwd, **kw):
            if '（architecture）' in prompt and '# 本步骤' in prompt and not done:
                s = common.load_run(rid)
                done.append((s['acting']['role'], s['acting']['provider'], provider))
                other = cli.peer(provider)
                studio.handle(dict(cmd='rolePick', role='S01', key='role_provider', value=other))  # not the one at work
                self.assertNotIn('swap', common.load_run(rid))
                studio.handle(dict(cmd='rolePick', role='S02', key='role_provider', value=provider))  # the one at work already
                self.assertNotIn('swap', common.load_run(rid))
                self.assertIn('马上', studio.handle(dict(cmd='rolePick', role='S02', key='role_provider', value=other))['message'])
                self.assertTrue(common.load_run(rid)['swap'])
                raise cli.Swapped()
            return agent(provider, prompt, cwd, **kw)
        self.assertEqual(pipeline.run(rid, invoke), 'WAITING_H2')
        self.assertEqual(done[0][:2], ('S02', done[0][2]))
        self.assertEqual(self.providers(agent, 'architecture')[0], cli.peer(done[0][2]))
        self.assertIn('Phil 中途更换了本角色的模型', next(p for p in agent.prompts if '# 本步骤' in p and '（architecture）' in p))
        s = common.load_run(rid)
        self.assertFalse({'swap', 'acting'} & set(s))
        self.assertEqual(s['steps']['architecture']['attempts'], 1)

    def test_role_changed_while_waiting_for_the_old_platform(self):
        import studio
        self.picks({'S02': 'codex'}, {'S02': 'off'})
        rid, agent = self.start('S')
        agent.limit_once = {'codex'}
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        self.assertTrue(common.load_run(rid)['resume_at'])
        self.assertIn('继续', studio.handle(dict(cmd='rolePick', role='S02', key='role_provider', value='claude'))['message'])
        s = common.load_run(rid)
        self.assertEqual((s['status'], s.get('resume_at')), ('QUEUED', None))
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'architecture')[-1], 'claude')

    def test_choice_counts_more_than_a_planned_correction(self):
        import studio
        self.picks()
        rid, agent = self.start('S')
        with common.edit_run(rid) as s:
            s['steps']['architecture'].update(cross_to='codex', cross_from='claude')
        plan = lambda: next(x for x in studio.detail(rid)['steps'] if x['id'] == 'architecture')['plan']
        self.assertEqual(plan(), dict(provider='codex', model=None))
        studio.handle(dict(cmd='rolePick', role='S02', key='role_provider', value='claude:sonnet'))
        self.assertEqual(plan(), dict(provider='claude', model='sonnet'))
        with common.edit_run(rid) as s:  # left by an engine that did not know the choice
            s['steps']['architecture'].update(cross_to='codex', cross_from='claude')
        studio.handle(dict(cmd='rolePick', role='S02', key='role_cross', value='off'))
        self.assertNotIn('cross_to', common.load_run(rid)['steps']['architecture'])
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'architecture'), ['claude'])

    def test_a_replaced_agent_is_really_stopped(self):
        import time
        keep = cli.auth_status, cli.pick, cli.command, cli.STOP_POLL, cli._env
        cli.auth_status, cli.STOP_POLL, cli._env = lambda p: (True, ''), 0.1, lambda: dict(os.environ)
        cli.pick = lambda p, m=None: dict(exe='x', model='m', effort='e')
        mark = common.ROOT / 'proj' / 'late.txt'
        mark.parent.mkdir(parents=True, exist_ok=True)
        child = f"import time; time.sleep(4); open({str(mark)!r}, 'w').write('x')"
        cli.command = lambda *a: [sys.executable, '-I', '-c', f'import subprocess, sys; sys.stdin.read(); subprocess.run([sys.executable, "-I", "-c", {child!r}])']
        try:
            t = time.monotonic()
            with self.assertRaises(cli.Swapped):
                cli.invoke('claude', '任务', mark.parent, stop=lambda: time.monotonic() - t > 1)
            self.assertLess(time.monotonic() - t, 3.5)
            time.sleep(max(0, 5 - (time.monotonic() - t)))
            self.assertFalse(mark.exists())  # its own child processes are gone too
        finally:
            cli.auth_status, cli.pick, cli.command, cli.STOP_POLL, cli._env = keep

    def test_cross_fix_waits_when_other_platform_disabled(self):
        rid, agent = self.start('S')
        agent.skip['architecture'] = 1
        common.save_settings(dict(codex=False))
        try:
            self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
            self.assertIn('交叉修改', common.load_run(rid)['error'])
        finally:
            common.save_settings(dict(codex=True))
        self.assertEqual(pipeline.run(rid, agent) if pipeline.resume(rid) else None, 'WAITING_H2')

    def test_run_call_budget_pauses(self):
        rid, agent = self.start('R')
        with common.edit_run(rid) as s:
            s['usage']['calls'] = 90
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        self.assertIn('预算', common.load_run(rid)['error'])

    def test_h2_reject_restarts_from_step(self):
        rid, agent = self.go('E')
        pipeline.run(rid, agent)
        pipeline.approve(rid, 'H1')
        pipeline.run(rid, agent)
        n = len(agent.calls)
        pipeline.reject(rid, 'H2', '第一集节奏太快', restart='edit')
        s = common.load_run(rid)
        self.assertEqual(s['order'][s['cursor']], 'edit')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(agent.calls[n][0], 'edit')
        self.assertIn('H1', common.load_run(rid)['gates'])

    def test_blocker_after_rounds_then_continue_with_issues(self):
        rid, agent = self.go('S')
        pipeline.run(rid, agent)
        pipeline.approve(rid, 'H1')
        bad = ('revise', [dict(severity='blocker', step='develop', detail='启动即崩溃')])
        agent.verdicts['code_review'] = [bad] * 12
        self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')
        agent.verdicts['code_review'] = []
        pipeline.accept_issues(rid)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertTrue(any(i['step'] == 'code_review' for i in common.load_run(rid)['open_issues']))

    def test_pause_and_tamper_detection(self):
        rid, agent = self.go('R')
        with common.edit_run(rid) as s:
            s['pause'] = True
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        pipeline.resume(rid)
        pipeline.run(rid, agent)
        pipeline.approve(rid, 'H1')
        pipeline.run(rid, agent)
        s = common.load_run(rid)
        pdf = common.ROOT / s['project'] / f'09_Documents/{rid}/manuscript/manuscript.pdf'
        pdf.write_bytes(b'%PDF-1.4\n' + b'1' * 4096)
        with self.assertRaises(ValueError):
            pipeline.approve(rid, 'H2')

    def test_phil_notes_reach_every_later_step(self):
        rid, agent = self.go('R')
        pipeline.run(rid, agent)
        pipeline.reject(rid, 'H1', '基准改用V310', restart='brief')
        n = len(agent.prompts)
        pipeline.run(rid, agent)
        self.assertEqual([c[0] for c in agent.calls[n:]], ['brief', 'direction'])
        self.assertTrue(all('基准改用V310' in p for p in agent.prompts[n:]))
        n = len(agent.prompts)
        pipeline.approve(rid, 'H1', '期刊选ISPRS')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertTrue(all('基准改用V310' in p and '期刊选ISPRS' in p for p in agent.prompts[n:]))
        with self.assertRaises(ValueError):
            pipeline.reject(rid, 'H2', '长' * 4001)  # never cut silently
        self.assertEqual(common.load_run(rid)['status'], 'WAITING_H2')

    def test_brief_and_direction_stay_with_claude(self):
        rid, agent = self.go('R')
        if True:
            agent.skip['direction'] = 1
            self.assertEqual(pipeline.run(rid, agent), 'WAITING_H1')
            for start in ('brief', 'direction'):
                pipeline.reject(rid, 'H1', '更精简一些', restart=start)
                self.assertIn('更精简一些', common.load_run(rid)['feedback'][start][-1]['text'])
                self.assertEqual(pipeline.run(rid, agent), 'WAITING_H1')
            self.assertEqual({p for _, p in agent.calls}, {'claude'})
            self.assertEqual(self.providers(agent, 'direction').count('claude'), 4)
            self.assertFalse(any('你是交叉校正者' in p for p in agent.prompts))
            self.assertIn('这是修改稿', agent.prompts[-1])
            agent.skip['direction'] = 2
            pipeline.reject(rid, 'H1', '再改', restart='direction')
            self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')
            self.assertEqual({p for _, p in agent.calls}, {'claude'})  # no cross diagnosis either

    def test_run_paused_before_4_2_continues_with_claude(self):
        rid, agent = self.go('R')
        pipeline.run(rid, agent)
        pipeline.reject(rid, 'H1', '更精简一些')
        with common.edit_run(rid) as s:  # what 4.1 left behind after Codex failed the rewrite
            s.update(status='PAUSED')
            s['steps']['brief'].update(attempts=1, cross_to='claude', cross_from='codex')
        agent.calls.clear()
        agent.skip['brief'] = 1
        pipeline.resume(rid)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H1')
        self.assertEqual(agent.calls, [('brief', 'claude'), ('brief', 'claude'), ('direction', 'claude')])

    SOLO = dict(R=['brief', 'direction', 'literature', 'protocol', 'manuscript'], S=['brief', 'positioning', 'prd'],
                E=['brief', 'positioning', 'syllabus', 'research', 'scripts'])

    def test_named_modules_never_reach_codex_and_codex_work_is_checked(self):
        for line, solo in self.SOLO.items():
            steps = common.expand(line)
            self.assertEqual([x['id'] for x in steps if x.get('solo')], solo)
            rid, agent = self.start(line)
            for x in steps:  # every review sends everything it may back once
                if x['kind'] == 'review':
                    agent.verdicts[x['id']] = [('revise', [dict(severity='major', step=y, detail='改') for y in x['rework']])]
            self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
            made, open_codex = {}, set()
            by_id = {x['id']: x for x in steps}
            for (name, provider), prompt in zip(agent.calls, agent.prompts):
                sid = name.split(':')[-1]
                if name.startswith('check:'):
                    self.assertEqual(provider, 'claude')
                    open_codex.discard(sid)
                elif by_id[sid]['kind'] == 'review':
                    if provider == 'codex':  # neither judges Codex work nor a Claude-only module
                        self.assertFalse({x for x in by_id[sid]['reviews'] if made[x] == 'codex'})
                        self.assertFalse(by_id[by_id[sid]['reviews'][0]].get('solo'))
                        scope = prompt.split('## 被审查的产物')[1].split('## ')[0]
                        self.assertFalse([x for x in solo if f'（{x}）' in scope])
                    else:
                        open_codex -= set(by_id[sid]['reviews'])
                else:
                    if sid in solo:
                        self.assertEqual(provider, 'claude', (line, sid))
                    made[sid] = provider
                    (open_codex.add if provider == 'codex' else open_codex.discard)(sid)
            self.assertEqual(open_codex, set(), line)  # nothing by Codex reaches H2 unchecked
            self.assertIn(('check:metrics', 'claude'), agent.calls)

    def test_check_finding_is_corrected_by_claude(self):
        rid, agent = self.start('R')
        agent.verdicts['check:metrics'] = [('revise', [dict(severity='major', step='metrics', detail='口径缺失')])]
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual([c for c in agent.calls if 'metrics' in c[0]], [('metrics', 'codex'), ('check:metrics', 'claude'), ('metrics', 'claude')])
        self.assertTrue(any('口径缺失' in p and '你是交叉校正者' in p for p in agent.prompts))

    def test_check_waits_for_claude_without_repeating_codex(self):
        rid, agent = self.start('R')
        blocked = [True]

        def invoke(provider, prompt, cwd, **kw):
            if '# 复核 Codex 的产物' in prompt and blocked:
                blocked.clear()
                raise cli.Limit('fake limit')
            return agent(provider, prompt, cwd, **kw)
        self.assertEqual(pipeline.run(rid, invoke), 'PAUSED')
        pipeline.resume(rid)
        self.assertEqual(pipeline.run(rid, invoke), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'metrics'), ['codex'])
        rec = common.load_run(rid)['steps']['metrics']
        self.assertEqual((rec['status'], rec['check']['verdict']), ('done', 'pass'))
        self.assertNotIn('unchecked', rec)

    def test_blocked_paper_review_is_diagnosed_by_claude(self):
        rid, agent = self.start('R')
        agent.verdicts['peer_review'] = [('revise', [dict(severity='blocker', step='manuscript', detail='结论无依据')])] * 3
        agent.diag['peer_review'] = 'manuscript'
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertEqual(self.providers(agent, 'diagnosis:peer_review'), ['claude'])
        self.assertEqual(set(self.providers(agent, 'manuscript')), {'claude'})

    def picks(self, provider=None, cross=None):
        common.save_settings(dict(role_provider=provider or {}, role_cross=cross or {}))
        self.addCleanup(common.save_settings, dict(role_provider={}, role_cross={}))

    def test_model_choice_per_role(self):
        self.picks({'R01': 'codex:gpt-x', 'R03': 'claude:sonnet', 'R07': 'codex'})
        rid, agent = self.start('R')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        got = {(n, p, m) for (n, p), m in zip(agent.calls, agent.models)}
        self.assertLessEqual({('direction', 'codex', 'gpt-x'), ('check:direction', 'claude', None), ('data', 'claude', 'sonnet'),
                              ('brief', 'claude', None), ('experiment', 'codex', None), ('citations', 'codex', None)}, got)
        cited = next(p for (n, _), p in zip(agent.calls, agent.prompts) if n == 'citations')
        self.assertIn('（manuscript）', cited.split('## 被审查的产物')[1].split('## ')[0])  # a reviewer Phil chose sees everything

    def test_choice_during_a_run_applies_to_the_next_step(self):
        rid, agent = self.start('S')

        def invoke(provider, prompt, cwd, **kw):
            if '本步骤：架构设计' in prompt:
                common.save_settings(dict(role_provider={'S03': 'codex'}, role_cross={'S03': 'off'}))
            return agent(provider, prompt, cwd, **kw)
        self.picks()
        self.assertEqual(pipeline.run(rid, invoke), 'WAITING_H2')
        self.assertEqual([c for c in agent.calls if 'ux' in c[0]], [('ux', 'codex')])  # Phil switched the check off

    def test_random_choices_are_always_respected(self):
        import random
        rnd = random.Random(7)
        reg = common.registry()
        names = [x['id'] for x in reg['roles'] if x['executor'] != 'local']
        self.picks()
        for n in range(12):
            line = common.LINES[n % 3] if isinstance(common.LINES, (list, tuple)) else list(common.LINES)[n % 3]
            st = dict(role_provider={x: rnd.choice(['claude', 'codex', 'claude:sonnet', 'codex:gpt-x']) for x in names if rnd.random() < .5},
                      role_cross={x: rnd.choice(common.CROSS) for x in names if rnd.random() < .5})
            common.save_settings(st)
            steps = common.expand(line)
            by_id, known = {x['id']: x for x in steps}, common.roles()
            rid, agent = self.start(line)
            for x in steps:
                if x['kind'] == 'review' and rnd.random() < .6:
                    agent.verdicts[x['id']] = [('revise', [dict(severity='major', step=y, detail='改') for y in rnd.sample(x['rework'], min(2, len(x['rework'])))])]
                if x['kind'] == 'work' and rnd.random() < .2:
                    agent.verdicts['check:' + x['id']] = [('revise', [dict(severity='major', step=x['id'], detail='改')])]
            self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2', (line, st))
            made, due, first = {}, set(), set()
            full = common.settings()
            for (name, provider), model in zip(agent.calls, agent.models):
                sid = name.split(':')[-1]
                step = by_id[sid]
                want, wanted_model = common.role_choice(full, known['C02' if name.startswith('check:') else 'C04' if name.startswith('diagnosis:') else step['role']])
                if want == provider:
                    self.assertEqual(model, wanted_model)
                else:
                    self.assertIsNone(model)
                if name.startswith('diagnosis:'):
                    continue
                if name.startswith('check:'):
                    self.assertNotEqual(provider, made[sid])
                    due.discard(sid)
                elif step['kind'] == 'review':
                    if want:
                        self.assertEqual(provider, want)
                    due -= {x for x in step['reviews'] if made.get(x) != provider}
                else:
                    if sid not in first:
                        self.assertEqual(provider, want or known[step['role']]['executor'])
                        first.add(sid)
                    policy = common.cross_policy(full, known[step['role']], provider)
                    if step.get('solo'):  # a role chosen for Codex may still be corrected by Claude after its check
                        self.assertEqual(provider, step['solo'])
                    made[sid] = provider
                    (due.add if policy == 'check' else due.discard)(sid)
            self.assertEqual(due, set(), (line, st))  # everything that must be checked was checked by the other platform

    def test_chosen_model_is_never_replaced(self):
        old = cli.select
        cli.select = lambda p, refresh=False: dict(exe='x', version='9', model='best', effort='xhigh', levels=[], catalog=[dict(model='gpt-a', name='A', levels=['low', 'high'])])
        try:
            self.assertEqual(cli.pick('codex')['model'], 'best')
            self.assertEqual((cli.pick('codex', 'gpt-a')['model'], cli.pick('codex', 'gpt-a')['effort']), ('gpt-a', 'high'))
            self.assertEqual(cli.pick('claude', 'sonnet')['model'], 'sonnet')
            with self.assertRaises(cli.ServiceError):
                cli.pick('codex', 'gpt-gone')
        finally:
            cli.select = old

    def test_workbench_saves_a_choice(self):
        import studio
        self.picks()
        ok = lambda **q: studio.handle(dict(cmd='rolePick', **q))
        ok(role='R03', key='role_provider', value='claude:sonnet')
        ok(role='R03', key='role_cross', value='check')
        self.assertEqual(common.settings()['role_provider'], {'R03': 'claude:sonnet'})
        for bad in (dict(role='R03', key='role_provider', value='claude:nope'), dict(role='C00', key='role_provider', value='claude'),
                    dict(role='R03', key='claude', value='')):
            with self.assertRaises(ValueError):
                ok(**bad)
        ok(role='R03', key='role_provider', value='')
        self.assertEqual(common.settings()['role_provider'], {})
        view = pipeline.role_views(common.registry(), common.settings())
        self.assertEqual((view['R01']['cross'], view['R03']['cross'], view['S02']['cross'], view['R07']['default'], view['R08']['default']),
                         ('off', 'check', 'fix', 'claude', None))
        self.assertNotIn('C00', view)

    def test_reset_time_is_read_from_both_platforms(self):
        from datetime import datetime, timezone, timedelta
        at = datetime(2026, 12, 20, 14, 5, tzinfo=timezone(timedelta(hours=11)))
        for text, want in [("You've hit your 5-hour limit · resets 6pm (Australia/Sydney)", '2026-12-20T18:00'),
                           ("You've hit your 5-hour limit · resets 3am (Australia/Sydney)", '2026-12-21T03:00'),
                           ("You've hit your weekly limit · resets Dec 24, 5pm (Australia/Sydney)", '2026-12-24T17:00'),
                           ("You've hit your weekly limit · resets Jan 2 at 5:30pm (Australia/Sydney)", '2027-01-02T17:30'),
                           ('5-hour limit reached ∙ resets 2pm', '2026-12-20T14:00'),
                           ("You've hit your usage limit. Upgrade to Pro (https://x), visit https://y to purchase more credits or try again at Dec 20th, 2026 3:15 PM.", '2026-12-20T15:15'),
                           ("You've hit your usage limit. Upgrade to Pro or try again at 11:47 PM.", '2026-12-20T23:47'),
                           ("You've hit your usage limit. Try again in 2 days 3 hours 5 minutes.", '2026-12-22T17:10')]:
            self.assertEqual(cli.reset_time(text, at).isoformat()[:16], want, text)
            self.assertIsInstance(cli.classify('claude', 1, text), cli.Limit, text)
        self.assertIsNone(cli.reset_time("You've hit your usage limit.", at))
        self.assertNotIsInstance(cli.classify('codex', 1, '429 rate limit reached for requests'), cli.Limit)

    def test_quota_pause_continues_by_itself(self):
        from datetime import datetime, timedelta
        rid, agent = self.go('R')
        soon = datetime.now().astimezone() + timedelta(hours=1)
        hit = [soon, None]

        def invoke(provider, prompt, cwd, **kw):
            if hit:
                raise cli.Limit('额度用尽', hit.pop(0))
            return agent(provider, prompt, cwd, **kw)

        def later():
            with common.edit_run(rid) as s:
                s['resume_at'] = (datetime.now().astimezone() - timedelta(seconds=1)).isoformat(timespec='seconds')
        self.assertEqual(pipeline.run(rid, invoke), 'PAUSED')
        s = common.load_run(rid)
        self.assertEqual(s['resume_at'], (soon + timedelta(minutes=2)).isoformat(timespec='seconds'))
        self.assertIn('自动继续', s['error'])
        pipeline.kick()
        self.assertEqual(common.load_run(rid)['status'], 'PAUSED')  # not before the time
        naps = []
        self.assertEqual(pipeline.wait_for_quota(rid, lambda sec: (naps.append(sec), later())), 'QUEUED')
        self.assertEqual(len(naps), 2)
        self.assertEqual(pipeline.run(rid, invoke), 'PAUSED')  # second time without a stated time: retry later
        self.assertIn('自动重试', common.load_run(rid)['error'])
        later()
        pipeline.kick()
        self.assertEqual(pipeline.run(rid, invoke), 'WAITING_H1')
        self.assertNotIn('resume_at', common.load_run(rid))

    def test_only_quota_pauses_continue_by_themselves(self):
        rid, agent = self.go('R')

        def login(provider, prompt, cwd, **kw):
            raise cli.ServiceError(provider, 'auth', '登录失效')
        self.assertEqual(pipeline.run(rid, login), 'PAUSED')
        self.assertNotIn('resume_at', common.load_run(rid))
        pipeline.resume(rid)

        def stopped(provider, prompt, cwd, **kw):  # Phil asks for a pause while the quota runs out
            with common.edit_run(rid) as s:
                s['pause'] = True
            raise cli.Limit('额度用尽')
        self.assertEqual(pipeline.run(rid, stopped), 'PAUSED')
        s = common.load_run(rid)
        self.assertNotIn('resume_at', s)
        self.assertFalse(s['pause'])
        pipeline.resume(rid)
        agent.limit_once.add('claude')
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        self.assertIn('resume_at', common.load_run(rid))
        pipeline.pause(rid)  # "取消自动继续"
        self.assertNotIn('resume_at', common.load_run(rid))
        self.assertEqual(pipeline.wait_for_quota(rid, self.fail), 'PAUSED')

    def test_planned_cap_knows_when_calls_leave_the_window(self):
        from datetime import datetime, timedelta
        reg = common.registry()
        reg['budget']['providers']['codex'] = dict(calls_per_window=2, calls_per_day=100)
        old, base = pipeline.usage_entries, datetime.now().astimezone()
        pipeline.usage_entries = lambda hours=None: [dict(provider='codex', time=(base - timedelta(hours=h)).isoformat()) for h in (4, 3, 1)]
        try:
            with self.assertRaises(cli.Limit) as e:
                pipeline.budget_gate(dict(line='R', usage={}), 'codex', reg)
            self.assertAlmostEqual((e.exception.resets - base).total_seconds(), 2 * 3600, delta=2)
        finally:
            pipeline.usage_entries = old

    def test_length_limit(self):
        f = TMP / 'long.md'
        f.write_text('字' * 50, encoding='utf-8')
        self.assertEqual(checks.check_file(f, dict(kind='md', max=50)), [])
        self.assertIn('过长', checks.check_file(f, dict(kind='md', max=49))[0])

    def test_references_are_copied_and_shown_to_every_step(self):
        src = TMP / 'elsewhere' / '任务书.md'
        src.parent.mkdir(exist_ok=True)
        src.write_text('基准用 V310', encoding='utf-8')
        bad = src.with_name('key.txt')
        bad.write_text('ghp_' + 'a' * 30, encoding='utf-8')
        rid, agent = self.go('R')
        with self.assertRaises(ValueError):
            pipeline.add_references(rid, [str(src), str(bad)])
        self.assertNotIn('references', common.load_run(rid))
        self.assertEqual(pipeline.add_references(rid, [str(src)]), 1)
        self.assertEqual(pipeline.add_references(rid, [str(src)]), 0)
        rel = common.load_run(rid)['references'][0]['path']
        self.assertEqual((common.ROOT / common.load_run(rid)['project'] / rel).read_text(encoding='utf-8'), '基准用 V310')
        pipeline.run(rid, agent)
        self.assertTrue(all(rel in p for p in agent.prompts))

    def test_strongest_model_choice(self):
        cat = [dict(slug='tiny', priority=1, visibility='list', description='Fast and affordable agentic coding model.'),
               dict(slug='hidden', priority=2, visibility='hide', description='Our most capable model.'),
               dict(slug='new', priority=3, visibility='list', description='Our most capable and intuitive model.'),
               dict(slug='old', priority=4, visibility='list', description='Previous generation model for complex coding.')]
        self.assertEqual(cli.strongest(cat)['slug'], 'new')
        self.assertEqual(cli.strongest(cat[3:])['slug'], 'old')
        self.assertGreater(cli.version_key('codex-cli 0.179.0'), cli.version_key('codex-cli 0.179.0-alpha.5.1'))
        self.assertGreater(cli.version_key('2.1.354 (Claude Code)'), cli.version_key('2.1.88 (Claude Code)'))
        self.assertEqual(cli.classify('codex', 1, "The 'x' model is not supported when using Codex").category, 'model')

    def test_each_start_looks_up_the_model_again(self):
        rid, agent = self.go('R')
        asked, old = [], (cli.select, cli.invoke)

        def select(p, refresh=False):
            asked.append((p, refresh))
            return dict(exe='x', version='9', model='best-' + p, effort='xhigh')
        cli.select, cli.invoke = select, lambda *a, stop=None, **k: agent(*a, **k)
        try:
            self.assertEqual(pipeline.run(rid), 'WAITING_H1')
            self.assertEqual(asked, [('claude', True), ('codex', True)])
            self.assertEqual(common.load_run(rid)['models']['codex']['model'], 'best-codex')
            pipeline.reject(rid, 'H1', '重写')
            pipeline.run(rid)
            self.assertEqual(len(asked), 4)

            def missing(p, refresh=False):
                raise cli.ServiceError(p, 'model', '找不到')
            cli.select = missing
            pipeline.reject(rid, 'H1', '重写')
            self.assertEqual(pipeline.run(rid), 'PAUSED')
        finally:
            cli.select, cli.invoke = old

    def test_discussion_at_h1(self):
        rid, agent = self.go('R')
        with self.assertRaises(ValueError):
            pipeline.ask(rid, '还没到 H1')
        pipeline.run(rid, agent)
        before = common.load_run(rid)
        seen = []

        def reply(text):
            def f(provider, prompt, cwd, read=None, **kw):
                seen.append((provider, prompt, read))
                if isinstance(text, Exception):
                    raise text
                return dict(text=text, seconds=1.0)
            return f
        pipeline.ask(rid, '为什么用NDVI？', 'codex')
        with self.assertRaises(ValueError):
            pipeline.ask(rid, '第二个问题')  # one at a time
        self.assertEqual(pipeline.answer(rid, reply('应改用V310。\n\n**修改意见清单**\n1. 改基准')), 'codex')
        self.assertEqual(pipeline.answer(rid, reply('重复')), 'nothing-to-answer')
        s = common.load_run(rid)
        self.assertEqual([m['by'] for m in s['discussion']], ['phil', 'codex'])
        self.assertEqual((s['discussion'][1]['text'], s['discussion'][1]['proposal']), ('应改用V310。', '1. 改基准'))
        self.assertTrue(seen[0][2])  # read-only mode requested
        self.assertIn(f'00_Requirements/{rid}/brief.md', seen[0][1])
        self.assertEqual((s['status'], s['cursor'], s['steps']['brief']), (before['status'], before['cursor'], before['steps']['brief']))
        self.assertEqual(s['usage']['calls'], before['usage']['calls'] + 1)
        pipeline.ask(rid, '再问一次', 'claude')
        self.assertEqual(pipeline.answer(rid, reply(cli.Limit('额度用尽'))), 'error')  # visible, not stuck, no silent switch
        self.assertIn('应改用V310', seen[-1][1])
        s = common.load_run(rid)
        self.assertNotIn('talk', s)
        self.assertIn('额度用尽', s['discussion'][-1]['text'])

    def test_discussion_is_read_only(self):
        for net in (False, True):
            use = dict(exe='x', model='m', effort='high')
            c = cli.command('claude', TMP, net, use, read=TMP)
            for flag in ('--tools', '--allowedTools'):
                self.assertFalse({'Write', 'Edit', 'Bash'} & {x.split('(')[0] for x in c[c.index(flag) + 1].split(',')})
            self.assertNotIn('acceptEdits', c)
            x = cli.command('codex', TMP, net, use, read=TMP)
            self.assertEqual(x[x.index('--sandbox') + 1], 'read-only')
        self.assertIn('workspace-write', cli.command('codex', TMP, True, use))
        self.assertIn('acceptEdits', cli.command('claude', TMP, True, use))

    def test_studio_state(self):
        import studio
        rid, agent = self.go('R')
        st = studio.handle({'cmd': 'state'})
        self.assertIn('lines', st)
        self.assertTrue(any(r['id'] == rid for r in st['runs']))
        d = studio.handle({'cmd': 'run', 'id': rid})
        self.assertEqual(d['run']['id'], rid)


if __name__ == '__main__':
    try:
        unittest.main(verbosity=2)
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
