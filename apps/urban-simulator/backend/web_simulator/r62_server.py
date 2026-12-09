"""Local live traffic preview using the proven R6.1 static server.
The R5 endpoint remains read-only; only local R6.2 control calls mutate session state.
"""
from __future__ import annotations
import argparse,json,urllib.parse,webbrowser
from pathlib import Path
from r62_runtime import Owner,resolve_inputs
from r5_static import serve

def make_server(frontend,root,owner,port):
 server=serve(frontend,root,port);base=server.RequestHandlerClass
 class Handler(base):
  def json_response(self,d,code=200):
   data=json.dumps(d,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode('utf-8');self.send_response(code);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)));self.send_header('X-Content-Type-Options','nosniff');self.end_headers();self.wfile.write(data)
  def do_GET(self):
   url=urllib.parse.urlsplit(self.path)
   if url.path=='/r62-api/state':
    d=owner.get();known=urllib.parse.parse_qs(url.query).get('known',[''])[0]
    if known==str(d.get('run_id')):d.pop('heads',None)
    self.json_response(d);return
   super().do_GET()
  def do_POST(self):
   if urllib.parse.urlsplit(self.path).path!='/r62-api/control':self.send_error(404);return
   host=self.headers.get('Host','');origin=self.headers.get('Origin');allowed=f'127.0.0.1:{server.server_port}'
   if host!=allowed or origin not in (None,'http://'+allowed):self.json_response({'error':'Local origin required'},403);return
   try:
    n=int(self.headers.get('Content-Length','0'))
    if not 0<n<=4096 or self.headers.get_content_type()!='application/json':raise ValueError('Invalid JSON request length/type')
    self.json_response(owner.request(json.loads(self.rfile.read(n))))
   except Exception as e:self.json_response({'error':str(e)},409)
 server.RequestHandlerClass=Handler
 return server

def main():
 p=argparse.ArgumentParser();p.add_argument('--setup',type=Path,required=True);p.add_argument('--frontend',type=Path,required=True);p.add_argument('--logs',type=Path,required=True);p.add_argument('--port',type=int,default=8774);p.add_argument('--open',action='store_true');a=p.parse_args();root,inputs=resolve_inputs(a.setup);o=Owner(inputs,a.logs)
 with make_server(a.frontend,root,o,a.port) as s:
  o.thread.start();url=f'http://127.0.0.1:{s.server_port}/?r5=1&r62=1';print('[R6.2 DEVELOPMENT PREVIEW]',url,flush=True)
  if a.open:webbrowser.open(url)
  try:s.serve_forever()
  except KeyboardInterrupt:pass
  finally:o.close()
if __name__=='__main__':main()
