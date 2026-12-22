"""Offline test for starting and stopping the local services: a slow stand-in server on spare ports, in a copy of the platform folder."""
import sys, os, json, shutil, socket, subprocess, tempfile, threading, time, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
TMP = Path(tempfile.mkdtemp(prefix='aiwf_svc_')).resolve()
WORK = TMP / '00_Platform/06_Python_Workers'
SERVER = '''import sys, time, json
from http.server import BaseHTTPRequestHandler, HTTPServer
time.sleep(3)  # slow to get ready, like the real one
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'{"status":"ok"}')
    def log_message(self, *a): pass
port = int(sys.argv[1])
while True:  # takes the next port when its own is busy, like the real one
    try: s = HTTPServer(('127.0.0.1', port), H); break
    except OSError: port += 1
s.serve_forever()
'''


def free():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class ServicesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        WORK.mkdir(parents=True)
        os.environ.update(LOCALAPPDATA=str(TMP / 'local'), AIWF_ROOT=str(TMP))
        shutil.copy(HERE / 'common.py', WORK)
        (TMP / '00_Platform/01_Paperclip').mkdir()
        cls.fake = TMP / '00_Platform/01_Paperclip/fake.py'
        cls.fake.write_text(SERVER, encoding='utf-8')
        cls.port = free()
        text = (HERE / 'services.py').read_text(encoding='utf-8')
        a, b = text.index('APPS = {'), text.index('NO_WINDOW =')
        text = text[:a] + f"APPS = {{'paperclip': ({cls.port}, '/')}}\n" + text[b:]
        a, b = text.index('def args(app):'), text.index('def _postgres(env):')
        text = text[:a] + f"def args(app):\n    return PLATFORM, dict(os.environ), [PYTHON, '-I', r'{cls.fake}', '{cls.port}']\n\n\n" + text[b:]
        (WORK / 'services.py').write_text(text, encoding='utf-8')
        sys.path.insert(0, str(WORK))
        import services
        cls.s = services

    def tearDown(self):
        self.s.stop()

    def servers(self):
        return [p for p in self.s._processes('paperclip')]

    def test_two_starts_give_one_server(self):
        out = []
        both = [threading.Thread(target=lambda: out.append(self.s.start(wait=20))) for _ in range(2)]
        [t.start() for t in both]
        [t.join() for t in both]
        self.assertEqual(out, [dict(paperclip=True)] * 2)
        self.assertEqual(len(self.servers()), 2)  # one runner and its server

    def test_a_second_runner_ends_at_once(self):
        cmd = [self.s.PYTHON, '-I', '-B', str(WORK / 'services.py'), 'run', 'paperclip']
        first = subprocess.Popen(cmd)
        time.sleep(1)
        self.assertEqual(subprocess.run(cmd, timeout=10).returncode, 0)
        self.assertIsNone(first.poll())

    def test_stop_also_ends_a_leftover_without_its_port(self):
        self.s.start(wait=20)
        left = subprocess.Popen([self.s.PYTHON, '-I', str(self.fake), str(self.port)])  # gets another port
        other = subprocess.Popen([self.s.PYTHON, '-c', 'import time; time.sleep(60)', 'paperclip'])  # not ours
        time.sleep(4)
        self.assertEqual(self.s.stop(), dict(paperclip=False))
        self.assertIsNotNone(left.wait(5))
        self.assertIsNone(other.poll())
        other.kill()
        self.assertEqual(self.servers(), [])


if __name__ == '__main__':
    try:
        unittest.main()
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
