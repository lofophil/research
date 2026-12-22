"""Loopback bridge for n8n. Fixed actions only, every request needs the local token.

n8n decides when (H2 webhook, daily, weekly); this process decides what is allowed. It accepts a run id, never text,
URLs, channels or commands. Publishing still requires Phil's frozen H2 approval inside the run record."""
import sys, os, json, hmac, secrets, re
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from common import ROOT, registry

TOKEN_FILE = Path(os.environ['LOCALAPPDATA']) / 'AI_Workflow/bridge.token'


def token():
    if not TOKEN_FILE.exists():
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(secrets.token_urlsafe(32), encoding='ascii')
    return TOKEN_FILE.read_text(encoding='ascii').strip()


def act(path, body):
    if path == '/publish':
        import publisher
        run = str(body.get('run', ''))
        if not re.fullmatch(r'[RSE]-\d{8}-\d{6}(-\d+)?', run):
            raise ValueError('运行编号无效')
        result = publisher.publish_run(run)
        import integrations
        if not os.environ.get('AIWF_NOSYNC'):
            integrations.notify(run, 'publish')
        return dict(run=run, channels=result)
    if path == '/metrics':
        import publisher, gitsync
        if gitsync.due():  # n8n calls this every day at 09:00, also when the workbench is closed
            gitsync.trigger()
        return dict(runs=publisher.sync_metrics())
    if path == '/weekly':
        sys.path.insert(0, str(ROOT / '00_Platform/07_System_Configuration'))
        import weekly_github
        return dict(report=weekly_github.main())
    raise KeyError(path)


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, obj):
        raw = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self.reply(200, dict(status='ok')) if self.path == '/health' else self.reply(404, {})

    def do_POST(self):
        if not hmac.compare_digest(self.headers.get('X-AIWF-Token', ''), token()):
            return self.reply(403, dict(error='forbidden'))
        try:
            size = int(self.headers.get('Content-Length') or 0)
            if size > 4096:
                return self.reply(413, {})
            self.reply(200, act(self.path, json.loads(self.rfile.read(size) or b'{}')))
        except KeyError:
            self.reply(404, dict(error='未知动作'))
        except Exception as e:
            self.reply(409, dict(error=str(e)[:400]))

    def log_message(self, *_):
        pass


def serve():
    token()
    ThreadingHTTPServer(('127.0.0.1', registry()['integrations']['bridge']['port']), Handler).serve_forever()


if __name__ == '__main__':
    serve()
