"""Read-only replay of the accepted B2 smoke routes, no TraCI owner."""
from __future__ import annotations
import math,collections,xml.etree.ElementTree as ET
from maps.canonical import model
from maps.native_compiler import native
from maps.native_compiler.pipeline import run_native,binary
from . import mesh as m,build

def near_height(idx,p):
    x,y,z=p
    hs=idx.heights(x,y)
    if any(abs(v-z)<=.35 for v in hs):return min(abs(v-z) for v in hs),0.
    # Permit only 25 cm of edge round-off at lane/connector joins; not snapping.
    best=None
    for t in idx.candidates((x-.25,y-.25,x+.25,y+.25)):
        for a,b in zip(t,t[1:]+t[:1]):
            d=(b[0]-a[0],b[1]-a[1]);den=d[0]**2+d[1]**2
            if den<=1e-12:continue
            u=max(0.,min(1.,((x-a[0])*d[0]+(y-a[1])*d[1])/den))
            q=tuple(a[i]+(b[i]-a[i])*u for i in range(3));dx=math.dist(p[:2],q[:2]);dz=abs(z-q[2])
            if dx<=.25 and dz<=.35 and (best is None or (dx,dz)<(best[1],best[0])):best=(dz,dx)
    return best

def record(b2,home,ref,road_file,tmp,previous=None):
    cfg=b2/"smoke/probe.sumocfg"
    inv=model.load(b2/"smoke/route_inventory.json")
    exe=binary(home,"sumo")
    if previous is not None:
        import shutil
        for name in ("fcd.xml","tripinfo.xml","summary.xml","sumo.log"):
            shutil.copyfile(previous/name,tmp/name)
    else:
        run_native([exe,"-c",cfg,"--seed","101","--step-length","0.5","--end","1800",
                    "--time-to-teleport","300","--collision.action","warn","--no-step-log","true",
                    "--fcd-output",tmp/"fcd.xml","--fcd-output.attributes","id,x,y,z,angle,type,speed,lane,pos",
                    "--fcd-output.geo","false","--precision","6","--tripinfo-output",tmp/"tripinfo.xml",
                    "--tripinfo-output.write-unfinished","true","--summary-output",tmp/"summary.xml"],
                    tmp,tmp/"sumo.log",360)
    smoke=native.verify_smoke(tmp/"tripinfo.xml",tmp/"summary.xml",inv)
    idx=build.load_index(road_file);frames=[];bad=[];counts=collections.Counter();ids=set();max_z=0.;max_xy=0.
    tier_examples={}
    for event,t in ET.iterparse(tmp/"fcd.xml",events=("end",)):
        if t.tag!="timestep":continue
        frame={"time":float(t.get("time")),"vehicles":[]}
        for v in t.findall("vehicle"):
            a=v.attrib;ident=a["id"];ids.add(ident)
            # SUMO emits z only for networks with elevation. A missing z is
            # not accepted as ground when B2 is known to be multi-level.
            m.require(all(k in a for k in ("x","y","z","angle","lane")),"FCD missing native pose attribute")
            p=tuple(float(a[k]) for k in ("x","y","z"))
            hit=near_height(idx,p)
            if hit is None:
                if len(bad)<100:bad.append({"id":ident,"time":frame["time"],"lane":a["lane"],"xyz":p})
                counts["off_surface"]+=1
            else:max_z=max(max_z,hit[0]);max_xy=max(max_xy,hit[1])
            tier="flyover" if abs(p[2]-13.)<.35 else "ring" if abs(p[2]-6.5)<.35 else "ground" if abs(p[2])<.35 else "approach"
            counts[tier]+=1
            row={"id":ident,"class":inv[ident]["class"],"lane":a["lane"],"xyz":p,"position":ref.geographic(p),
                 "ecef":ref.point(p),"heading":float(a["angle"]),"speed":float(a.get("speed","0"))}
            frame["vehicles"].append(row)
            if tier in ("ground","ring","flyover") and tier not in tier_examples:tier_examples[tier]={"time":frame["time"],"vehicle":row}
        if frame["vehicles"]:frames.append(frame)
        t.clear()
    report={"smoke":smoke,"samples":sum(counts[t] for t in ("ground","ring","flyover","approach")),
            "tier_counts":dict(counts),"vehicles":len(ids),"max_z_error_m":max_z,"max_xy_edge_tolerance_m":max_xy,
            "off_surface_examples":bad,"tier_examples":tier_examples,
            "reused_verified_fcd":previous is not None,"scope":"actual SUMO FCD pose revalidated against reconstructed surface; no mesh snapping"}
    model.save(tmp/"pose_qa.json",report)
    m.require(ids==set(inv) and frames,"FCD vehicle inventory mismatch")
    m.require(not counts["off_surface"],"native vehicle pose off surface: "+str(bad[:5]))
    m.require(all(counts[t]>0 for t in ("ground","ring","flyover")),"FCD did not exercise all three levels")
    model.save(tmp/"replay.json",{"schema":1,"mode":"RECORDED_SUMO_PROBE","frames":frames,"tier_examples":tier_examples})
    return report
