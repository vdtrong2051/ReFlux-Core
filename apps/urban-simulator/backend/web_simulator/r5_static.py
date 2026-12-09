"""Read-only loopback R5 static host, supports immutable baseline + final overlays."""
import argparse,json,mimetypes,urllib.parse,webbrowser,hashlib,gzip
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

def read(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def serve(frontend,root,port=8773):
    frontend=Path(frontend).resolve();root=Path(root).resolve();catalog=read(root/'catalog.json');allowed={};baselines={};revisions={}
    for row in catalog['maps']:
        mid=row['id'];p=(root/mid).resolve()
        if p.parent!=root:raise ValueError('Invalid map ID')
        manifest=p/'CHECKSUMS.json';revisions[mid]=hashlib.sha256(manifest.read_bytes()).hexdigest();allowed[mid]={k:v for k,v in read(manifest).items() if k in ('map.json','preview.png') or k.startswith(('content/','tilesets/'))}
        if (p/'BASELINE.json').is_file():
            info=read(p/'BASELINE.json');base=Path(info['root']).resolve()
            with (base/'CHECKSUMS.json').open('rb') as f:actual=hashlib.file_digest(f,'sha256').hexdigest()
            if actual!=info['checksums_sha256']:raise ValueError('Baseline manifest changed '+mid)
            baselines[mid]=base
    if not (frontend/'index.html').is_file():raise ValueError('Frontend build missing')
    class Handler(BaseHTTPRequestHandler):
        protocol_version='HTTP/1.1'
        def do_GET(self):self.respond(False)
        def do_HEAD(self):self.respond(True)
        def respond(self,head):
            url=urllib.parse.unquote(urllib.parse.urlsplit(self.path).path);digest=None;immutable=False;revision=None
            if url=='/favicon.ico':self.send_response(204);self.send_header('Content-Length','0');self.end_headers();return
            if url=='/r5-data/catalog.json':base=root;rel='catalog.json'
            elif url.startswith('/r5-data/'):
                path=url[len('/r5-data/'):];version=None
                if path.startswith('v/'):
                    version,sep,path=path[2:].partition('/')
                    if not sep:self.send_error(404);return
                parts=path.split('/',1)
                if len(parts)!=2 or parts[0] not in allowed or parts[1] not in allowed[parts[0]]:self.send_error(404);return
                mid,rel=parts;base=root/mid;digest=allowed[mid][rel];revision=revisions[mid]
                if version is not None:
                    if version!=revision:self.send_error(404);return
                    immutable=True
                if not (base/rel).is_file() and mid in baselines:base=baselines[mid]
            else:base=frontend;rel=url.lstrip('/') or 'index.html'
            p=(base/rel).resolve()
            if not p.is_relative_to(base.resolve()) or not p.is_file():self.send_error(404);return
            try:
                stat=p.stat();cache='private, max-age=31536000, immutable' if immutable else 'private, no-cache';etag='"'+(digest or f'{stat.st_mtime_ns:x}-{stat.st_size:x}')+'"';is_json=p.suffix=='.json';compress=is_json and 'gzip' in self.headers.get('Accept-Encoding','')
                # ETag represents variant; private cache revalidates across runs and ports.
                if compress:etag=etag[:-1]+'-gz"'
                if self.headers.get('If-None-Match')==etag:
                    self.send_response(304);self.send_header('ETag',etag);self.send_header('Cache-Control',cache);self.send_header('Vary','Accept-Encoding');
                    if revision:self.send_header('X-ReFlux-Revision',revision)
                    self.end_headers();return
                data=gzip.compress(p.read_bytes(),compresslevel=3,mtime=0) if compress else None
                self.send_response(200);self.send_header('Content-Type','model/gltf-binary' if p.suffix=='.glb' else mimetypes.guess_type(p.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(len(data) if data is not None else stat.st_size));self.send_header('Cache-Control',cache);self.send_header('ETag',etag);self.send_header('Vary','Accept-Encoding');self.send_header('X-Content-Type-Options','nosniff')
                if revision:self.send_header('X-ReFlux-Revision',revision)
                if compress:self.send_header('Content-Encoding','gzip')
                self.end_headers()
                if not head:
                    if data is not None:self.wfile.write(data)
                    else:
                        with p.open('rb') as f:
                            while data:=f.read(256*1024):self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError):pass
        def log_message(self,fmt,*args):
            if len(args)>1 and str(args[1]).startswith(('4','5')):super().log_message(fmt,*args)
    return ThreadingHTTPServer(('127.0.0.1',port),Handler)

def main():
    p=argparse.ArgumentParser();p.add_argument('--frontend',required=True);p.add_argument('--root',required=True);p.add_argument('--port',type=int,default=8773);p.add_argument('--open',action='store_true');a=p.parse_args()
    with serve(a.frontend,a.root,a.port) as s:
        url=f'http://127.0.0.1:{s.server_port}/?r5=1';print('[R5 STATIC]',url,flush=True)
        if a.open:webbrowser.open(url)
        try:s.serve_forever()
        except KeyboardInterrupt:pass
if __name__=='__main__':main()
