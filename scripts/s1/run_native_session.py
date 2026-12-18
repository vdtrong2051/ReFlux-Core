"""Local native live preview and observation on one SessionService owner."""
import argparse,hmac,os,secrets,sys,mimetypes
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"apps/command-center/backend"),str(ROOT/"apps/urban-simulator/backend")]
from maps.canonical import model
from maps.urban_scene import build,server
from maps.urban_scene.reconstruct import verified_manifest
from core.simulation.native_session import make_kernel, prepare
from maps import registry
from fastapi.responses import FileResponse
import json
from core.simulation.service import SessionService
from adapters.websocket.api import create_app
from fastapi import Request,HTTPException
from fastapi.responses import RedirectResponse,HTMLResponse
from fastapi.staticfiles import StaticFiles

def resolve_probe(setup: Path, key: str, runtime: Path, profile=None):
    entry = registry.catalog(ROOT)["maps"][key]
    folder, native = registry.native_package(setup, entry)
    pin = entry["scene"]
    scene = registry.resolve_path(setup / "Data/Compiled", pin["revision"])
    manifest = verified_manifest(setup, scene, pin["manifest_sha256"])
    identity = dict(map_key=key, native_revision=native["revision"],
                    network_sha256=native["network_sha256"])
    bound = model.load(scene / "scene.json")
    for record in (manifest, bound):
        if any(record.get(k) != v for k, v in identity.items()):
            raise ValueError("scene/native identity")
    if (manifest["geometry_sha256"] != native["geometry_sha256"]
            or manifest["scene_sha256"] != pin["scene_sha256"]
            or model.sha(scene / "scene.json") != pin["scene_sha256"]):
        raise ValueError("scene geometry or checksum")

    source = ROOT / "config/maps/coordination-registry.json"
    record = model.load(source)[key]
    if record["native"] != folder.name or record["scene"] != scene.name:
        raise ValueError("coordination registry revision")
    if "coordination" in entry and entry["coordination"] != record["coordination"]:
        raise ValueError("coordination catalog mismatch")
    artifacts = record["coordination"]
    identity["native_manifest_sha256"] = entry["native"]["manifest_sha256"]
    for name in ("network.json", "road-lines.json", "report.json"):
        path = registry.resolve_path(setup / "Data/Compiled", artifacts[name]["path"])
        if model.sha(path) != artifacts[name]["sha256"]:
            raise ValueError("coordination checksum " + name)
        artifacts[name]["path"] = str(path)
        data = model.load(path)
        if any(data.get(k) != v for k, v in identity.items()):
            raise ValueError("coordination identity " + name)
        if name == "network.json":
            graph = data
    remapped = setup / "Data/Runtime" / ("scenario-" + native["revision"]) if profile else None
    if remapped is not None and "runtime" in entry:
        binding = entry["runtime"]
        if binding["path"] != remapped.name or model.sha(remapped / "manifest.json") != binding["manifest_sha256"]:
            raise ValueError("scenario catalog mismatch")
    runtime.mkdir(parents=True, exist_ok=False)
    doc = prepare(ROOT, folder, native, runtime, remapped, probes_only=True, coordination=graph, profile=profile)
    doc.update(scene=pin, coordination=artifacts, registry=str(source))
    model.save(runtime / "runtime.json", doc)
    return scene, graph


def make_app(setup,scene,runtime,admin,observer,*,graph=None,shutdown=None,optimizer_mode="OBSERVE"):
    # Windows registry MIME mappings may classify .mjs as text/plain. Native
    # preview must serve the same module contract as the dedicated QA server.
    mimetypes.add_type("text/javascript",".mjs")
    doc=model.load(runtime/"runtime.json")
    types = {"car": "passenger"}
    m=verified_manifest(setup,scene,model.sha(scene/"manifest.json")) if graph is None else graph
    if m["network_sha256"]!=doc["network_sha256"]:raise ValueError("live scene/native mismatch")
    ref=build.Reference(model.load(scene/"scene.json")["native_location"])
    from core.optimizer import OptimizerConfig, OptimizerMode
    opt_cfg=OptimizerConfig(mode=OptimizerMode(optimizer_mode))
    service=SessionService(lambda:make_kernel(runtime,doc,optimizer_config=opt_cfg,enable_infrastructure=bool(doc.get("infrastructure"))),live=True)
    app=create_app(service,{admin:{"audience":"truth","actor":"ioc","admin":True},
                            observer:{"audience":"observation","actor":"observer","admin":False}},root=ROOT,shutdown=shutdown)
    if graph is not None:
        @app.get("/coordination/road-lines.json")
        async def roads():
            return FileResponse(doc["coordination"]["road-lines.json"]["path"])

        @app.get("/api/v1/coordination")
        async def turns(request: Request, edge: str, vehicle_class: str = "passenger"):
            if not hmac.compare_digest(request.headers.get("x-reflux-token", ""), admin):
                raise HTTPException(403, "TRUTH_TOKEN_REQUIRED")
            session = (await service.call("view", "truth"))["session"]
            if session["network_hash"] != graph["network_sha256"] or session["map_revision"] != graph["native_revision"]:
                raise HTTPException(409, "SESSION_NETWORK_MISMATCH")
            successors = graph["successors"].get(vehicle_class, {})
            if edge not in successors:
                raise HTTPException(404, "EDGE_OR_CLASS_NOT_RETAINED")
            return dict(session_id=session["session_id"], network_sha256=session["network_hash"],
                        edge=edge, mapping=graph["edges"][edge], successors=successors[edge])
    @app.get("/")
    async def home():return RedirectResponse("/preview/index.html?live=1" + ("&coordination=1" if graph is not None else ""))
    @app.get("/api/v1/native-frame")
    async def native_frame(request:Request):
        token=request.headers.get("x-reflux-token","")
        if not hmac.compare_digest(token,admin):raise HTTPException(403,"TRUTH_TOKEN_REQUIRED")
        d=await service.call("view","truth");t=d["traffic"] or {};s=d["session"];vs=[]
        for v in t.get("vehicles",[]):
            xyz=v["position_sumo"];p=ref.geographic(xyz)
            vs.append({"id":v["vehicle_id"],"class":types.get(v["type_id"],v["type_id"]),"lane":v["lane_id"],"xyz":xyz,
                       "position":p,"ecef":ref.point(xyz),"heading":v["heading_deg"],"speed":v["speed_mps"]})
        return {"status":s["status"],"time":s["simulation_ms"]/1000,"vehicles":vs,
                "signals":t.get("signals",[]),"network_sha256":s["network_hash"],
                "identity":{k:s[k] for k in ("session_id","run_id","map_revision","network_hash","tick","simulation_ms")},
                "profile":doc.get("profile"),"road_notice":(d.get("observation") or {}).get("road_notice"),
                "event_sequence":[e["seq"] for e in d["events"]]}
    @app.get("/native-observation",response_class=HTMLResponse)
    async def observation():
        return """<!doctype html><html lang=vi><meta charset=utf-8><title>ReFlux — Native observation & Optimizer</title>
<style>body{font:15px system-ui;margin:20px;color:#17334a}table{border-collapse:collapse;width:100%;margin-bottom:16px}td,th{padding:6px;border-bottom:1px solid #ddd;text-align:left}button,select{padding:4px 8px;margin-right:6px}.card{border:1px solid #d5e0ea;border-radius:6px;padding:12px;margin-bottom:14px}</style>
<h1>ReFlux — Command Center</h1><p id=s>Chưa kết nối</p><p id=e></p>
<div class=card><strong>Traffic Optimizer</strong> | Mode: <span id=om>-</span> | Fallback: <span id=of>-</span> | Proposals: <span id=op>0</span> | Executed: <span id=oe>0</span>
<div><label>Mode <select id=msel><option>OBSERVE</option><option>MANUAL</option><option>AUTOMATIC</option><option>DISABLED</option></select></label><button onclick="setMode()">Apply Mode (Admin)</button><input id=adm placeholder="Admin token (for mode/approve)" size=28></div>
<h3>Congestion & Incidents</h3><table><thead><tr><th>Edge</th><th>State</th><th>Source</th><th>Speed m/s</th><th>Halting</th></tr></thead><tbody id=det></tbody></table>
<h3>Optimizer Decisions</h3><table><thead><tr><th>ID</th><th>Target</th><th>Action</th><th>Approval</th><th>Execution</th><th>Reason</th><th>Action</th></tr></thead><tbody id=dec></tbody></table></div>
<h3>Native Lanes</h3><table><thead><tr><th>Native lane</th><th>Xe</th><th>Tốc độ m/s</th><th>Đang dừng</th><th>Lượt vào/tick</th></tr></thead><tbody id=t></tbody></table>
<script>const token=prompt('Observer or Admin token');
async function setMode(){const adm=document.querySelector('#adm').value||token;const mode=document.querySelector('#msel').value;await fetch('/api/v1/optimizer/mode',{method:'POST',headers:{'x-reflux-token':adm,'content-type':'application/json'},body:JSON.stringify({mode})});}
async function actDec(id,verb){const adm=document.querySelector('#adm').value||token;await fetch('/api/v1/optimizer/decisions/'+id+'/'+verb,{method:'POST',headers:{'x-reflux-token':adm}});}
async function tick(){try{const r=await fetch('/api/v1/session',{headers:{'x-reflux-token':token}});if(!r.ok)throw Error(r.status);const d=await r.json(),o=d.observation;document.querySelector('#s').textContent=d.session.status+' | tick '+d.session.tick+' | '+o.status;document.querySelector('#e').textContent=o.road_notice?JSON.stringify(o.road_notice):'';const tbody=document.querySelector('#t');tbody.replaceChildren();for(const x of o.traffic||[]){const tr=document.createElement('tr');for(const v of [x.lane_id,x.count,x.speed_mps?.toFixed(2)??'—',x.halting_count,x.entries_this_tick]){const td=document.createElement('td');td.textContent=v;tr.append(td)}tbody.append(tr)}
const ro=await fetch('/api/v1/optimizer',{headers:{'x-reflux-token':token}});if(ro.ok){const opt=await ro.json();document.querySelector('#om').textContent=opt.mode;document.querySelector('#of').textContent=opt.fallback_active?(opt.fallback_reason||'ACTIVE'):'OK';document.querySelector('#op').textContent=opt.counters.proposals;document.querySelector('#oe').textContent=opt.counters.executed;const db=document.querySelector('#det');db.replaceChildren();for(const x of opt.detections||[]){const tr=document.createElement('tr');for(const v of [x.location.edge_id,x.state,x.source,x.supporting_measurements.speed_mps??'—',x.supporting_measurements.halting_count]){const td=document.createElement('td');td.textContent=v;tr.append(td)}db.append(tr)}}
const rd=await fetch('/api/v1/optimizer/decisions?limit=15',{headers:{'x-reflux-token':token}});if(rd.ok){const dj=await rd.json();const dc=document.querySelector('#dec');dc.replaceChildren();for(const x of dj.items||[]){const tr=document.createElement('tr');for(const v of [x.decision_id,x.target,x.action_type,x.approval_state,x.execution_result,x.reason]){const td=document.createElement('td');td.textContent=v;tr.append(td)}const td=document.createElement('td');if(x.approval_state==='PROPOSED'){const b1=document.createElement('button');b1.textContent='Approve';b1.onclick=()=>actDec(x.decision_id,'approve');const b2=document.createElement('button');b2.textContent='Reject';b2.onclick=()=>actDec(x.decision_id,'reject');td.append(b1,b2)}tr.append(td);dc.append(tr)}}
setTimeout(tick,800)}catch(e){document.querySelector('#s').textContent='Lỗi '+e}}if(token)tick()</script>"""
    for prefix,p in server.roots(ROOT,scene).items():app.mount(prefix.rstrip("/"),StaticFiles(directory=p,html=True),name=prefix.strip("/"))
    return app

def main():
    p = argparse.ArgumentParser()
    p.add_argument("--setup", type=Path, required=True)
    source = p.add_mutually_exclusive_group(required=True)
    source.add_argument("--scene", type=Path)
    source.add_argument("--map", choices=registry.MAPS)
    p.add_argument("--runtime", type=Path, required=True)
    p.add_argument("--port", type=int, default=8773)
    p.add_argument("--active-file", type=Path)
    p.add_argument("--profile", help="Admitted native demand profile or event arm")
    p.add_argument("--optimizer-mode", choices=["DISABLED", "OBSERVE", "MANUAL", "AUTOMATIC"], default="OBSERVE")
    a = p.parse_args()
    graph = None
    if a.map:
        print("Native S1", a.map, a.profile or "probes only", flush=True)
        a.scene, graph = resolve_probe(a.setup.resolve(), a.map, a.runtime, a.profile)
    admin=secrets.token_urlsafe(24);observer=secrets.token_urlsafe(24)
    print("Urban token:",admin,flush=True);print("Command Center token:",observer,flush=True)
    print(f"Urban: http://127.0.0.1:{a.port}/",flush=True);print(f"Observation: http://127.0.0.1:{a.port}/native-observation",flush=True)
    import uvicorn
    def shutdown():
        instance.should_exit = True
    app = make_app(a.setup,a.scene,a.runtime,admin,observer,graph=graph,shutdown=shutdown,optimizer_mode=a.optimizer_mode)
    instance = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, access_log=False))
    active = a.active_file
    if active:
        if active.resolve().is_relative_to(ROOT):
            p.error("Active file must be outside Git workspace")
        with active.open("x", encoding="utf-8") as stream:
            json.dump(dict(pid=os.getpid(), port=a.port, token=admin, out=str(a.runtime)), stream)
    try:
        instance.run()
        if not instance.started:
            raise RuntimeError("Native server did not start")
    finally:
        if active:
            active.unlink(missing_ok=True)
if __name__=="__main__":main()
