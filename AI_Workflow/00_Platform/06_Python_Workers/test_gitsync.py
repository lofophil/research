"""Offline tests for the GitHub and website mirror: a small in-memory Git server replaces the network."""
import sys, json, base64, unittest, re
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pipeline import common, pipeline, FakeAgent
import os, publisher, keys, gitsync

REPO, SITE, COURSE = 'phil/research', 'ozatlas/ozatlas.github.io', 'lofophil/course'
BRIEF = '''# 立项书：甲研究

## 1 核心问题

旧问题说法

## 2 目标

1. 目标

## 3 主要内容与边界

- **数据甲**：使用公开的月度覆盖度产品，时间从二〇一六年开始，覆盖全州范围。
- **独有内容**：另外保留三个完整流域作为独立测试区域，不参与任何建模。

## 4 验收标准

- AC1：给出误差表。

## 5 需要 Phil 决定的事

1. 无
'''
DIRECTION = '''# 研究方向书：甲研究方向

## 1 核心问题

**主问题**：哪些数据能延续？<script>alert(1)</script> [坏链接](javascript:alert(1)) 联系 someone@example.com

## 2 研究目标

1. 筛选

## 3 研究内容

- **数据甲**：使用公开的月度覆盖度产品，时间从二〇一六年开始，覆盖全州范围。

| a | b |
|---|---|
| 1 | 2 |

## 4 关键假设与创新点

假设

## 5 主要风险与需要 Phil 决定的事

风险
'''


class Git:
    """Blobs, trees, commits and one branch per repository, close enough to GitHub's Git data API."""
    def __init__(self):
        self.repos, self.log, self.fail, self.n = {}, [], None, 0
        for r in (REPO, SITE, COURSE):
            self.repos[r] = dict(blobs={}, trees={'t0': {}}, commits={'c0': 't0'}, head='c0', authors=[])
        self.put(REPO, 'README.md', b'# research')
        self.put(SITE, 'index.html', b'home')
        self.put(COURSE, 'README.md', b'# course')

    def put(self, repo, path, data):
        g = self.repos[repo]
        tree = dict(self.tree(repo))
        g['blobs'][gitsync.blob_sha(data)] = data
        tree.pop(path, None) if data is None else tree.__setitem__(path, gitsync.blob_sha(data))
        self.commit(g, tree)

    def drop(self, repo, path):
        g = self.repos[repo]
        self.commit(g, {k: v for k, v in self.tree(repo).items() if k != path})

    def commit(self, g, tree):
        self.n += 1
        g['trees'][f't{self.n}'], g['commits'][f'c{self.n}'], g['head'] = tree, f't{self.n}', f'c{self.n}'

    def tree(self, repo):
        g = self.repos[repo]
        return g['trees'][g['commits'][g['head']]]

    def file(self, repo, path):
        return self.repos[repo]['blobs'][self.tree(repo)[path]]

    def __call__(self, method, url, body, data, headers):
        ok = lambda o: (200, json.dumps(o).encode())
        self.log.append((method, url, headers))
        repo = '/'.join(url.split('/repos/')[1].split('/')[:2])
        if repo not in self.repos:
            return 404, b'{"message":"Not Found"}'
        rest, g = url.split(repo, 1)[1], self.repos[repo]
        if self.fail and self.fail in url and method != 'GET':
            return 422, b'{"message":"nope"}'
        if rest == '':
            return ok(dict(default_branch='main', permissions=dict(push=True)))
        if g.get('empty') and method == 'PUT' and rest == '/contents/README.md':
            g['empty'] = False
            self.put(repo, 'README.md', base64.b64decode(body['content']))
            return ok({})
        if g.get('empty'):
            return 409, b'{"message":"Git Repository is empty."}'
        if rest.startswith('/git/ref/heads/'):
            return ok(dict(object=dict(sha=g['head'])))
        if method == 'GET' and rest.startswith('/git/commits/'):
            return ok(dict(tree=dict(sha=g['commits'][rest.split('/')[-1]])))
        if method == 'GET' and rest.startswith('/git/trees/'):
            t = g['trees'][rest.split('/')[-1].split('?')[0]]
            return ok(dict(truncated=False, tree=[dict(path=p, sha=s, type='blob', size=len(g['blobs'][s])) for p, s in t.items()]))
        if method == 'GET' and rest.startswith('/git/blobs/'):
            return ok(dict(content=base64.b64encode(g['blobs'][rest.split('/')[-1]]).decode()))
        if rest == '/git/blobs':
            raw = base64.b64decode(body['content'])
            g['blobs'][gitsync.blob_sha(raw)] = raw
            return ok(dict(sha=gitsync.blob_sha(raw)))
        if rest == '/git/trees':
            t = dict(g['trees'][body['base_tree']])
            for x in body['tree']:
                if 'content' in x:
                    raw = x['content'].encode()
                    g['blobs'][gitsync.blob_sha(raw)] = raw
                    t[x['path']] = gitsync.blob_sha(raw)
                elif x['sha'] is None:
                    del t[x['path']]
                else:
                    t[x['path']] = x['sha']
            self.n += 1
            g['trees'][f't{self.n}'] = t
            return ok(dict(sha=f't{self.n}'))
        if rest == '/git/commits':
            self.n += 1
            assert body['parents'] == [g['head']]
            g['commits'][f'c{self.n}'] = body['tree']
            g['authors'].append(body['author'])
            return ok(dict(sha=f'c{self.n}'))
        if rest.startswith('/git/refs/heads/') and method == 'PATCH':
            assert body['force'] is False
            g['head'] = body['sha']
            return ok({})
        raise AssertionError(url)


class GitSyncTest(unittest.TestCase):
    def setUp(self):
        for s in common.list_runs():
            common.run_path(s['id']).unlink()
        gitsync.STATUS.unlink(missing_ok=True)
        gitsync.APP_STATUS.unlink(missing_ok=True)
        gitsync.COURSE_STATUS.unlink(missing_ok=True)
        for f in gitsync.EN.glob('*.json'):
            f.unlink()
        self.calls, self.reply = [], self.good
        import agent_cli
        agent_cli.invoke = lambda *a, **k: (self.calls.append((a, k)), dict(text=self.reply(a[1]), seconds=1, usage={}))[1]
        self.git = publisher.TRANSPORT = Git()
        keys.secret, keys.bound = (lambda s: 'test-key-' + s), (lambda s: True)
        common.save_settings(dict(research_repo=REPO, github_sync=True, software_sync=True, course_sync=True))
        (common.ROOT / 'Readme.md').write_text('说明', encoding='utf-8')
        s = self.run_ = pipeline.new_run('R', '同步测试')
        self.base = common.ROOT / s['project']
        for name, text in (('brief', BRIEF), ('research_direction', DIRECTION)):
            self.write(f'00_Requirements/{s["id"]}/{name}.md', text)
        self.write(f'04_Code/{s["id"]}/exp/a.py', 'print(1)\n')
        self.write(f'04_Code/{s["id"]}/exp/big.csv', '1,2\n')
        for n in ('region_nsw.png', 'chart.png'):
            self.write(f'05_Images/{s["id"]}/figures/{n}', b'\x89PNG\0' + n.encode())
        for private in ('01_Raw_Data', '02_Processed_Data', '08_Results', '09_Documents', '12_Logs'):
            self.write(f'{private}/{s["id"]}/private.md', 'PRIVATE')
        with common.edit_run(s['id']) as r:
            r.update(status='WAITING_H1', decisions=[dict(gate='H1', action='reject', note='请改问题\n第二行', time=common.now())])
            r['steps']['analysis']['status'] = 'done'
        self.p = 'projects/' + s['project'].split('/')[1] + '/'

    @staticmethod
    def good(prompt):
        """A stand-in translator: every run of Chinese becomes a word, structure and links stay."""
        src = prompt.split('<<<SOURCE\n')[1].split('\nSOURCE>>>')[0]
        return re.sub(r'[\u3000-\u303f\uff00-\uffef]', ' ', re.sub(r'[\u4e00-\u9fff]+', 'word', src))

    def page(self, lang='en'):
        path = ('' if lang == 'en' else 'zh/') + 'research/' + self.p.split('/')[1].lower().replace('_', '-') + '/index.html'
        return self.git.file(SITE, path).decode() if path in self.git.tree(SITE) else None

    def test_both_languages_in_one_commit_without_help(self):
        out = gitsync.sync()
        self.assertEqual((out['error'], out['notes']), (None, []))
        self.assertEqual([len(self.git.repos[r]['authors']) for r in (REPO, SITE)], [1, 1])
        self.assertIsNotNone(self.page('zh'))
        self.assertIn('lang="en-AU"', self.page())
        self.assertNotRegex(re.sub(r'>中文<', '', self.page()), r'[\u4e00-\u9fff]')
        self.assertNotIn('<script>alert', self.page())
        gitsync.sync()
        self.assertEqual(len(self.calls), 1)  # nothing changed, no new call
        self.assertEqual(self.calls[0][1]['read'], gitsync.EN)  # read-only

    def published(self, line, **more):
        """An accepted run whose website page is online."""
        s = pipeline.new_run(line, '一个已经发布的成品')
        slug = 'item-' + line.lower()
        card = dict(title_en='Good <b>item</b>', title_zh='好成品', summary_en='It helps.', summary_zh='有用。', version='1.2.0')
        prefix = common.registry()['publishing']['site_paths'][line] + slug + '/'
        with common.edit_run(s['id']) as r:
            r.update(status='ACCEPTED', publish=dict(channels=dict(website=dict(state='SUBMITTED', prefix=prefix, card=card, files=[], finished=common.now()), **more)))
        return s['id']

    def test_published_products_join_the_lists(self):
        script = common.registry()['publishing']['sync']['list_script']
        both = lambda: (gitsync.sync_software(), gitsync.sync_course(), gitsync.sync())[2]
        both()
        self.assertIn('var tools = []', self.git.file(SITE, script).decode())
        self.assertNotIn('courses/index.html', self.git.tree(SITE))
        rid = self.published('R')
        self.published('S', release=dict(state='ONLINE', download='https://github.com/x/y.zip'))
        self.published('E')
        hidden = pipeline.new_run('S', '没有发布的软件')
        with common.edit_run(hidden['id']) as r:
            r['status'] = 'ACCEPTED'
        out = both()
        self.assertIsNone(out['error'])
        read = lambda path: self.git.file(SITE, path).decode()
        for path, title in (('research/index.html', 'Good &lt;b&gt;item'), ('zh/research/index.html', '好成品')):
            self.assertIn('href="item-r/index.html"', read(path))
            self.assertIn(title, read(path))
        for path, title in (('courses/index.html', 'Good &lt;b&gt;item'), ('zh/courses/index.html', '好成品')):
            self.assertIn(title, read(path))
        js = read(script)
        self.assertEqual(js.count('"id":'), 1)
        self.assertIn('https://github.com/x/y.zip', js)
        self.assertNotIn('courses', js)
        self.assertNotIn('<b>item', read('courses/index.html'))
        with common.edit_run(rid) as r:  # while it is being corrected the public version stays listed
            r.update(status='RUNNING', revisions=[dict(publish=r.pop('publish'), before={})])
        both()
        self.assertIn('好成品', read('zh/research/index.html'))

    def test_videos_and_categories_of_courses(self):
        posts = lambda *x: dict(state='ONLINE', posts=[dict(key=k, title=t, when='2026-12-28T01:40:03Z', seen=True, **u) for k, t, u in x])
        rid = self.published('E', youtube=posts(('ep01', 'One </script><b> | Ep 1', dict(url='https://www.youtube.com/watch?v=abcdefghij1'))), shorts=posts(('ep01', 'Short "one"', {}), ('ep02', 'Twice', {})))
        entry = lambda t, v, kind, when: f'<entry><yt:videoId>{v}</yt:videoId><title>{t}</title><link rel="alternate" href="https://www.youtube.com/{kind}{v}"/><published>{when}</published></entry>'
        feed = '<feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">' + entry('Short "one"', 'oldoldoldol', 'shorts/', '2026-01-01T00:00:00+00:00') + entry('Short "one"', 'watchwatch1', 'watch?v=', '2026-12-28T01:40:41+00:00') + '%s</feed>'
        news, old, channel = [''], publisher.TRANSPORT, publisher.youtube.channel
        publisher.youtube.channel = lambda: dict(id='UC1', title='PL&RS')
        publisher.TRANSPORT = lambda method, url, *a: (200, (feed % news[0]).encode()) if 'feeds/videos.xml' in url else old(method, url, *a)
        read = lambda path: json.loads(self.git.file(SITE, path).decode().split('id="course-data">')[1].split('</script>')[0])
        try:
            gitsync.sync_software()
            self.assertNotIn('courses/index.html', self.git.tree(SITE))  # software has nothing to do with courses
            gitsync.push_courses()
            c, = read('courses/index.html')
            self.assertEqual([(v['kind'], v['id']) for v in c['videos']], [('full', 'abcdefghij1')])  # the Shorts are not in the feed yet
            self.assertEqual(c['videos'][0]['title'], 'One </script><b> | Ep 1')
            news[0] = entry('Short "one"', 'shortshort1', 'shorts/', '2026-12-28T01:40:41+00:00') + entry('Twice', 'twicetwice1', 'shorts/', '2026-12-28T01:41:00+00:00') + entry('Twice', 'twicetwice2', 'shorts/', '2026-12-28T01:42:00+00:00')
            gitsync.sync_lists(wait=0)
            c, = read('zh/courses/index.html')
            self.assertEqual([(v['kind'], v['id']) for v in c['videos']], [('full', 'abcdefghij1'), ('short', 'shortshort1')])  # two of the same name: no guess
            project = common.load_run(rid)['project']
            self.assertEqual(c['category_name'], common.registry()['publishing']['course']['categories'].get(project, {}).get('zh') or next(p['name'] for p in common.projects()['E'] if p['id'] == project))
            self.assertEqual(gitsync.category(dict(project='03_Education/05_AI')), ('ai', dict(en='AI workflows', zh='AI 工作流')))
            self.assertEqual(gitsync.category(dict(project='03_Education/06_New_Topic'))[0::1], ('new-topic', dict(en='New Topic', zh='06_New_Topic')))
            ask, known = gitsync.projects, common.registry()['publishing']['course']['categories']
            gitsync.projects = lambda: dict(E=[dict(id='03_Education/05_AI', name='a'), dict(id='03_Education/09_AI', name='b'), dict(id=project, name='c')])
            try:
                self.assertEqual((gitsync.category(dict(project='03_Education/05_AI'))[0], gitsync.category(dict(project='03_Education/09_AI'))[0]), ('ai', '09-ai'))  # two projects never share a category
            finally:
                gitsync.projects = ask
            with common.edit_run(rid) as s:  # a project without a name in the settings gets the one that the AI wrote
                s['project'] = '03_Education/11_Maps'
                s['publish']['channels']['website']['card'].update(category_en='Map making', category_zh='地图制作')
            gitsync.push_courses()
            self.assertEqual([read(p)[0]['category_name'] for p in ('courses/index.html', 'zh/courses/index.html')], ['Map making', '地图制作'])
        finally:
            publisher.TRANSPORT, publisher.youtube.channel = old, channel

    def test_each_update_leaves_the_other_alone(self):
        pub = common.registry()['publishing']
        script, state = pub['sync']['list_script'], pub['sync']['site_path'] + gitsync.STATE
        # the record of the time before the split names the Tools list too
        self.git.put(SITE, script, b'old list')
        self.git.put(SITE, state, json.dumps(dict(files={script: gitsync.blob_sha(b'old list')})).encode())
        self.git.put(SITE, 'tools/index.html', b'by hand')
        self.published('S')
        self.assertIsNone(gitsync.sync()['error'])  # research first: the list stays as it is
        self.assertEqual(self.git.file(SITE, script), b'old list')
        self.assertIsNone(common.read_json(gitsync.APP_STATUS))
        research, repo = {k: v for k, v in self.git.tree(SITE).items() if 'research/' in k}, self.git.repos[REPO]['head']
        out = gitsync.sync_software()
        self.assertEqual((out['error'], out['site']['skipped'], out['site']['changed']), (None, [], 1))
        self.assertIn(b'item-s', self.git.file(SITE, script))
        self.assertEqual({k: v for k, v in self.git.tree(SITE).items() if 'research/' in k}, research)
        self.assertEqual((self.git.repos[REPO]['head'], self.git.file(SITE, 'tools/index.html')), (repo, b'by hand'))
        listed = self.git.file(SITE, script)
        self.write(f'00_Requirements/{self.run_["id"]}/research_direction.md', DIRECTION + '\n新的一段\n')
        self.assertIsNone(gitsync.sync()['error'])
        self.assertEqual(self.git.file(SITE, script), listed)
        head = self.git.repos[SITE]['head']
        gitsync.sync_software()
        self.assertEqual(self.git.repos[SITE]['head'], head)  # nothing new, no commit
        files = gitsync.build_repo()
        self.assertFalse([p for p in files if '02_Software' in p or '07_AI_App' in p or 'AI_App' in p or '08_AI_Course' in p])

    def test_repository_tells_others_how_to_use_it(self):
        home = common.ROOT / '06_AI_Paper'
        for rel in ('LICENSE', 'GETTING_STARTED.md', 'requirements.txt', 'templates/README.md', 'app/AI_Paper.ico', 'app/AI_Paper.exe', 'runs/x.json'):
            (home / rel).parent.mkdir(parents=True, exist_ok=True)
            (home / rel).write_text('x', encoding='utf-8')
        files = gitsync.build_repo()
        (home / 'runs/x.json').unlink()
        (home / 'LICENSE').unlink()  # the other tests share this folder
        for rel in ('GETTING_STARTED.md', 'requirements.txt', 'templates/README.md', 'app/AI_Paper.ico'):
            self.assertIn('AI_Workflow/06_AI_Paper/' + rel, files)
        self.assertFalse([p for p in files if p.endswith('.exe') or '/runs/' in p])
        page = files['README.md'].decode()
        for link in re.findall(r'\]\((AI_Workflow/06_AI_Paper/[^)]+)\)', page):
            self.assertIn(link, files)
        self.assertIn('GETTING_STARTED.md', page)
        self.assertIn('LICENSE', files)

    @unittest.skipUnless((common.ROOT / '08_AI_Course/config/course.json').is_file(), 'this copy holds AI Paper only')
    def test_the_daily_update_asks_whether_the_videos_went_out(self):
        rid = self.published('E')
        asked, old = [], (publisher.due, publisher.refresh, publisher.find_shorts)
        publisher.due, publisher.refresh, publisher.find_shorts = lambda s: ['shorts'], lambda r, every=50: asked.append(r) or dict(shorts='ONLINE'), lambda r: 0
        try:
            gitsync.sync_course(wait=0)
        finally:
            publisher.due, publisher.refresh, publisher.find_shorts = old
        self.assertEqual(asked, [rid])

    def test_course_repository(self):
        home = common.ROOT / '08_AI_Course'
        for rel, text in (('README.md', '# AI Course'), ('engine/course.py', 'print(1)'), ('skills/README.md', '来源'), ('skills/other.md', 'PRIVATE'), ('studio/model.py', 'PRIVATE'), ('runs/x.json', 'PRIVATE'), ('config/studio.json', '{}')):
            (home / rel).parent.mkdir(parents=True, exist_ok=True)
            (home / rel).write_text(text, encoding='utf-8')
        self.git.put(COURSE, 'courses/item-e/README.md', b'published at H2')
        self.published('E')
        gitsync.sync_software()
        # a list page that was put there by hand and is equal is taken over and can be updated later
        self.git.put(SITE, 'courses/index.html', gitsync.build_courses()['courses/index.html'])
        tools = self.git.file(SITE, common.registry()['publishing']['sync']['list_script'])
        out = gitsync.sync_course()
        others = [self.git.repos[r]['head'] for r in (REPO, SITE)]
        self.assertEqual((out['site']['skipped'], self.git.file(SITE, common.registry()['publishing']['sync']['list_script'])), ([], tools))
        self.assertIn('zh/courses/index.html', self.git.tree(SITE))
        self.assertEqual((out['error'], out['repo']['skipped']), (None, []))
        tree = self.git.tree(COURSE)
        self.assertTrue({'README.md', 'workflow/README.md', 'workflow/engine/course.py', 'workflow/skills/README.md', 'workflow/config/course.json', 'workflow/config/studio.json'} <= set(tree))
        self.assertFalse(any(b'PRIVATE' in self.git.file(COURSE, k) for k in tree))
        self.assertEqual(self.git.file(COURSE, 'courses/item-e/README.md'), b'published at H2')
        self.assertIn('https://ozatlas.github.io/courses/item-e/', self.git.file(COURSE, 'README.md').decode())
        head = self.git.repos[COURSE]['head']
        gitsync.sync_course()
        self.assertEqual((self.git.repos[COURSE]['head'], [self.git.repos[r]['head'] for r in (REPO, SITE)]), (head, others))
        self.git.repos[COURSE] = dict(blobs={}, trees={'t0': {}}, commits={'c0': 't0'}, head='c0', authors=[], empty=True)  # made without a README
        self.assertIsNone(gitsync.sync_course()['error'])
        self.assertIn(b'## Courses', self.git.file(COURSE, 'README.md'))
        self.assertIn('workflow/engine/course.py', self.git.tree(COURSE))
        del self.git.repos[COURSE]  # Phil has not made it yet
        with common.edit_run(next(s['id'] for s, _ in gitsync.products('E'))) as r:
            r['publish']['channels']['website']['card']['title_en'] = 'A better title'
        gitsync.sync_software()
        self.assertNotIn(b'A better title', self.git.file(SITE, 'courses/index.html'))
        out = gitsync.sync_course()
        self.assertIn(b'A better title', self.git.file(SITE, 'courses/index.html'))  # one failing does not stop the other
        self.assertIn('请先新建这个库', out['error'])
        self.assertTrue(out['last_ok'])

    def test_the_right_to_write_is_really_asked_for(self):
        real, answer = self.git, {}

        def git(method, url, body, data, headers):
            if method == 'POST' and url.endswith('/git/blobs') and body == {}:
                return answer['status'], json.dumps(dict(message=answer['text'])).encode()
            return real(method, url, body, data, headers)
        publisher.TRANSPORT = git
        for status, text, right in ((422, 'Validation Failed', True), (409, 'Git Repository is empty.', True), (403, 'Resource not accessible by personal access token', False)):
            answer.update(status=status, text=text)
            self.assertEqual(publisher.writable(COURSE), right)
        with self.assertRaisesRegex(ValueError, 'lofophil/course.*Repository access'):
            publisher.call('github', 'POST', publisher.gh(COURSE + '/git/blobs'), {})

    def test_each_update_has_its_own_switch_and_time(self):
        started, old = [], gitsync.trigger
        gitsync.trigger = lambda part: started.append(part) or True
        try:
            self.assertEqual(gitsync.kick(), ['paper', 'app', 'course'])
            gitsync.sync()
            gitsync.sync_course()
            self.assertEqual((gitsync.due('paper'), gitsync.due('app'), gitsync.due('course'), gitsync.kick()), (False, True, False, ['app']))
            common.save_settings(dict(software_sync=False))
            self.assertEqual((gitsync.kick(), gitsync.ready('paper'), gitsync.view('app')['on'], gitsync.view()['on']), ([], True, False, True))
        finally:
            gitsync.trigger = old

    def test_without_quota_the_old_english_page_stays_and_catches_up(self):
        import agent_cli
        gitsync.sync()
        self.write(f'00_Requirements/{self.run_["id"]}/research_direction.md', DIRECTION.replace('筛选', '筛选 2027 年数据'))
        back = datetime.now().astimezone() + timedelta(hours=2)

        def limited(prompt):
            raise agent_cli.Limit('额度用尽', back)
        self.reply = limited
        out = gitsync.sync()
        self.assertIn('2027', self.page('zh'))
        self.assertIn('an update is pending', self.page())
        self.assertEqual(datetime.fromisoformat(out['again']).replace(microsecond=0), (back + timedelta(minutes=2)).replace(microsecond=0))
        self.assertTrue(out['notes'])
        self.reply, slept, gitsync.time.sleep = self.good, [], lambda s: slept.append(s)
        out = gitsync.run()
        self.assertIn('2027', self.page())
        self.assertNotIn('an update is pending', self.page())
        self.assertEqual(out['notes'], [])

    def test_translation_check(self):
        zh = '## 1 甲\n\n用反射率（[说明](https://a.org/x?b=1)）。共 1200 个，阈值 0.5。见[甲](https://doi.org/10.1/a(b))的方法'
        en = '## 1 A\n\nUses reflectance ([notes](https://a.org/x?b=1)). In total 1,200, threshold 0.5. See the method of [A](https://doi.org/10.1/a(b))'
        self.assertEqual(gitsync.faults(zh, en), [])
        for old, new in (('0.5', '0.6'), ('x?b=1', 'x?b=2'), ('## 1 A', 'A'), ('Uses', '使用')):
            self.assertTrue(gitsync.faults(zh, en.replace(old, new)), new)

    def test_a_wrong_translation_is_not_published(self):
        slept, gitsync.time.sleep = [], lambda s: slept.append(s)
        self.reply = lambda p: self.good(p).replace('- **', '- 9999 **')
        out = gitsync.run()
        self.assertIsNone(self.page())
        self.assertIn('多出数字 9999', out['notes'][0])
        self.assertEqual(len(self.calls), 3)  # then it stops until the text changes
        gitsync.sync()
        self.assertEqual(len(self.calls), 3)

    def write(self, rel, data):
        f = self.base / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data if isinstance(data, bytes) else data.encode())

    def test_only_the_listed_content_is_uploaded(self):
        out = gitsync.sync()
        self.assertIsNone(out['error'])
        files = self.git.tree(REPO)
        rid = self.run_['id']
        mine = {k for k in files if k.startswith('projects/')}
        self.assertEqual(mine, {self.p + 'README.md', f'{self.p}records/{rid}.md', f'{self.p}code/{rid}/exp/a.py', self.p + 'figures/region_nsw.png'})
        self.assertIn('AI_Workflow/Readme.md', files)
        self.assertTrue(all(k.startswith(('projects/', 'AI_Workflow/')) or k in ('README.md', gitsync.STATE) for k in files))
        self.assertFalse(any(b'PRIVATE' in self.git.file(REPO, k) for k in files))
        self.assertIn('请改问题\n第二行', self.git.file(REPO, f'{self.p}records/{rid}.md').decode())
        self.assertEqual(self.git.file(REPO, self.p + 'figures/region_nsw.png')[:4], b'\x89PNG')
        self.assertEqual(self.git.repos[REPO]['authors'][0]['email'], 'phil@users.noreply.github.com')

    def test_two_documents_become_one_without_repeats(self):
        title, body = gitsync.merged(common.load_run(self.run_['id']))
        self.assertEqual(title, '甲研究方向')
        self.assertEqual(body.count('**数据甲**'), 1)
        self.assertIn('**独有内容**', body)
        self.assertIn('AC1', body)
        self.assertNotIn('@example.com', body)
        self.write(f'00_Requirements/{self.run_["id"]}/brief.md', '# 立项书：乙\n\n没有编号的正文')
        self.assertIn('没有编号的正文', gitsync.merged(common.load_run(self.run_['id']))[1])

    def test_website_pages_are_safe_and_nothing_else_changes(self):
        gitsync.sync()
        files = self.git.tree(SITE)
        self.assertEqual(self.git.file(SITE, 'index.html'), b'home')
        self.assertTrue(all(k in ('index.html', 'assets/js/aiwf.js') or k.startswith(('zh/research/', 'research/')) for k in files))
        page = next(self.git.file(SITE, k).decode() for k in files if re.search(r'zh/research/.+/index.html', k))
        self.assertNotIn('<script>alert', page)
        self.assertNotIn('href="javascript:', page)
        self.assertIn('<table class="data">', page)
        for _, url, h in self.git.log:
            self.assertEqual(h['Authorization'], 'Bearer test-key-' + ('research' if REPO in url else 'github'))

    def test_no_change_no_commit_and_later_changes_are_small(self):
        gitsync.sync()
        head = self.git.repos[REPO]['head']
        out = gitsync.sync()
        self.assertEqual((self.git.repos[REPO]['head'], out['repo']['changed']), (head, 0))
        self.write(f'04_Code/{self.run_["id"]}/exp/a.py', 'print(2)\n')
        self.assertEqual(gitsync.sync()['repo']['changed'], 1)
        (self.base / f'04_Code/{self.run_["id"]}/exp/a.py').unlink()
        self.assertEqual(gitsync.sync()['repo']['removed'], 1)

    def test_edits_and_deletions_on_github_are_respected(self):
        gitsync.sync()
        rec, code = f'{self.p}records/{self.run_["id"]}.md', f'{self.p}code/{self.run_["id"]}/exp/a.py'
        self.git.put(REPO, self.p + 'README.md', b'edited by hand')
        self.git.drop(REPO, code)
        self.write(f'04_Code/{self.run_["id"]}/exp/a.py', 'print(3)\n')
        with common.edit_run(self.run_['id']) as r:
            r['decisions'].append(dict(gate='H1', action='approve', note='同意', time=common.now()))
        for _ in range(2):
            out = gitsync.sync()
            self.assertEqual(len(out['repo']['skipped']), 2)
        self.assertEqual(self.git.file(REPO, self.p + 'README.md'), b'edited by hand')
        self.assertNotIn(code, self.git.tree(REPO))
        self.assertIn('同意', self.git.file(REPO, rec).decode())

    def test_a_key_stops_everything_before_upload(self):
        for bad in ('ghp_' + 'a' * 36, 'test-key-research'):
            self.write(f'04_Code/{self.run_["id"]}/exp/a.py', f'k = "{bad}"\n')
            out = gitsync.sync()
            self.assertIn('疑似包含密钥', out['error'])
            self.assertNotIn(bad, out['error'])
            self.assertEqual([x for x in self.git.log if x[0] != 'GET'], [])

    def test_failure_is_reported_and_retried(self):
        self.git.fail = '/git/refs/'
        out = gitsync.sync()
        self.assertIn('422', out['error'])
        self.assertNotIn(gitsync.STATE, self.git.tree(REPO))
        self.assertFalse(gitsync.due())  # waits 30 minutes
        self.git.fail = None
        self.assertIsNone(gitsync.sync()['error'])

    def test_once_a_day(self):
        self.assertTrue(gitsync.due())
        gitsync.sync()
        self.assertFalse(gitsync.due())
        with common.edit_run(self.run_['id']) as r:
            r['decisions'].append(dict(gate='H1', action='approve', note='同意', time=common.now()))
        self.assertFalse(gitsync.due())  # changes wait for the next daily update
        slot = gitsync.slot()
        self.assertEqual((slot.hour, slot.minute), (common.registry()['publishing']['sync']['hour'], 0))
        self.assertTrue(timedelta(0) <= datetime.now().astimezone() - slot < timedelta(days=1))
        st = common.read_json(gitsync.STATUS)
        for start, more, due in ((slot - timedelta(minutes=1), {}, True), (slot, {}, False), (datetime.now().astimezone(), dict(error='x'), False),
                                 (datetime.now().astimezone() - timedelta(minutes=31), dict(error='x'), True), (datetime.now().astimezone() - timedelta(minutes=31), dict(finished=None), True)):
            common.write_json(gitsync.STATUS, dict(st, started=start.isoformat(), **more))
            self.assertEqual(gitsync.due(), due, (start, more))

        common.save_settings(dict(github_sync=False))
        self.assertFalse(gitsync.ready())

    def test_missing_platform_files_do_not_empty_the_repository(self):
        gitsync.sync()
        old, gitsync.platform_paths = gitsync.platform_paths, lambda: []
        try:
            self.assertIn('少了一半', gitsync.sync()['error'])
        finally:
            gitsync.platform_paths = old

    def test_cancelled_and_other_lines_stay_private(self):
        s = pipeline.new_run('S', '私有软件')
        with common.edit_run(s['id']) as r:
            r['decisions'] = [dict(gate='H1', action='reject', note='PRIVATE', time=common.now())]
        pipeline.cancel(self.run_['id'])
        self.assertFalse(any(k.startswith('projects/') for k in gitsync.build_repo()))

    def test_a_second_sync_does_not_run_beside_the_first(self):
        with common.file_lock(gitsync.EN / 'sync.lock'):
            gitsync.sync()
        self.assertEqual(self.git.log, [])


if __name__ == '__main__':
    unittest.main()
