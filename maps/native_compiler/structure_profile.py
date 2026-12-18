"""Source-backed elevation profiles. No topology changes and no surveyed heights.
The solver uses interval constraints propagated by shortest path on staged OSM topology.
All intermediate stations are geometry samples, never new routing nodes.
"""
from __future__ import annotations
import collections,heapq,math,xml.etree.ElementTree as ET
from pyproj import Transformer

GRADE=.12
TARGET=5.5
MIN_CLEARANCE=4.15 # 3.6 m modeled free space + .55 m deck
EPS=1e-7

def need(ok,msg):
    if not ok: raise ValueError(msg)

def xyz(s):
    return [tuple(map(float,p.split(",")))+(0.,)*(3-len(p.split(","))) for p in s.split()]

def shape_text(p):return " ".join(",".join(f"{v:.6f}" for v in q) for q in p)
def mix(a,b,f):return tuple(x+(y-x)*f for x,y in zip(a,b))
def cells(a,b,size=32):
    return ((i,j) for i in range(math.floor(min(a[0],b[0])/size),math.floor(max(a[0],b[0])/size)+1)
            for j in range(math.floor(min(a[1],b[1])/size),math.floor(max(a[1],b[1])/size)+1))
def crossing(a,b,c,d):
    x,y=a[:2];u,v=b[0]-x,b[1]-y;s,t=c[:2];r,w=d[0]-s,d[1]-t
    den=u*w-v*r
    if abs(den)<EPS:return None
    f=((s-x)*w-(t-y)*r)/den;g=((s-x)*v-(t-y)*u)/den
    if 1e-6<f<1-1e-6 and 1e-6<g<1-1e-6:return f,g
    return None

def projection(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];den=dx*dx+dy*dy
    f=max(0.,min(1.,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/den)) if den>1e-15 else 0.
    q=mix(a,b,f)
    return math.dist(p[:2],q[:2]),f

def envelope(graph,anchors):
    if any(cost<0 for neighbors in graph.values() for cost in neighbors.values()):
        # Port offsets make the difference constraints directed. Use a bounded
        # label-correcting solve when a legitimate offset produces a negative
        # edge; Dijkstra's nonnegative-weight assumption would be invalid.
        dist=dict(anchors);queue=collections.deque(dist);pending=set(dist);depth={k:0 for k in dist}
        limit=len(set(graph)|set(anchors))
        while queue:
            u=queue.popleft();pending.remove(u)
            for v,cost in graph.get(u,{}).items():
                value=dist[u]+cost
                if value<dist.get(v,math.inf)-1e-10:
                    dist[v]=value;depth[v]=depth[u]+1
                    need(depth[v]<limit,"infeasible native/source grade cycle")
                    if v not in pending:queue.append(v);pending.add(v)
        return dist
    dist=dict(anchors);q=[(v,i,k) for i,(k,v) in enumerate(dist.items())]
    heapq.heapify(q);serial=len(q)
    while q:
        d,_,u=heapq.heappop(q)
        if d!=dist[u]:continue
        for v,l in graph[u].items():
            x=d+l
            if x<dist.get(v,math.inf):
                dist[v]=x;heapq.heappush(q,(x,serial,v));serial+=1
    return dist

class Profile:
    def __init__(self,canonical,ledger,location):
        self.ledger=ledger
        selected=set(ledger["selected_ids"]);self.ways={w["id"]:w for w in canonical["ways"] if w["id"] in selected}
        self.refs=ledger["way_nodes"]
        from .native import coincident_approaches
        self.aliases=coincident_approaches(ledger|{"selected":self.ways})
        proj=Transformer.from_crs(4326,location.get("projParameter") or 32649,always_xy=True)
        ox,oy=map(float,location["netOffset"].split(","))
        self.xy={}
        for k,row in ledger["nodes"].items():
            if row.get("geometry_only"):
                need(row.get("source_way") in row["ways"] and len(row.get("source_section",[]))==2 and 0<row["station_fraction"]<1,"invalid geometry station provenance")
                lon,lat=row["modeled_lon_lat"]
            else:
                p=canonical["nodes"][row["source"]];lon,lat=p["lon"],p["lat"]
                if "modeled_lon_lat" in row:lon,lat=row["modeled_lon_lat"]
            x,y=proj.transform(lon,lat);self.xy[k]=(x+ox,y+oy)
        for r in ledger.get("import_coordinate_adjustments",[]):
            x,y=proj.transform(*r["import_lon_lat"]);self.xy[r["node"]]=(x+ox,y+oy)
        self.old={k:float(v["z_model_m"]) for k,v in ledger["nodes"].items()}
        self.segments=[];self.byway=collections.defaultdict(list);self.bins=collections.defaultdict(list)
        self.points=collections.defaultdict(set)
        for wid,refs in self.refs.items():
            for i,(a,b) in enumerate(zip(refs,refs[1:])):
                if a==b or math.dist(self.xy[a],self.xy[b])<EPS:continue
                k=len(self.segments);self.segments.append((wid,i,a,b));self.byway[wid].append(k)
                for cell in cells(self.xy[a],self.xy[b]):self.bins[cell].append(k)
        self.constraints=[];self.tunnel_stations=[]
    def layer(self,w):return self.ways[w]["structure"]["layer"]
    def station(self,w,i,f):
        a,b=self.refs[w][i:i+2]
        if f<=1e-8:return a
        if f>=1-1e-8:return b
        # Merge floating point-identical stations without quantizing geometry.
        f=round(float(f),10);self.points[(w,i)].add(f)
        return (w,i,f)
    def old_height(self,k):
        if isinstance(k,str):return self.old[k]
        w,i,f=k;a,b=self.refs[w][i:i+2]
        return self.old[a]+f*(self.old[b]-self.old[a])
    def edge_interval(self,w,a,b):
        refs=self.refs[w];ia=[i for i,v in enumerate(refs) if v==a];ib=[i for i,v in enumerate(refs) if v==b]
        if not ia:ia=[i for i,v in enumerate(refs) if v in self.aliases.get(a,())]
        if not ib:ib=[i for i,v in enumerate(refs) if v in self.aliases.get(b,())]
        pairs=[(i,j) for i in ia for j in ib if i!=j]
        need(pairs,"native endpoint not mapped to staged way: "+str((w,a,b)))
        i,j=min(pairs,key=lambda t:abs(t[1]-t[0]))
        return list(range(min(i,j),max(i,j))),i<j
    def locate(self,w,indices,p):
        candidates=[]
        for i in indices:
            a,b=self.refs[w][i:i+2]
            d,f=projection(p,self.xy[a],self.xy[b]);candidates.append((d,i,f))
        need(candidates,"empty source interval")
        _,i,f=min(candidates)
        return i,f
    def source_crossings(self):
        rows=[]
        for n,(w,i,a,b) in enumerate(self.segments):
            lv=self.layer(w)
            if not lv:continue
            for m in sorted({j for cell in cells(self.xy[a],self.xy[b]) for j in self.bins[cell]}):
                w2,k,d,e=self.segments[m];l2=self.layer(w2)
                if l2==lv or {a,b}&{d,e} or (l2!=0 and m<n):continue
                h=crossing(self.xy[a],self.xy[b],self.xy[d],self.xy[e])
                if h:
                    f,g=h;sa=self.station(w,i,f);sb=self.station(w2,k,g)
                    rows.append({"ways":[w,w2],"layers":[lv,l2],"stations":[sa,sb],
                                 "offsets":[0.,0.],"old_gap":(self.old_height(sa)-self.old_height(sb))*(1 if lv>l2 else -1)})
        return rows
    def native_crossings(self,geometry,edges,register=False):
        rows=[];segs=[];bins=collections.defaultdict(list)
        for lane in geometry["lanes"]:
            if lane["internal"]:continue
            w=lane["source_way_ids"];need(len(w)==1,"ambiguous native source way "+lane["id"])
            w=w[0];lv=self.layer(w);eid=lane["edge"];e=edges[eid]
            ends=frozenset((e.get("from"),e.get("to")))
            for a,b in zip(lane["shape_xyz_m"],lane["shape_xyz_m"][1:]):
                if math.dist(a[:2],b[:2])<=EPS:continue
                n=len(segs);segs.append((eid,w,lv,a,b,lane["id"],ends))
                for cell in cells(a,b):bins[cell].append(n)
        for n,(eid,w,lv,a,b,lid,ends) in enumerate(segs):
            if not lv:continue
            for m in sorted({j for cell in cells(a,b) for j in bins[cell]}):
                eid2,w2,l2,c,d,lid2,ends2=segs[m]
                if l2==lv or ends&ends2 or (l2!=0 and m<n):continue
                h=crossing(a,b,c,d)
                if not h:continue
                f,g=h;p,q=mix(a,b,f),mix(c,d,g)
                row={"edges":[eid,eid2],"ways":[w,w2],"lanes":[lid,lid2],"layers":[lv,l2],
                     "xy":list(p[:2]),"z":[p[2],q[2]],"clearance_m":(p[2]-q[2])*(1 if lv>l2 else -1)}
                if register:
                    stations=[]
                    for e,wi,pt in ((edges[eid],w,p),(edges[eid2],w2,q)):
                        indices,_=self.edge_interval(wi,e.get("from"),e.get("to"))
                        i,t=self.locate(wi,indices,pt);stations.append(self.station(wi,i,t))
                    row.update(stations=stations,offsets=[p[2]-self.old_height(stations[0]),q[2]-self.old_height(stations[1])],old_gap=row["clearance_m"])
                rows.append(row)
        return rows
    def solve(self,geometry,edges,port_constraints=None,iteration=0):
        port_constraints=[] if port_constraints is None else port_constraints
        self.tunnel_stations=[]
        self.constraints=self.source_crossings()+self.native_crossings(geometry,edges,True)
        for w in self.ways:
            if self.ways[w]["structure"]["tunnel"] in (None,"no"):continue
            refs=self.refs[w];lengths=[math.dist(self.xy[a],self.xy[b]) for a,b in zip(refs,refs[1:])]
            total=sum(lengths);need(total>EPS,"zero-length tunnel "+w)
            half=total/2;acc=0.
            for i,L in enumerate(lengths):
                if L>EPS and acc+L>=half:
                    self.tunnel_stations.append((w,self.station(w,i,(half-acc)/L)));break
                acc+=L
        graph=collections.defaultdict(dict);self.paths={};base=dict(self.old)
        for w,i,a,b in self.segments:
            pts=[(0.,a)]
            for f in sorted(self.points[(w,i)]):
                k=(w,i,f);base[k]=self.old_height(k);pts.append((f,k))
            pts.append((1.,b));self.paths[(w,i)]=pts
            length=math.dist(self.xy[a],self.xy[b])
            for (u,k),(v,l) in zip(pts,pts[1:]):
                cost=GRADE*length*(v-u);graph[k][l]=min(graph[k].get(l,math.inf),cost);graph[l][k]=graph[k][l]
        source_slopes=[(k,l,cost) for k,adj in graph.items() for l,cost in adj.items()]
        for row in port_constraints:
            a,b=row["stations"];da,db=row["offsets"];budget=GRADE*row["length_m"]
            graph[a][b]=min(graph[a].get(b,math.inf),budget+da-db)
            graph[b][a]=min(graph[b].get(a,math.inf),budget+db-da)
        lo={k:r["height_m"] for k,r in self.ledger["deck_anchors"].items()};hi=dict(lo)
        for r in self.constraints:
            a,b=r["stations"];lv,l2=r["layers"];da,db=r["offsets"]
            za,zb=base[a]+da,base[b]+db
            if lv<l2:a,b=b,a;za,zb=zb,za;da,db=db,da;lv,l2=l2,lv
            if za-zb>=TARGET:continue
            if l2<0:
                hi[b]=min(hi.get(b,math.inf),min(-TARGET,za-TARGET)-db)
                lo[a]=max(lo.get(a,-math.inf),za-da)
            else:
                lo[a]=max(lo.get(a,-math.inf),zb+TARGET-da)
                hi[b]=min(hi.get(b,math.inf),zb-db)
        for _,k in self.tunnel_stations:hi[k]=min(hi.get(k,math.inf),-TARGET)
        reverse=collections.defaultdict(dict)
        for a,neighbors in graph.items():
            for b,cost in neighbors.items():reverse[b][a]=cost
        lower={k:-v for k,v in envelope(reverse,{k:-v for k,v in lo.items()}).items()};upper=envelope(graph,hi)
        conflict=[(str(k),lower[k],upper[k]) for k in lower.keys()&upper.keys() if lower[k]>upper[k]+1e-6]
        need(not conflict,"infeasible model elevation constraints: "+str(conflict[:20]))
        targets={k:max(lower.get(k,-math.inf),min(upper.get(k,math.inf),v)) for k,v in base.items()}
        # Independent clamping is feasible only when the original height field
        # already satisfies every graph edge. New native port constraints need
        # a joint projection: the shortest-path envelope is feasible, remains
        # above the feasible lower envelope and preserves fixed anchors.
        self.new=envelope(graph,targets)
        self.base=base
        # Verify every actual grade constraint, not just central Huế.
        bad=[]
        for r in self.constraints:
            a,b=r["stations"];da,db=r["offsets"]
            g=(self.new[a]+da-self.new[b]-db)*(1 if r["layers"][0]>r["layers"][1] else -1)
            if g<MIN_CLEARANCE-1e-6:bad.append((r["ways"],g))
        need(not bad,"remaining source/native-station separation conflicts: "+str(bad[:20]))
        grade_errors=[(str(k),str(l)) for k,l,cost in source_slopes
                      if abs(self.new[k]-self.new[l])>cost+.0002 and abs(base[k]-base[l])<=cost+.0002]
        need(not grade_errors,"new source slope violation "+str(grade_errors[:10]))
        violations,max_grade=self.port_grade_constraints(geometry,edges)
        if violations:
            old={tuple(row["movement"]) for row in port_constraints}
            additional=[row for row in violations if tuple(row["movement"]) not in old]
            need(iteration<8 and additional,"native port grade solve did not converge: "+str(violations[:3]))
            print("[NATIVE PORT GRADE]",iteration+1,"additional constraints",len(additional),flush=True)
            return self.solve(geometry,edges,port_constraints+additional,iteration+1)
        return {"source_crossings":sum("edges" not in r for r in self.constraints),
                "native_lane_crossings":sum("edges" in r for r in self.constraints),
                "before_conflicts":sum(r["old_gap"]<MIN_CLEARANCE for r in self.constraints),
                "after_station_conflicts":0,"changed_staged_nodes":sum(abs(self.new[k]-v)>1e-6 for k,v in self.old.items()),
                "changed_virtual_stations":sum(isinstance(k,tuple) and abs(self.new[k]-v)>1e-6 for k,v in base.items()),
                "tunnel_body_anchors":{w:self.new[k] for w,k in self.tunnel_stations},
                "fixed_central_nodes":len(self.ledger["deck_anchors"]),"native_port_constraints":len(port_constraints),
                "native_port_solve_passes":iteration+1,"max_connector_endpoint_grade":max_grade}

    def port_grade_constraints(self,geometry,edges):
        """Couple the actual native mouth heights through complete via chains."""
        lanes={l["id"]:l for l in geometry["lanes"]};byindex={(l["edge"],str(l["index"])):l for l in geometry["lanes"]}
        internal={(c["from"],c["fromLane"],c["to"],c["toLane"]):c for c in geometry["connections"] if c["from"].startswith(":")}
        endpoints={};violations=[];maximum=0.
        def endpoint(lane,at_end):
            key=lane["id"],at_end
            if key not in endpoints:
                need(len(lane["source_way_ids"])==1,"ambiguous source for native port")
                way=lane["source_way_ids"][0];edge=edges[lane["edge"]];indices,_=self.edge_interval(way,edge.get("from"),edge.get("to"))
                point=lane["shape_xyz_m"][-1 if at_end else 0]
                delta=self.delta(way,indices,point) if self.changed(way,indices) else 0.
                endpoints[key]=(point[2]+delta,way,indices,point)
            return endpoints[key]
        for c in geometry["connections"]:
            if c["from"] not in edges or c["to"] not in edges:continue
            a=byindex[c["from"],c["fromLane"]];b=byindex[c["to"],c["toLane"]]
            za,wa,ia,pa=endpoint(a,True);zb,wb,ib,pb=endpoint(b,False)
            via=c.get("via");seen=set();length=0.
            while via:
                need(via in lanes and via not in seen,"broken native grade via chain");seen.add(via)
                lane=lanes[via];pts=lane["shape_xyz_m"]
                length+=sum(math.dist(u[:2],v[:2]) for u,v in zip(pts,pts[1:]))
                link=internal.get((lane["edge"],str(lane["index"]),c["to"],c["toLane"]))
                need(link is not None,"incomplete native grade via chain")
                via=link.get("via")
            grade=abs(za-zb)/length if length>EPS else (0. if abs(za-zb)<1e-5 else math.inf)
            maximum=max(maximum,grade)
            if abs(za-zb)<=GRADE*length+.0001:continue
            i,f=self.locate(wa,ia,pa);sa=self.station(wa,i,f)
            i,f=self.locate(wb,ib,pb);sb=self.station(wb,i,f)
            violations.append({"movement":[c[k] for k in ("from","fromLane","to","toLane")],"stations":[sa,sb],
                "offsets":[pa[2]-self.old_height(sa),pb[2]-self.old_height(sb)],"length_m":length,"grade":grade})
        if not violations:
            # Legal longitudinal grades can still form a steep transverse
            # triangle. Couple only the mouths of those junctions, using
            # the same source-station constraints as the via-chain solve.
            from maps.road_model.junction_patch import geometry_clusters,JunctionPatch
            import numpy as np
            for jid,cluster in geometry_clusters(geometry).items():
                keys=list(cluster["ports"])
                ports=[endpoints[key] for key in keys]
                if not ports or max(x[0] for x in ports)-min(x[0] for x in ports)<1e-7:continue
                patch=JunctionPatch([[p[0],p[1],z] for z,_,_,p in ports],
                                    [(np.asarray(l["shape_xyz_m"]),l["width_m"]) for l in cluster["lanes"].values()])
                if patch.max_gradient<=.20+1e-7:continue
                anchors=[]
                for _,way,indices,point in ports:
                    i,f=self.locate(way,indices,point)
                    station=self.station(way,i,f)
                    anchors.append((station,point[2]-self.old_height(station)))
                for j,(station,offset) in enumerate(anchors[1:],1):
                    violations.append(dict(movement=["junction",jid,j],stations=[anchors[0][0],station],
                                           offsets=[anchors[0][1],offset],length_m=0.,grade=patch.max_gradient))
        return violations,maximum
    def delta(self,w,indices,p):
        i,f=self.locate(w,indices,p)
        a,b=self.refs[w][i:i+2]
        path=self.paths.get((w,i),[(0.,a),(1.,b)])
        for (u,k),(v,l) in zip(path,path[1:]):
            if f<=v+1e-10:
                t=max(0.,min(1.,(f-u)/(v-u)))
                return (1-t)*(self.new[k]-self.base[k])+t*(self.new[l]-self.base[l])
        k=path[-1][1];return self.new[k]-self.base[k]
    def changed(self,w,indices):
        return any(abs(self.new[k]-self.base[k])>1e-6 for i in indices
                   for _,k in self.paths.get((w,i),[(0.,self.refs[w][i]),(1.,self.refs[w][i+1])]))
    def adjust(self,w,indices,pts):
        # Add vertices along each native segment at <=2m plus every projected
        # profile break. Native XY is unchanged (inserted points are collinear).
        out=[]
        breaks=[]
        for i in indices:
            a,b=self.refs[w][i:i+2]
            for f,k in self.paths.get((w,i),[]):
                breaks.append(mix(self.xy[a],self.xy[b],f))
        for a,b in zip(pts,pts[1:]):
            length=math.dist(a[:2],b[:2]);n=max(1,math.ceil(length/2))
            fs={i/n for i in range(n)}
            for pt in breaks:
                d,f=projection(pt,a,b)
                if d<8 and 1e-8<f<1-1e-8:fs.add(f)
            last=None
            for f in sorted(fs):
                q=mix(a,b,f)
                if last is not None and math.dist(q,last)<1e-6:continue
                out.append((q[0],q[1],q[2]+self.delta(w,indices,q)));last=q
        q=pts[-1];out.append((q[0],q[1],q[2]+self.delta(w,indices,q)))
        return out
    def make_patch(self,root,geometry,edges,folder):
        nr=ET.Element("nodes");er=ET.Element("edges")
        junc={j.get("id"):j for j in root.findall("junction")}
        for k,z in self.new.items():
            if not isinstance(k,str) or k not in junc or abs(z-self.old[k])<1e-6:continue
            j=junc[k];attrs={"id":k,"x":j.get("x"),"y":j.get("y"),"z":f"{z:.6f}"}
            # Explicit junction polygon is a native coordinate reference only;
            # shift its height consistently, keeping XY and junction semantics.
            if j.get("shape"):
                attrs["shape"]=shape_text([(x,y,h+z-self.old[k]) for x,y,h in xyz(j.get("shape"))])
            ET.SubElement(nr,"node",attrs)
        predicted={};changed=[]
        lanes_by_edge=collections.defaultdict(list)
        for l in geometry["lanes"]:lanes_by_edge[l["edge"]].append(l)
        for e in edges.values():
            eid=e.get("id");ls=e.findall("lane")
            w=next((l["source_way_ids"][0] for l in lanes_by_edge.get(eid,[]) if l["source_way_ids"]),None)
            need(w is not None,"unmapped edge "+eid)
            ix,_=self.edge_interval(w,e.get("from"),e.get("to"))
            if not self.changed(w,ix):continue
            a,b=[junc[e.get(k)] for k in ("from","to")]
            points=xyz(e.get("shape","")) or [tuple(float(j.get(k,"0")) for k in ("x","y","z")) for j in (a,b)]
            sh=self.adjust(w,ix,points)
            # Keep all traffic attributes from the imported network. Only shape
            # and original lane length are supplied as geometry patch fields.
            attrs={"id":eid,"shape":shape_text(sh),"numLanes":str(len(ls)),"length":ls[0].get("length")}
            el=ET.SubElement(er,"edge",attrs)
            for l in ls:
                p=self.adjust(w,ix,xyz(l.get("shape")))
                predicted[l.get("id")]=p
                ET.SubElement(el,"lane",index=l.get("index"),shape=shape_text(p))
            changed.append(eid)
        ET.ElementTree(nr).write(folder/"profile.nod.xml",encoding="utf-8",xml_declaration=True)
        ET.ElementTree(er).write(folder/"profile.edg.xml",encoding="utf-8",xml_declaration=True)
        return predicted,{"patched_junctions":len(nr),"patched_edges":len(changed),"patched_lanes":len(predicted),"edge_ids":changed}

def height_at(points,xy):
    d,h=min((projection(xy,a,b)[0],mix(a,b,projection(xy,a,b)[1])[2])
            for a,b in zip(points,points[1:]))
    return d,h

def audit_native_samples(profile,geometry,predicted=None):
    byid={l["id"]:l for l in geometry["lanes"]};bad=[];rows=[]
    predicted=predicted or {}
    for r in profile.constraints:
        if "edges" not in r:continue
        zs=[];distances=[]
        for lid in r["lanes"]:
            p=predicted.get(lid,byid[lid]["shape_xyz_m"])
            d,h=height_at(p,r["xy"]);zs.append(h);distances.append(d)
        gap=(zs[0]-zs[1])*(1 if r["layers"][0]>r["layers"][1] else -1)
        row={k:r[k] for k in ("edges","ways","lanes","layers","xy")}
        row.update(z=zs,clearance_m=gap,xy_errors_m=distances,old_gap=r["old_gap"])
        rows.append(row)
        if max(distances)>.25 or gap<MIN_CLEARANCE-1e-5:bad.append(row)
    return {"samples":rows,"crossings":len(rows),"violations":bad,
            "min_clearance_m":min((r["clearance_m"] for r in rows),default=None),
            "scope":"original native crossing locations re-evaluated; no sample loss from subdividing shape segments"}
