"""Read-only loopback server; bounded browser requests and adequate backlog."""
import http.server,urllib.parse,threading,traceback
from pathlib import Path
from maps.urban_scene.server import roots
def make_server(workspace,scene,preview=None,port=0,log=None):
    paths=roots(workspace,scene)
    if preview is not None:paths["/preview/"]=preview
    lock=threading.Lock()
    def record(text):
        if log is None:return
        with lock:
            with Path(log).open("a",encoding="utf8") as f:f.write(str(text)+"\n")
    class Handler(http.server.SimpleHTTPRequestHandler):
        protocol_version="HTTP/1.1"
        # Windows registry MIME defaults can label ES modules text/plain.
        extensions_map=http.server.SimpleHTTPRequestHandler.extensions_map|{".mjs":"text/javascript"}
        def setup(self):
            super().setup();self.connection.settimeout(60)
        def translate_path(self,path):
            u=urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            if u=="/":u="/preview/index.html"
            for prefix,root in paths.items():
                if u.startswith(prefix):
                    p=(root/u[len(prefix):]).resolve()
                    if p.is_relative_to(root.resolve()) and p.is_file():return str(p)
            return str(scene/".unavailable")
        def list_directory(self,path):self.send_error(404);return None
        def end_headers(self):
            self.send_header("Cache-Control","no-cache")
            self.send_header("X-Content-Type-Options","nosniff")
            super().end_headers()
        def log_message(self,fmt,*args):
            if len(args)>1 and str(args[1]).startswith(("4","5")):record(fmt%args)
    class Server(http.server.ThreadingHTTPServer):
        request_queue_size=128
        daemon_threads=True
        def handle_error(self,request,client_address):record(traceback.format_exc())
    srv=Server(("127.0.0.1",port),Handler);record("listening "+str(srv.server_address));return srv
