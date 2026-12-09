"""Read-only loopback HTTP host for R1 review, without importing the simulation owner."""
import argparse, json, mimetypes, threading, urllib.parse, webbrowser
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from functools import partial

def serve(frontend,scene,port=0):
    frontend=Path(frontend).resolve();scene=Path(scene).resolve();m=json.loads((scene/'manifest.json').read_text(encoding='utf-8'));allowed={'manifest.json',*(t['path'] for t in m['tiles'])}
    if not (frontend/'index.html').is_file():raise ValueError('Frontend build missing')
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):self.respond(False)
        def do_HEAD(self):self.respond(True)
        def respond(self,head):
            url=urllib.parse.unquote(urllib.parse.urlsplit(self.path).path)
            if url=='/favicon.ico':
                self.send_response(204);self.end_headers();return
            if url=='/r1-ready':
                b=b'{"mode":"R1_STATIC_REVIEW","traffic":false}';self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(b)));self.end_headers()
                if not head:self.wfile.write(b)
                return
            if url.startswith('/r1-data/'):
                rel=url[len('/r1-data/'):];root=scene
                if rel not in allowed:self.send_error(404);return
            else:root=frontend;rel=url.lstrip('/') or 'index.html'
            try:
                path=(root/rel).resolve()
                if not path.is_relative_to(root) or not path.is_file():self.send_error(404);return
                self.send_response(200);self.send_header('Content-Type',mimetypes.guess_type(path.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(path.stat().st_size));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.end_headers()
                if not head:
                    with path.open('rb') as f:
                        while b:=f.read(1024*256):self.wfile.write(b)
            except (BrokenPipeError,ConnectionResetError):pass
        def log_message(self,fmt,*args):
            if len(args)>1 and str(args[1]).startswith(('4','5')):super().log_message(fmt,*args)
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)

def main():
    p=argparse.ArgumentParser();p.add_argument('--frontend',required=True);p.add_argument('--scene',required=True);p.add_argument('--port',type=int,default=8773);p.add_argument('--open',action='store_true');a=p.parse_args()
    with serve(a.frontend,a.scene,a.port) as s:
        url=f'http://127.0.0.1:{s.server_port}/?r1=1';print('[R1 STATIC]',url,flush=True)
        if a.open:webbrowser.open(url)
        try:s.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':main()
