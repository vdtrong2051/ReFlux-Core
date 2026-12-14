"""Exercise a real local browser against the existing single-owner service."""
from __future__ import annotations
import importlib.util,os,secrets,socket,subprocess,threading,time
from pathlib import Path

def verify(workspace,setup,scene,runtime,out):
    import uvicorn
    spec=importlib.util.spec_from_file_location("native_preview",workspace/"scripts/s1/run_native_session.py")
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    admin,observer=secrets.token_urlsafe(24),secrets.token_urlsafe(24)
    app=module.make_app(setup,scene,runtime,admin,observer)
    out.mkdir(parents=True,exist_ok=True)
    sock=socket.socket();sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,access_log=False,log_level="warning"))
    thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
    try:
        deadline=time.monotonic()+30
        while not server.started:
            if not thread.is_alive() or time.monotonic()>deadline:raise RuntimeError("native session server did not start")
            time.sleep(.05)
        env=dict(os.environ,REFLUX_QA_ADMIN=admin,REFLUX_QA_OBSERVER=observer)
        front=workspace/"apps/urban-simulator/frontend"
        with (out/"browser.log").open("wb") as log:
            result=subprocess.run(["node",str(front/"scripts/qa-live-map.mjs"),f"http://127.0.0.1:{port}/preview/index.html",str(out),str(front)],cwd=workspace,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=300)
        from maps.canonical import model
        report=model.load(out/"live_browser.json")
        if result.returncode or report["status"]!="PASS":raise RuntimeError("live browser synchronization failed: "+str(out/"live_browser.json"))
        return report
    finally:
        server.should_exit=True;thread.join(timeout=30);sock.close()
        if thread.is_alive():raise RuntimeError("native browser server did not close")
