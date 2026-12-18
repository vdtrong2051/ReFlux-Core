"""Structure-aware physical scene; routing geometry remains authoritative."""
from __future__ import annotations
import collections,math
from . import mesh as m,surface as s
from maps.native_compiler.structure_profile import mix

ROOF_TOP=-.25
ROOF_BOTTOM=-.80
FLOOR_LIMIT=-4.40

def registry(canonical,profile,geometry,edges):
    # Source cycle membership, not a guessed circular shape.
    inc=collections.defaultdict(list)
    ways=profile.ways
    for w in ways.values():
        if w["tags"].get("junction") not in ("roundabout","circular"):continue
        for a,b in zip(profile.refs[w["id"]],profile.refs[w["id"]][1:]):
            if a==b:continue
            inc[a].append((b,w["id"]));inc[b].append((a,w["id"]))
    seen=set();rings=[];reviews=[];open_arcs=[]
    for first in sorted(inc):
        if first in seen:continue
        stack=[first];group=set();wids=set()
        while stack:
            n=stack.pop()
            if n in group:continue
            group.add(n);seen.add(n)
            for b,w in inc[n]:wids.add(w);stack.append(b) if b not in group else None
        ends=sorted(n for n in group if len(inc[n])==1)
        if len(ends)==2 and all(len(inc[n])<=2 for n in group):
            open_arcs.append({"ways":sorted(wids),"endpoints":ends})
            continue
        if len(group)<3 or any(len(inc[n])!=2 for n in group):
            reviews.append({"ways":sorted(wids),"reason":"SOURCE_CYCLE_NOT_SIMPLE"});continue
        order=[first];prev=None;cur=first
        while True:
            nxt=min(n for n,_ in inc[cur] if n!=prev)
            if nxt==first:break
            m.require(nxt not in order,"non-simple source cycle")
            order.append(nxt);prev,cur=cur,nxt
        m.require(set(order)==group,"incomplete source cycle traversal")
        pts=[(*profile.xy[n],profile.new[n]) for n in order]
        rings.append({"id":"RB-"+min(wids,key=int),"ways":sorted(wids,key=int),"nodes":order,
                      "polygon":pts,"z_range":[min(p[2] for p in pts),max(p[2] for p in pts)]})
    edge_roles={};junction_roles=collections.defaultdict(set)
    tunnels={};bridges={}
    for l in geometry["lanes"]:
        if l["internal"]:continue
        eid=l["edge"];w=l["source_way_ids"][0];tags=ways[w]["structure"]
        z=[p[2] for p in l["shape_xyz_m"]]
        bridge=tags["bridge"] not in (None,"no")
        tunnel=tags["tunnel"] not in (None,"no")
        ramp=tags["ramp_candidate"] or (max(z)-min(z)>.25 and (min(z)<-.25 or max(z)>.25))
        role="tunnel" if tunnel else "bridge" if bridge else "ramp" if ramp else "road"
        old=edge_roles.get(eid)
        if old is None or old=="road":edge_roles[eid]=role
        if tunnel:tunnels.setdefault(w,[]).append(l["id"])
        if bridge:bridges.setdefault(w,[]).append(l["id"])
        e=edges[eid]
        if role in ("ramp","bridge","tunnel"):
            for k in ("from","to"):junction_roles[e.get(k)].add(role)
    # At complex grade transitions use the swept movement envelope rather
    # than SUMO's generic right-of-way polygon. Ordinary junctions retain it.
    arms=collections.defaultdict(set)
    for eid,e in edges.items():
        for k in ("from","to"):arms[e.get(k)].add(eid.lstrip("-"))
    merges=sorted(n for n,roles in junction_roles.items() if roles&{"ramp","bridge","tunnel"} and len(arms[n])>=3)
    portal_sides={}
    tunnel_neighbors=collections.defaultdict(set)
    for eid,role in edge_roles.items():
        if role=="tunnel":
            e=edges[eid]
            a,b=e.get("from"),e.get("to")
            tunnel_neighbors[a].add(b);tunnel_neighbors[b].add(a)
    for eid,role in edge_roles.items():
        if role=="tunnel":
            e=edges[eid];portal_sides[eid]=[len(tunnel_neighbors[e.get(k)])==1 for k in ("from","to")]
    return {"rings":rings,"unresolved_cycles":reviews,**({"open_arcs":open_arcs} if open_arcs else {}),
            "edge_roles":edge_roles,"portal_sides":portal_sides,
            "merge_junctions":merges,"tunnels":tunnels,"bridges":bridges}

class Islands:
    def __init__(self,reg):
        self.reg=reg;self.idx=m.RoadIndex(32);self.samples=[];self.removed_area=0.
        self.tris=[]
        for r in reg["rings"]:
            z=sum(r["z_range"])/2;ts=m.polygon_tris([r["polygon"]],z)
            m.require(ts,"empty roundabout cycle "+r["id"])
            for t in ts:self.idx.add(t);self.tris.append((t,r))
        self.bytriangle={id(t):r for t,r in self.tris}
    def clip(self,t,j):
        pieces=[list(t)];bb=m.bbox(t)
        for clip in self.idx.candidates(bb):
            if not s.positive_bbox(bb,m.bbox(clip)):continue
            r=self.bytriangle[id(clip)];lo,hi=r["z_range"]
            # No subtraction across disconnected levels (notably Hue ground).
            if j["id"] not in r["nodes"] and (max(p[2] for p in t)<lo-.35 or min(p[2] for p in t)>hi+.35):continue
            kept=[]
            for poly in pieces:
                outside,overlap=s.partition(poly,clip)
                if overlap:
                    self.removed_area+=s.polygon_area(overlap);kept.extend(outside)
                else:kept.append(poly)
            pieces=kept
            if not pieces:break
        return [q for p in pieces for q in s.triangulate(p)]
    def capture_core(self,road_index):
        """Independent invariant: no generic junction fill in an island
        location not covered by any actual lane/connector at that level."""
        rows=[]
        for r in self.reg["rings"]:
            pts=r["polygon"];lo,hi=r["z_range"];bb=m.bbox(pts)
            poly=m.polygon_tris([pts],sum(r["z_range"])/2);samples=[]
            for i in range(1,12):
                for j in range(1,12):
                    x=bb[0]+(bb[2]-bb[0])*i/12;y=bb[1]+(bb[3]-bb[1])*j/12
                    if not any(m.within_xy((x,y,0),t) for t in poly):continue
                    if any(lo-.35<=z<=hi+.35 for z in road_index.heights(x,y)):continue
                    samples.append((x,y))
            rows.append({"id":r["id"],"ways":r["ways"],"z_range":r["z_range"],"samples":samples})
        self.samples=rows
    def verify(self,road_index):
        rows=[];bad=[]
        for r in self.samples:
            lo,hi=r["z_range"];covered=[]
            for x,y in r["samples"]:
                if any(lo-.35<=z<=hi+.35 for z in road_index.heights(x,y)):covered.append([x,y])
            if covered:bad.append({"id":r["id"],"xy":covered})
            rows.append({"id":r["id"],"ways":r["ways"],"protected_samples":len(r["samples"]),"filled_samples":len(covered)})
        return {"rings":rows,"removed_junction_area_m2":self.removed_area,"protected_samples":sum(r["protected_samples"] for r in rows),"violations":bad}

def below(poly,zlimit):
    out=[];a=poly[-1];inside=a[2]<=zlimit
    for b in poly:
        ok=b[2]<=zlimit
        if ok!=inside:
            f=(zlimit-a[2])/(b[2]-a[2]);out.append(mix(a,b,f))
        if ok:out.append(b)
        a,inside=b,ok
    return out

def roof_triangles(tri):
    poly=below(tri,FLOOR_LIMIT)
    if len(poly)<3:return []
    return list(s.triangulate([(x,y,ROOF_TOP) for x,y,z in poly]))

def roof_covers(index,p):
    return p[2]<=FLOOR_LIMIT+1e-6 and bool(index.heights(*p[:2]))

def exposed(road_index,p,n,side,width):
    test=m.offset(p,n,side*(width/2+.22))
    return not any(abs(q-p[2])<.18 for q in road_index.heights(*test[:2]))
