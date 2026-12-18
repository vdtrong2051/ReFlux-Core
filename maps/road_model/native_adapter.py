"""PlainXML adapter for the source-led road model; no direct native logic edits."""
import copy, math, xml.etree.ElementTree as ET
from collections import defaultdict,Counter
import numpy as np
from shapely.geometry import LineString,Point,Polygon
from shapely.errors import GEOSException
from shapely.ops import substring
from pyproj import CRS,Transformer
from scipy.interpolate import CubicSpline
from .alignment import norm
from .network_surface import solve_ring_domain

HAN_APPROACH={"118609224","118609278","1282340769","1067770062"}

def project_lane_corrections(data):
    """Explicit user-observed model correction, not a surveyed claim.
    Apply only to the identified one-way Han bridge approaches."""
    out=copy.deepcopy(data);report=[]
    if data["map_key"]!="m01":return out,report
    for w in out["ways"]:
        if w["id"] not in HAN_APPROACH:continue
        if len(w["directions"])!=1:raise ValueError("Han approach not one-way "+w["id"])
        direction=w["directions"][0];old=copy.deepcopy(w["lanes"])
        w["tags"]["lanes"]="2"
        if "lanes:"+direction in w["tags"]:w["tags"]["lanes:"+direction]="2"
        w["lanes"][direction]=2;w["lanes"]["total"]=2
        for e in out["edges"]:
            if e["source_way"]==w["id"] and e["direction"]==direction:e["lane_count_intent"]=2
        report.append({"way":w["id"],"direction":direction,"old_lane_intent":old,"new":2,"provenance":"USER_OBSERVED_PROJECT_MODEL_CORRECTION"})
    if {r["way"] for r in report}!=HAN_APPROACH:raise ValueError("Han approach correction inventory missing")
    return out,report

def native_widths(geo):
    by=defaultdict(lambda:defaultdict(list))
    for l in geo["lanes"]:
        if not l["internal"]:
            for w in l.get("source_way_ids",()):by[w][l["edge"]].append(l)
    return {w:{"counts":sorted({len(ls) for ls in es.values()}),
               "widths":sorted({round(sum(float(l["width_m"]) for l in ls),5) for ls in es.values()})} for w,es in by.items()}

def _shape(l):
    vals=[tuple(map(float,x.split(","))) for x in l.get("shape","").split()]
    return np.array([x if len(x)==3 else (*x,0.) for x in vals],dtype=float)

def _lane(e,l):
    return {"id":l.get("id"),"edge":e,"index":int(l.get("index")),"internal":False,
            "shape_xyz_m":_shape(l).tolist(),"width_m":float(l.get("width","3.2"))}

def _native_points(ring,loc):
    to_ll=Transformer.from_crs(32649,4326,always_xy=True)
    native=Transformer.from_crs(4326,CRS.from_user_input(loc["projParameter"]),always_xy=True)
    xy=np.asarray(ring["points"]);lon,lat=to_ll.transform(xy[:,0],xy[:,1]);x,y=native.transform(lon,lat)
    return np.c_[x,y]+np.array(list(map(float,loc["netOffset"].split(","))))

def forward_ring_connector(points,axis,width):
    """Remove local sampled-arc station folds, retaining both native ports."""
    p=_clean_connector(points);original=LineString(p[:,:2]);ref=LineString(axis)
    for _ in range(len(p)):
        ss=[ref.project(Point(v[:2])) for v in p]
        ds=np.array([(b-a+ref.length/2)%ref.length-ref.length/2 for a,b in zip(ss,ss[1:])])
        bad=np.flatnonzero(ds < -PORT_EPS)
        if not len(bad):return p
        k=int(bad[0]);index=k+1 if k+1<len(p)-1 else k
        if index==0:raise ValueError('infeasible ring port station order')
        q=np.delete(p,index,axis=0);line=LineString(q[:,:2])
        if not line.is_simple or line.hausdorff_distance(original)>width:
            raise ValueError('ring station repair exceeds lane envelope')
        segment=LineString([p[index-1,:2],p[index+1,:2]])
        if segment.length<=PORT_EPS:raise ValueError('collapsed ring station repair')
        u=segment.project(Point(p[index,:2]))/segment.length
        if abs(p[index,2]-((1-u)*p[index-1,2]+u*p[index+1,2]))>PORT_EPS:
            raise ValueError('ring station repair changes grade')
        p=q
    raise ValueError('ring station repair did not converge')


def _arc(a,b,axis):
    p=LineString(axis);L=p.length;sa=p.project(Point(a[:2]));sb=p.project(Point(b[:2]));span=(sb-sa)%L
    if span<1e-7 or span>L*.6:raise ValueError("roundabout port station order")
    s=np.linspace(sa,sa+span,max(5,int(math.ceil(span/.10))+1))
    curve=_ring_curve(axis)
    xy=curve(s%L)
    ts=norm(curve(s%L,1));normal=np.c_[-ts[:,1],ts[:,0]]
    offa=(a[:2]-xy[0])@normal[0];offb=(b[:2]-xy[-1])@normal[-1]
    u=np.linspace(0,1,len(s));f=u*u*(3-2*u)
    xy+=((1-f)*offa+f*offb)[:,None]*normal
    q=np.c_[xy,a[2]+(b[2]-a[2])*u];q[0]=a;q[-1]=b
    return q

def _ring_curve(axis):
    xy=np.asarray(axis,dtype=float)
    if xy.ndim!=2 or xy.shape[1]!=2 or len(xy)<4 or not np.isfinite(xy).all():raise ValueError("invalid ring axis")
    xy=xy[np.r_[True,np.linalg.norm(np.diff(xy,axis=0),axis=1)>1e-8]]
    if np.linalg.norm(xy[0]-xy[-1])>PORT_EPS:raise ValueError("open ring axis")
    xy[-1]=xy[0]
    s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(xy,axis=0),axis=1))]
    return CubicSpline(s,xy,bc_type="periodic")

def _bezier(a,b,ta,tb,scale):
    length=np.linalg.norm(b[:2]-a[:2]);ha,hb=scale if isinstance(scale,tuple) else (scale,scale)
    p1=a.copy();p2=b.copy();p1[:2]+=length*ha*ta;p2[:2]-=length*hb*tb
    p1[2]=a[2]+(b[2]-a[2])/3;p2[2]=a[2]+2*(b[2]-a[2])/3
    u=np.linspace(0,1,max(9,int(math.ceil(length/.35))+1))[:,None]
    return (1-u)**3*a+3*(1-u)**2*u*p1+3*(1-u)*u*u*p2+u**3*b

# PlainXML is written at six decimal places. Never manufacture a short
# segment merely to make GEOS accept a zero-length native shared port.
PORT_EPS=1e-6

def _clean_connector(raw):
    q=np.asarray(raw,dtype=float)
    if q.ndim!=2 or q.shape[1]!=3 or len(q)==0 or not np.isfinite(q).all():
        raise ValueError("empty, malformed or nonfinite connector")
    q=np.round(q,6)
    # Remove only repeated XYZ vertices. A vertical-only segment cannot
    # represent a drivable planar connection; reject rather than flatten it.
    q=q[np.r_[True,np.linalg.norm(np.diff(q,axis=0),axis=1)>1e-8]]
    if len(q)>1 and np.any(np.linalg.norm(np.diff(q[:,:2],axis=0),axis=1)<=1e-8):
        raise ValueError("vertical-only connector segment")
    return q

def _port_tangent(p,at_end):
    if p.ndim!=2 or p.shape[1]!=3 or len(p)<2 or not np.isfinite(p).all():
        raise ValueError("missing or invalid lane port tangent")
    steps=np.diff(p[:,:2],axis=0)
    usable=steps[np.linalg.norm(steps,axis=1)>1e-8]
    if not len(usable):raise ValueError("zero-length lane port tangent")
    return norm(usable[-1] if at_end else usable[0])

def solve_cluster_ports(imported,plan,folder):
    """Build ring cross sections on directed source stations before connectors.

    The importer independently trims every lane at every junction. On short
    curved sections those trims can cross, leaving a 20 cm lane whose end is
    beyond the next lane's start. Reusing those ports cannot yield a forward
    connector. All lanes now use one source station interval per edge and one
    common trim per source junction, bounded by both adjacent section lengths.
    This changes modeled geometry only; lane attributes and connections stay.
    """
    path=folder/"corrected.edg.xml"
    if not path.is_file():return []
    tree=ET.parse(path);edges={e.get("id"):e for e in tree.getroot() if e.tag=="edge"}
    loc=imported["root"].find("location").attrib;changes=[]
    nodes={j.get("id"):np.array([float(j.get(k,"0")) for k in ("x","y","z")]) for j in imported["root"].findall("junction")}
    ring_nodes={};ring_edges=set();node_ring={};ring_islands={}
    for ring in plan["rings"]:
        axis=_native_points(ring,loc);ref=LineString(axis);L=ref.length;curve=_ring_curve(axis)
        selected=sorted({e for w in ring["ways"] for e in imported["byway"].get(w,())})
        ring_edges.update(selected)
        sections={};incident=defaultdict(list)
        for eid in selected:
            edge=edges[eid];p=_shape(edge)
            if len(p)==0:p=np.array([nodes[edge.get("from")],nodes[edge.get("to")]])
            if len(p)<2:raise ValueError("missing untrimmed ring section "+eid)
            start=ref.project(Point(p[0,:2]));end=ref.project(Point(p[-1,:2]));span=(end-start)%L
            if span<=PORT_EPS:raise ValueError("invalid directed source section "+eid)
            source_stations=np.array([ref.project(Point(v[:2])) for v in p])
            directed_steps=(np.diff(source_stations)+L/2)%L-L/2
            if np.any(directed_steps < -1e-4) or abs(directed_steps.sum()-span)>max(.01,span*.01):
                raise ValueError("reverse or ambiguous directed source section "+eid)
            sections[eid]=(start,span,p)
            for node in (edge.get("from"),edge.get("to")):incident[node].append(span)
        trims={node:min(spans)*.25 for node,spans in incident.items()}
        for eid,(start,span,source) in sections.items():
            edge=edges[eid];lo=trims[edge.get("from")];hi=span-trims[edge.get("to")]
            if hi<=lo:raise ValueError("cluster consumes source section "+eid)
            stations=np.linspace(start+lo,start+hi,max(3,int(math.ceil((hi-lo)/.10))+1))
            xy=curve(stations%L)
            tangents=norm(curve(stations%L,1))
            normal=np.c_[-tangents[:,1],tangents[:,0]]
            lanes=sorted(imported["normal"][eid].findall("lane"),key=lambda l:int(l.get("index")))
            widths=[float(l.get("width","3.2")) for l in lanes];total=sum(widths)
            for node in (edge.get("from"),edge.get("to")):
                ring_nodes[node]=max(ring_nodes.get(node,0.),total)
                node_ring[node]=ring["id"]
            offset=-total/2 if edge.get("spreadType")=="center" else -total
            lane_xml={l.get("index"):l for l in edge.findall("lane")}
            for lane,width in zip(lanes,widths):
                before=_shape(lane);offset+=width/2
                q=np.c_[xy+offset*normal,np.interp(np.linspace(lo/span,hi/span,len(stations)),[0,1],[before[0,2],before[-1,2]])]
                q=_clean_connector(q)
                if not LineString(q[:,:2]).is_simple:raise ValueError("invalid offset ring section "+lane.get("id"))
                value=" ".join(",".join(format(float(x),".6f") for x in v) for v in q)
                lane.set("shape",value);lane_xml[lane.get("index")].set("shape",value)
                changes.append({"ring":ring["id"],"lane":lane.get("id"),"source_station_start_m":start,"source_span_m":span,"trim_start_m":lo,"trim_end_m":span-hi,"offset_m":offset,"width_m":width,"before_endpoints":before[[0,-1]].tolist(),"before_shape_xyz":before.tolist(),"after_endpoints":q[[0,-1]].tolist()})
                offset+=width/2
        ring_islands[ring["id"]]=solve_ring_domain(axis,[_lane(e,l) for e in selected for l in imported["normal"][e].findall("lane")])[1]
    # Approach mouths are part of the same junction solve. Retaining the
    # importer's independent trim while moving ring ports can leave the mouth
    # behind an inner lane. Reserve a shared approach cross section for the
    # transition, bounded by the available lane length (including short links).
    for eid,edge in sorted(edges.items()):
        if eid in ring_edges or eid not in imported["normal"]:continue
        start=ring_nodes.get(edge.get("from"),0.);end=ring_nodes.get(edge.get("to"),0.)
        if not start and not end:continue
        lanes=imported["normal"][eid].findall("lane");lane_xml={l.get("index"):l for l in edge.findall("lane")}
        width=sum(float(l.get("width","3.2")) for l in lanes)
        paths=[_shape(l) for l in lanes]
        lengths=[float(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1).sum()) for p in paths]
        recovered=min(lengths)<width
        if recovered:
            # Overlapping trims can collapse an approach too. Recover its
            # full source section and reserve a mouth at *both* junctions.
            # Connections at the other end are regenerated below as well.
            source=_shape(edge)
            if len(source)==0:source=np.array([nodes[edge.get("from")],nodes[edge.get("to")]])
            distance=np.r_[0,np.cumsum(np.linalg.norm(np.diff(source[:,:2],axis=0),axis=1))]
            ss=np.linspace(0,distance[-1],max(5,int(math.ceil(distance[-1]/.1))+1))
            center=np.column_stack([np.interp(ss,distance,source[:,i]) for i in range(3)])
            tangent=norm(np.gradient(center[:,:2],axis=0));normal=np.c_[-tangent[:,1],tangent[:,0]]
            offset=-width/2 if edge.get("spreadType")=="center" else -width
            paths=[]
            for lane in lanes:
                w=float(lane.get("width","3.2"));offset+=w/2
                q=center.copy();q[:,:2]+=offset*normal;paths.append(q);offset+=w/2
            # Pick the nearest feasible common source cross section, using
            # every lane's swept half-width, rather than shrinking the island.
            valid=np.ones(len(ss),dtype=bool)
            for lane,q in zip(lanes,paths):
                for node in (edge.get("from"),edge.get("to")):
                    if node not in node_ring:continue
                    obstacle=ring_islands[node_ring[node]].buffer(float(lane.get("width","3.2"))+.01)
                    valid &= np.array([not obstacle.covers(Point(v[:2])) for v in q])
            candidates=np.flatnonzero(valid)
            if not len(candidates):raise ValueError("no swept-safe approach cross section "+eid)
            a=int(candidates[0]) if start else max(1,int(len(ss)*.1))
            b=int(candidates[-1]) if end else min(len(ss)-2,int(len(ss)*.9))
            if b-a<2:raise ValueError("junction cluster consumes approach "+eid)
            paths=[q[a:b+1] for q in paths]
            lengths=[float(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1).sum()) for p in paths]
        bound=min(lengths)*.2
        lo=min(max(start,width)/2,bound) if start and not recovered else 0.
        hi=min(max(end,width)/2,bound) if end and not recovered else 0.
        for lane,p,length in zip(lanes,paths,lengths):
            s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1))]
            keep=np.r_[lo,s[(s>lo)&(s<length-hi)],length-hi]
            q=_clean_connector(np.column_stack([np.interp(keep,s,p[:,i]) for i in range(3)]))
            value=" ".join(",".join(format(float(x),".6f") for x in v) for v in q)
            lane.set("shape",value);lane_xml[lane.get("index")].set("shape",value)
            changes.append({"ring":node_ring.get(edge.get("from"),node_ring.get(edge.get("to"))),"lane":lane.get("id"),"edge":eid,"role":"approach","trim_start_m":lo,"trim_end_m":hi,"before_endpoints":p[[0,-1]].tolist(),"after_endpoints":q[[0,-1]].tolist()})
    tree.write(path,encoding="utf-8",xml_declaration=True)
    return changes

def safe_connection(a,b,ta,tb,axis,island,width,continuation,fresh=None):
    """Return a valid custom shape or a proven native shared-port marker.

    A one-point native connection is not a LineString. Its movement stays
    in PlainXML and netconvert owns the final internal shape. `fresh` must
    come from an actual, complete imported movement (never an invented chord).
    """
    a,b=np.asarray(a,dtype=float),np.asarray(b,dtype=float)
    if a.shape!=(3,) or b.shape!=(3,) or not np.isfinite([a,b]).all() or not math.isfinite(width) or width<=0:
        raise ValueError("invalid connector ports or width")
    ref=LineString(axis)
    if not ref.is_valid or ref.length<=PORT_EPS:raise ValueError("invalid ring axis")
    required_clearance=width/2-.001
    same_xy=np.linalg.norm(b[:2]-a[:2])<=PORT_EPS
    if same_xy and abs(b[2]-a[2])>PORT_EPS:
        raise ValueError("coincident XY ports have incompatible elevations")
    if not same_xy and any(Point(p[:2]).distance(island)<required_clearance for p in (a,b)):
        raise ValueError("connector port intersects buffered island")
    rejected=[]
    # Coincident ports must be justified by the imported movement, not by
    # a fabricated Bezier loop or epsilon-offset endpoint.
    def candidates():
        if fresh is not None:yield "validated_compiler_connector",fresh
        if not same_xy:
            if continuation:
                try:yield "ring_arc",_arc(a,b,axis)
                except (ValueError,GEOSException) as e:rejected.append("ring_arc: "+str(e))
            for scale in (.35,.5,.75,1.,.2,.1,1.5,2.):
                yield "tangent_bezier",_bezier(a,b,ta,tb,scale)
            for ha in (.1,.2,.35,.5,.75,1.,1.5,2.):
                for hb in (.1,.2,.35,.5,.75,1.,1.5,2.):
                    if ha!=hb:yield "asymmetric_tangent_bezier",_bezier(a,b,ta,tb,(ha,hb))
    for kind,raw in candidates():
        try:
            q=_clean_connector(raw)
            if continuation and kind=='ring_arc':q=forward_ring_connector(q,axis,width)
            if np.linalg.norm(q[0]-a)>1e-4 or np.linalg.norm(q[-1]-b)>1e-4:
                raise ValueError("endpoint mismatch")
            if len(q)==1:
                if kind!="validated_compiler_connector" or not same_xy:
                    raise ValueError("collapsed non-shared connector")
                if Point(q[0,:2]).distance(island)<required_clearance:
                    raise ValueError("shared port intersects buffered island")
                return q,"native_shared_port"
            line=LineString(q[:,:2])
            if not line.is_valid or not line.is_simple or line.length<=1e-7:
                raise ValueError("non-simple or zero-length connector")
            if line.distance(island)<required_clearance:raise ValueError("connector intersects buffered island")
            if line.length>max(8*np.linalg.norm(b[:2]-a[:2]),10.,ref.length*.6):
                raise ValueError("connector length exceeds envelope")
            if continuation:
                ss=[ref.project(Point(v[:2])) for v in q]
                steps=[(y-x+ref.length/2)%ref.length-ref.length/2 for x,y in zip(ss,ss[1:])]
                if any(s < -PORT_EPS for s in steps) or sum(steps)>ref.length*.7:
                    raise ValueError("connector reverses ring station order")
            return q,kind
        except (ValueError,GEOSException) as e:
            rejected.append(kind+": "+str(e))
    raise ValueError("no island-safe legal connection geometry; "+("; ".join(dict.fromkeys(rejected)) or "no proven native movement for coincident ports"))

def write_ring_connections(imported,plan,folder):
    """Use actual import lane ports and preserve every corrected connection."""
    loc=imported["root"].find("location").attrib
    port_changes=solve_cluster_ports(imported,plan,folder)
    approach_ring={c["edge"]:c["ring"] for c in port_changes if c.get("role")=="approach"}
    way_ring={};models={}
    for ring in plan["rings"]:
        if ring["status"]!="PASS":raise ValueError("invalid source ring")
        ident=ring["id"];xy=_native_points(ring,loc)
        for w in ring["ways"]:way_ring[w]=ident
        es={e for w in ring["ways"] for e in imported["byway"].get(w,())}
        ls=[_lane(e,l) for e in es for l in imported["normal"][e].findall("lane")]
        if not ls:raise ValueError("native roundabout omitted "+ident)
        domain,island,detail=solve_ring_domain(xy,ls)
        models[ident]=(xy,island,detail)
    tree=ET.parse(folder/"corrected.con.xml");rows=[];errors=[]
    def ring_for(edge):
        ids={way_ring[w] for w in imported["ids"].get(edge,()) if w in way_ring}
        if len(ids)>1:raise ValueError("multiple roundabout membership "+edge)
        return next(iter(ids),None)
    original={(c.get("from"),c.get("fromLane"),c.get("to"),c.get("toLane")):c for c in imported["connections"]}
    for c in tree.getroot().findall("connection"):
        a,b=c.get("from"),c.get("to");ra,rb=ring_for(a),ring_for(b)
        cluster=approach_ring.get(a) or approach_ring.get(b)
        if not ra and not rb and not cluster:continue
        if ra and rb and ra!=rb:
            errors.append({"from":a,"to":b,"error":"connection between distinct ring models"});continue
        r=ra or rb or cluster;axis,island,detail=models[r]
        diagnostic={"ring":r,"from":a,"to":b,"fromLane":c.get("fromLane"),"toLane":c.get("toLane")}
        try:
            la=imported["byindex"][a,c.get("fromLane")];lb=imported["byindex"][b,c.get("toLane")]
            p,q=_shape(la),_shape(lb)
            ta=_port_tangent(p,True);tb=_port_tangent(q,False)
            diagnostic.update({"start_xyz":p[-1].tolist(),"end_xyz":q[0].tolist(),"start_tangent_xy":ta.tolist(),"end_tangent_xy":tb.tolist(),"from_width_m":float(la.get("width","3.2")),"to_width_m":float(lb.get("width","3.2")),"source_junction":imported["normal"][a].get("to"),"port_distance_xy_m":float(np.linalg.norm(p[-1,:2]-q[0,:2]))})
            width=max(float(la.get("width","3.2")),float(lb.get("width","3.2")))
            candidate=original.get((a,c.get("fromLane"),b,c.get("toLane")))
            diagnostic["native_movement_present"]=candidate is not None
            fresh=None;seen=set();via_shapes=[]
            if candidate is not None:
                parts=[p[-1:]];via=candidate.get("via")
                while via:
                    if via in seen:raise ValueError("cyclic native via chain "+via)
                    seen.add(via);part=_shape(imported["lanes"][via])
                    via_shapes.append({"lane":via,"shape_xyz":part.tolist()})
                    if part.ndim!=2 or part.shape[1]!=3 or not len(part) or not np.isfinite(part).all():raise ValueError("invalid native via shape "+via)
                    parts.append(part)
                    ei,ix=imported["lane_edge"][via]
                    following=imported["internal_connections"].get((ei,ix,b,c.get("toLane")))
                    if following is None:
                        diagnostic["native_via_issue"]="incomplete native via chain "+via
                        break
                    via=following.get("via")
                if "native_via_issue" not in diagnostic:
                    parts.append(q[:1]);fresh=np.concatenate(parts)
                    diagnostic["native_points_raw"]=len(fresh)
                    diagnostic["native_points_distinct"]=int(1+np.count_nonzero(np.linalg.norm(np.diff(fresh,axis=0),axis=1)>1e-8))
            shape,kind=safe_connection(p[-1],q[0],ta,tb,axis,island,width,bool(ra and rb),fresh=fresh)
            if kind=="native_shared_port":
                # Preserve movement, let the compiler emit its own valid shape.
                c.attrib.pop("shape",None)
            else:
                c.set("shape"," ".join(",".join(format(float(x),".6f") for x in v) for v in shape))
            ref=LineString(axis);stations=[ref.project(Point(v[:2])) for v in shape]
            increments=[(y-x+ref.length/2)%ref.length-ref.length/2 for x,y in zip(stations,stations[1:])]
            rows.append(diagnostic|{"kind":kind,"points":len(shape),"native_via_count":len(seen),"native_via_chain":via_shapes,"shape_xyz":shape.tolist(),"axis_projected_stations_m":stations,"axis_signed_increments_m":increments})
        except (ValueError,KeyError,ArithmeticError,GEOSException) as e:
            errors.append(diagnostic|{"error":str(e)})
    import json
    (folder/"ring_connection_solver.json").write_text(json.dumps({"connections":rows,"errors":errors,"rings":{k:v[2]|{"axis_xy":v[0].tolist(),"island_xy":list(v[1].exterior.coords)} for k,v in models.items()},"cluster_ports":port_changes},indent=2),encoding="utf8")
    if errors:raise ValueError("roundabout connection solver failed: "+str(errors[:10]))
    tree.write(folder/"corrected.con.xml",encoding="utf-8",xml_declaration=True)
    return {"connections":len(rows),"rings":len(models)}

def verify_shared_port_movements(final,report):
    """A compiler-owned point connector must survive final compilation.
    Existing class-level checks are not a substitute for exact lane pairs.
    """
    def key(c):return (c.get("from"),c.get("fromLane"),c.get("to"),c.get("toLane"))
    actual={key(c) for c in final["connections"]}
    expected={key(c) for c in report["connections"] if c["kind"]=="native_shared_port"}
    missing=sorted(expected-actual)
    return {"expected":len(expected),"preserved":len(expected)-len(missing),"missing":[list(k) for k in missing]}

def verify_lane_pair_inventory(final,plain):
    """Check every corrected normal lane pair, including its multiplicity."""
    fields=("from","fromLane","to","toLane")
    expected=Counter(tuple(c.get(k) for k in fields) for c in ET.parse(plain).getroot().findall("connection"))
    actual=Counter(tuple(c.get(k) for k in fields) for c in final["connections"])
    return {"expected":sum(expected.values()),"actual":sum(actual.values()),
            "missing":[{"pair":list(k),"count":v} for k,v in sorted((expected-actual).items())],
            "extra":[{"pair":list(k),"count":v} for k,v in sorted((actual-expected).items())]}

def splice_offset_loops(points,width,source_axis):
    """Excise local offset loops at their actual intersections, in finite steps.

    Directed source geometry is authoritative: overlaps, source loops and
    intersections at different elevations are not offset cusps.
    """
    p=_clean_connector(points);original=LineString(p[:,:2])
    reference=LineString(np.asarray(source_axis)[:,:2])
    if not math.isfinite(width) or width<=0 or not reference.is_simple or reference.is_ring or reference.length<=PORT_EPS:
        raise ValueError("ambiguous directed source geometry")
    for _ in range(len(p)):
        if LineString(p[:,:2]).is_simple:break
        hit=None
        for i in range(len(p)-1):
            a=LineString(p[i:i+2,:2])
            for j in range(i+2,len(p)-1):
                b=LineString(p[j:j+2,:2]);intersection=a.intersection(b)
                if intersection.is_empty:continue
                if intersection.geom_type!='Point':raise ValueError("ambiguous overlapping offset segments")
                u=a.project(intersection)/a.length;v=b.project(intersection)/b.length
                za=p[i,2]+u*(p[i+1,2]-p[i,2]);zb=p[j,2]+v*(p[j+1,2]-p[j,2])
                if abs(za-zb)>PORT_EPS:raise ValueError("incompatible intersection elevations")
                q=np.array([intersection.x,intersection.y,za])
                loop=np.vstack((q,p[i+1:j+1],q))
                # Locality is spatial, not source arc length: at a sharp bend
                # nearest-source projections can jump between adjacent arms.
                if max(np.linalg.norm(x[:2]-q[:2]) for x in loop)>width:
                    raise ValueError("intersection is not a localized offset loop")
                hit=_clean_connector(np.vstack((p[:i+1],q,p[j+1:])))
                if len(hit)>=len(p):raise ValueError("offset splice made no progress")
                break
            if hit is not None:break
        if hit is None:raise ValueError("unclassified non-simple offset geometry")
        p=hit
    line=LineString(p[:,:2]);stations=[reference.project(Point(x[:2])) for x in p]
    if not line.is_simple or line.length<=PORT_EPS or not np.isfinite(p).all():raise ValueError("invalid local offset repair")
    for _ in range(len(p)):
        backwards=np.flatnonzero(np.diff(stations)<-PORT_EPS)
        if not len(backwards):break
        k=int(backwards[0]);options=[]
        for index in (k,k+1):
            if index==0 or index==len(p)-1:continue
            a,b=p[index-1],p[index+1];segment=LineString([a[:2],b[:2]])
            if segment.length<=PORT_EPS or max(np.linalg.norm(p[j,:2]-p[index,:2]) for j in (index-1,index+1))>width:continue
            u=segment.project(Point(p[index,:2]))/segment.length
            if abs(p[index,2]-(a[2]+u*(b[2]-a[2])))>PORT_EPS:continue
            candidate=np.delete(p,index,axis=0);candidate_line=LineString(candidate[:,:2])
            if not candidate_line.is_simple:continue
            ss=[reference.project(Point(x[:2])) for x in candidate]
            if sum(max(0.,-s) for s in np.diff(ss))>=sum(max(0.,-s) for s in np.diff(stations)):continue
            options.append((candidate_line.hausdorff_distance(original),index,candidate,ss))
        if not options:raise ValueError("offset repair reverses source stations")
        error,_,p,stations=min(options,key=lambda x:(x[0],x[1]))
        if error>width:raise ValueError("station repair exceeds lane-width envelope")
    line=LineString(p[:,:2])
    if np.any(np.diff(stations)<-PORT_EPS):raise ValueError("offset repair reverses source stations")
    error=float(line.hausdorff_distance(original))
    if error>width:raise ValueError("offset repair exceeds lane-width envelope")
    return p,error


def regularize_offset_path(points,width,source_axis=None):
    """Remove offset cusps with a port/tangent constrained lane alignment.

    The source path is the constraint, and the actual lane width bounds model
    displacement. A reverse/loop cannot pass by increasing a station tolerance.
    Already simple paths are preserved exactly.
    """
    p=_clean_connector(points);source=LineString(p[:,:2])
    if source.is_simple:return p,0.
    if source_axis is None:raise ValueError("offset regularization requires directed source geometry")
    reference=LineString(np.asarray(source_axis)[:,:2])
    if not reference.is_valid or not reference.is_simple or reference.length<=PORT_EPS:
        raise ValueError("invalid or reversing source geometry")
    # Local cusps do not justify refitting an entire lane. Ambiguous splices
    # fail explicitly rather than falling through to global curve fitting.
    return splice_offset_loops(p,width,source_axis)

def prepare_plain_lane_shapes(folder):
    """Ordinary lanes must be regenerated from full edge geometry, not cut twice."""
    import json
    report=json.loads((folder/"ring_connection_solver.json").read_text(encoding="utf8"))
    custom={r["lane"] for r in report.get("cluster_ports",[])};tree=ET.parse(folder/"corrected.edg.xml");removed=0
    for edge in tree.getroot().findall("edge"):
        for lane in edge.findall("lane"):
            if edge.get("id")+"_"+lane.get("index") not in custom and "shape" in lane.attrib:
                del lane.attrib["shape"];removed+=1
    tree.write(folder/"corrected.edg.xml",encoding="utf-8",xml_declaration=True)
    return {"ordinary_shapes_regenerated":removed,"custom_lanes":len(custom)}


def single_lane_axis_path(p,axis,width):
    """Keep the directed source hairpin when a single-lane offset crosses itself."""
    from shapely.ops import substring
    ref=LineString(np.asarray(axis)[:,:2])
    a,b=[ref.project(Point(x[:2])) for x in (p[0],p[-1])]
    if not ref.is_simple or b<=a or any(ref.distance(Point(x[:2]))>width for x in (p[0],p[-1])):
        raise ValueError("single lane ports outside directed axis")
    xy=np.array(substring(ref,a,b).coords)
    xy[0],xy[-1]=p[0,:2],p[-1,:2]
    if not LineString(xy).is_simple:raise ValueError("non-simple single lane axis")
    if np.ptp(p[:,2])>PORT_EPS:raise ValueError("nonplanar single lane offset")
    q=np.column_stack((xy,np.full(len(xy),p[0,2])))
    q[-1]=p[-1]
    return q,LineString(xy).hausdorff_distance(LineString(p[:,:2]))

def repair_native_offsets(net,source_axis):
    """Validate all lanes; repair defective normal offsets without moving ports.

    SUMO logical lengths remain authoritative for departPos and lane positions.
    Only shape attributes of validated defective lanes are changed.
    """
    candidates={};rows=[]
    for lid,lane in net['lanes'].items():
        p=_shape(lane)
        if len(p)<2 or not np.isfinite(p).all():raise ValueError('invalid native lane '+lid)
        line=LineString(p[:,:2])
        if line.is_simple:continue
        eid=net['lane_edge'][lid][0]
        if eid not in net['normal']:raise ValueError('non-simple internal lane '+lid)
        width=float(lane.get('width','3.2'))
        edge=net['normal'][eid]
        try:
            q,error=regularize_offset_path(p,width,source_axis(eid))
        except ValueError as exc:
            if (str(exc)!="intersection is not a localized offset loop" or
                    edge.get("type")!="highway.track" or len(edge.findall("lane"))!=1):
                raise
            q,error=single_lane_axis_path(p,source_axis(eid),width)
        if not np.array_equal(p[[0,-1]],q[[0,-1]]):raise ValueError('offset port mutation '+lid)
        ref=LineString(np.asarray(source_axis(eid))[:,:2]);candidate=LineString(q[:,:2])
        stations=[ref.project(candidate.interpolate(t)) for t in np.linspace(0,candidate.length,max(2,int(candidate.length/.5)+1))]
        if np.any(np.diff(stations)<-PORT_EPS):raise ValueError('offset station reversal '+lid)
        candidates[lid]=q
        rows.append({'lane':lid,'hausdorff_m':error,'removed_length_m':line.length-candidate.length,
                     'logical_length_m':float(lane.get('length')),'shape_length_before_m':line.length,'shape_length_after_m':candidate.length,
                     'logical_length_preserved':True,'endpoint_ports_preserved':True})
    for lid,q in candidates.items():
        lane=net['lanes'][lid];eid=net['lane_edge'][lid][0];old=LineString(_shape(lane)[:,:2]);new=LineString(q[:,:2])
        for other in net['normal'][eid].findall('lane'):
            oid=other.get('id')
            if oid==lid:continue
            shape=candidates.get(oid,_shape(other));neighbor=LineString(shape[:,:2])
            if not new.intersection(neighbor).difference(old.buffer(PORT_EPS)).is_empty:
                raise ValueError('new neighboring lane crossing '+lid+' / '+oid)
    for lid,q in candidates.items():
        net['lanes'][lid].set('shape',' '.join(','.join(format(float(v),'.6f') for v in p) for p in q))
    return rows

def publish_solved_native_geometry(folder):
    """Materialize the shared-port solution in the actual SUMO network.

    Netconvert preserves connection ``shape`` metadata but clips custom normal
    lane shapes again; its internal lane endpoints can consequently disagree
    with that metadata. Bind both normal lanes and complete internal via chains
    to the solved ports. Keep the compiler's full movement/access/TLS inventory.
    This runs before native validation, real SUMO smoke, export and mesh creation.
    """
    import json,shutil
    from maps.native_compiler import native
    path=folder/"network.net.xml";net=native.read_net(path)
    report=json.loads((folder/"ring_connection_solver.json").read_text(encoding="utf8"))
    if report["errors"]:raise ValueError("cannot publish failed port solution")
    original=copy.deepcopy(net["root"]);proposals={};updates={};regularized=[]
    def put(lid,q):
        q=_clean_connector(q)
        if len(q)<2 or not LineString(q[:,:2]).is_simple or LineString(q[:,:2]).length<=0:
            raise ValueError("invalid materialized lane "+lid)
        value=" ".join(",".join(format(float(x),".6f") for x in v) for v in q)
        if lid in proposals and proposals[lid]!=value:raise ValueError("incompatible shared native via geometry "+lid)
        proposals[lid]=value
    selected={row["lane"] for row in report.get("cluster_ports",[])}
    imported=native.read_net(folder/"import.net.xml")
    plain={e.get("id"):e for e in ET.parse(folder/"corrected.edg.xml").getroot().findall("edge")}
    source_nodes={j.get("id"):[float(j.get(k,"0")) for k in ("x","y","z")] for j in imported["root"].findall("junction")}
    def source_axis(eid):
        edge=plain[eid];p=_shape(edge)
        return p if len(p) else np.array([source_nodes[edge.get("from")],source_nodes[edge.get("to")]])
    for edge in plain.values():
        eid=edge.get("id")
        for lane in edge.findall("lane"):
            actual=net["byindex"].get((eid,lane.get("index")))
            if actual is not None and actual.get("id") in selected:
                q,error=regularize_offset_path(_shape(lane),float(actual.get("width","3.2")),source_axis(eid))
                if error:regularized.append({"lane":actual.get("id"),"hausdorff_m":error,"bound_m":float(actual.get("width","3.2"))})
                put(actual.get("id"),q)
    referenced={(r["from"],r["fromLane"]) for r in report["connections"]}|{(r["to"],r["toLane"]) for r in report["connections"]}
    for edge,index in referenced:
        lane=net["byindex"][edge,index];lid=lane.get("id")
        if lid not in proposals:
            q,error=regularize_offset_path(_shape(imported["byindex"][edge,index]),float(lane.get("width","3.2")),source_axis(edge))
            if error:regularized.append({"lane":lid,"hausdorff_m":error,"bound_m":float(lane.get("width","3.2"))})
            put(lid,q)
    connections={(c.get("from"),c.get("fromLane"),c.get("to"),c.get("toLane")):c for c in net["connections"]}
    chains=0;reported={tuple(r[k] for k in ("from","fromLane","to","toLane")) for r in report["connections"]}
    for row in report["connections"]:
        if row["kind"]=="native_shared_port":continue
        key=tuple(row[k] for k in ("from","fromLane","to","toLane"));c=connections.get(key)
        if c is None:raise ValueError("compiled lane movement absent "+str(key))
        q=np.asarray(row["shape_xyz"],dtype=float)
        a=net["byindex"][row["from"],row["fromLane"]];b=net["byindex"][row["to"],row["toLane"]]
        start=_shape(a) if a.get("id") not in proposals else np.array([list(map(float,v.split(","))) for v in proposals[a.get("id")].split()])
        end=_shape(b) if b.get("id") not in proposals else np.array([list(map(float,v.split(","))) for v in proposals[b.get("id")].split()])
        if max(np.linalg.norm(start[-1]-q[0]),np.linalg.norm(end[0]-q[-1]))>1e-5:
            raise ValueError("solved movement/normal port mismatch "+str(key))
        via=c.get("via");parts=[];seen=set()
        while via:
            if via in seen or via not in net["lanes"]:raise ValueError("broken compiled via chain "+str(key))
            seen.add(via);lane=net["lanes"][via];p=_shape(lane)
            parts.append((via,float(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1).sum())))
            edge,index=net["lane_edge"][via];following=net["internal_connections"].get((edge,index,row["to"],row["toLane"]))
            if following is None:raise ValueError("incomplete compiled via chain "+str(key))
            via=following.get("via")
        if not parts or any(length<=0 for _,length in parts):raise ValueError("nonpositive compiled internal section "+str(key))
        stations=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q[:,:2],axis=0),axis=1))]
        breaks=np.r_[0,np.cumsum([length for _,length in parts])];breaks=breaks/breaks[-1]*stations[-1]
        for (lid,_),lo,hi in zip(parts,breaks,breaks[1:]):
            keep=np.r_[lo,stations[(stations>lo)&(stations<hi)],hi]
            put(lid,np.column_stack([np.interp(keep,stations,q[:,i]) for i in range(3)]))
        chains+=1
    # A restored normal lane also participates at its other junction. Bind
    # every affected neighboring movement to the same port, rather than
    # leaving a seam outside the initially reported ring movement subset.
    neighbors=0
    for key,c in connections.items():
        if key in reported:continue
        a=net["byindex"][key[0],key[1]];b=net["byindex"][key[2],key[3]]
        if a.get("id") not in proposals and b.get("id") not in proposals:continue
        def desired(lane):
            value=proposals.get(lane.get("id"))
            return _shape(lane) if value is None else np.array([list(map(float,v.split(","))) for v in value.split()])
        ap,bp=desired(a),desired(b);via=c.get("via");parts=[];seen=set();raw=[]
        while via:
            if via in seen or via not in net["lanes"]:raise ValueError("broken neighboring via chain "+str(key))
            seen.add(via);p=_shape(net["lanes"][via]);raw.append(p)
            parts.append((via,float(np.linalg.norm(np.diff(p[:,:2],axis=0),axis=1).sum())))
            edge,index=net["lane_edge"][via];following=net["internal_connections"].get((edge,index,key[2],key[3]))
            if following is None:raise ValueError("incomplete neighboring via chain "+str(key))
            via=following.get("via")
        if not raw:raise ValueError("missing neighboring internal geometry "+str(key))
        if max(np.linalg.norm(ap[-1]-raw[0][0]),np.linalg.norm(bp[0]-raw[-1][-1]))<=1e-5:continue
        ta,tb=_port_tangent(ap,True),_port_tangent(bp,False);width=max(float(a.get("width","3.2")),float(b.get("width","3.2")))
        oldline=LineString(np.concatenate(raw)[:,:2]);candidates=[]
        for scale in (.1,.2,.35,.5,.75,1.,1.5,2.):
            q=_clean_connector(_bezier(ap[-1],bp[0],ta,tb,scale))
            if len(q)<2:continue
            line=LineString(q[:,:2])
            if not line.is_simple or line.length>max(10.,8*np.linalg.norm(bp[0,:2]-ap[-1,:2])):continue
            conflict=False
            for ring_id,model in report["rings"].items():
                ring_z=[p["after_endpoints"][0][2] for p in report["cluster_ports"] if p.get("ring")==ring_id and "source_span_m" in p]
                if ring_z and max(abs(q[:,2]-ring_z[0]))<1e-6 and line.distance(Polygon(model["island_xy"]))<width/2-.001:
                    conflict=True;break
            if not conflict:candidates.append((float(line.hausdorff_distance(oldline)),q))
        if not candidates:raise ValueError("no coherent neighboring connector "+str(key))
        _,q=min(candidates,key=lambda x:x[0]);stations=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q[:,:2],axis=0),axis=1))]
        breaks=np.r_[0,np.cumsum([length for _,length in parts])]
        if breaks[-1]<=0 or any(length<=0 for _,length in parts):raise ValueError("invalid neighboring internal sections "+str(key))
        breaks=breaks/breaks[-1]*stations[-1]
        for (lid,_),lo,hi in zip(parts,breaks,breaks[1:]):
            keep=np.r_[lo,stations[(stations>lo)&(stations<hi)],hi]
            put(lid,np.column_stack([np.interp(keep,stations,q[:,i]) for i in range(3)]))
        neighbors+=1
    for lid,value in proposals.items():
        lane=net["lanes"][lid];lane.set("shape",value)
        updates[("lane",lid)]={"shape":value}
    localized=repair_native_offsets(net,source_axis)
    for row in localized:
        lid=row['lane'];updates.setdefault(('lane',lid),{})['shape']=net['lanes'][lid].get('shape')
    for junction in net["root"].findall("junction"):
        lid=junction.get("id")
        if junction.get("type")=="internal" and lid in proposals:
            p=_shape(net["lanes"][lid])[0];row={k:format(float(v),".6f") for k,v in zip(("x","y","z"),p)}
            junction.attrib.update(row);updates[("junction",lid)]=row
    # Exact full-tree audit: changes are limited to geometry and physical
    # lengths. Permissions, requests/foes, TLS bindings/programs and provenance
    # are compared byte-for-value, including fields unknown to this adapter.
    import itertools
    count=0
    for a,b in itertools.zip_longest(original.iter(),net["root"].iter()):
        if a is None or b is None:raise ValueError("native XML inventory changed")
        expected=dict(a.attrib);expected.update(updates.get((a.tag,a.get("id")),{}))
        if a.tag!=b.tag or expected!=b.attrib or len(a)!=len(b) or (a.text or "").strip()!=(b.text or "").strip():
            raise ValueError("non-geometric native mutation "+str((a.tag,a.get("id"))))
        count+=1
    shutil.copyfile(path,folder/"netconvert.net.xml")
    ET.ElementTree(net["root"]).write(path,encoding="utf-8",xml_declaration=True)
    from maps.native_compiler.structure_candidate import continuity
    seams=continuity(native.read_net(path))
    max_xy=max((v[0] for v in seams.values()),default=0.);max_z=max((v[1] for v in seams.values()),default=0.)
    if max_xy>1e-4 or max_z>1e-4:raise ValueError("unbound native shared ports: "+str((max_xy,max_z)))
    detail={"xml_elements_checked":count,"lanes":len(proposals),"connector_chains":chains,"neighboring_connectors":neighbors,"all_non_geometry_attributes_unchanged":True,"regularized_offsets":regularized,"localized_offsets":localized,"logical_lengths_preserved":True,"ports_checked":len(seams),"max_port_xy_gap_m":max_xy,"max_port_z_gap_m":max_z}
    (folder/"solved_native_geometry.json").write_text(json.dumps(detail,indent=2),encoding="utf8")
    return detail

def semantic_movements(net,ledger,native_module):
    """Class-level source node/way/direction movements, independent of lane IDs."""
    selected=ledger["way_nodes"];nodes=ledger["nodes"];out=set()
    for c in net["connections"]:
        a,b=c.get("from"),c.get("to");ea,eb=net["normal"][a],net["normal"][b]
        aa=[w for w in net["ids"][a] if w in selected];bb=[w for w in net["ids"][b] if w in selected]
        if len(aa)!=1 or len(bb)!=1:raise ValueError("ambiguous movement source")
        wa,wb=aa[0],bb[0];junction=ea.get("to")
        sid=nodes.get(junction,{}).get("source",junction)
        da=native_module.native_direction(a,ea,selected[wa]);db=native_module.native_direction(b,eb,selected[wb])
        for cls in native_module.classes_for_connection(net,c):
            out.add((sid,wa,da,wb,db,cls))
    return out
