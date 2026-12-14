"""Native revision and complete stage inventory verification."""
import hashlib,json
from pathlib import Path
def need(ok,msg):
    if not ok:raise RuntimeError(msg)
def sha(p):
    with Path(p).open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def read(p):return json.loads(Path(p).read_text(encoding="utf-8-sig"))
def save(p,d):
    p=Path(p);p.parent.mkdir(parents=True,exist_ok=True);tmp=p.with_suffix(p.suffix+".tmp")
    tmp.write_text(json.dumps(d,indent=2,sort_keys=True,ensure_ascii=False)+"\n",encoding="utf8");tmp.replace(p)
def safe(root,rel):
    f=root/rel;need(f.resolve().is_relative_to(root.resolve()) and not f.is_symlink(),"unsafe artifact path");return f
def inventory(folder,manifest):
    for name,h in manifest["files"].items():need(sha(safe(folder,name))==h,"artifact changed: "+str(folder/name))
def verify_native_inventory(folder,manifest,expected_fields):
    # The manifest hash is pinned to the completed StructureRecovery candidate.
    # B2's artifact count is NOT the candidate's inventory.
    for key,want in expected_fields.items():
        need(manifest.get(key)==want,"native identity "+key+": expected "+str(want)+", got "+str(manifest.get(key)))
    files=manifest.get("files")
    need(isinstance(files,dict) and bool(files),"native manifest inventory missing")
    required={"compile/network.net.xml","compile/grade_clearance.json","geometry/native_geometry.json",
              "geometry/source_mapping.json","geometry/route_policy.json","smoke/route_inventory.json",
              "smoke/tripinfo.xml","smoke/summary.xml","smoke/fcd.xml","smoke/tunnel_fcd.json"}
    need(required<=set(files),"native manifest missing required artifacts: "+str(sorted(required-set(files))))
    collected={}
    for stage_name in ("source","compile","geometry","smoke"):
        stage_dir=folder/stage_name;receipt=stage_dir/"receipt.json"
        key=stage_name+"/receipt.json"
        need(key in files and sha(safe(folder,key))==files[key],"native stage receipt changed: "+stage_name)
        d=read(receipt)
        need(d.get("stage")==stage_name and isinstance(d.get("files"),dict),"native stage receipt invalid: "+stage_name)
        actual={a.relative_to(stage_dir).as_posix() for a in stage_dir.rglob("*") if a.is_file() and a!=receipt}
        need(actual==set(d["files"]),"native stage inventory changed: "+stage_name+
             " missing="+str(sorted(set(d["files"])-actual))+" extra="+str(sorted(actual-set(d["files"]))))
        for name,h in d["files"].items():
            need(sha(safe(stage_dir,name))==h,"native stage artifact changed: "+stage_name+"/"+name)
            collected[stage_name+"/"+name]=h
        collected[key]=sha(receipt)
    need(collected==files,"native manifest/receipt inventory mismatch: missing="+str(sorted(set(files)-set(collected)))+
         " extra="+str(sorted(set(collected)-set(files)))+
         " changed="+str(sorted(k for k in set(files)&set(collected) if files[k]!=collected[k])))
    return len(collected)
