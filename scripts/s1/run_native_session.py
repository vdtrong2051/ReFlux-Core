"""Local native live preview and observation on one SessionService owner (OC-06B)."""

from __future__ import annotations

import argparse
import mimetypes
import os
from pathlib import Path
import secrets
import sys
import json

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT),
    str(ROOT / "apps/command-center/backend"),
    str(ROOT / "apps/urban-simulator/backend"),
]

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from adapters.websocket.api import create_app
from adapters.websocket.auth import Role, is_valid_host_and_origin
from core.simulation.native_session import make_kernel, prepare
from core.simulation.service import SessionService
from maps import registry
from maps.canonical import model
from maps.urban_scene import build, server
from maps.urban_scene.reconstruct import verified_manifest


def resolve_probe(setup: Path, key: str, runtime: Path, profile=None):
    entry = registry.catalog(ROOT)["maps"][key]
    folder, native = registry.native_package(setup, entry)
    pin = entry["scene"]
    scene = registry.resolve_path(setup / "Data/Compiled", pin["revision"])
    manifest = verified_manifest(setup, scene, pin["manifest_sha256"])
    identity = dict(
        map_key=key,
        native_revision=native["revision"],
        network_sha256=native["network_sha256"],
    )
    bound = model.load(scene / "scene.json")
    for record in (manifest, bound):
        if any(record.get(k) != v for k, v in identity.items()):
            raise ValueError("scene/native identity")
    if (
        manifest["geometry_sha256"] != native["geometry_sha256"]
        or manifest["scene_sha256"] != pin["scene_sha256"]
        or model.sha(scene / "scene.json") != pin["scene_sha256"]
    ):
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
        if (
            binding["path"] != remapped.name
            or model.sha(remapped / "manifest.json") != binding["manifest_sha256"]
        ):
            raise ValueError("scenario catalog mismatch")
    runtime.mkdir(parents=True, exist_ok=False)
    doc = prepare(
        ROOT,
        folder,
        native,
        runtime,
        remapped,
        probes_only=True,
        coordination=graph,
        profile=profile,
    )
    doc.update(scene=pin, coordination=artifacts, registry=str(source))
    model.save(runtime / "runtime.json", doc)
    return scene, graph


def make_app(
    setup,
    scene,
    runtime,
    admin,
    observer,
    *,
    operator=None,
    graph=None,
    shutdown=None,
    optimizer_mode="OBSERVE",
    auto_browser_role: str | None = "OPERATOR",
):
    mimetypes.add_type("text/javascript", ".mjs")
    doc = model.load(runtime / "runtime.json")
    types = {"car": "passenger"}
    m = verified_manifest(setup, scene, model.sha(scene / "manifest.json")) if graph is None else graph
    if m["network_sha256"] != doc["network_sha256"]:
        raise ValueError("live scene/native mismatch")
    scene_doc = model.load(scene / "scene.json")
    ref = build.Reference(scene_doc["native_location"])
    from core.optimizer import OptimizerConfig, OptimizerMode

    opt_cfg = OptimizerConfig(mode=OptimizerMode(optimizer_mode))
    service = SessionService(
        lambda: make_kernel(
            runtime,
            doc,
            optimizer_config=opt_cfg,
            enable_infrastructure=bool(doc.get("infrastructure")),
        ),
        live=True,
    )
    tokens = {
        admin: {"audience": "truth", "actor": "ioc", "admin": True, "role": "ADMIN", "app": "cli"},
        observer: {
            "audience": "observation",
            "actor": "observer",
            "admin": False,
            "role": "OBSERVER",
            "app": "command",
        },
    }
    if operator:
        tokens[operator] = {
            "audience": "truth",
            "actor": "operator",
            "admin": False,
            "role": "OPERATOR",
            "app": "urban",
        }

    def map_summary():
        heads = []
        sh_path = scene / "roads/signal_heads.json"
        if sh_path.is_file():
            heads = json.loads(sh_path.read_text(encoding="utf-8"))
        return {
            "map_key": doc.get("map_key"),
            "native_revision": doc.get("native_revision"),
            "network_sha256": doc.get("network_sha256"),
            "scene_revision": scene_doc.get("revision"),
            "native_location": scene_doc.get("native_location"),
            "bounds": scene_doc.get("bounds"),
            "signal_heads_count": len(heads),
            "profile": doc.get("profile"),
        }

    app = create_app(
        service,
        tokens,
        root=ROOT,
        shutdown=shutdown,
        auto_browser_role=auto_browser_role,
        map_summary_provider=map_summary,
    )
    auth_store = app.state.auth_store

    def _auth_any(request: Request, min_role: Role = Role.OBSERVER, *, require_truth: bool = False):
        ok_ho, ho_err = is_valid_host_and_origin(request.headers)
        if not ok_ho:
            raise HTTPException(403, ho_err)
        p = auth_store.authenticate(headers=request.headers, cookies=request.cookies)
        if p is None:
            raise HTTPException(401, "TOKEN_REQUIRED")
        if p.role < min_role:
            raise HTTPException(403, "ROLE_INSUFFICIENT")
        if require_truth and p.audience != "truth":
            raise HTTPException(403, "TRUTH_TOKEN_REQUIRED")
        return p

    if graph is not None:

        @app.get("/coordination/road-lines.json")
        async def roads():
            return FileResponse(doc["coordination"]["road-lines.json"]["path"])

        @app.get("/api/v1/coordination")
        async def turns(request: Request, edge: str, vehicle_class: str = "passenger"):
            _auth_any(request, Role.OBSERVER)
            session = (await service.call("view", "observation"))["session"]
            if (
                session["network_hash"] != graph["network_sha256"]
                or session["map_revision"] != graph["native_revision"]
            ):
                raise HTTPException(409, "SESSION_NETWORK_MISMATCH")
            successors = graph["successors"].get(vehicle_class, {})
            if edge not in successors:
                raise HTTPException(404, "EDGE_OR_CLASS_NOT_RETAINED")
            return dict(
                session_id=session["session_id"],
                network_sha256=session["network_hash"],
                edge=edge,
                mapping=graph["edges"][edge],
                successors=successors[edge],
            )

    @app.get("/")
    async def home():
        return RedirectResponse(
            "/preview/index.html?live=1" + ("&coordination=1" if graph is not None else "")
        )

    @app.get("/api/v1/native-frame")
    async def native_frame(request: Request):
        _auth_any(request, Role.OPERATOR, require_truth=True)
        d = await service.call("view", "truth")
        t = d["traffic"] or {}
        s = d["session"]
        vs = []
        for v in t.get("vehicles", []):
            xyz = v["position_sumo"]
            p = ref.geographic(xyz)
            vs.append(
                {
                    "id": v["vehicle_id"],
                    "class": types.get(v["type_id"], v["type_id"]),
                    "lane": v["lane_id"],
                    "xyz": xyz,
                    "position": p,
                    "ecef": ref.point(xyz),
                    "heading": v["heading_deg"],
                    "speed": v["speed_mps"],
                }
            )
        return {
            "status": s["status"],
            "time": s["simulation_ms"] / 1000,
            "vehicles": vs,
            "signals": t.get("signals", []),
            "network_sha256": s["network_hash"],
            "identity": {
                k: s[k]
                for k in ("session_id", "run_id", "map_revision", "network_hash", "tick", "simulation_ms")
            },
            "profile": doc.get("profile"),
            "road_notice": (d.get("observation") or {}).get("road_notice"),
            "event_sequence": [e["seq"] for e in d["events"]],
        }

    @app.get("/native-observation", response_class=HTMLResponse)
    async def observation():
        return """<!doctype html><html lang=vi><meta charset=utf-8><title>ReFlux — Native observation & Optimizer</title>
<style>body{font:15px system-ui;margin:20px;color:#17334a}table{border-collapse:collapse;width:100%;margin-bottom:16px}td,th{padding:6px;border-bottom:1px solid #ddd;text-align:left}button,select{padding:4px 8px;margin-right:6px}.card{border:1px solid #d5e0ea;border-radius:6px;padding:12px;margin-bottom:14px}</style>
<h1>ReFlux — Command Center</h1><p id=s>Đang xác thực phiên…</p><p id=role></p><p id=e></p>
<div class=card><strong>Traffic Optimizer</strong> | Mode: <span id=om>-</span> | Fallback: <span id=of>-</span> | Proposals: <span id=op>0</span> | Executed: <span id=oe>0</span>
<div><label>Mode <select id=msel><option>OBSERVE</option><option>MANUAL</option><option>AUTOMATIC</option><option>DISABLED</option></select></label><button onclick="setMode()">Apply Mode (Admin)</button></div>
<h3>Congestion & Incidents</h3><table><thead><tr><th>Edge</th><th>State</th><th>Source</th><th>Speed m/s</th><th>Halting</th></tr></thead><tbody id=det></tbody></table>
<h3>Optimizer Decisions</h3><table><thead><tr><th>ID</th><th>Target</th><th>Action</th><th>Approval</th><th>Execution</th><th>Reason</th><th>Action</th></tr></thead><tbody id=dec></tbody></table></div>
<h3>Native Lanes</h3><table><thead><tr><th>Native lane</th><th>Xe</th><th>Tốc độ m/s</th><th>Đang dừng</th><th>Lượt vào/tick</th></tr></thead><tbody id=t></tbody></table>
<script>let csrf='';
async function boot(){const r=await fetch('/api/v1/auth/bootstrap',{method:'POST',credentials:'same-origin',headers:{'content-type':'application/json'},body:JSON.stringify({app:'command'})});if(!r.ok)throw Error('Bootstrap '+r.status);const p=await r.json();csrf=p.csrf_token||'';document.querySelector('#role').textContent='Role: '+p.role+' | Actor: '+p.actor+' | Audience: '+p.audience;tick();}
async function post(url,body){const h={'x-reflux-csrf':csrf};if(body!==undefined)h['content-type']='application/json';const r=await fetch(url,{method:'POST',credentials:'same-origin',headers:h,body:body===undefined?undefined:JSON.stringify(body)});if(!r.ok)document.querySelector('#e').textContent='HTTP '+r.status+': '+await r.text();}
async function setMode(){const mode=document.querySelector('#msel').value;await post('/api/v1/optimizer/mode',{mode});}
async function actDec(id,verb){await post('/api/v1/optimizer/decisions/'+id+'/'+verb);}
async function tick(){try{const r=await fetch('/api/v1/session',{credentials:'same-origin'});if(!r.ok)throw Error(r.status);const d=await r.json(),o=d.observation;document.querySelector('#s').textContent=d.session.status+' | tick '+d.session.tick+' | '+o.status;document.querySelector('#e').textContent=o.road_notice?JSON.stringify(o.road_notice):'';const tbody=document.querySelector('#t');tbody.replaceChildren();for(const x of o.traffic||[]){const tr=document.createElement('tr');for(const v of [x.lane_id,x.count,x.speed_mps?.toFixed(2)??'—',x.halting_count,x.entries_this_tick]){const td=document.createElement('td');td.textContent=v;tr.append(td)}tbody.append(tr)}
const ro=await fetch('/api/v1/optimizer',{credentials:'same-origin'});if(ro.ok){const opt=await ro.json();document.querySelector('#om').textContent=opt.mode;document.querySelector('#of').textContent=opt.fallback_active?(opt.fallback_reason||'ACTIVE'):'OK';document.querySelector('#op').textContent=opt.counters.proposals;document.querySelector('#oe').textContent=opt.counters.executed;const db=document.querySelector('#det');db.replaceChildren();for(const x of opt.detections||[]){const tr=document.createElement('tr');for(const v of [x.location.edge_id,x.state,x.source,x.supporting_measurements.speed_mps??'—',x.supporting_measurements.halting_count]){const td=document.createElement('td');td.textContent=v;tr.append(td)}db.append(tr)}}
const rd=await fetch('/api/v1/optimizer/decisions?limit=15',{credentials:'same-origin'});if(rd.ok){const dj=await rd.json();const dc=document.querySelector('#dec');dc.replaceChildren();for(const x of dj.items||[]){const tr=document.createElement('tr');for(const v of [x.decision_id,x.target,x.action_type,x.approval_state,x.execution_result,x.reason]){const td=document.createElement('td');td.textContent=v;tr.append(td)}const td=document.createElement('td');if(x.approval_state==='PROPOSED'){const b1=document.createElement('button');b1.textContent='Approve';b1.onclick=()=>actDec(x.decision_id,'approve');const b2=document.createElement('button');b2.textContent='Reject';b2.onclick=()=>actDec(x.decision_id,'reject');td.append(b1,b2)}tr.append(td);dc.append(tr)}}
setTimeout(tick,800)}catch(e){document.querySelector('#s').textContent='Lỗi '+e}}boot().catch(e=>{document.querySelector('#s').textContent='Lỗi xác thực: '+e});</script>"""

    for prefix, p in server.roots(ROOT, scene).items():
        app.mount(prefix.rstrip("/"), StaticFiles(directory=p, html=True), name=prefix.strip("/"))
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
    p.add_argument(
        "--optimizer-mode",
        choices=["DISABLED", "OBSERVE", "MANUAL", "AUTOMATIC"],
        default="OBSERVE",
    )
    p.add_argument("--read-only", action="store_true", help="Auto-bootstrap browsers as OBSERVER instead of OPERATOR")
    a = p.parse_args()
    graph = None
    if a.map:
        print("Native S1", a.map, a.profile or "probes only", flush=True)
        a.scene, graph = resolve_probe(a.setup.resolve(), a.map, a.runtime, a.profile)
    admin = secrets.token_urlsafe(24)
    operator = secrets.token_urlsafe(24)
    observer = secrets.token_urlsafe(24)
    auto_role = "OBSERVER" if a.read_only else "OPERATOR"
    print(f"Urban: http://127.0.0.1:{a.port}/urban", flush=True)
    print(f"Preview (Live 3D): http://127.0.0.1:{a.port}/", flush=True)
    print(f"Command Center: http://127.0.0.1:{a.port}/command", flush=True)
    print(f"Observation: http://127.0.0.1:{a.port}/native-observation", flush=True)
    print(f"Browser auto-bootstrap role: {auto_role} (ADMIN requires explicit ticket/CLI)", flush=True)
    import uvicorn

    def shutdown():
        instance.should_exit = True

    app = make_app(
        a.setup,
        a.scene,
        a.runtime,
        admin,
        observer,
        operator=operator,
        graph=graph,
        shutdown=shutdown,
        optimizer_mode=a.optimizer_mode,
        auto_browser_role=auto_role,
    )
    instance = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=a.port, access_log=False))
    active = a.active_file
    if active:
        if active.resolve().is_relative_to(ROOT):
            p.error("Active file must be outside Git workspace")
        with active.open("x", encoding="utf-8") as stream:
            json.dump(
                dict(
                    pid=os.getpid(),
                    port=a.port,
                    token=admin,
                    out=str(a.runtime),
                    map=a.map,
                    profile=a.profile,
                    auto_role=auto_role,
                ),
                stream,
            )
    try:
        instance.run()
        if not instance.started:
            raise RuntimeError("Native server did not start")
    finally:
        if active:
            active.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
