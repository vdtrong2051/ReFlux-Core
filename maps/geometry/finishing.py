"""Constrained additive finishing, with native network and base mesh immutable."""
from __future__ import annotations
import collections,math,shutil,struct
import numpy as np
from maps.canonical import model
from maps.urban_scene import mesh as m,surface as s,build
EPS=.075
CLEARANCE=4.15
def need(ok,msg):m.require(ok,msg)
def tup(t):return tuple(tuple(map(float,p)) for p in t)

class Index:
    """Compact index over millions of immutable triangles; no Python copy of the mesh."""
    def __init__(self,arr,cell=16):
        self.arr=arr;self.cell=cell;bins=collections.defaultdict(list)
        need(arr.ndim==3 and arr.shape[1:]==(3,3),"invalid mesh shape")
        self.lo=arr.min(axis=1);self.hi=arr.max(axis=1)
        need(np.isfinite(self.lo).all() and np.isfinite(self.hi).all(),"nonfinite mesh")
        a=np.floor(self.lo[:,:2]/cell).astype(np.int32);b=np.floor(self.hi[:,:2]/cell).astype(np.int32)
        for k,(x,y,u,v) in enumerate(zip(a[:,0],a[:,1],b[:,0],b[:,1])):
            for i in range(int(x),int(u)+1):
                for j in range(int(y),int(v)+1):bins[i,j].append(k)
        self.bins={k:np.asarray(v,dtype=np.int32) for k,v in bins.items()}
    def ids(self,bb):
        x,y,u,v=(math.floor(t/self.cell) for t in bb)
        a=[self.bins[i,j] for i in range(x,u+1) for j in range(y,v+1) if (i,j) in self.bins]
        if not a:return np.empty(0,np.int32)
        k=a[0] if len(a)==1 else np.unique(np.concatenate(a))
        lo,hi=self.lo[k],self.hi[k]
        return k[(lo[:,0]<=bb[2])&(hi[:,0]>=bb[0])&(lo[:,1]<=bb[3])&(hi[:,1]>=bb[1])]
    def candidates(self,bb):
        return (tup(t) for t in self.arr[self.ids(bb)])
    def heights(self,x,y):
        ids=self.ids((x-.001,y-.001,x+.001,y+.001))
        if not len(ids):return []
        t=self.arr[ids];a,b,c=t[:,0],t[:,1],t[:,2]
        cross=lambda u,v,p,q:u*q-v*p
        den=cross(b[:,0]-a[:,0],b[:,1]-a[:,1],c[:,0]-a[:,0],c[:,1]-a[:,1])
        k=np.abs(den)>=1e-9
        if not k.any():return []
        a,b,c,den=a[k],b[k],c[k],den[k]
        v=cross(x-a[:,0],y-a[:,1],c[:,0]-a[:,0],c[:,1]-a[:,1])/den
        w=cross(b[:,0]-a[:,0],b[:,1]-a[:,1],x-a[:,0],y-a[:,1])/den
        u=1-v-w;k=np.minimum(np.minimum(u,v),w)>=-1e-7
        return (u[k]*a[k,2]+v[k]*b[k,2]+w[k]*c[k,2]).tolist()

class Protect:
    def __init__(self):self.idx=m.RoadIndex(32);self.tags={}
    def add(self,t,lo=-math.inf,hi=math.inf,reason="protected"):
        t=tuple(t);self.idx.add(t);self.tags[id(t)]=(lo,hi,reason)
    def reason(self,t):
        bb=m.bbox(t);lo=min(v[2] for v in t);hi=max(v[2] for v in t)
        for q in self.idx.candidates(bb):
            a,b,label=self.tags[id(q)]
            if lo>b or hi<a or not s.positive_bbox(bb,m.bbox(q)):continue
            _,ov=s.partition(list(t),q)
            if s.polygon_area(ov)>s.EPS:return label
        return None

def protect(geo,canonical,ref,veg):
    out=Protect();counts=collections.Counter()
    for r in geo["structure_registry"]["rings"]:
        lo,hi=r["z_range"]
        for t in m.polygon_tris([r["polygon"]],(lo+hi)/2):out.add(t,lo-.35,hi+.35,"roundabout")
        counts["roundabouts"]+=1
    nodes=canonical["nodes"];ways={r["id"]:r for r in canonical["scene_ways"]}
    def tag(tags):
        if build.feature_kind(tags)=="buildings":return "building"
        if tags.get("area:highway") in ("traffic_island","median") or tags.get("traffic_calming")=="island":return "island"
    def add(rings,reason):
        try:
            tris=m.polygon_tris([[(*ref.xy(nodes[n]["lon"],nodes[n]["lat"]),0) for n in ring] for ring in rings],0)
        except (KeyError,ValueError):return
        for t in tris:out.add(t,reason=reason)
        if tris:counts[reason]+=1
    for row in ways.values():
        r=row["nodes"];reason=tag(row["tags"])
        if reason and len(r)>=4 and r[0]==r[-1]:add([r],reason)
    for row in canonical["scene_relations"]:
        reason=tag(row["tags"])
        if not reason:continue
        outer=build.assemble_rings([q["ref"] for q in row["members"] if q["type"]=="w" and q["role"] in ("outer","")],ways)
        inner=build.assemble_rings([q["ref"] for q in row["members"] if q["type"]=="w" and q["role"]=="inner"],ways)
        if outer and inner is not None:add(outer+inner,reason)
    def box(x,y,z,r,reason,lo,hi):
        a,b,c,d=(x-r,y-r,z),(x+r,y-r,z),(x+r,y+r,z),(x-r,y+r,z)
        out.add((a,b,c),lo,hi,reason);out.add((a,c,d),lo,hi,reason);counts[reason]+=1
    for v in veg:
        x,y=ref.xy(*v["position"][:2]);z=v["position"][2]
        box(x,y,z,.75,"furniture",z-.3,z+8)
    for n in nodes.values():
        if n.get("tags",{}).get("traffic_calming")=="island":
            x,y=ref.xy(n["lon"],n["lat"]);box(x,y,0,.75,"island_point",-math.inf,math.inf)
    return out,dict(counts)

def terrain_ok(t,terrain):
    if terrain is None:return True
    # A conservative upper bound including ALL vertices of intersected
    # terrain cells; only small safe patches pass. No terrain is changed.
    x,y,u,v=m.bbox(t)
    i=max(0,math.floor((x-terrain.x0)/terrain.step));j=max(0,math.floor((y-terrain.y0)/terrain.step))
    k=min(terrain.z.shape[1]-1,math.ceil((u-terrain.x0)/terrain.step));l=min(terrain.z.shape[0]-1,math.ceil((v-terrain.y0)/terrain.step))
    return i<=k and j<=l and min(p[2] for p in t)>=float(terrain.z[j:l+1,i:k+1].max())+.05

class Repair:
    def __init__(self,base,protected=None,terrain=None):
        self.base=base;self.extra=m.RoadIndex(8);self.protected=protected or Protect();self.terrain=terrain
        self.stats=collections.Counter();self.rows=[];self.examples=[]
    def candidates(self,bb):
        yield from self.base.candidates(bb);yield from self.extra.candidates(bb)
    def heights(self,x,y):return self.base.heights(x,y)+self.extra.heights(x,y)
    def covered(self,p,tol=.15):return any(abs(z-p[2])<=tol for z in self.heights(*p[:2]))
    def reject(self,label,t,source):
        self.stats["skipped_"+label]+=1
        if len(self.examples)<80:self.examples.append({"reason":label,"source":source,"xyz":list(t[0])})
        return []
    def add(self,t,source,deck=False):
        t=m.oriented(*t)
        if t is None:return []
        self.stats["candidates"]+=1
        if min(v[2] for v in t)<-.25:return self.reject("tunnel",t,source)
        pieces=[list(t)];bb=m.bbox(t)
        for q in self.candidates(bb):
            if not s.positive_bbox(bb,m.bbox(q)):continue
            next_p=[]
            for poly in pieces:
                outside,ov=s.partition(poly,q)
                if not ov:next_p.append(poly);continue
                delta=[v[2]-m.z_at(v,q) for v in ov]
                if max(map(abs,delta))<=EPS:next_p.extend(outside)
                elif min(delta)>=CLEARANCE or max(delta)<=-CLEARANCE:next_p.append(poly)
                else:return self.reject("ambiguous_grade",t,source)
            pieces=next_p
            if not pieces:self.stats["already_covered"]+=1;return []
            if len(pieces)>128:return self.reject("fragmentation",t,source)
        out=[]
        for poly in pieces:
            for q in s.triangulate(poly):
                longest=max(math.dist(a[:2],b[:2]) for a,b in zip(q,q[1:]+q[:1]))
                if longest<.001 or 2*s.polygon_area(q)/longest<.001:
                    self.stats["microscopic_fragments"]+=1;continue
                reason=self.protected.reason(q)
                if reason:return self.reject(reason,t,source)
                if not terrain_ok(q,self.terrain):return self.reject("terrain",t,source)
                out.append(q)
        for q in out:self.extra.add(q);self.rows.append((q,deck))
        if out:self.stats["repaired_"+source.split(":")[0]]+=1;self.stats["added_triangles"]+=len(out)
        return out

def rounded(a,b,c,width):
    da,db=math.dist(a[:2],b[:2]),math.dist(b[:2],c[:2])
    if min(da,db)<.05 or width<=0:return []
    u=((b[0]-a[0])/da,(b[1]-a[1])/da);v=((c[0]-b[0])/db,(c[1]-b[1])/db)
    angle=math.atan2(u[0]*v[1]-u[1]*v[0],u[0]*v[0]+u[1]*v[1])
    if not math.radians(18)<=abs(angle)<=math.radians(150):return []
    sign=-1 if angle>0 else 1;start=math.atan2(u[0]*sign,-u[1]*sign);r=min(width/2,6.)
    n=max(2,math.ceil(abs(angle)/math.radians(12)))
    arc=[(b[0]+r*math.cos(start+angle*i/n),b[1]+r*math.sin(start+angle*i/n),b[2]) for i in range(n+1)]
    return [t for x,y in zip(arc,arc[1:]) if (t:=m.oriented(b,x,y))]

def gap(r,a,b,width,source,deck=False):
    length=math.dist(a[:2],b[:2])
    if length<.05 or width<=.15:return
    n=m.normal(a,b);q=build.mix(a,b,.5)
    probes=[q,m.offset(q,n,width*.35),m.offset(q,n,-width*.35)]
    r.stats["corridor_probes"]+=len(probes)
    if all(r.covered(v) for v in probes):return
    f=min(.5,1./length)
    for t in m.strip([build.mix(a,b,.5-f),build.mix(a,b,.5+f)],width*.92):r.add(t,source,deck)

def holes(mask):
    h,w=mask.shape;seen=np.zeros_like(mask,dtype=bool);groups=[]
    for y,x in zip(*np.nonzero(~mask)):
        if seen[y,x]:continue
        seen[y,x]=True;stack=[(int(y),int(x))];group=[];outside=False
        while stack:
            j,i=stack.pop();group.append((j,i));outside|=j==0 or i==0 or j==h-1 or i==w-1
            for v in range(max(0,j-1),min(h,j+2)):
                for u in range(max(0,i-1),min(w,i+2)):
                    if not mask[v,u] and not seen[v,u]:seen[v,u]=True;stack.append((v,u))
        if not outside and len(group)<=16 and max(j for j,i in group)-min(j for j,i in group)<=5 and max(i for j,i in group)-min(i for j,i in group)<=5:groups.append(group)
    return groups

def corridor(x,y,z,segs):
    for a,b,width in segs:
        dx,dy=b[0]-a[0],b[1]-a[1];d=dx*dx+dy*dy
        if d<1e-8:continue
        q=build.mix(a,b,max(0,min(1,((x-a[0])*dx+(y-a[1])*dy)/d)))
        if abs(q[2]-z)<=.15 and math.dist((x,y),q[:2])<=width*.45:return True
    return False

def junction_holes(r,j,lanes):
    from rasterio.features import rasterize
    from rasterio.transform import from_origin
    x,y,z=j["xyz_m"]
    if z<-.25:return
    step=.25;radius=5;left=x-radius;top=y+radius;n=40
    bb=(left,y-radius,x+radius,top)
    flat=[t for t in r.candidates(bb) if all(abs(v[2]-z)<=EPS for v in t)]
    if not flat:return
    mask=rasterize([({"type":"Polygon","coordinates":[[v[:2] for v in (*t,t[0])]]},1) for t in flat],out_shape=(n,n),transform=from_origin(left,top,step,step),fill=0,dtype="uint8").astype(bool)
    groups=holes(mask);r.stats["junction_windows"]+=1
    if not groups:return
    segs=[]
    for ident in j.get("int_lanes",[])+j.get("inc_lanes",[]):
        l=lanes.get(ident)
        if not l:continue
        pts=m.clean(l["shape_xyz_m"])
        for a,b in zip(pts,pts[1:]):
            if m.box_intersects(bb,m.bbox((a,b))):segs.append((a,b,float(l["width_m"])))
    for group in groups:
        if not all(corridor(left+(i+.5)*step,top-(k+.5)*step,z,segs) for k,i in group):
            r.stats["protected_nontraffic_holes"]+=1;continue
        r.stats["small_hole_candidates"]+=1
        for k,i in group:
            a=left+i*step;b=top-(k+1)*step
            A,B,C,D=(a,b,z),(a+step,b,z),(a+step,b+step,z),(a,b+step,z)
            for t in ((A,B,C),(A,C,D)):r.add(t,"hole:"+j["id"],z>2.8)

def compact_tile(src,dst,row):
    with src.open("rb") as stream:
        n,i=struct.unpack("<II",stream.read(8))
        need(n>0 and i>0 and i%3==0 and i//3==row["triangles"],"tile header")
        xyz=np.fromfile(stream,dtype="<u4",count=n*3).reshape(n,3);ids=np.fromfile(stream,dtype="<u4",count=i)
        need(len(ids)==i and int(ids.max())<n and not stream.read(1),"tile indices")
    need(np.isfinite(xyz.view("<f4")).all(),"nonfinite tile")
    unique,inv=np.unique(xyz,axis=0,return_inverse=True);new=inv.reshape(-1)[ids].astype("<u4")
    need(np.array_equal(unique[new],xyz[ids]),"vertex welding altered triangle coordinates")
    dst.parent.mkdir(parents=True,exist_ok=True)
    with dst.open("wb") as stream:
        stream.write(struct.pack("<II",len(unique),i));stream.write(unique.astype("<u4",copy=False).tobytes());stream.write(new.tobytes())
    return row|{"sha256":model.sha(dst)},{"vertices_before":n,"vertices_after":len(unique),"bytes_before":src.stat().st_size,"bytes_after":dst.stat().st_size}

def copy_stage(base,tmp,exclude=()):
    stats=collections.Counter();rows=[]
    for f in sorted(base.rglob("*")):
        if not f.is_file():continue
        rel=f.relative_to(base).as_posix()
        if rel in ("receipt.json","tiles.json") or rel.startswith("tiles/") or rel in exclude:continue
        dst=tmp/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(f,dst)
    if (base/"tiles.json").is_file():
        for row in model.load(base/"tiles.json"):
            src=base/row["path"];dst=tmp/row["path"]
            need(model.sha(src)==row["sha256"],"source tile changed")
            if row["layer"] in ("structures","buildings"):
                # Cesium computes these normals; preserve face normals exactly.
                dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(src,dst);r=row
                with src.open("rb") as f:n,i=struct.unpack("<II",f.read(8))
                c={"vertices_before":n,"vertices_after":n,"bytes_before":src.stat().st_size,"bytes_after":dst.stat().st_size}
            else:r,c=compact_tile(src,dst,row)
            rows.append(r);stats.update(c)
        model.save(tmp/"tiles.json",rows)
    return rows,dict(stats)

def verify(r,geo,grade,replay,require_crossings=True):
    samples=poses=0;maxdz=0.;bad=[];vehicles=set();clear=[]
    for l in geo["lanes"]:
        for p in s.lane_samples(l):
            samples+=1
            if not r.covered(p) and len(bad)<20:bad.append({"lane":l["id"],"xyz":p})
    need(not bad,"coverage gap: "+str(bad))
    for frame in replay["frames"]:
        for v in frame["vehicles"]:
            p=v["xyz"];hs=r.heights(*p[:2]);need(hs and min(abs(z-p[2]) for z in hs)<=.35,"pose gap "+v["id"])
            maxdz=max(maxdz,min(abs(z-p[2]) for z in hs));poses+=1;vehicles.add(v["id"])
    for c in grade["samples"]:
        hs=r.heights(*c["xy"]);target=sorted(c["z"]);need(hs,"missing crossing")
        a,b=[min(hs,key=lambda h:abs(h-z)) for z in target]
        need(abs(a-target[0])<=.25 and abs(b-target[1])<=.25 and b-a-.55>=3.6,"separated surface regression")
        clear.append(b-a-.55)
    need(samples and poses and (clear or not require_crossings),"empty acceptance inventory")
    return {"lane_samples":samples,"pose_samples":poses,"vehicles":len(vehicles),"max_pose_z_error_m":maxdz,
            "crossings":len(clear),"min_clearance_m":min(clear) if clear else None,"coverage_gaps":0}

def finish(geo,canon,ref,base,terrain_folder,env,rep,grade,tmp):
    arr=np.load(base/"road_triangles.npy",mmap_mode="r",allow_pickle=False)
    pr,inventory=protect(geo,canon,ref,model.load(env/"vegetation.json"))
    r=Repair(Index(arr),pr,build.Terrain.load(terrain_folder/"terrain.npz"))
    registry=geo["structure_registry"];roles=registry["edge_roles"]
    lanes={l["id"]:l for l in geo["lanes"]};byindex={(l["edge"],str(l["index"])):l for l in geo["lanes"]}
    merges=set(registry["merge_junctions"]);merge_lanes={l for j in geo["junctions"] if j["id"] in merges for l in j.get("int_lanes",[])}
    def deck(l,pts):return min(v[2] for v in pts)>.6 and (roles.get(l["edge"]) in ("bridge","ramp") or min(v[2] for v in pts)>2.8)
    for i,l in enumerate(geo["lanes"]):
        if i%20000==0:print("[FINISH LANES]",i,"/",len(lanes),flush=True)
        pts=m.clean(l["shape_xyz_m"]);w=float(l["width_m"])
        if len(pts)<2 or s.is_point_connector(l,pts):continue
        segs=list(zip(pts,pts[1:]))
        if not l["internal"] or l["id"] in merge_lanes:
            for a,b,c in zip(pts,pts[1:],pts[2:]):
                for t in rounded(a,b,c,w):r.add(t,"corner:"+l["id"],deck(l,t))
        for a,b in (segs if not l["internal"] else [max(segs,key=lambda ab:math.dist(ab[0][:2],ab[1][:2]))]):
            gap(r,a,b,w,"corridor:"+l["id"],deck(l,(a,b)))
    seen=set()
    for c in geo["connections"]:
        a=byindex.get((c.get("from"),str(c.get("fromLane"))))
        b=lanes.get(c.get("via")) if c.get("via") else byindex.get((c.get("to"),str(c.get("toLane"))))
        if not a or not b or not a["shape_xyz_m"] or not b["shape_xyz_m"]:continue
        u=tuple(a["shape_xyz_m"][-1]);v=tuple(b["shape_xyz_m"][0]);d=math.dist(u[:2],v[:2])
        if not .025<=d<=.75 or abs(u[2]-v[2])>.15:continue
        key=(u,v,min(float(a["width_m"]),float(b["width_m"])))
        if key in seen:continue
        seen.add(key);gap(r,u,v,key[2],"seam:"+a["id"],deck(a,(u,v)) and deck(b,(u,v)))
    for j in geo["junctions"]:
        arms={lanes[i]["edge"] for i in j.get("inc_lanes",[]) if i in lanes and not lanes[i]["internal"]}
        if j["id"] in merges or (len(arms)>=3 and len(j.get("int_lanes",[]))>=2):junction_holes(r,j,lanes)
    qa=verify(r,geo,grade,model.load(rep/"replay.json"))
    patches=[t for t,deck in r.rows];out=np.lib.format.open_memmap(tmp/"road_triangles.npy",mode="w+",dtype="<f8",shape=(len(arr)+len(patches),3,3))
    for i in range(0,len(arr),50000):out[i:min(i+50000,len(arr))]=arr[i:i+50000]
    if patches:out[len(arr):]=np.asarray(patches,dtype="<f8")
    out.flush();del out
    rows,weld=copy_stage(base,tmp,exclude=("road_triangles.npy",))
    writer=m.Tiles(ref,tmp/"patches/tiles");overview=m.Tiles(ref,tmp/"patches/tiles",cell=2048)
    for t,deck in r.rows:
        need(writer.add("roads",t),"unrenderable repair")
        if deck:need(writer.add("structures",tuple((x,y,z-.55) for x,y,z in reversed(t))),"unrenderable underside")
        overview.add("overview_roads",tuple((x,y,z+.12) for x,y,z in t))
    rows.extend(row|{"path":"patches/"+row["path"]} for row in writer.write()+overview.write())
    model.save(tmp/"tiles.json",rows)
    result={"source_triangles":len(arr),"added_triangles":len(patches),"surface_triangles":len(arr)+len(patches),
            "added_area_m2":sum(s.polygon_area(t) for t in patches),"protected":inventory,"stats":dict(r.stats),
            "skipped_examples":r.examples,"tile_weld":weld,"checks":qa,
            "scope":"bounded additive repairs only; no source triangle removed; no arbitrary island fill"}
    model.save(tmp/"finishing_qa.json",result);return result
