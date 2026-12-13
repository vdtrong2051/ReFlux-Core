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

def make_server(workspace,scene,port=0):
    paths=roots(workspace,scene)
    class Handler(http.server.SimpleHTTPRequestHandler):
        def translate_path(self,path):
            u=urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            if u=="/":u="/preview/index.html"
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
    a=p.parse_args()
    if not (a.scene/"scene.json").is_file():raise RuntimeError("scene.json missing")
    manifest=model.load(a.scene/"manifest.json")
    if manifest.get("scene_sha256")!=model.sha(a.scene/"scene.json"):
        raise RuntimeError("scene contract hash mismatch")
    server=make_server(a.workspace.resolve(),a.scene.resolve(),a.port)
    print(f"ReFlux M01 Preview: http://127.0.0.1:{server.server_port}/",flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close()
if __name__=="__main__":main()
