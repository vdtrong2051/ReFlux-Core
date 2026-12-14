"""Local native live preview and observation on one SessionService owner."""
import argparse,hmac,os,secrets,sys,mimetypes
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"apps/command-center/backend"),str(ROOT/"apps/urban-simulator/backend")]
from maps.canonical import model
from maps.urban_scene import build,server
from maps.urban_scene.reconstruct import verified_manifest
from core.simulation.native_session import make_kernel
from core.simulation.service import SessionService
from adapters.websocket.api import create_app
from fastapi import Request,HTTPException
from fastapi.responses import RedirectResponse,HTMLResponse
from fastapi.staticfiles import StaticFiles

def make_app(setup,scene,runtime,admin,observer):
    # Windows registry MIME mappings may classify .mjs as text/plain. Native
    # preview must serve the same module contract as the dedicated QA server.
    mimetypes.add_type("text/javascript",".mjs")
    doc=model.load(runtime/"runtime.json")
    m=verified_manifest(setup,scene,model.sha(scene/"manifest.json"))
    if m["network_sha256"]!=doc["network_sha256"]:raise ValueError("live scene/native mismatch")
    ref=build.Reference(model.load(scene/"scene.json")["native_location"])
    service=SessionService(lambda:make_kernel(runtime,doc),live=True)
    app=create_app(service,{admin:{"audience":"truth","actor":"ioc","admin":True},
                            observer:{"audience":"observation","actor":"observer","admin":False}},root=ROOT)
    @app.get("/")
    async def home():return RedirectResponse("/preview/index.html?live=1")
    @app.get("/api/v1/native-frame")
    async def native_frame(request:Request):
        token=request.headers.get("x-reflux-token","")
        if not hmac.compare_digest(token,admin):raise HTTPException(403,"TRUTH_TOKEN_REQUIRED")
        d=await service.call("view","truth");t=d["traffic"] or {};s=d["session"];vs=[]
        for v in t.get("vehicles",[]):
            xyz=v["position_sumo"];p=ref.geographic(xyz)
            vs.append({"id":v["vehicle_id"],"class":v["type_id"],"lane":v["lane_id"],"xyz":xyz,
                       "position":p,"ecef":ref.point(xyz),"heading":v["heading_deg"],"speed":v["speed_mps"]})
        return {"status":s["status"],"time":s["simulation_ms"]/1000,"vehicles":vs,
                "signals":t.get("signals",[]),"network_sha256":s["network_hash"],
                "identity":{k:s[k] for k in ("session_id","run_id","map_revision","network_hash","tick","simulation_ms")},
                "event_sequence":[e["seq"] for e in d["events"]]}
    @app.get("/native-observation",response_class=HTMLResponse)
    async def observation():
        return """<!doctype html><html lang=vi><meta charset=utf-8><title>ReFlux — Native observation</title>
<style>body{font:16px system-ui;margin:24px;color:#17334a}table{border-collapse:collapse;width:100%}td,th{padding:6px;border-bottom:1px solid #ddd;text-align:left}</style>
<h1>ReFlux — Command Center</h1><p id=s>Chưa kết nối</p><p id=e></p><table><thead><tr><th>Native lane</th><th>Xe</th><th>Tốc độ m/s</th><th>Đang dừng</th><th>Lượt vào/tick</th></tr></thead><tbody id=t></tbody></table>
<script>const token=prompt('Observer token');async function tick(){try{const r=await fetch('/api/v1/session',{headers:{'x-reflux-token':token}});if(!r.ok)throw Error(r.status);const d=await r.json(),o=d.observation;document.querySelector('#s').textContent=d.session.status+' | tick '+d.session.tick+' | '+o.status;document.querySelector('#e').textContent=o.road_notice?JSON.stringify(o.road_notice):'';const tbody=document.querySelector('#t');tbody.replaceChildren();for(const x of o.traffic||[]){const tr=document.createElement('tr');for(const v of [x.lane_id,x.count,x.speed_mps?.toFixed(2)??'—',x.halting_count,x.entries_this_tick]){const td=document.createElement('td');td.textContent=v;tr.append(td)}tbody.append(tr)}setTimeout(tick,500)}catch(e){document.querySelector('#s').textContent='Lỗi '+e}}if(token)tick()</script>"""
    for prefix,p in server.roots(ROOT,scene).items():app.mount(prefix.rstrip("/"),StaticFiles(directory=p,html=True),name=prefix.strip("/"))
    return app

def main():
    p=argparse.ArgumentParser();p.add_argument("--setup",type=Path,required=True);p.add_argument("--scene",type=Path,required=True);p.add_argument("--runtime",type=Path,required=True);p.add_argument("--port",type=int,default=8773);a=p.parse_args()
    admin=secrets.token_urlsafe(24);observer=secrets.token_urlsafe(24)
    print("Urban token:",admin,flush=True);print("Command Center token:",observer,flush=True)
    print(f"Urban: http://127.0.0.1:{a.port}/",flush=True);print(f"Observation: http://127.0.0.1:{a.port}/native-observation",flush=True)
    import uvicorn
    uvicorn.run(make_app(a.setup,a.scene,a.runtime,admin,observer),host="127.0.0.1",port=a.port,access_log=False)
if __name__=="__main__":main()
