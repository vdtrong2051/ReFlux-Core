"""Stable logical registry for maps and immutable legacy scenario artifacts.

G0 bytes remain immutable; authorized demand/event relocations are hash-verified.
Compiled packages live outside Git and are always addressed by revision/hash.
"""
from __future__ import annotations
import json
import hashlib
from pathlib import Path

MAPS={"m01":"dn-urban-arterial","m02":"dn-hoaxuan-construction",
      "m03":"dn-hanriver-event","m04":"dn-tuyloan-incident"}
EVENTS={"urban":"m01","demo":"m01","construction":"m02","diff":"m03","flood":"m03","highway":"m04"}

def read(path):return json.loads(Path(path).read_text(encoding="utf-8-sig"))
def sha(path):
    with Path(path).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def resolve_path(root,path):
    root=Path(root).resolve();p=root/path
    if Path(path).is_absolute() or not p.resolve().is_relative_to(root) or p.is_symlink():
        raise ValueError("unsafe registry path: "+str(path))
    return p
def catalog(workspace=None):
    root=Path(workspace) if workspace is not None else Path(__file__).resolve().parents[1]
    data=read(root/"config/maps/catalog.json")
    if data.get("schema_version")!=1 or set(data["maps"])!=set(MAPS):
        raise ValueError("invalid map catalog")
    for key,entry in data["maps"].items():
        if entry["id"]!=key or entry["slug"]!=MAPS[key]:
            raise ValueError("map catalog identity "+key)
    return data
def classify_scenario(path):
    parts=path.split("/")
    if parts[0]!="scenarios":raise ValueError("not a scenario path")
    if len(parts)>3 and parts[1] in ("_c1_demand","demand") and parts[2] in MAPS:return "demand",parts[2]
    if len(parts)>3 and parts[1] in ("_c2_events","events") and parts[2] in EVENTS:return "events",parts[2]
    inverse={slug:key for key,slug in MAPS.items()}
    if parts[1] in inverse:return "packages",inverse[parts[1]]
    return "support",parts[1]
def scenario_catalog(workspace,verify=True):
    root=Path(workspace);data=read(root/"config/provenance/data_manifest.json")
    out={"schema_version":1,"demand":{},"events":{},"packages":{},"support":{}}
    for row in data["tracked_files"]:
        path=row["path"]
        if not path.startswith("scenarios/"):continue
        if verify and sha(resolve_path(root,path))!=row["sha256"]:raise ValueError("protected scenario changed: "+path)
        kind,key=classify_scenario(path)
        out[kind].setdefault(key,[]).append({"path":path,"sha256":row["sha256"]})
    if len([r for kind in ("demand","events","packages","support") for rows in out[kind].values() for r in rows])!=174:
        raise ValueError("protected scenario inventory")
    for kind in ("demand","events","packages","support"):
        for rows in out[kind].values():rows.sort(key=lambda r:r["path"])
    out["event_maps"]=EVENTS
    return out
def native_package(setup,entry):
    pin=entry["native"]
    if pin is None:raise ValueError("native revision not admitted for "+entry["id"])
    folder=resolve_path(Path(setup)/"Data/Compiled",pin["revision"])
    m=read(folder/"manifest.json")
    if sha(folder/"manifest.json")!=pin["manifest_sha256"] or sha(Path(setup)/"Data/Manifests"/(pin["revision"]+".json"))!=pin["manifest_sha256"]:raise ValueError("native manifest identity")
    if m.get("map_key")!=entry["id"]:raise ValueError("native map identity")
    for k in ("revision","network_sha256","geometry_sha256"):
        if m.get(k)!=pin[k]:raise ValueError("native identity "+k)
    for name,h in m["files"].items():
        if sha(resolve_path(folder,name))!=h:raise ValueError("native artifact changed "+name)
    return folder,m
