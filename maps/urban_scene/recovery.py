"""Read-only baseline audit and comparison; no B1/B2 mutation."""
from pathlib import Path
import math,shutil,collections
import numpy as np
from maps.canonical import model
from . import mesh
OLD_REV="scene-m01-c93006466ba002703a25"
OLD_SHA="57842f4cb136885bd939d7a0b3bf3d020fd4e93459519a771264b97c8c74c211"
OLD_RUN="20261213T092417604112Z"

def verify_old(setup,run):
    folder=setup/"Data/Compiled"/OLD_REV
    p=folder/"manifest.json"
    mesh.require(model.sha(p)==OLD_SHA,"rejected B3 baseline changed")
    d=model.load(p)
    mesh.require(d["revision"]==OLD_REV and len(d["files"])==1936,"old scene inventory mismatch")
    for name,h in d["files"].items():
        f=folder/name
        mesh.require(f.resolve().is_relative_to(folder.resolve()) and model.sha(f)==h,"old scene artifact changed "+name)
    old=setup/"Evidence/S1/B3"/OLD_RUN
    r=model.load(old/"LATEST.json")
    mesh.require(r["status"]=="PASS" and r["checks"]["reproducibility"]["detail"]["sha256"]==OLD_SHA,"old B3 receipt changed")
    images=r["checks"]["cesium_camera_qa"]["detail"]["screenshot_sha256"]
    dest=run/"before_camera";dest.mkdir(exist_ok=True)
    for name,h in images.items():
        f=old/"scene/camera_qa"/name
        mesh.require(model.sha(f)==h,"old screenshot changed "+name)
        shutil.copyfile(f,dest/name)
    qa=model.load(folder/"roads/road_qa.json")
    env=model.load(folder/"environment/environment_qa.json")
    model.save(run/"baseline_geometry_audit.json",{
        "old_revision":OLD_REV,"old_manifest_sha256":OLD_SHA,"old_artifacts_verified":len(d["files"]),
        "native_lanes":qa["lane_surfaces"],"internal_lanes":qa["internal_lane_surfaces"],
        "road_triangles":qa["triangles"],"buildings":env["buildings"],
        "building_conflicts_omitted":env["buildings_conflict_omitted"],"before_camera_count":len(images),
        "quality_status":"REJECTED_BY_USER","scope":"immutable baseline; no native recompilation"})
    return folder

def compare(geo,canon,ref,old,new,run):
    # Three equally scaled views: source lane axes, old mesh, reconstructed mesh.
    from maps.canonical.model import m01_structure_evidence
    x,y=ref.xy(*m01_structure_evidence(canon)["focus_lon_lat"])
    size=720;half=360.;scale=1.;colors=["#59636c","#3289b5","#b44a35"]
    def tier(z):return 0 if z<3.25 else 1 if z<9.75 else 2
    def coord(p):return f"{p[0]-x+half:.2f},{y+half-p[1]:.2f}"
    svg=['<svg xmlns="http://www.w3.org/2000/svg" width="2200" height="820" viewBox="0 0 2200 820">',
         '<rect width="2200" height="820" fill="white"/>',
         '<text x="18" y="28" font-family="sans-serif" font-size="22">M01 native versus rejected and reconstructed road surfaces — equal scale</text>',
         '<text x="18" y="52" font-family="sans-serif" font-size="15">Ground: gray / ring: blue / flyover: red. Colors classify modeled elevation, not legal road class.</text>',
         '<defs><clipPath id="clip"><rect width="720" height="720"/></clipPath></defs>']
    for panel,label in enumerate(("Native lane axes","Before: rejected B3-R","After: structure candidate")):
        svg.append(f'<g transform="translate({12+panel*730},75)"><text x="0" y="-7" font-family="sans-serif" font-size="16">{label}</text><g clip-path="url(#clip)"><rect width="720" height="720" fill="#eef1f1"/>')
        if panel==0:
            for l in geo["lanes"]:
                if l["internal"]:continue
                p=l["shape_xyz_m"]
                if not p or max(q[0] for q in p)<x-half or min(q[0] for q in p)>x+half or max(q[1] for q in p)<y-half or min(q[1] for q in p)>y+half:continue
                svg.append(f'<polyline points="{" ".join(coord(q) for q in p)}" stroke="{colors[tier(sum(q[2] for q in p)/len(p))]}" fill="none" stroke-width="0.7"/>')
        else:
            arr=np.load((old if panel==1 else new)/"road_triangles.npy",mmap_mode="r")
            paths=[[],[],[]]
            for start in range(0,len(arr),20000):
                a=np.asarray(arr[start:start+20000])
                keep=(a[:,:,0].max(1)>=x-half)&(a[:,:,0].min(1)<=x+half)&(a[:,:,1].max(1)>=y-half)&(a[:,:,1].min(1)<=y+half)
                for tri in a[keep]:
                    paths[tier(float(tri[:,2].mean()))].append("M"+"L".join(coord(p) for p in tri)+"Z")
            for c,path in zip(colors,paths):
                svg.append(f'<path d="{"".join(path)}" fill="{c}"/>')
        svg.append('</g></g>')
    svg.append('</svg>')
    (run/"geometry_before_after.svg").write_text("\n".join(svg),encoding="utf-8")

def audit_native(geo,canon,ref,run):
    from maps.canonical.model import m01_structure_evidence
    focus=ref.xy(*m01_structure_evidence(canon)["focus_lon_lat"])
    lanes={l["id"]:l for l in geo["lanes"]}
    byindex={(l["edge"],str(l["index"])):l for l in geo["lanes"]}
    checked=0;rows=[];near=[]
    for c in geo["connections"]:
        a=byindex.get((c.get("from"),str(c.get("fromLane"))))
        b=lanes.get(c.get("via")) if c.get("via") else byindex.get((c.get("to"),str(c.get("toLane"))))
        if not a or not b or not a["shape_xyz_m"] or not b["shape_xyz_m"]:continue
        p,q=a["shape_xyz_m"][-1],b["shape_xyz_m"][0]
        xy=math.dist(p[:2],q[:2]);dz=abs(p[2]-q[2]);checked+=1
        if xy>.25 or dz>.15:
            row={"from":a["id"],"next":b["id"],"gap_xy_m":round(xy,4),"delta_z_m":round(dz,4),"native_endpoint":p}
            rows.append(row)
            if math.dist(p[:2],focus)<=500:near.append(row)
    rows.sort(key=lambda x:(x["gap_xy_m"]+x["delta_z_m"]),reverse=True)
    near.sort(key=lambda x:(x["gap_xy_m"]+x["delta_z_m"]),reverse=True)
    model.save(run/"native_continuity_review.json",{
        "connections_checked":checked,"endpoint_review_count":len(rows),"focus_review_count":len(near),
        "largest_source_endpoint_differences":rows[:100],"focus_examples":near[:100],
        "scope":"native connector seam candidates; not a declaration of broken topology; inspect separately from visual mesh. No network edits."})
