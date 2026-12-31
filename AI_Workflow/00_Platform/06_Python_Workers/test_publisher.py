"""Offline tests for publishing: a simulated GitHub and Socialync replace the network."""
import sys, json, base64, unittest, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, timedelta, timezone
import test_pipeline as tp
from test_pipeline import common, pipeline, FakeAgent
import publisher, keys, os



class Remote:
    """Enough of both APIs to check what would really arrive."""
    def __init__(self):
        self.log, self.files, self.blobs, self.trees, self.releases, self.posts = [], {}, {}, {}, [], {}
        self.drop, self.account, self.n = None, 'yt-1', 0
        self.cap, self.texts, self.deny = 10, {}, 0  # posts per day, texts per platform, how often changing them fails

    def __call__(self, method, url, body, data, headers):
        self.log.append((method, url, body, headers))
        if self.drop and self.drop in url and method != 'GET':
            self.drop = None
            raise ConnectionError('cut')
        self.n += 1
        ok = lambda o, c=200: (c, json.dumps(o).encode())
        if 'socialync' in url:
            if '/connections' in url:
                return ok(dict(data=[dict(platform=p, status='connected', profileId=self.account if p == 'youtube' else p) for p in publisher.PLATFORM.values()]))
            if url.endswith('/media'):
                return ok(dict(id=f'm{self.n}', files=[dict(uploadUrl='https://upload.example.com/x', method='PUT', contentType='video/mp4')]))
            if url.endswith('/finalize'):
                return ok(dict(mediaId=f'upload:m{self.n}'))
            if url.endswith('/posts'):
                key, day = headers['Idempotency-Key'], body['scheduledAt'][:10]
                if key not in self.posts and sum(p['scheduledAt'][:10] == day for p in self.posts.values()) >= self.cap:
                    return ok(dict(error=dict(code='daily_cap_reached', message='Daily draft cap reached: 10 drafts per UTC day per profile on this plan.')), 429)
                self.posts.setdefault(key, dict(body, id=f'p{len(self.posts)}'))
                return ok(dict(id=self.posts[key]['id'], status='scheduled'))
            if method == 'PATCH' and 'platformCaptions' in body:
                self.deny -= 1
                if self.deny >= 0:
                    return ok(dict(failed=[{}]))
                pid = url.rsplit('/', 1)[1]
                self.texts[pid] = body['platformCaptions']
                there = next(p['platforms'] for p in self.posts.values() if p['id'] == pid)
                return ok(dict(id=pid, updated=[dict(platform=k) for k in body['platformCaptions']], skipped=[dict(platform=k, reason='nothing in this edit applies to this platform') for k in there if k not in body['platformCaptions']]))
            return ok(dict(id='x', status='published'))
        if 'upload.example.com' in url:
            assert 'Authorization' not in headers
            return 200, b''
        repo = '/'.join(url.split('/repos/')[1].split('/')[:2])
        rest = url.split(repo, 1)[1]
        store = self.files.setdefault(repo, {})
        if rest == '':
            return ok(dict(default_branch='main', permissions=dict(push=True)))
        if method == 'GET' and rest.startswith('/git/trees/'):
            return ok(dict(truncated=False, tree=[dict(path=k, type='blob', sha=publisher.blob_sha(v)) for k, v in store.items()]))
        if method == 'GET' and rest.startswith('/git/blobs/'):
            return ok(dict(content=base64.b64encode(next(v for v in store.values() if publisher.blob_sha(v) == rest.split('/')[-1])).decode()))
        if rest.startswith('/git/ref/'):
            return ok(dict(object=dict(sha='c0')))
        if rest.startswith('/git/commits/'):
            return ok(dict(tree=dict(sha='t0')))
        if rest == '/git/blobs':
            self.blobs[f'b{self.n}'] = base64.b64decode(body['content'])
            return ok(dict(sha=f'b{self.n}'))
        if rest == '/git/trees':
            assert body['base_tree'] == 't0'
            self.trees[repo] = body['tree']
            return ok(dict(sha='t1'))
        if rest == '/git/commits':
            assert body['author']['email'].endswith('@users.noreply.github.com')
            return ok(dict(sha='c1'))
        if rest.startswith('/git/refs/'):
            assert body['force'] is False
            for x in self.trees[repo]:
                store.pop(x['path']) if x['sha'] is None else store.__setitem__(x['path'], self.blobs[x['sha']])
            return ok({})
        if rest.startswith('/releases?'):
            return ok(self.releases)
        if rest == '/releases':
            self.releases.append(dict(body, id=7 + len(self.releases), assets=[]))
            return ok(self.releases[-1])
        if '/assets?' in rest:
            next(r for r in self.releases if f'/{r["id"]}/' in rest)['assets'].append(dict(name=url.split('name=')[1], size=len(data)))
            return ok({})
        if rest.startswith('/releases/'):
            one = next(r for r in self.releases if rest.endswith(f'/{r["id"]}'))
            one.update(body or {})
            return ok(one)
        raise AssertionError(url)


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self.remote = Remote()
        publisher.TRANSPORT = self.remote
        keys.secret = lambda s: 'test-' + s
        common.save_settings(dict(research_repo='phil/research'))

    def h2(self, line, page=None):
        agent = FakeAgent()
        s = pipeline.new_run(line, '测试发布流程的目标')
        pipeline.run(s['id'], agent)
        pipeline.approve(s['id'], 'H1')
        self.assertEqual(pipeline.run(s['id'], agent), 'WAITING_H2')
        return s['id']

    def approve(self, rid, **q):
        import integrations
        integrations.dispatch_publish = lambda run: 'queued'
        return pipeline.approve(rid, 'H2', '好', q)

    def social(self, **q):
        start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        return dict(dict(channels=['youtube', 'x', 'facebook', 'instagram', 'tiktok'], profile='prof', start=start, interval_hours=24,
                         tiktok_privacy='SELF_ONLY', accounts=dict(youtube='yt-1')), **q)

    def test_nothing_is_sent_without_h2_approval(self):
        rid = self.h2('R')
        with self.assertRaises(ValueError):
            publisher.publish_run(rid)
        pipeline.approve(rid, 'H2')  # accepted without channels
        with self.assertRaises(ValueError):
            publisher.publish_run(rid)
        self.assertEqual(self.remote.log, [])

    def test_research_goes_to_repo_and_site_once(self):
        rid = self.h2('R')
        self.approve(rid, channels=['github', 'website'])
        self.assertEqual(publisher.publish_run(rid), dict(github='ONLINE', website='SUBMITTED'))
        self.assertIn('ndvi-study/README.md', self.remote.files['phil/research'])
        self.assertIn('ndvi-study/04_Code/experiments/a.py', self.remote.files['phil/research'])
        self.assertIn('research/ndvi-study/index.html', self.remote.files['ozatlas/ozatlas.github.io'])
        for _, url, _, headers in self.remote.log:
            if '/repos/' in url:
                self.assertEqual(headers['Authorization'], 'Bearer test-' + ('research' if '/repos/phil/' in url else 'github'))
        n = len(self.remote.log)
        publisher.publish_run(rid)
        self.assertEqual(len(self.remote.log), n)

    def test_existing_page_is_never_overwritten(self):
        self.remote.files['ozatlas/ozatlas.github.io'] = {'research/ndvi-study/index.html': b'mine'}
        rid = self.h2('R')
        self.approve(rid, channels=['website'])
        self.assertEqual(publisher.publish_run(rid), dict(website='FAILED'))
        self.assertEqual(self.remote.files['ozatlas/ozatlas.github.io']['research/ndvi-study/index.html'], b'mine')

    SITE = 'ozatlas/ozatlas.github.io'

    def revised(self, line, first, change=None, restart='site'):
        """Publish, then let Phil ask for a correction and run it up to H2 again."""
        rid, agent = self.h2(line), FakeAgent()
        self.approve(rid, **first)
        publisher.publish_run(rid)
        pipeline.revise(rid, '摘要里的数字写错了', restart)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertTrue(any('摘要里的数字写错了' in p for p in agent.prompts))
        return rid

    def test_a_revision_replaces_the_page_only_after_h2(self):
        rid = self.revised('R', dict(channels=['github', 'website']))
        files = self.remote.files[self.SITE]
        old = dict(files)
        self.assertEqual(set(old), {'research/ndvi-study/index.html', 'zh/research/ndvi-study/index.html', 'research/ndvi-study/aiwf.json'})
        s = common.load_run(rid)
        self.assertEqual(set(publisher.online(s)), {'github', 'website'})  # still online meanwhile
        self.assertTrue(publisher.preview(s)['website']['replaces'])
        first = common.ROOT / s['project'] / '11_Products' / rid
        kept = {p: p.read_bytes() for p in first.rglob('*') if p.is_file()}
        self.approve(rid, channels=['website'])
        self.assertEqual(files, old)
        self.assertEqual(publisher.publish_run(rid), dict(github='ONLINE', website='SUBMITTED'))
        self.assertNotEqual(files['research/ndvi-study/index.html'], old['research/ndvi-study/index.html'])
        self.assertEqual(json.loads(files['research/ndvi-study/aiwf.json'])['version'], 2)
        self.assertEqual({p: p.read_bytes() for p in kept}, kept)
        self.assertTrue((first.parent / (rid + '_v2') / 'ACCEPTED.json').is_file())
        n = len(self.remote.log)
        publisher.publish_run(rid)
        self.assertEqual(len(self.remote.log), n)

    def test_a_page_edited_on_github_is_not_replaced(self):
        rid = self.revised('R', dict(channels=['website']))
        self.remote.files[self.SITE]['research/ndvi-study/index.html'] = b'edited by Phil'
        self.approve(rid, channels=['website'])
        self.assertEqual(publisher.publish_run(rid), dict(website='FAILED'))
        self.assertIn('已在 GitHub 上改动', common.load_run(rid)['publish']['channels']['website']['error'])
        self.assertEqual(self.remote.files[self.SITE]['research/ndvi-study/index.html'], b'edited by Phil')

    def test_giving_up_a_revision_restores_the_accepted_version(self):
        rid = self.revised('R', dict(channels=['website']))
        s = common.load_run(rid)
        page = common.ROOT / s['project'] / f'09_Documents/{rid}/publish/site/index.html'
        accepted = common.ROOT / s['project'] / '11_Products' / rid / f'09_Documents/{rid}/publish/site/index.html'
        self.assertNotEqual(page.read_bytes(), accepted.read_bytes())
        s = pipeline.cancel(rid)
        self.assertEqual((s['status'], s['revisions'], s['steps']['H2']['status'], list(s['publish']['channels'])), ('ACCEPTED', [], 'done', ['website']))
        self.assertEqual(page.read_bytes(), accepted.read_bytes())
        self.assertNotIn('cancel', s)
        pipeline.revise(rid, '再改一次', 'site')  # possible again, also when stopped while queued
        self.assertEqual(pipeline.cancel(rid)['status'], 'ACCEPTED')

    def test_revision_of_software_and_course(self):
        rid = self.revised('S', dict(channels=['release', 'website']), restart='release_build')
        self.approve(rid, channels=['release', 'website'])
        self.assertEqual(publisher.publish_run(rid), dict(release='ONLINE', website='SUBMITTED'))
        self.assertEqual(len({r['tag_name'] for r in self.remote.releases}), 2)
        rid = self.revised('E', self.social(channels=['x']))
        self.assertIn('不支持替换视频', publisher.preview(common.load_run(rid))['x']['problem'])
        pipeline.approve(rid, 'H2')  # nothing new to publish: the earlier posts stay known
        self.assertEqual(common.load_run(rid)['publish']['channels']['x']['state'], 'SCHEDULED')

    def test_revision_needs_an_accepted_product_and_a_later_step(self):
        rid = self.h2('R')
        with self.assertRaises(ValueError):
            pipeline.revise(rid, '改一下', 'site')
        self.approve(rid, channels=['website'])
        for note, step in (('改一下', 'brief'), ('改一下', None), ('', 'site'), ('改一下', 'site')):  # the last: not published yet
            with self.assertRaises(ValueError):
                pipeline.revise(rid, note, step)

    def test_page_faults_go_back_to_the_ai_not_to_phil(self):
        rid = self.h2('R')
        s = common.load_run(rid)
        base = common.ROOT / s['project'] / f'09_Documents/{rid}/publish'
        self.assertEqual(publisher.site_problems(s), [])
        (base / 'site/zh/index.html').write_text('<img src="../../../research/ndvi-study/a.png"><a href="../../index.html">x</a><a href="https://a.org">y</a>', encoding='utf-8')
        self.assertIn('文件不存在', publisher.site_problems(s)[0])
        (base / 'site/a.png').write_bytes(b'\x89PNG')
        self.assertEqual(publisher.site_problems(s), [])
        man = json.loads((base / 'manifest.json').read_text(encoding='utf-8'))
        for k, v in (('title_en', '植被'), ('summary_zh', ''), ('slug', s['project'].split('/')[1].lower().replace('_', '-'))):
            (base / 'manifest.json').write_text(json.dumps(dict(man, **{k: v})), encoding='utf-8')
            self.assertTrue(publisher.site_problems(s), k)

    def test_software_release_and_full_source_archive(self):
        rid = self.h2('S')
        self.approve(rid, channels=['release', 'website'])
        self.assertEqual(publisher.publish_run(rid), dict(release='ONLINE', website='SUBMITTED'))
        self.assertFalse(self.remote.releases[0]['draft'])
        self.assertEqual(sorted(a['name'] for a in self.remote.releases[0]['assets'])[0], 'App-1.0.0-win-x64.zip')

    def test_the_same_video_is_one_post_and_a_full_day_moves_on(self):
        rid = self.h2('E')
        self.approve(rid, **self.social(channels=['x', 'facebook', 'instagram', 'tiktok']))
        with common.edit_run(rid) as s:  # every platform has its own text; both episodes at the same time
            for ch, c in s['publish']['channels'].items():
                for p in c['posts']:
                    p.update(text=f'{ch} {p["key"]}', when=s['publish']['channels']['x']['posts'][0]['when'])
            keys_ = [p['key'] for p in c['posts']]
        first = common.load_run(rid)['publish']['channels']['x']['posts'][0]['when']
        self.remote.cap, self.remote.deny = 1, 1
        self.assertEqual(set(publisher.publish_run(rid).values()), {'FAILED', 'SCHEDULED'})  # the platform whose text was the post's own is ready, the others wait for theirs
        self.assertEqual(set(publisher.publish_run(rid).values()), {'SCHEDULED'})
        self.assertEqual(len(self.remote.posts), 2)  # nothing twice
        a, b = self.remote.posts.values()
        self.assertEqual((len(a['platforms']), a['scheduledAt'], b['scheduledAt'][10:]), (4, first, first[10:]))
        self.assertEqual((datetime.fromisoformat(b['scheduledAt'][:10]) - datetime.fromisoformat(first[:10])).days, 1)
        plan = common.load_run(rid)['publish']['channels']
        for post, key in zip((a, b), keys_):
            got = {publisher.PLATFORM[ch]: post['caption'] for ch in plan} | self.remote.texts[post['id']]
            self.assertEqual(got, {publisher.PLATFORM[ch]: f'{ch} {key}' for ch in plan})
        self.assertEqual({(p['post'], p['when'], p.get('text_due')) for c in plan.values() for p in c['posts']}, {(x['id'], x['scheduledAt'], None) for x in (a, b)})
        old = publisher.TRANSPORT  # the answer for one platform does not count for the others
        publisher.TRANSPORT = lambda m, u, *x: (200, json.dumps(dict(kind='scheduled', posts=[dict(platform='twitter', status='success'), dict(platform='tiktok', status='failed', error=dict(message='expired'))])).encode())
        try:
            for ch in ('x', 'tiktok', 'facebook'):
                publisher.look_social(ch, plan[ch])
        finally:
            publisher.TRANSPORT = old
        self.assertEqual((plan['x']['state'], plan['tiktok']['state'], 'expired' in plan['tiktok']['error'], '没有这个平台' in plan['facebook']['error']), ('ONLINE', 'SCHEDULED', True, True))

    def test_one_broken_account_does_not_stop_the_others(self):
        rid = self.h2('E')
        self.approve(rid, **self.social())
        self.remote.account = 'someone-else'
        states = publisher.publish_run(rid)
        self.assertEqual((states.pop('youtube'), set(states.values())), ('FAILED', {'SCHEDULED'}))
        self.assertTrue(all('youtube' not in p['platforms'] for p in self.remote.posts.values()))

    def test_course_posts_each_episode_per_platform(self):
        rid = self.h2('E')
        self.approve(rid, **self.social())
        self.assertEqual(set(publisher.publish_run(rid).values()), {'SCHEDULED'})
        self.assertEqual(len(self.remote.posts), 4)
        yt = [p for p in self.remote.posts.values() if 'youtube' in p['platforms']]
        self.assertEqual([p['title'] for p in yt], ['第一集', '第一集'])
        self.assertNotEqual(yt[0]['scheduledAt'], yt[1]['scheduledAt'])
        self.assertTrue(all(p.get('tiktokPrivacyLevel') == 'SELF_ONLY' for p in self.remote.posts.values() if 'tiktok' in p['platforms']))

    def test_unknown_outcome_waits_for_phil_and_never_duplicates(self):
        rid = self.h2('E')
        self.approve(rid, **self.social(channels=['x']))
        self.remote.drop = '/posts'
        self.assertEqual(publisher.publish_run(rid), dict(x='UNKNOWN'))
        self.assertEqual(publisher.publish_run(rid), dict(x='UNKNOWN'))
        publisher.resolve_unknown(rid, 'x', False)
        self.assertEqual(publisher.publish_run(rid), dict(x='SCHEDULED'))
        self.assertEqual(len(self.remote.posts), 2)

    def test_changed_account_stops_channel(self):
        rid = self.h2('E')
        self.approve(rid, **self.social(channels=['youtube']))
        self.remote.account = 'someone-else'
        self.assertEqual(publisher.publish_run(rid), dict(youtube='FAILED'))
        self.assertEqual(self.remote.posts, {})

    def test_archive_tampering_and_secrets_are_blocked(self):
        rid = self.h2('R')
        s = common.load_run(rid)
        code = common.ROOT / s['project'] / f'04_Code/{rid}/experiments/a.py'
        original = code.read_bytes()
        code.write_text('token = "ghp_' + 'a' * 36 + '"', encoding='utf-8')
        self.assertIn('密钥', publisher.preview(s)['github']['problem'])
        code.write_bytes(original)
        self.approve(rid, channels=['github'])
        (common.ROOT / s['project'] / '11_Products' / rid / f'04_Code/{rid}/experiments/a.py').write_text('changed', encoding='utf-8')
        self.assertEqual(publisher.publish_run(rid), dict(github='FAILED'))
        self.assertNotIn('ndvi-study/README.md', self.remote.files.get('phil/research', {}))

    def test_checkpoint_review_uses_real_metrics(self):
        rid = self.h2('R')
        self.approve(rid, channels=['github'])
        publisher.publish_run(rid)
        s = common.load_run(rid)

        def agent(provider, prompt, cwd, **_):
            (Path(cwd) / f'09_Documents/{rid}/launch/review_day1.md').write_text('复盘', encoding='utf-8')
            return dict(text='ok', seconds=1)
        self.assertTrue(pipeline.checkpoint_review(rid, 1, agent).endswith('review_day1.md'))
        self.assertIn('1', common.load_run(rid)['publish']['checkpoints'])


if __name__ == '__main__':
    try:
        unittest.main(verbosity=1)
    finally:
        shutil.rmtree(tp.TMP, ignore_errors=True)
