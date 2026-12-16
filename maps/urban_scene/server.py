"""Loopback-only preview server. Exposes only three explicit read-only roots."""
from __future__ import annotations
import argparse, functools, http.server, mimetypes, os, threading, urllib.parse
from pathlib import Path
from maps.canonical import model

def roots(workspace,scene):
    front=workspace/"apps/urban-simulator/frontend"
    cesium=front/"node_modules/cesium/Build/Cesium"
    if not (cesium/"Cesium.js").is_file():cesium=front/"public/vendor/cesium"
    if not (cesium/"Cesium.js").is_file():raise FileNotFoundError("Cesium local distribution missing; reuse existing frontend npm cache")
    return {"/preview/":front/"public/map-preview","/scene/":scene,"/assets/":front/"public/assets","/cesium/":cesium}

def make_server(workspace,scene,port=0,coordination=None):
    paths=roots(workspace,scene)
    if coordination is not None:
        roads=coordination/'road-lines.json'
        document=model.load(roads)
        bound=model.load(scene/'scene.json')
        if any(document.get(k)!=bound.get(k) for k in ('map_key','native_revision','network_sha256')):
            raise ValueError('coordination view belongs to a different native network')
    class Handler(http.server.SimpleHTTPRequestHandler):
        extensions_map=http.server.SimpleHTTPRequestHandler.extensions_map|{'.mjs':'text/javascript','.js':'text/javascript'}
        def translate_path(self,path):
            u=urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            if u=="/":u="/preview/index.html"
            if coordination is not None and u=='/coordination/road-lines.json':return str(roads)
            for prefix,root in paths.items():
                if u.startswith(prefix):
                    rel=u[len(prefix):];p=(root/rel).resolve()
                    if p.is_relative_to(root.resolve()) and p.is_file():return str(p)
            return str(scene/".unavailable")
        def list_directory(self,path):
            self.send_error(404);return None
        def end_headers(self):
            self.send_header("Cache-Control","no-cache");self.send_header("X-Content-Type-Options","nosniff")
            super().end_headers()
        def log_message(self,*args):pass
    return http.server.ThreadingHTTPServer(("127.0.0.1",port),Handler)

def main():
    p=argparse.ArgumentParser();p.add_argument("--workspace",type=Path,required=True);p.add_argument("--scene",type=Path,required=True);p.add_argument("--port",type=int,default=8773)
    p.add_argument('--coordination',type=Path,help='directory containing the verified coordination view')
    a=p.parse_args()
    if not (a.scene/"scene.json").is_file():raise RuntimeError("scene.json missing")
    manifest=model.load(a.scene/"manifest.json")
    if manifest.get("scene_sha256")!=model.sha(a.scene/"scene.json"):
        raise RuntimeError("scene contract hash mismatch")
    coordination=a.coordination.resolve() if a.coordination is not None else None
    from maps.urban_scene.preview_server import make_server as make_preview_server
    server=make_preview_server(a.workspace.resolve(),a.scene.resolve(),port=a.port,coordination=coordination)
    query='?coordination=1' if coordination is not None else ''
    print(f"ReFlux Preview: http://127.0.0.1:{server.server_port}/{query}",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=="__main__":main()
