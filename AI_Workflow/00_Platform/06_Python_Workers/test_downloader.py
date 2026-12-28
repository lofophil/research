"""Offline tests of the data downloader against a local web server. No real key and no real site is used.

Run:  C:\\ProgramData\\miniconda3\\python.exe -I -B 00_Platform/06_Python_Workers/test_downloader.py"""
import sys, os, json, time, threading, unittest, hashlib, http.server
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_pipeline as tp  # sets up the temporary root
from test_pipeline import FakeAgent, common, pipeline, cli
import downloader, keys, checks

VAULT = {}
keys._read = lambda service: VAULT.get(service)
keys.forget = lambda service: VAULT.pop(service, None)
SECRET = 'geheim-schluessel-0815'
H5 = b'\x89HDF\r\n\x1a\n' + os.urandom(3_000_000)
seen, plan = [], {}


def bind(aid, value=SECRET):
    VAULT['data:' + aid] = (value, str(time.monotonic_ns()))


class Site(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):
        pass

    def reply(self, code, body=b'', **head):
        self.send_response(code)
        for k, v in dict(head, Content_Length=str(len(body))).items():
            self.send_header(k.replace('_', '-'), v)
        self.end_headers()
        self.wfile.write(body)

    def do_HEAD(self):
        self.send_response(200)
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(len(plan['tif'])))
        self.end_headers()

    def part_of_tif(self):
        data = plan['tif']
        a, _, b = (self.headers.get('Range') or 'bytes=0-')[6:].partition('-')
        a, b = int(a), min(int(b or len(data)), len(data) - 1)
        seen.append(('tif', self.path, None, b - a + 1))
        self.reply(206, data[a:b + 1], Content_Range=f'bytes {a}-{b}/{len(data)}')

    def do_GET(self):
        if self.path.endswith('.tif'):
            return self.part_of_tif()
        path, host = self.path.split('?')[0], self.headers['Host'].split(':')[0]
        seen.append((host, self.path, self.headers.get('Authorization'), self.headers.get('Range')))
        mode = plan.get(path, 'ok')
        mode = mode.pop(0) if isinstance(mode, list) and mode else 'ok' if isinstance(mode, list) else mode
        if mode == '404':
            return self.reply(404)
        if mode == '503':
            return self.reply(503)
        if path.startswith('/login/') and self.headers.get('Authorization') != 'Bearer ' + SECRET:
            return self.reply(401)
        if path.startswith('/login/'):
            return self.reply(303, Location=f'http://localhost:{PORT}/signed{path}')
        if mode == 'html':
            return self.reply(200, b'<!DOCTYPE html><html>login</html>')
        start, tag = 0, plan.get('etag', '"v1"')
        if self.headers.get('Range') and self.headers.get('If-Range') == tag:
            start = int(self.headers['Range'][6:].split('-')[0])
        body = H5[start:]
        self.send_response(206 if start else 200)
        self.send_header('ETag', tag)
        self.send_header('Content-Length', str(len(body)))
        if start:
            self.send_header('Content-Range', f'bytes {start}-{len(H5) - 1}/{len(H5)}')
        self.end_headers()
        if mode == 'cut':
            self.wfile.write(body[:1_400_000])
            self.wfile.flush()
            self.close_connection = True
            return self.connection.close()
        if mode == 'slow':
            for i in range(0, len(body), 60_000):
                try:
                    self.wfile.write(body[i:i + 60_000])
                except OSError:
                    return
                time.sleep(0.08)
            return
        self.wfile.write(body)


server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Site)
server.daemon_threads = True
server.handle_error = lambda *a: None  # clients that stop early are part of the tests
PORT = server.server_address[1]
threading.Thread(target=server.serve_forever, daemon=True).start()
downloader.LOCAL.update({f'127.0.0.1:{PORT}', f'localhost:{PORT}'})
downloader.PAUSE, downloader.POLL = 0.01, 0.2
_c = common.CONFIG
_d = json.loads(_c.read_text(encoding='utf-8'))
_d['data_accounts'].append(dict(id='site', name='测试网站', hosts=['127.0.0.1'], auth='bearer', register='https://example.org/register', key_url='https://example.org/key'))
_d['data_accounts'].append(dict(id='tok', name='令牌网站', hosts=['127.0.0.1'], auth='bearer', format='jwt', register='https://example.org/register', key_url='https://example.org/key'))
_d['downloads']['min_free_gb'] = 0.001
_c.write_text(json.dumps(_d, ensure_ascii=False), encoding='utf-8')
common._ids.clear()


def item(path, account=None, name=None, **k):
    return dict(url=f'http://127.0.0.1:{PORT}{path}', path='01_Raw_Data/t/' + (name or path.strip('/').replace('/', '_')), account=account, bbox=None, **k)


def listing(*files, **k):
    return dict(dict(files=list(files), accounts=[], manual=[], note=''), **k)


class DownloadTest(unittest.TestCase):
    def setUp(self):
        VAULT.clear(); seen.clear(); plan.clear()
        self.base = common.ROOT / 'proj' / self._testMethodName
        self.base.mkdir(parents=True, exist_ok=True)

    def get(self, *files, **k):
        return downloader.fetch(self.base, listing(*files), **k)

    def test_key_goes_only_to_its_own_site(self):
        bind('site')
        out = self.get(item('/login/a.h5', 'site'), item('/open/b.h5'))
        self.assertEqual((out['failed'], out['refused'], len(out['records'])), ([], {}, 2))
        self.assertEqual({h: a for h, p, a, r in seen if 'a.h5' in p}, {'127.0.0.1': 'Bearer ' + SECRET, 'localhost': None})
        self.assertIsNone(next(a for h, p, a, r in seen if 'b.h5' in p))
        text = (self.base / downloader.INDEX).read_text(encoding='utf-8')
        self.assertNotIn(SECRET, text)
        self.assertEqual(out['records']['01_Raw_Data/t/login_a.h5']['sha256'], hashlib.sha256(H5).hexdigest())

    def test_all_ways_to_send_a_key(self):
        url = f'http://127.0.0.1:{PORT}/x'
        bind('k')
        a = lambda **k: dict(dict(id='k', hosts=['127.0.0.1']), **k)
        self.assertEqual(downloader.signed(url, a(auth='basic'))[2], (SECRET, ''))
        self.assertEqual(downloader.signed(url, a(auth='header', param='X-Key'))[1], {'X-Key': SECRET})
        self.assertEqual(downloader.signed(url + '?a=1', a(auth='query', param='API_Key'))[0], url + '?a=1&API_Key=' + SECRET)
        self.assertEqual(downloader.signed('https://127.0.0.1.evil.org/x', a(auth='bearer')), ('https://127.0.0.1.evil.org/x', {}, None))

    def test_interrupted_file_continues(self):
        plan['/a.h5'] = ['cut', 'ok']
        out = self.get(item('/a.h5'))
        self.assertEqual(out['records']['01_Raw_Data/t/a.h5']['sha256'], hashlib.sha256(H5).hexdigest())
        self.assertRegex(seen[1][3], r'bytes=\d{6,}-')
        seen.clear()
        self.get(item('/a.h5'))
        self.assertEqual(seen, [])  # already here: nothing is requested again

    def test_changed_file_starts_again(self):
        plan['/a.h5'] = ['cut'] + ['503'] * 4
        self.assertEqual(self.get(item('/a.h5'))['failed'][0]['kind'], 'network')
        self.assertTrue((self.base / '01_Raw_Data/t/a.h5.part').is_file())
        plan.update({'/a.h5': 'ok', 'etag': '"v2"'})
        out = self.get(item('/a.h5'))
        self.assertEqual(out['records']['01_Raw_Data/t/a.h5']['bytes'], len(H5))
        self.assertEqual((self.base / '01_Raw_Data/t/a.h5').read_bytes(), H5)

    def test_refused_key_and_login_page(self):
        bind('site', 'wrong')
        plan['/page.h5'] = 'html'
        out = self.get(item('/login/a.h5', 'site'), item('/ok.h5'), item('/page.h5'))
        self.assertIn('site', out['refused'])
        self.assertEqual([f['kind'] for f in out['failed']], ['bad'])
        self.assertIn('01_Raw_Data/t/ok.h5', out['records'])

    def test_stop_and_limits(self):
        plan['/a.h5'] = 'slow'
        out = self.get(item('/a.h5'), stop=lambda: len(seen) > 0)
        self.assertEqual((out['reason'], out['records']), ('stopped', {}))
        part = self.base / '01_Raw_Data/t/a.h5.part'
        self.assertGreater(part.stat().st_size, 0)
        plan.clear()
        self.assertEqual(self.get(item('/a.h5'))['records']['01_Raw_Data/t/a.h5']['bytes'], len(H5))
        self.assertIsNotNone(seen[-1][3])  # continued, not started again
        real = downloader.shutil.disk_usage
        downloader.shutil.disk_usage = lambda p: type('D', (), dict(free=1))()
        try:
            self.assertIn('硬盘', self.get(item('/b.h5'))['reason'])
        finally:
            downloader.shutil.disk_usage = real

    def test_existing_files_are_never_overwritten(self):
        mine = self.base / '01_Raw_Data/t'
        mine.mkdir(parents=True)
        (mine / 'a.h5').write_bytes(H5)
        (mine / 'b.h5').write_bytes(b'Phil')
        out = self.get(item('/a.h5'), item('/b.h5'))
        self.assertEqual(out['records']['01_Raw_Data/t/a.h5']['status'], 'existing')
        self.assertEqual((mine / 'b.h5').read_bytes(), b'Phil')
        self.assertEqual(out['failed'][0]['kind'], 'bad')

    def test_list_is_checked(self):
        good = dict(url='https://example.org/a.tif', path='01_Raw_Data/x/a.tif', account=None, bbox=[140, -38, 154, -28])
        f = self.base / 'l.json'

        def bad(**k):
            f.write_text(json.dumps(listing(dict(good, **k))), encoding='utf-8')
            return '；'.join(downloader.validate(self.base, 'l.json'))
        self.assertEqual(bad(), '')
        for k, word in [(dict(url='http://example.org/a.tif'), 'https'), (dict(url='file:///C:/a.tif'), 'https'), (dict(url='https://u:p@example.org/a.tif'), '用户名'),
                        (dict(path='01_Raw_Data/../a.tif'), '..'), (dict(path='04_Code/a.tif'), '01_Raw_Data'), (dict(path='01_Raw_Data/a.exe'), '程序'),
                        (dict(url='https://example.org/a.tif?token=1'), '密钥'), (dict(account='nobody'), 'accounts'), (dict(account='earthdata'), '不适用'),
                        (dict(bbox=[154, -38, 140, -28]), 'bbox'), (dict(url='https://example.org/a.h5'), 'GeoTIFF'),
                        (dict(url='https://data.lpdaac.earthdatacloud.nasa.gov/a.tif', account='earthdata'), 'bbox')]:
            self.assertIn(word, bad(**k), k)
        f.write_text(json.dumps(listing()), encoding='utf-8')
        self.assertIn('note', downloader.validate(self.base, 'l.json')[0])
        for host in ('127.0.0.1', '10.0.0.1', '169.254.169.254', 'localhost'):
            with self.assertRaises(downloader.Bad):
                downloader.public_host(host, host)

    def test_area_keeps_exact_pixels(self):
        import numpy as np, rasterio, clip
        from rasterio.transform import from_origin
        a = np.random.default_rng(1).integers(0, 250, (2, 1500, 1800), dtype='uint8')
        src, out = self.base / 'big.tif', self.base / 'cut.tif'
        with rasterio.open(src, 'w', driver='GTiff', width=1800, height=1500, count=2, dtype='uint8', crs='EPSG:4326', nodata=255,
                           transform=from_origin(140, -28, 0.01, 0.01), tiled=True, blockxsize=256, blockysize=256, compress='deflate') as d:
            d.write(a)
        clip.main(str(src.resolve()), [145.0, -36.0, 148.0, -33.0], str(out))
        with rasterio.open(out) as o, rasterio.open(src) as d:
            b = o.bounds
            self.assertTrue(b.left <= 145 and b.right >= 148 and b.bottom <= -36 and b.top >= -33)
            self.assertLess(o.width * o.height, 0.35 * d.width * d.height)
            r, c = d.index(b.left + 1e-6, b.top - 1e-6)
            self.assertTrue((o.read() == a[:, r:r + o.height, c:c + o.width]).all())
            self.assertEqual((o.nodata, o.crs), (255, d.crs))

    def test_area_is_read_over_http_and_the_process_is_ended(self):
        import numpy as np, rasterio
        from rasterio.transform import from_origin
        a, src = np.random.default_rng(2).integers(0, 250, (1, 4096, 4096), dtype='uint8'), self.base / 'src.tif'
        with rasterio.open(src, 'w', driver='GTiff', width=4096, height=4096, count=1, dtype='uint8', crs='EPSG:4326', transform=from_origin(140, -28, 0.002, 0.002), tiled=True, blockxsize=256, blockysize=256) as d:
            d.write(a)
        plan['tif'] = src.read_bytes()
        out = self.get(dict(item('/a.tif'), bbox=[144.0, -32.4, 145.0, -31.4]), dict(item('/a.tif', name='far.tif'), bbox=[10, 10, 11, 11]))
        rec = out['records']['01_Raw_Data/t/a.tif']
        with rasterio.open(self.base / '01_Raw_Data/t/a.tif') as o:
            self.assertEqual((o.width, o.height), (rec['area']['width'], rec['area']['height']))
            r, c = round((-28 - o.bounds.top) / 0.002), round((o.bounds.left - 140) / 0.002)
            self.assertTrue((o.read() == a[:, r:r + o.height, c:c + o.width]).all())
        self.assertLess(sum(x[3] for x in seen), 0.4 * len(plan['tif']))
        self.assertEqual([(f['path'][-7:], f['kind']) for f in out['failed']], [('far.tif', 'bad')])
        self.assertFalse(list((self.base / '01_Raw_Data').rglob('*.part*')))

    def test_added_site(self):
        for bad in (dict(host='com.au'), dict(host='127.0.0.1'), dict(host='localhost'), dict(host='api.earthdata.nasa.gov'), dict(auth='header'), dict(register='http://x.org')):
            with self.assertRaises(ValueError):
                downloader.add_account(dict(dict(name='N', host='data.example.org', auth='bearer'), **bad))
        aid = downloader.add_account(dict(name='N', host='https://Data.Example.org/files', auth='header', param='X-Key'))
        bind(aid)
        view = next(a for a in downloader.account_views() if a['id'] == aid)
        self.assertTrue(view['bound'] and view['hosts'] == ['data.example.org'])
        self.assertNotIn(SECRET, json.dumps(downloader.account_views()))
        downloader.remove_account(aid)
        self.assertNotIn('data:' + aid, VAULT)

    def test_expired_token_counts_as_missing(self):
        import base64
        jwt = lambda t: 'x.' + base64.urlsafe_b64encode(json.dumps(dict(exp=t)).encode()).decode().rstrip('=') + '.y'
        data = listing(item('/login/a.h5', 'site'))
        bind('site', jwt(time.time() - 60))
        self.assertEqual(downloader.needs(self.base, data)[0]['why'], '密钥已过期')
        bind('site', jwt(time.time() + 86400))
        self.assertEqual(downloader.needs(self.base, data), [])


    def test_the_window_for_a_key_really_opens(self):
        """Starts keys.py exactly as the button does, up to the first question; the screen is replaced, nothing is stored."""
        import subprocess
        code = """import sys, runpy, tkinter
from tkinter import simpledialog, messagebox
class Screen:
    def __getattr__(self, name): return lambda *a, **k: 100
tkinter.Tk = Screen
messagebox.askyesno = lambda *a, **k: False  # a stored YouTube client: enter it again
simpledialog.askstring = lambda title, text, **k: print('ASKED', title)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name='__main__')"""
        import keys as k
        for service in ('social', 'youtube', 'data:earthdata'):
            r = subprocess.run([sys.executable, '-I', '-B', '-X', 'utf8', '-c', code, k.__file__, service], capture_output=True, text=True, encoding='utf-8', env=os.environ, timeout=30)
            self.assertIn('ASKED', r.stdout, service + r.stderr)

    def test_format_of_a_key(self):
        import base64
        b = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip('=')
        token = f'{b(dict(alg="RS256"))}.{b(dict(exp=time.time() + 86400))}.sig-_1'
        nasa = next(a for a in downloader.accounts().values() if a['id'] == 'earthdata')
        plain, basic = dict(id='p', auth='bearer'), dict(id='b', auth='basic')
        self.assertEqual(nasa['format'], 'jwt')
        for pasted in (token, f'  {token}\n', 'Bearer ' + token, token[:30] + '\r\n' + token[30:]):
            self.assertEqual((keys.clean(pasted, nasa), keys.problem(keys.clean(pasted, nasa), nasa)), (token, ''))
        for wrong in ('phil', 'user:word', token + token, token.rsplit('.', 1)[0], 'a.b.c', token[5:]):
            self.assertIn('eyJ', keys.problem(keys.clean(wrong, nasa), nasa), wrong)
            self.assertNotIn(wrong, keys.problem(wrong, nasa))
        self.assertEqual(keys.problem(SECRET, plain), '')
        self.assertIn('换行', keys.problem('ab\ncd', plain))
        self.assertIn('全角', keys.problem('ab。cd', plain))
        self.assertEqual((keys.clean(' me:my word ', basic), keys.problem('me:my word', basic)), ('me:my word', ''))
        self.assertEqual(keys.clean(' abc\n'), 'abc')  # publishing keys: as before

    def test_key_with_a_line_break_is_not_a_network_fault(self):
        bind('site', 'abc\ndef')
        data = listing(item('/login/a.h5', 'site'))
        self.assertIn('换行', downloader.needs(self.base, data)[0]['why'])
        out = self.get(item('/login/a.h5', 'site'), item('/ok.h5'))
        self.assertIn('换行', out['refused']['site'])
        self.assertEqual((out['failed'], len(out['records']), [s for s in seen if 'login' in s[1]]), ([], 1, []))
        view = next(a for a in downloader.account_views() if a['id'] == 'site')
        self.assertTrue(view['bound'] and '换行' in view['problem'])
        self.assertNotIn('abc', json.dumps(downloader.account_views()))
        bind('tok', 'not-a-token')
        self.assertIn('eyJ', self.get(item('/login/a.h5', 'tok'))['refused']['tok'])

    def test_new_key_during_the_download_starts_its_files_again(self):
        bind('site', 'wrong')
        plan['/slow.h5'] = 'slow'
        shown = []

        def progress(p):
            shown.append(p)
            if p['need'] and p['need'][0]['files'] == 12 and len(shown) > 2:
                bind('site')
        out = self.get(*[item(f'/login/{i}.h5', 'site') for i in range(12)], item('/slow.h5'), item('/fine.h5'), progress=progress)
        self.assertEqual((out['refused'], out['failed'], len(out['records'])), ({}, [], 14))
        need = next(p['need'] for p in shown if p['need'])[0]
        self.assertEqual((need['id'], need['files']), ('site', 12))
        self.assertIn('拒绝了密钥', need['why'])
        self.assertLess(next(p['done'] for p in shown if p['need']), 14)  # told while the others were still being downloaded
        self.assertEqual(shown[-1]['need'], [])
        self.assertNotIn(SECRET, json.dumps(shown))


class FlowTest(unittest.TestCase):
    def setUp(self):
        VAULT.clear(); seen.clear(); plan.clear()

    def start(self, *lists):
        agent = FakeAgent()
        agent.downloads = list(lists)
        rid = pipeline.new_run('R', '测试下载步骤的研究问题')['id']
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H1')
        pipeline.approve(rid, 'H1')
        return rid, agent

    def test_waits_for_the_account_then_continues(self):
        name = os.urandom(4).hex() + '.h5'
        rid, agent = self.start(listing(item('/login/a.h5', 'site', name)))
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        s = common.load_run(rid)
        self.assertEqual([(n['id'], n['files'], n['why']) for n in s['need']], [('site', 1, '尚未绑定')])
        self.assertEqual((seen, [c for c in agent.calls if c[0] == 'data']), ([], []))  # asked before anything is downloaded
        self.assertIn('site', next(p for p in agent.prompts if '数据下载清单（sources）' in p and '可用的登录账号' in p))
        pipeline.kick()
        self.assertEqual(common.load_run(rid)['status'], 'PAUSED')
        bind('site', 'wrong')
        pipeline.kick()
        self.assertEqual(common.load_run(rid)['status'], 'QUEUED')
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        s = common.load_run(rid)
        self.assertIn('拒绝了密钥', s['need'][0]['why'])
        pipeline.kick()
        self.assertEqual(common.load_run(rid)['status'], 'PAUSED')  # the same wrong key does not start it again
        bind('site')
        pipeline.kick()
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        s = common.load_run(rid)
        self.assertEqual((s['steps']['download']['status'], s['steps']['download']['provider']), ('done', 'local'))
        log = common.ROOT / s['project'] / f'08_Results/{rid}/data/download_log.json'
        self.assertEqual(json.loads(log.read_text(encoding='utf-8'))['files'][0]['bytes'], len(H5))
        everything = json.dumps(s, ensure_ascii=False) + log.read_text(encoding='utf-8') + ''.join(agent.prompts)
        self.assertNotIn(SECRET, everything)
        manifest = (common.ROOT / s['project'] / f'08_Results/{rid}/candidate/manifest.json').read_text(encoding='utf-8')
        self.assertIn('download_log.json', manifest)

    def test_history_tells_when_a_key_fails_and_when_it_is_replaced(self):
        plan['/slow.h5'], n = 'slow', os.urandom(4).hex()
        bind('site', 'wrong')
        rid, agent = self.start(listing(item('/login/a.h5', 'site', n + 'a.h5'), item('/slow.h5', name=n + 'b.h5')))
        real = downloader.need_account

        def later(*a):
            threading.Timer(0.5, bind, ('site',)).start()
            return real(*a)
        downloader.need_account = later
        try:
            self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        finally:
            downloader.need_account = real
        text = [h['text'] for h in common.load_run(rid)['history'] if h['step'] == 'download']
        first = next(i for i, x in enumerate(text) if '拒绝了密钥' in x and '其余数据继续下载' in x)
        self.assertTrue(any('密钥已更新' in x for x in text[first:]), text)
        self.assertEqual(sum('拒绝了密钥' in x for x in text), 1)

    def test_phil_does_without_the_account(self):
        rid, agent = self.start(listing(item('/login/a.h5', 'site', os.urandom(4).hex() + '.h5'), manual=[dict(what='SEED 月度栅格', how='发邮件申请', path='01_Raw_Data/none' + os.urandom(3).hex())]))
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        need = common.load_run(rid)['need']
        self.assertEqual([n['kind'] for n in need], ['account', 'manual'])
        self.assertEqual(pipeline.skip_data(rid, need[0]['id'])['status'], 'PAUSED')
        self.assertEqual(pipeline.skip_data(rid, need[1]['id'])['status'], 'QUEUED')
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertIn('不使用「测试网站」', next(p for p in reversed(agent.prompts) if '（manuscript）' in p))
        self.assertEqual(seen, [])

    def test_wrong_link_goes_back_to_the_list(self):
        plan['/gone.h5'] = '404'
        n = os.urandom(4).hex()
        rid, agent = self.start(listing(item('/gone.h5', name=n + '.h5')), listing(item('/fine.h5', name=n + '.h5')))
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        made = [c for c in agent.calls if c[0] == 'sources']
        self.assertEqual(len(made), 2)
        self.assertTrue(any('404' in p for p in agent.prompts))

    def test_wrong_links_three_times_stop_for_phil(self):
        plan['/gone.h5'] = '404'
        one = listing(item('/gone.h5', name=os.urandom(4).hex() + '.h5'))
        rid, agent = self.start(one, one, one)
        self.assertEqual(pipeline.run(rid, agent), 'BLOCKED')

    def test_site_down_is_retried_later(self):
        plan['/down.h5'] = '503'
        rid, agent = self.start(listing(item('/down.h5', name=os.urandom(4).hex() + '.h5')))
        self.assertEqual(pipeline.run(rid, agent), 'PAUSED')
        s = common.load_run(rid)
        self.assertEqual(s['waiting_for'], 'network')
        with common.edit_run(rid) as s:
            s['resume_at'] = '2020-01-01T00:00:00+00:00'
        plan.clear()
        pipeline.kick()
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')

    def test_pause_during_a_download(self):
        plan['/big.h5'] = 'slow'
        rid, agent = self.start(listing(item('/big.h5', name=os.urandom(4).hex() + '.h5')))
        t = threading.Thread(target=pipeline.run, args=(rid, agent))
        t.start()
        for _ in range(200):
            time.sleep(0.05)
            if seen:
                break
        pipeline.pause(rid)
        t.join(20)
        self.assertEqual(common.load_run(rid)['status'], 'PAUSED')
        plan.clear()
        pipeline.resume(rid)
        self.assertEqual(pipeline.run(rid, agent), 'WAITING_H2')
        self.assertIsNotNone([r for h, p, a, r in seen if 'big' in p][-1])

    def test_runs_started_before_the_new_steps(self):
        new = ('sources', 'download')
        for at, state in ((2, 'pending'), (7, 'done')):
            rid, agent = self.start()
            path = common.run_path(rid)
            s = json.loads(path.read_text(encoding='utf-8'))
            s['order'] = [x for x in s['order'] if x not in new]
            for x in new:
                s['steps'].pop(x)
            want = s['order'][at]
            s['cursor'] = at
            common.write_json(path, s)
            s = common.load_run(rid)
            self.assertEqual((s['order'][s['cursor']], s['steps']['download']['status'], s['order']), (want, state, common.step_ids('R')))
        self.assertEqual(want, 'analysis')


if __name__ == '__main__':
    unittest.main()
