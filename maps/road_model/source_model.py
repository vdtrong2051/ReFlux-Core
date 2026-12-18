"""Source-first alignment plan. All shape edits precede native compilation."""
from collections import Counter, defaultdict
import math, xml.etree.ElementTree as ET
import numpy as np
from scipy.interpolate import CubicSpline, CubicHermiteSpline
from shapely.geometry import LineString, Polygon, Point
from shapely.ops import substring
from pyproj import Transformer
from .alignment import Curve, fit_ring, fit_open_checked, sample_curve, clean, norm
from .topology import extract_cycles, physical_sections, reconstruct_chains
from .surfaces import ring_surface, triangulate

def sparse_ring(q,width):
    """Four observed vertices constrain a periodic interpolation, not its chords.
    No survey claim: corners of a sparse OSM quadrilateral are not evidence of
    straight road sections. Preserve observed vertices; require convex simple
    ring and a valid annulus at the modeled lane width."""
    q=clean(q)
    p=Polygon(q)
    if len(q)!=5 or not np.allclose(q[0],q[-1]) or not p.is_valid or p.area<=0 or abs(p.convex_hull.area-p.area)>1e-5:
        raise ValueError("not a simple convex four-observation roundabout")
    t=np.r_[0,np.cumsum(np.linalg.norm(np.diff(q,axis=0),axis=1))]
    sp=CubicSpline(t,q,bc_type="periodic",axis=0)
    c=Curve("sparse_periodic_interpolation",t,sp,sp.derivative(),True,0.,q)
    ring_surface(c,width)
    return c

def bounded_interpolant(q,bound=1.5):
    """G1 Hermite, all source anchors exact, bounded control handles.
    Handles are solved in source coordinates, not on mesh vertices."""
    q=clean(q)
    lengths=np.linalg.norm(np.diff(q,axis=0),axis=1)
    u=np.diff(q,axis=0)/lengths[:,None]
    closed=np.linalg.norm(q[0]-q[-1])<1e-7
    d=np.vstack((u[0],u[:-1]+u[1:],u[-1]))
    if closed:d[0]=d[-1]=u[0]+u[-1]
    # Exact 180-degree reversal is a topological turnaround, not a smooth
    # through-alignment. Reject instead of making a singular derivative.
    d=norm(d)
    scale=np.r_[lengths[0],np.maximum(lengths[:-1],lengths[1:]),lengths[-1]]
    if closed:scale[0]=scale[-1]=max(lengths[0],lengths[-1])
    m=d*np.minimum(1.,2.7*bound/scale)[:,None]
    s=np.r_[0,np.cumsum(lengths)]
    sp=CubicHermiteSpline(s,q,m,axis=0)
    c=Curve("bounded_hermite",s,sp,sp.derivative(),closed,0.,q)
    t,p=sample_curve(c)
    line=LineString(p)
    if not line.is_simple:raise ValueError("interpolant self-intersection")
    c.error_m=line.hausdorff_distance(LineString(q))
    if c.error_m>bound:raise ValueError("bounded interpolation deviation")
    return c,t,p

def anchored_parts(c,t,p,q):
    if len(c.knots)==len(q) and np.max(np.linalg.norm(c.evaluate(c.knots)-q,axis=1))<1e-7:
        # These are interpolation knots, not nearest-point guesses.
        idx=[int(np.argmin(np.abs(t-k))) for k in c.knots]
        if any(abs(t[i]-k)>1e-8 for i,k in zip(idx,c.knots)):raise ValueError("missing semantic knot")
        parts=[p[a:b+1].tolist() for a,b in zip(idx,idx[1:])]
        for i,part in enumerate(parts):part[0]=q[i].tolist();part[-1]=q[i+1].tolist()
        return parts
    return split_sampled(p,q,c.periodic)

def _coords(part):
    if part.geom_type=="Point":return [list(part.coords[0])]
    return [list(x) for x in part.coords]

def split_sampled(samples,anchors,closed=False):
    """Partition an aligned physical chain at source stations, with shared ports."""
    p=np.asarray(samples,dtype=float);line=LineString(p)
    q=np.asarray(anchors,dtype=float)
    if closed:
        s=line.project(Point(q[0]))
        if s>1e-7 and line.length-s>1e-7:
            a=_coords(substring(line,s,line.length));b=_coords(substring(line,0,s))
            line=LineString(a+b[1:])
    stations=[float(line.project(Point(x))) for x in q]
    stations[0]=0.;stations[-1]=line.length
    if any(b-a<1e-7 for a,b in zip(stations,stations[1:])):
        raise ValueError("nonmonotone or zero source station")
    parts=[_coords(substring(line,a,b)) for a,b in zip(stations,stations[1:])]
    for a,b in zip(parts,parts[1:]):b[0]=a[-1].copy()
    if closed:parts[-1][-1]=parts[0][0].copy()
    return parts

def metric(data):
    keys=list(data["nodes"])
    proj=Transformer.from_crs(4326,32649,always_xy=True)
    x,y=proj.transform([data["nodes"][n]["lon"] for n in keys],[data["nodes"][n]["lat"] for n in keys])
    return dict(zip(keys,np.c_[x,y]))

def ring_width(ways,ids,native_widths=None):
    if native_widths:
        counts={x for i in ids for x in native_widths.get(i,{}).get("counts",[])}
        widths={x for i in ids for x in native_widths.get(i,{}).get("widths",[])}
        if len(counts)==1 and len(widths)==1:return next(iter(counts)),next(iter(widths)),"NATIVE"
    counts={ways[i]["lanes"].get("forward") for i in ids}
    known={x for x in counts if x is not None}
    if len(known)>1:raise ValueError("roundabout lane transition requires variable cross section")
    n=next(iter(known),1)
    return n,n*3.2,"OSM" if None not in counts else "MODELED_UNVERIFIED"

def build_plan(data,native_widths=None):
    xy=metric(data);pos={};segments={};rings=[];errors=[];kinds=Counter();ways={w["id"]:w for w in data["ways"]}
    # Ring stations are fitted first. Their approach nodes subsequently use the
    # same coordinate, so a junction is never joined by a mesh repair.
    def assign(n,p):
        old=pos.get(n)
        if old is not None and math.dist(old,p)>1e-5:
            raise ValueError("inconsistent shared source port "+n)
        pos[n]=list(map(float,p))
    def put(w,a,b,part):
        k=(w,a,b)
        if k in segments:raise ValueError("duplicate source segment "+str(k))
        assign(a,part[0]);assign(b,part[-1]);segments[k]=part
    ringways=set()
    for cyc in extract_cycles(data["ways"],allow_open=True):
        ringways.update(cyc.ways)
        q=np.array([xy[n] for n in cyc.nodes]);origin=q[0].copy();q-=origin
        row={"id":"RB-"+cyc.ways[0],"ways":list(cyc.ways),"source_nodes":len(q)-1}
        try:
            count,width,prov=ring_width(ways,cyc.ways,native_widths)
            try:c=fit_ring(q,width)
            except ValueError:
                c=sparse_ring(q,width)
            _,pts=sample_curve(c)
            # c.knots are original source node stations for all ring candidates.
            targets=c.evaluate(c.knots)
            parts=split_sampled(pts,targets,True)
            by_pair={ (a,b):[list(np.asarray(v)+origin) for v in part]
                      for a,b,part in zip(cyc.nodes,cyc.nodes[1:],parts)}
            if len(by_pair)!=len(parts):raise ValueError("repeated ring source pair")
            pending=[]
            for w in cyc.ways:
                for a,b in zip(ways[w]["nodes"],ways[w]["nodes"][1:]):
                    part=by_pair.get((a,b))
                    if part is None:part=list(reversed(by_pair[(b,a)]))
                    pending.append((w,a,b,part))
            for w,a,b,part in pending:put(w,a,b,part)
            surface=ring_surface(c,width);tris=triangulate(surface)
            row.update(status="PASS",kind=c.kind,lane_count=count,width_m=width,width_provenance=prov,
                       island_area_m2=Polygon(surface.interiors[0]).area,area_m2=surface.area,triangles=len(tris),
                       points=[list(v+origin) for v in pts],
                       island=[list(np.asarray(v)+origin) for v in surface.interiors[0].coords],
                       max_observed_station_shift_m=float(np.max(np.linalg.norm(targets-q,axis=1))))
        except (ValueError,ArithmeticError,KeyError) as e:
            row.update(status="FAIL",error=str(e));errors.append({"object":row["id"],"error":str(e)})
        rings.append(row)
    # Fit each compatible physical chain, retaining topology anchors. Protect
    # ring approaches, restrictions, semantic nodes, and grade conflicts.
    protected={j["source_node"] for j in data["junctions"] if j["state"]!="SAME_LAYER_CANDIDATE"}
    protected|={m["ref"] for r in data["restrictions"] for m in r["members"] if m["type"]=="n"}
    protected|={n for n,x in data["nodes"].items() if x.get("tags")}
    incidence=defaultdict(set)
    for w in ways.values():
        for n in set(w["nodes"]):incidence[n].add(w["id"])
    protected|={n for n,v in incidence.items() if len(v)>1}
    protected|=set(pos)
    sections=physical_sections(data)
    chains=reconstruct_chains([s for s in sections if s.way not in ringways],protected)
    completed=0
    for chain in chains:
        ids=list(chain[0].nodes)
        for s in chain[1:]:ids.extend(s.nodes[1:])
        q=np.array([pos.get(n,xy[n]) for n in ids]);origin=q[0].copy();q-=origin
        rejected=[]
        for solver in (fit_open_checked,bounded_interpolant):
            try:
                c,t,pts=solver(q)
                parts=anchored_parts(c,t,pts,q)
                if not c.periodic:
                    parts[0][0]=q[0].tolist();parts[-1][-1]=q[-1].tolist()
                pending=[];offset=0
                for section in chain:
                    n=section.nodes
                    for a,b in zip(n,n[1:]):
                        part=[list(np.asarray(v)+origin) for v in parts[offset]];offset+=1
                        pending.append((section.way,a,b,part))
                local={}
                keys=set()
                for w,a,b,part in pending:
                    k=(w,a,b)
                    if k in keys or k in segments:raise ValueError("duplicate source segment "+str(k))
                    keys.add(k)
                    for n,v in ((a,part[0]),(b,part[-1])):
                        if n in local and math.dist(local[n],v)>1e-5:raise ValueError("chain port mismatch "+n)
                        if n in pos and math.dist(pos[n],v)>1e-5:raise ValueError("external port mismatch "+n)
                        if n in protected and n not in pos and math.dist(xy[n],v)>1e-5:raise ValueError("semantic anchor drift "+n)
                        local[n]=v
                for w,a,b,part in pending:put(w,a,b,part)
                completed+=1;kinds[c.kind]+=1
                break
            except (ValueError,ArithmeticError) as e:rejected.append(str(e))
        else:errors.append({"object":chain[0].id,"error":" | ".join(rejected)})
    # Source graph is not replaced. Every original ordered way segment must
    # have exactly one modeled path, or it is a real blocker.
    missing=[]
    for w in ways.values():
        for a,b in zip(w["nodes"],w["nodes"][1:]):
            if (w["id"],a,b) not in segments:missing.append([w["id"],a,b])
    return {"map_key":data["map_key"],"source_sha256":data["source_sha256"],"positions":pos,
            "segments":[{"way":w,"a":a,"b":b,"points":v} for (w,a,b),v in sorted(segments.items())],
            "rings":rings,"chains":len(chains),"chains_pass":completed,"curve_types":dict(kinds),
            "source_sections":len(sections),"directed_edges":len(data["edges"]),
            "errors":errors,"missing_segments":missing}

def materialize_osm(path,plan,prep):
    """Modify only candidate OSM geometry, retain original way/node/relation IDs.
    New nodes are geometry-only, unique, deterministic; no source rewrite."""
    if plan["errors"] or plan["missing_segments"]:raise ValueError("source model incomplete")
    root=ET.parse(path).getroot()
    elements={x.get("id"):x for x in root.findall("node")}
    ids={int(k) for k in elements};next_id=max(ids)+1
    inv=Transformer.from_crs(32649,4326,always_xy=True)
    by={(x["way"],x["a"],x["b"]):x["points"] for x in plan["segments"]}
    source={n:r["source"] for n,r in prep["nodes"].items()}
    old={n:(float(e.get("lon")),float(e.get("lat"))) for n,e in elements.items()}
    # Preserve the compiler's distinct-node tiny coordinate adjustment.
    for n,r in prep["nodes"].items():
        sid=r["source"];q=plan["positions"].get(sid)
        if q is None:continue
        lon,lat=inv.transform(*q)
        if sid in old:
            lon+=old[n][0]-old[sid][0];lat+=old[n][1]-old[sid][1]
        elements[n].set("lon",format(lon,".12f"));elements[n].set("lat",format(lat,".12f"))
        r["modeled_lon_lat"]=[float(elements[n].get("lon")),float(elements[n].get("lat"))]
    new=[]
    for w in root.findall("way"):
        wid=w.get("id");refs=[nd.get("ref") for nd in w.findall("nd")]
        expanded=[]
        tags=w.findall("tag")
        for nd in w.findall("nd"):w.remove(nd)
        for t in tags:w.remove(t)
        for a,b in zip(refs,refs[1:]):
            ET.SubElement(w,"nd",ref=a)
            expanded.append(a)
            part=by.get((wid,source[a],source[b]))
            if part is None:raise ValueError("selected source segment missing "+wid)
            dist=np.r_[0,np.cumsum(np.linalg.norm(np.diff(np.array(part),axis=0),axis=1))]
            za=prep["nodes"][a]["z_model_m"];zb=prep["nodes"][b]["z_model_m"]
            for q,s in zip(part[1:-1],dist[1:-1]):
                if s<=1e-7 or dist[-1]-s<=1e-7:continue
                lon,lat=inv.transform(*q);ident=str(next_id);next_id+=1
                e=ET.Element("node",id=ident,version="1",lon=format(lon,".12f"),lat=format(lat,".12f"))
                ET.SubElement(e,"tag",k="ele",v=str(round(za+(zb-za)*s/dist[-1],6)))
                new.append(e);ET.SubElement(w,"nd",ref=ident)
                expanded.append(ident)
                prep["nodes"][ident]={"source":None,"ways":[wid],"layers":list(prep["nodes"][a]["layers"]),
                    "geometry_only":True,"source_section":[source[a],source[b]],"source_way":wid,
                    "station_fraction":float(s/dist[-1]),"modeled_lon_lat":[float(lon),float(lat)],
                    "z_model_m":float(za+(zb-za)*s/dist[-1])}
        ET.SubElement(w,"nd",ref=refs[-1])
        prep["way_nodes"][wid]=expanded+[refs[-1]]
        for t in tags:w.append(t)
    # OSM readers expect nodes before ways.
    first_way=next((i for i,e in enumerate(root) if e.tag=="way"),len(root))
    tail=list(root)[first_way:]
    del root[first_way:]
    root.extend(new);root.extend(tail)
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)
    return {"modeled_source_nodes":len(plan["positions"]),"geometry_nodes_added":len(new),"ways":len(root.findall("way"))}
