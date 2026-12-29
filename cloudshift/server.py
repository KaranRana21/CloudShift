"""Dependency-free, local-only HTTP demo with scoped POST command requests."""
from __future__ import annotations
import argparse
import json
import secrets
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from .engine import Engine, Conflict, NotFound

STATIC = Path(__file__).parent / 'static'
MAX_BODY = 32768


def make_server(engine, host='127.0.0.1', port=8765):
    token = secrets.token_urlsafe(32)
    allowed = {'localhost', '127.0.0.1', '[::1]'}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def write(self, payload, code=200, content_type='application/json; charset=utf-8'):
            body = json.dumps(payload).encode() if isinstance(payload, (dict,list)) else payload
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
        def host_valid(self):
            return self.headers.get('Host','').split(':')[0] in allowed
        def do_GET(self):
            if not self.host_valid():
                return self.write({'error':'Unexpected Host'},403)
            try:
                if self.path == '/api/snapshot':
                    return self.write(engine.snapshot())
                if self.path == '/api/session':
                    return self.write({'token': token})
                file = {'/':'index.html', '/app.js':'app.js','/style.css':'style.css'}.get(self.path)
                if file:
                    mime = {'.html':'text/html','.js':'text/javascript','.css':'text/css'}[Path(file).suffix]
                    return self.write((STATIC/file).read_bytes(), content_type=mime+'; charset=utf-8')
                self.write({'error':'not found'},404)
            except (BrokenPipeError, ConnectionResetError):
                pass
        def do_POST(self):
            if not self.host_valid() or not secrets.compare_digest(self.headers.get('X-CloudShift-Token',''),token):
                return self.write({'error':'Invalid local session'},403)
            if self.path != '/api/commands':
                return self.write({'error':'not found'},404)
            try:
                n = int(self.headers.get('Content-Length','0'))
                if not 0 < n <= MAX_BODY:
                    return self.write({'error':'Invalid content length'},413)
                doc = json.loads(self.rfile.read(n))
                if not isinstance(doc,dict):
                    raise ValueError('Object required')
                result = engine.command(doc.get('action'),doc.get('actor'),
                                        self.headers.get('Idempotency-Key'),doc.get('job'))
                self.write(result)
            except (ValueError, TypeError, json.JSONDecodeError) as e:
                self.write({'error':str(e)},400)
            except Conflict as e:
                self.write({'error':str(e)},409)
            except NotFound:
                self.write({'error':'Unknown job'},404)
    return ThreadingHTTPServer((host,port),Handler)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default='cloudshift.db')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--count', type=int, default=18)
    args = parser.parse_args()
    engine = Engine(args.db)
    if not engine.snapshot()['jobs']:
        engine.seed(args.count)
    server = make_server(engine, port=args.port)
    print(f'CloudShift running locally at http://127.0.0.1:{server.server_port}',flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()

if __name__ == '__main__':
    main()
