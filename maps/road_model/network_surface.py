"""Semantic carriageway and junction domains before tessellation.

Fresh native compiler is the external junction/movement solver. Its output is
an input boundary of the new source-led road model, not an old mesh fallback.
No source-segment triangle repair or post-tessellation paving.
"""
from collections import defaultdict, Counter
import math
import numpy as np
from shapely import union_all, set_precision, constrained_delaunay_triangles, make_valid, STRtree
from shapely.geometry import LineString, Point, Polygon, MultiPoint, box
from shapely.geometry.polygon import orient
from .alignment import norm

GRID=.001
PAD=.004

def polygons(g):
    if g.geom_type=="Polygon":
        if not g.is_empty and g.area>1e-10:yield g
    elif hasattr(g,"geoms"):
        for x in g.geoms:yield from polygons(x)

def points(l):
    p=np.asarray(l["shape_xyz_m"],dtype=float)
    if p.ndim!=2 or p.shape[1]!=3 or len(p)==0 or not np.isfinite(p).all() or l["width_m"]<=0:raise ValueError("invalid native lane "+l["id"])
    return p[np.r_[True,np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1)>1e-9]]

def flat(lanes):
    return max(v[2] for l in lanes for v in l["shape_xyz_m"])-min(v[2] for l in lanes for v in l["shape_xyz_m"])<1e-7

def movement_envelope(l):
    p=points(l)[:,:2];w=l["width_m"]/2
    if len(p)==1:
        if not l["internal"]:raise ValueError("point normal lane "+l["id"])
        return Point(p[0]).buffer(w,quad_segs=8)
    if np.linalg.norm(p[0]-p[-1])>1e-8:
        p=p.copy();p[0]-=PAD*norm(p[1]-p[0]);p[-1]+=PAD*norm(p[-1]-p[-2])
    return LineString(p).buffer(w,cap_style="flat",join_style="round",quad_segs=8)

def station_rows(lanes):
    """One station lattice for the entire carriageway, lane 0 on the right."""
    ordered=sorted(lanes,key=lambda l:l["index"])
    paths=[points(l) for l in ordered]
    if any(len(p)<2 for p in paths):raise ValueError("point lane in cross section")
    stations=[]
    for p in paths:
        s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
        stations.append(s/s[-1])
    u=np.unique(np.concatenate(stations))
    # Keep all native knots; avoid the quadratic search of independent strips.
    rows=[];sides=[]
    for l,p,s in zip(ordered,paths,stations):
        c=np.column_stack([np.interp(u,s,p[:,i]) for i in range(3)])
        seg=norm(np.diff(p[:,:2],axis=0))
        tan=np.vstack((seg[0],seg[:-1]+seg[1:],seg[-1]))
        mag=np.linalg.norm(tan,axis=1)
        tan[mag<1e-8]=np.vstack((seg,seg[-1]))[mag<1e-8]
        tan=norm(tan)
        n=norm(np.column_stack([np.interp(u,s,tan[:,i]) for i in range(2)]))
        n=np.c_[-n[:,1],n[:,0],np.zeros(len(u))]
        w=float(l["width_m"])/2
        rows.append(c);sides.append((c-w*n,c+w*n))
    # Adjacent lanes share exactly one boundary, including its Z.
    result=[sides[0][0]]
    for i,c in enumerate(rows):
        result.append(c)
        result.append((sides[i][1]+sides[i+1][0])/2 if i+1<len(rows) else sides[i][1])
    return u,np.stack(result,axis=1),sides

def carriageway(lanes):
    """Full-width cross-section sweep; lane buffers are geometric constraints,
    not separate mesh surfaces. Fill the space between adjacent lane centres."""
    if len(lanes)==1:return movement_envelope(lanes[0])
    _,rows,sides=station_rows(lanes)
    strips=[]
    for a,b in zip(rows,rows[1:]):
        # The convex sweep is local to two successive transverse sections,
        # never a junction hull. It includes every shared lane boundary.
        q=MultiPoint(np.r_[a[:,:2],b[:,:2]]).convex_hull
        if q.geom_type=="Polygon" and q.area>1e-10:strips.append(q)
    constraints=[movement_envelope(l) for l in lanes]
    out=union_all(strips+constraints)
    if out.is_empty or not out.is_valid:raise ValueError("invalid carriageway domain")
    return out

def planar_junction(j,movements):
    """Compiler-solved junction perimeter + legal movement domain. This is
    geometry-level modeling, before partition/tessellation; no old mesh."""
    q=np.asarray(j.get("shape_xyz_m",[]),dtype=float)
    rows=[]
    if len(q)>=3:
        p=Polygon(q[:,:2])
        if p.area>1e-9:
            # Normalize polygon arrangement, not triangle topology. If a
            # compiler supplies self-intersecting boundaries, accept only its
            # explicitly bounded polygon faces; no convex-hull enlargement.
            valid=p if p.is_valid else make_valid(p)
            rows.extend(polygons(valid))
    rows.extend(movement_envelope(l) for l in movements)
    g=union_all(rows)
    if not g.is_valid:raise ValueError("invalid junction domain "+j["id"])
    return g

def sweep_grade(lanes):
    """3D ruled cross-section surface, including every lane centre as a
    constraint. No independent strips and no triangle repair."""
    _,rows,_=station_rows(lanes)
    for a,b in zip(rows,rows[1:]):
        for i in range(len(a)-1):
            for tri in ((a[i],a[i+1],b[i]),(a[i+1],b[i+1],b[i])):
                q=np.asarray(tri,dtype=float);u=q[1]-q[0];v=q[2]-q[0]
                det=u[0]*v[1]-u[1]*v[0]
                if abs(det)<1e-10:continue
                if det<0:q=q[[0,2,1]]
                yield tuple(tuple(map(float,x)) for x in q)

def partition_tiles(rows,cell=256):
    """Planar subdivision per absolute height. All shared tile boundaries
    are snapped once on a fixed metric lattice before tessellation."""
    groups=defaultdict(list)
    rows=list(rows)
    # Preserve narrow positive-area source domains. A level uses one precision
    # policy throughout union and clipping, so fallback cannot duplicate paving.
    exact_levels={z for _,z,p in rows if any(not set_precision(part,GRID).covers(part.representative_point()) for part in polygons(p))}
    for ident,z,p in rows:
        grid=0 if z in exact_levels else GRID
        for p in polygons(p if grid==0 else set_precision(p,grid)):
            x,y,u,v=p.bounds
            a0,a1=math.floor(x/cell),math.floor(u/cell)
            b0,b1=math.floor(y/cell),math.floor(v/cell)
            if a0==a1 and b0==b1:groups[(z,a0,b0)].append(p);continue
            for i in range(a0,a1+1):
                for j in range(b0,b1+1):
                    q=p.intersection(box(i*cell,j*cell,(i+1)*cell,(j+1)*cell),grid_size=grid)
                    if q.area>1e-10:groups[(z,i,j)].append(q)
    for i,(key,ps) in enumerate(sorted(groups.items())):
        if i%100==0 and len(groups)>100:print("[MODEL PARTITION]",i,"/",len(groups),flush=True)
        poly=union_all(ps,grid_size=0 if key[0] in exact_levels else GRID)
        if not poly.is_valid:raise ValueError("invalid planar partition "+str(key))
        yield key,poly

def plane_triangles(p,z):
    for poly in polygons(p):
        ts=constrained_delaunay_triangles(poly)
        area=0.
        for t in polygons(ts):
            q=list(orient(t,sign=1.).exterior.coords)[:-1]
            if len(q)!=3 or t.area<=0:raise ValueError("invalid tessellation")
            area+=t.area
            yield tuple((float(x),float(y),float(z)) for x,y in q)
        if abs(area-poly.area)>max(1e-6,poly.area*1e-9):raise ValueError("tessellation area mismatch")

def solve_ring_domain(xy,lanes):
    """Asymmetric cross-section from source curve + actual normal lane bounds.
    A source way need not be the exact centre of a multi-lane carriageway."""
    source=Polygon(xy)
    if not source.is_valid or source.area<=0:raise ValueError("invalid ring alignment")
    by=defaultdict(list)
    for l in lanes:by[l["edge"]].append(l)
    widths={round(sum(float(l["width_m"]) for l in ls),5) for ls in by.values()}
    counts={len(ls) for ls in by.values()}
    if len(widths)!=1 or len(counts)!=1:raise ValueError("variable ring cross section requires lane-section solution")
    width=next(iter(widths));maxw=max(float(l["width_m"]) for l in lanes)
    inward=-math.inf;outward=-math.inf
    for l in lanes:
        for v in points(l):
            p=Point(v[:2]);d=p.distance(source.boundary)*(1 if source.covers(p) else -1)
            inward=max(inward,d+float(l["width_m"])/2)
            outward=max(outward,-d+float(l["width_m"])/2)
    # Exact modeled lane count, bounded shape accommodation. No attempt to
    # shrink an island merely to hide a bad legal connector.
    if inward+outward>width+2*maxw+1e-6:raise ValueError("ring cross section inconsistent with native width")
    if inward+outward<width:
        delta=(width-inward-outward)/2;inward+=delta;outward+=delta
    island=source.buffer(-inward,quad_segs=12,join_style="round")
    outer=source.buffer(outward,quad_segs=12,join_style="round")
    if island.geom_type!="Polygon" or island.area<=.01 or outer.geom_type!="Polygon" or not outer.contains(island):
        raise ValueError("ring cannot retain a positive island with its lane cross section")
    domain=Polygon(outer.exterior.coords,[island.exterior.coords])
    if not domain.is_valid:raise ValueError("invalid ring offset domain")
    return domain,island,{"lane_count":next(iter(counts)),"width":width,"inward_m":inward,"outward_m":outward,"island_area_m2":island.area}

class NetworkSurface:
    def __init__(self,geo,plan,ref,checkpoints=None):
        self._initialize(geo,plan,ref)
        self._build(checkpoints)
    def _initialize(self,geo,plan,ref):
        self.geo=geo;self.plan=plan;self.ref=ref
        self.stats=Counter();self.domains=[];self.graded=[];self.patches=[];self.errors=[];self.rings=[];self.junctions=[]
        self.roles=geo.get("structure_registry",{}).get("edge_roles",{})
        self.by_edge=defaultdict(list);self.lanes={l["id"]:l for l in geo["lanes"]}
        for l in geo["lanes"]:self.by_edge[l["edge"]].append(l)
        self.normal=[l for l in geo["lanes"] if not l["internal"]]
    def _domain(self,ident,z,p):
        if not p.is_empty:
            if not p.is_valid:raise ValueError("invalid domain "+ident)
            self.domains.append((ident,float(z),p))
    def _build(self,checkpoints=None):
        phases=(("carriageways",self._carriageways),("junction_domains",self._junctions),("semantic_domains",self._rings))
        for name,fn in phases:
            if checkpoints is None:fn()
            else:checkpoints.state(name,self,fn)
    def _carriageways(self):
        normal_domains={}
        # Whole road carriageways, with shared cross sections.
        for i,(edge,lanes) in enumerate(sorted(self.by_edge.items())):
            if i%10000==0:print("[MODEL CARRIAGEWAYS]",i,"/",len(self.by_edge),flush=True)
            if lanes[0]["internal"]:continue
            if flat(lanes):
                normal_domains[edge]=carriageway(lanes)
                self._domain(edge,lanes[0]["shape_xyz_m"][0][2],normal_domains[edge])
                self.stats["flat_carriageways"]+=1
            else:
                normal_domains[edge]=union_all([Polygon(np.asarray(t)[:,:2]) for t in sweep_grade(lanes)])
                self.graded.append((edge,lanes))
                self.stats["graded_carriageways"]+=1
        self.normal_domains=normal_domains
    def _junctions(self):
        from .junction_patch import JunctionPatch,geometry_clusters
        from .continuous_surface import reconstruct_junctions
        clusters=geometry_clusters(self.geo)
        normal_domains=self.normal_domains
        done=set()
        planar={}
        replaced=set()
        for nodes,level,short,domain,movements in reconstruct_junctions(
            self.geo,clusters,self.by_edge,normal_domains,points,flat,movement_envelope
        ):
            self._domain('J:'+nodes[0],level,domain)
            replaced.update(short)
            for node in nodes:
                planar[node]=(nodes[0],len(set(clusters[node]['lanes']) & movements))
            done.update(movements)
        # Short flat links are reconstructed inside their physical junction.
        # Their independent cross sections would reintroduce the old flares.
        self.domains=[row for row in self.domains if row[0] not in replaced]
        self.stats['junction_links_reconstructed']=len(replaced)
        for j in self.geo["junctions"]:
            if j['id'] in planar:
                owner,count=planar[j['id']]
                self.stats['port_swept_junctions']+=1
                self.junctions.append({'id':j['id'],'physical_junction':owner,'movement_count':count,'planar_groups':1,'graded_movements':0})
                continue
            cluster=clusters.get(j['id'])
            ls=[l for lid,l in cluster['lanes'].items() if lid not in done] if cluster else []
            done.update(l["id"] for l in ls)
            if cluster and ls:
                patch=JunctionPatch(list(cluster['ports'].values()),[(points(l),float(l['width_m'])) for l in ls])
                if not patch.flat:
                    if patch.max_gradient>.20+1e-7:raise ValueError('junction patch exceeds native grade: '+j['id'])
                    # Approach carriageways own their swept area. The junction
                    # is partitioned against those domains before tessellation.
                    patch.domain=patch.domain.difference(union_all([normal_domains[e] for e in cluster['edges']]))
                    self.patches.append(patch)
                    self.stats['graded_junctions']+=1
                    self.junctions.append({'id':j['id'],'movement_count':len(ls),'planar_groups':0,'graded_movements':len(ls),'maximum_gradient':patch.max_gradient})
                    continue
                self._domain('J:'+j['id'],patch.level,patch.domain)
                self.stats['port_swept_junctions']+=1
                self.junctions.append({'id':j['id'],'movement_count':len(ls),'planar_groups':1,'graded_movements':0})
                continue
            # Dead ends have no movement surface; their normal carriageway
            # already owns the terminal cross-section. Internal junction IDs
            # are accounted for by their complete source-junction via chain.
            self.junctions.append({'id':j['id'],'movement_count':0,'planar_groups':0,'graded_movements':0})
        orphaned=[l['id'] for l in self.lanes.values() if l['internal'] and l['id'] not in done]
        if orphaned:raise ValueError('internal lanes lack a complete junction domain: '+str(orphaned[:12]))
        self.stats["junctions"]=len(self.junctions)
    def _rings(self):
        from pyproj import Transformer
        from .port_surface import close_port_seams,roundabout_shoulders
        to_ll=Transformer.from_crs(32649,4326,always_xy=True)
        ring_by_way=defaultdict(list)
        for l in self.normal:
            for w in l.get("source_way_ids",()):ring_by_way[w].append(l)
        protected=[];ring_edges=set()
        for ring in self.plan["rings"]:
            if ring["status"]!="PASS":raise ValueError("ring source model incomplete")
            lanes={l["id"]:l for w in ring["ways"] for l in ring_by_way.get(w,())}
            if not lanes:raise ValueError("ring missing in native "+ring["id"])
            by=defaultdict(list)
            for l in lanes.values():by[l["edge"]].append(l)
            ring_edges.update(by)
            pts=np.asarray(ring["points"]);lon,lat=to_ll.transform(pts[:,0],pts[:,1]);x,y=self.ref.xy(lon,lat)
            xy=np.c_[x,y]
            domain,island,detail=solve_ring_domain(xy,list(lanes.values()))
            zvals=[v[2] for l in lanes.values() for v in l["shape_xyz_m"]]
            if max(zvals)-min(zvals)>1e-7:raise ValueError("nonplanar roundabout requires continuous 3D ring "+ring["id"])
            level=float(zvals[0])
            protected.append((ring["id"],level,island))
            self._domain(ring["id"],level,domain)
            self.rings.append({"id":ring["id"],"source_alignment":ring["kind"],**detail})
        seams=list(close_port_seams(self.geo,self.domains,ring_edges,GRID))
        for (source,target),level,domain,area in seams:
            self._domain('port:'+source+'>'+target,level,domain)
        self.stats['repaired_port_seams']=len(seams)
        tapers=list(roundabout_shoulders(self.geo,self.domains,ring_edges,GRID))
        for lane,level,domain in tapers:
            self._domain('shoulder:'+lane,level,domain)
        self.stats['tapered_ring_shoulders']=len(tapers)
        # Remove island from the *semantic domain* only if no native vehicle
        # centreline crosses its interior. An incompatible network is a fail.
        by_z=defaultdict(list)
        for ident,z,p in protected:by_z[z].append((ident,p))
        for level,rows in by_z.items():
            islands=[p for _,p in rows];tree=STRtree(islands)
            for l in self.lanes.values():
                if not flat([l]) or abs(l["shape_xyz_m"][0][2]-level)>1e-7:continue
                p=points(l)
                line=Point(p[0,:2]) if len(p)==1 else LineString(p[:,:2])
                for i in tree.query(line,predicate="intersects"):
                    # Numerical boundary contact is allowed; interior driving is not.
                    if islands[i].buffer(-.001).intersects(line):
                        self.errors.append({"ring":rows[i][0],"lane":l["id"],"error":"native alignment enters semantic island"})
            for i,(ident,z,poly) in enumerate(self.domains):
                if z!=level:continue
                candidates=tree.query(poly,predicate="intersects")
                if len(candidates):
                    self.domains[i]=(ident,z,poly.difference(union_all([islands[k] for k in candidates])))
        if self.errors:raise ValueError("native/ring incompatibility "+str(self.errors[:12]))
        self.stats["roundabouts"]=len(self.rings)
    def triangles(self):
        for key,poly in partition_tiles(self.domains):
            for t in plane_triangles(poly,key[0]):
                self.stats["planar_triangles"]+=1
                yield t
        for edge,lanes in self.graded:
            for t in sweep_grade(lanes):
                self.stats["graded_triangles"]+=1
                yield t
        for patch in self.patches:
            for t in patch.triangles():
                self.stats['graded_junction_triangles']+=1
                yield t
