"""Independent backend launcher. DB must be outside the repository."""
import argparse
import logging
import sys
import threading
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT),str(ROOT/'apps/command-center/backend')]
from cc_backend.api import Settings,create_app


def main():
    p=argparse.ArgumentParser();p.add_argument('--database',type=Path,required=True);p.add_argument('--port',type=int,default=8767);p.add_argument('--observer-port',type=int,default=8766);p.add_argument('--backup',type=Path);p.add_argument('--stdin-shutdown',action='store_true',help='Owned verification launcher only');a=p.parse_args()
    db=a.database.resolve()
    if db.is_relative_to(ROOT) or (a.backup and a.backup.resolve().is_relative_to(ROOT)):p.error('database/backup must be outside repository')
    if not 1<=a.port<=65535 or not 1<=a.observer_port<=65535 or a.port==a.observer_port:p.error('invalid ports')
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(name)s %(message)s')
    if a.backup:
        from cc_backend.storage import Store
        Store(db).backup(a.backup.resolve());return
    import uvicorn
    server=uvicorn.Server(uvicorn.Config(create_app(Settings(db,a.observer_port)),host='127.0.0.1',port=a.port,workers=1,ws_max_size=1024,ws_per_message_deflate=False,timeout_graceful_shutdown=5))
    if a.stdin_shutdown:
        def stop():
            sys.stdin.readline()
            server.should_exit=True
        threading.Thread(target=stop,daemon=True).start()
    server.run()
    if not server.started:raise SystemExit(1)

if __name__=='__main__':main()
