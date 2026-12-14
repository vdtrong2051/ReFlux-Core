"""Transactional, checksum-preserving migration of protected scenario paths."""
from __future__ import annotations
import hashlib,json,subprocess,re
from pathlib import Path
MOVES={"scenarios/_c1_demand":"scenarios/demand","scenarios/_c2_events":"scenarios/events"}
WORDS={"_c1_demand":"demand","_c2_events":"events"}
LEGACY=("maps/compiler/","maps/physical/","scripts/s1/b3_final/")
TEXT={".py",".js",".mjs",".ts",".tsx",".md",".json",".yml",".yaml",".ps1",".toml",".cfg",".ini",".txt",".sh",".bat",".xml"}
def sha(b):return hashlib.sha256(b).hexdigest()
def relocate(path):
    for old,new in MOVES.items():
        if path.startswith(old+"/"):return new+path[len(old):]
    return path
def refs(data):
    s=data.decode("utf-8-sig")
    for a,b in WORDS.items():s=s.replace(a,b)
    # Preserve BOM and newline conventions.
    return (b"\xef\xbb\xbf" if data.startswith(b"\xef\xbb\xbf") else b"")+s.encode("utf-8")
def git(root,*a):
    return subprocess.check_output(["git","-C",str(root),*a])
def inventory(root):
    names=git(root,"ls-files","-z","--cached","--others","--exclude-standard")
    return sorted(set(x.decode("utf8") for x in names.split(b"\0") if x))
def safe(root,name):
    p=root/name
    if p.is_symlink() or not p.resolve().is_relative_to(root.resolve()):raise ValueError("unsafe path "+name)
    return p
def plan(root,*,names=None,replacements=None):
    root=Path(root);mp="config/provenance/data_manifest.json";data=json.loads((root/mp).read_text(encoding="utf-8-sig"))
    rows=data["tracked_files"]
    if len(rows)!=188 or len({r["path"] for r in rows})!=188:raise ValueError("G0 inventory")
    protected={r["path"] for r in rows};changes={};moves=[]
    for r in rows:
        old=r["path"];new=relocate(old);p=safe(root,old)
        if not p.is_file() or sha(p.read_bytes())!=r["sha256"]:raise ValueError("protected source mismatch "+old)
        if new!=old:
            target=safe(root,new)
            if target.exists():raise ValueError("migration target collision "+new)
            changes[new]=p.read_bytes();changes[old]=None
            moves.append({"old":old,"new":new,"sha256":r["sha256"]})
            r["path"]=new
    if not moves:raise ValueError("no old scenario payload to migrate")
    changes[mp]=(json.dumps(data,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode()
    files=names if names is not None else inventory(root)
    replacements=replacements or {}
    for name in files:
        if name in protected or name==mp:continue
        p=safe(root,name)
        if p.is_file() and (p.suffix in TEXT or p.name in (".gitattributes",".gitignore")):
            b=p.read_bytes()
            if any(x.encode() in b for x in WORDS):
                try:out=refs(b)
                except UnicodeDecodeError:continue
                if out!=b:changes[name]=out
    # Remove only legacy trees that have no executable consumers outside the
    # candidate tree. Any remaining dependency is reported, not force-deleted.
    blockers={}
    for prefix in LEGACY:
        own=[n for n in files if n.startswith(prefix) and safe(root,n).is_file()]
        if not own:continue
        needles={prefix,prefix.rstrip("/").replace("/","."),prefix.rstrip("/").replace("/","\\\\")}
        # Detect from maps import compiler / physical and direct script names.
        module=prefix.rstrip("/").split("/")[-1]
        hits=[]
        for n in files:
            if n.startswith(prefix) or n.endswith(".md") or safe(root,n).suffix not in TEXT:continue
            p=safe(root,n)
            if not p.is_file():continue
            try:s=(replacements.get(n,changes.get(n,p.read_bytes())) or b"").decode("utf-8-sig")
            except UnicodeError:continue
            if any(q in s for q in needles) or re.search(r"from\s+maps\s+import[^\n]*\b"+re.escape(module)+r"\b",s):hits.append(n)
        if hits:blockers[prefix]=sorted(set(hits));continue
        for n in own:
            if n not in protected:changes[n]=None
    return changes,{"moves":moves,"deletion_candidates":[n for n,v in changes.items() if v is None and n not in protected],"retained_dependency_blockers":blockers}

def verify_relocation(root,original,moves):
    root=Path(root);now=json.loads((root/"config/provenance/data_manifest.json").read_text(encoding="utf-8-sig"))["tracked_files"]
    want={relocate(r["path"]):r["sha256"] for r in original}
    if len(want)!=188 or {r["path"]:r["sha256"] for r in now}!=want:raise ValueError("relocation manifest differs")
    for n,h in want.items():
        if sha(safe(root,n).read_bytes())!=h:raise ValueError("relocation byte mismatch "+n)
    for m in moves:
        if safe(root,m["old"]).exists():raise ValueError("old file remains "+m["old"])
    return {"files_verified":len(want),"moved":len(moves)}
