"""Offline tests for publishing: a simulated GitHub and Socialync replace the network."""
import sys, json, base64, unittest, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from datetime import datetime, timedelta, timezone
import test_pipeline as tp
from test_pipeline import common, pipeline, FakeAgent
import publisher, keys, os

os.environ.pop('AIWF_PUBLISH_DRYRUN', None)


class Remote:
    """Enough of both APIs to check what would really arrive."""
    def __init__(self):
        self.log, self.files, self.blobs, self.trees, self.releases, self.posts = [], {}, {}, {}, [], {}
        self.drop, self.account, self.n = None, 'yt-1', 0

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
                key = headers['Idempotency-Key']
                self.posts.setdefault(key, dict(body, id=f'p{len(self.posts)}'))
                return ok(dict(id=self.posts[key]['id'], status='scheduled'))
            return ok(dict(id='x', status='published'))
        if 'upload.example.com' in url:
            assert 'Authorization' not in headers
            return 200, b''
        repo = '/'.join(url.split('/repos/')[1].split('/')[:2])
        rest = url.split(repo, 1)[1]
        store = self.files.setdefault(repo, {})
        if rest == '':
            return ok(dict(default_branch='main', permissions=dict(push=True)))
        if rest.startswith('/contents/'):
            path = rest[10:].split('?')[0]
            if path in store:
                return ok(dict(content=base64.b64encode(store[path]).decode()))
            return ok([]) if any(k.startswith(path + '/') for k in store) else (404, b'{}')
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
            return ok(dict(sha='c1'))
        if rest.startswith('/git/refs/'):
            assert body['force'] is False
            store.update({x['path']: self.blobs[x['sha']] for x in self.trees[repo]})
            return ok({})
        if rest.startswith('/releases?'):
            return ok(self.releases)
        if rest == '/releases':
            self.releases.append(dict(body, id=7, assets=[]))
            return ok(self.releases[-1])
        if '/assets?' in rest:
            self.releases[0]['assets'].append(dict(name=url.split('name=')[1], size=len(data)))
            return ok({})
        if rest.startswith('/releases/'):
            self.releases[0].update(body or {})
            return ok(self.releases[0])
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

    def test_software_release_and_full_source_archive(self):
        rid = self.h2('S')
        self.approve(rid, channels=['release', 'website'])
        self.assertEqual(publisher.publish_run(rid), dict(release='ONLINE', website='SUBMITTED'))
        self.assertFalse(self.remote.releases[0]['draft'])
        self.assertEqual(sorted(a['name'] for a in self.remote.releases[0]['assets'])[0], 'App-1.0.0-win-x64.zip')

    def test_course_posts_each_episode_per_platform(self):
        rid = self.h2('E')
        self.approve(rid, **self.social())
        self.assertEqual(set(publisher.publish_run(rid).values()), {'SCHEDULED'})
        self.assertEqual(len(self.remote.posts), 10)
        yt = [p for p in self.remote.posts.values() if p['platforms'] == ['youtube']]
        self.assertEqual([p['title'] for p in yt], ['第一集', '第一集'])
        self.assertNotEqual(yt[0]['scheduledAt'], yt[1]['scheduledAt'])
        self.assertTrue(all(p.get('tiktokPrivacyLevel') == 'SELF_ONLY' for p in self.remote.posts.values() if p['platforms'] == ['tiktok']))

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
