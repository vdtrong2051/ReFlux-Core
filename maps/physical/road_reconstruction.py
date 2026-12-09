"""Topology-preserving display geometry. Widths are approximate, not surveyed.
Use closed periodic ring axes and fillet the joined pavement boundary, not node discs.
"""
from __future__ import annotations
import collections,json,math
import numpy as np
import shapely as sh
from shapely.geometry import LineString,Point,Polygon
from scipy.interpolate import CubicSpline
from . import r1_bcd as b

def poly(g): return b.polygon(g)
def union(gs): return poly(sh.union_all(list(gs)))
def ids(r): return json.loads(r.profile_nodes_json)

def curve(line,step=1.,closed=False,max_shift=1.):
    a=np.asarray(line.coords)[:,:2];a=a[np.r_[True,np.linalg.norm(np.diff(a,axis=0),axis=1)>1e-7]]
    if len(a)<3:return line
    if closed and not np.allclose(a[0],a[-1],atol=1e-7,rtol=0):a=np.vstack([a,a[0]])
    if closed:a[-1]=a[0]
    s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(a,axis=0),axis=1))]
    if s[-1]<1:return line
    q=np.unique(np.r_[np.linspace(0,s[-1],max(3,int(np.ceil(s[-1]/step))+1)),s]);z=CubicSpline(s,a,bc_type='periodic' if closed else 'natural')(q)
    original=np.column_stack([np.interp(q,s,a[:,i]) for i in (0,1)]);delta=z-original;norm=np.linalg.norm(delta,axis=1);z=original+delta*np.minimum(1,max_shift/np.maximum(norm,1e-10))[:,None];z[0]=a[0];z[-1]=a[-1]
    return LineString(z)

def ring_groups(by,available):
    candidates={k:r for k,r in by.items() if k in available and (r.structure_role=='HUE_RING' or (r.structure_role=='GROUND' and json.loads(r.tags).get('junction')=='roundabout'))};inc=collections.defaultdict(set)
    for k,r in candidates.items():
        n=ids(r);inc[(r.structure_role,n[0])].add(k);inc[(r.structure_role,n[-1])].add(k)
    while candidates:
        k=next(iter(candidates));stack=[k];group={}
        while stack:
            k=stack.pop()
            if k not in candidates:continue
            r=candidates.pop(k);group[k]=r;n=ids(r)
            stack.extend(inc[(r.structure_role,n[0])]|inc[(r.structure_role,n[-1])])
        axis=sh.line_merge(sh.union_all([r.geometry for r in group.values()]))
        if axis.geom_type=='LineString' and axis.is_ring:yield group,curve(axis,.65,True,.75)

def ring_surface(axis,width):
    inside=Polygon(axis);outer=poly(inside.buffer(width/2,quad_segs=12));island=poly(inside.buffer(-width/2,quad_segs=12))
    if island.is_empty:raise ValueError('Ring island collapsed')
    return poly(outer.difference(island)),island

def fillet(g,radius):
    # A single surface boundary, with concave corner fillets and rounded convex corners.
    # No node-centered disks are added. Preserve narrow components through fallback.
    if g.is_empty:return g
    closed=poly(g.buffer(radius,quad_segs=8).buffer(-radius,quad_segs=8));opened=poly(closed.buffer(-radius*.45,quad_segs=8).buffer(radius*.45,quad_segs=8))
    return opened if not opened.is_empty else g

def node_point(r,n):
    return Point(r.geometry.coords[ids(r).index(n)])

def endpoint_incidence(by,available,all_nodes=False):
    inc=collections.defaultdict(list)
    for k in available:
        r=by[k];n=ids(r)
        if n:
            for v in (n if all_nodes else (n[0],n[-1])):inc[v].append(k)
    return inc

def ground_geometry(rows,by,district,patches):
    sm={x['road_id']:x for x in rows if x['role']=='GROUND'};rings=list(ring_groups(by,sm));ring_ids=set();islands=[];ring_records=[];replacement=[]
    for group,axis in rings:
        ring_ids.update(group);width=float(np.median([r.width_m for r in group.values()]));surf,island=ring_surface(axis,width);islands.append(island);replacement.append(surf);ring_records.append((group,axis,surf,island))
    base=union([*[r['geometry'] for k,r in sm.items() if k not in ring_ids],*replacement,*patches]);inc=endpoint_incidence(by,sm,True);deltas_add=[];deltas_remove=[];junctions=[];island_union=union(islands)
    # At each connected node, solve the boundary of the joined incident strips;
    # retain only local complete fillet deltas, not rectangular cut patches.
    for nid,keys0 in inc.items():
        keys=list(dict.fromkeys(keys0))
        if len(keys)<2:continue
        rs=[by[k] for k in keys];point=node_point(rs[0],nid);width=max(x.width_m for x in rs);radius=min(3.,max(.45,width*.19));region=point.buffer(max(5.,width*1.65));parts0=[sm[k]['geometry'] for k in keys if k not in ring_ids]
        for group,axis,surf,island in ring_records:
            if set(group)&set(keys):parts0.append(surf)
        joined=union(parts0);local=fillet(joined,radius);delta=local.difference(joined);rem=joined.difference(local)
        for p in b.parts(delta):
            if region.covers(p) and p.area>.002:deltas_add.append(p)
        # Do not cut a source centerline; rounding only boundary tips.
        for p in b.parts(rem):
            if region.covers(p) and p.area>.002 and all(not p.buffer(.03).intersects(x.geometry) for x in rs):deltas_remove.append(p)
        junctions.append(dict(node_id=str(nid),degree=len(keys),road_ids=json.dumps(keys),source='CONNECTED_BOUNDARY_FILLET_NO_NODE_PATCH',geometry=poly(joined.intersection(region))))
    # A small global edge fillet eliminates sawtooth artifacts at cross-section seams.
    # All original centerlines must remain covered; retain original strip if smoothing cuts it.
    surface=poly(base.difference(union(deltas_remove)).union(union(deltas_add)).difference(island_union).intersection(district))
    axes=sh.union_all([r.geometry.intersection(district) for r in by.values() if r.road_id in sm]);missing=axes.difference(surface.buffer(.04));
    repaired=[]
    if missing.length>.05:
        cover=surface.buffer(.04);sh.prepare(cover)
        for k,r in by.items():
            if k not in sm or k in ring_ids:continue
            axis=r.geometry.intersection(district)
            if not cover.covers(axis) and axis.difference(cover).length>.025:
                # Preserve a continuous narrow center strip through clipped/tapered
                # seams. No new movement, no junction-node disc, no island fill.
                repaired.append(poly(r.geometry.buffer(max(.32,min(1.4,r.width_m*.23)),cap_style='round',join_style='round',quad_segs=8).intersection(district)))
        surface=poly(surface.union(union(repaired)).difference(island_union).intersection(district))
    return surface,junctions,ring_records,dict(connected_nodes=len(junctions),axis_strip_repairs=len(repaired),roundabouts=len(rings),fillet_added_m2=float(union(deltas_add).area),fillet_removed_m2=float(union(deltas_remove).area),source_axis_outside_m=float(axes.difference(surface.buffer(.04)).length),interior_axis_outside_m=float(axes.intersection(district.buffer(-1.)).difference(surface.buffer(.04)).length),island_intrusion_m2=float(surface.intersection(island_union).area))

def z_at(road,p):
    a=np.asarray(road.geometry.coords);s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(a,axis=0),axis=1))];return float(np.interp(road.geometry.project(p),s,json.loads(road.profile_vertex_z_rel_json)))

def elevated_geometry(rows,decks,by,origin,district):
    from .r2 import road_dict
    sm={x['road_id']:x for x in rows if x['role'] not in ('GROUND','OTHER_GRADE_SEPARATED')};dm={x['road_id']:x for x in decks};rings=list(ring_groups(by,sm));groups=collections.defaultdict(list);rec=[];report=[];handled=set();inc=endpoint_incidence(by,sm)
    for group,axis in rings:
        ringkeys=set(group);ringnodes=set(n for r in group.values() for n in ids(r));branches={k for n in ringnodes for k in inc[n] if k not in ringkeys and by[k].structure_role=='HUE_APPROACH_CANDIDATE'}
        if not branches:continue
        h=float(np.median([json.loads(r.profile_vertex_z_rel_json)[0] for r in group.values()]));road_ring,island=ring_surface(axis,float(np.median([r.width_m for r in group.values()])));deck_ring,deck_island=ring_surface(axis,float(np.median([dm[k]['width_m'] for k in group])));road_ring=road_ring.intersection(district);deck_ring=deck_ring.intersection(district)
        def merge_ring(core,source,hole):
            additions=[]
            for k in branches:
                g=source[k]['geometry'];nodes=set(ids(by[k]))&ringnodes
                for n in nodes:
                    road=by[k];p=node_point(road,n);local=p.buffer(max(18.,road.width_m*3));joined=union([core,g]);new=fillet(joined,2.8);delta=new.difference(joined)
                    additions.extend(v for v in b.parts(delta) if local.covers(v) and v.area>.002)
            return poly(core.union(union(additions)).difference(hole).intersection(district))
        road_ring=merge_ring(road_ring,sm,island);deck_ring=merge_ring(deck_ring,dm,deck_island);deck_ring=poly(deck_ring.union(road_ring));branch_area=0.;branch_deck=0.;ring_road=road_ring;ring_deck=deck_ring
        # One owner at overlap. Ring is constant-height; approach elevation blends
        # continuously to the shared boundary only near its mapped attachment.
        groups['HUE_RING'].append(b.mesh_triangles(ring_road,lambda _:h,origin));depth=1.2
        def deck_mesh(shape,top,thick,exposed):
            toptri=b.mesh_triangles(sh.segmentize(shape,2.),top,origin);bottom=toptri.copy()
            for v in bottom:v[1]=max(0.,v[1]-thick(Point(float(v[0])+origin[0],origin[1]-float(v[2]))))
            walls=[]
            for p in b.parts(sh.segmentize(shape,2.)):
                for ring in [p.exterior,*p.interiors]:
                    for a,c in zip(ring.coords,list(ring.coords)[1:]):
                        line=LineString([a,c]);mid=line.interpolate(.5,normalized=True)
                        if exposed.distance(mid)>.025:continue
                        def xyz(q):return np.array([q[0]-origin[0],top(Point(q)),-(q[1]-origin[1])])
                        u,v=xyz(a),xyz(c);uu=u.copy();vv=v.copy();uu[1]=max(0.,u[1]-thick(Point(a)));vv[1]=max(0.,v[1]-thick(Point(c)));walls.extend([u,uu,v,v,uu,vv])
            return [toptri,bottom.reshape(-1,3,3)[:,[0,2,1],:].reshape(-1,3),np.asarray(walls).reshape(-1,3)]
        trimmed={k:poly(sm[k]['geometry'].difference(ring_road)) for k in branches};trimdeck={k:poly(dm[k]['geometry'].difference(ring_deck)) for k in branches};exposed=union([ring_deck,*trimdeck.values()]).boundary
        groups['deck'].extend(deck_mesh(ring_deck,lambda _:h-.06,lambda _:depth,exposed))
        for k in sorted(branches):
            r=by[k];rd=road_dict(r);old=sm[k]['geometry'];g=trimmed[k];dg=trimdeck[k];branch_area+=old.intersection(ring_road).area;branch_deck+=dm[k]['geometry'].intersection(ring_deck).area
            if g.is_empty:raise ValueError('Ramp fully consumed '+k)
            # At deck seam the same top and bottom heights, with smoothstep taper.
            def blend(p,z):
                d=ring_deck.distance(p);t=min(1.,d/15.);t=t*t*(3-2*t);return h+(z-h)*t
            def top(p):return max(0.,blend(p,z_at(r,p))-.06)
            def thick(p):
                t=min(1.,ring_deck.distance(p)/15.);return depth+(b.deck_depth(rd,p)-depth)*t
            groups[r.structure_role].append(b.profile_triangles(g,rd,origin,z_transform=blend));groups['deck'].extend(deck_mesh(dg,top,thick,exposed));sm[k]['geometry']=g;dm[k]['geometry']=dg;handled.add(k)
            rec.append(dict(road_id=k,geometry=g,ring=ring_deck,height=h))
        # Per-way source geometry remains intact in source_roads. Store ring as a unified object,
        # not as overlapping per-way polygons. Existing rows partition using nearest source axis.
        for k in ringkeys:
            sm[k]['geometry']=poly(sm[k]['geometry'].intersection(ring_road));dm[k]['geometry']=poly(dm[k]['geometry'].intersection(ring_deck));handled.add(k)
        report.append(dict(ring_ids=sorted(ringkeys),ramp_ids=sorted(branches),ring_height_m=h,road_overlap_removed_m2=branch_area,deck_overlap_removed_m2=branch_deck,island_intrusion_m2=ring_road.intersection(island).area,deck_internal_walls='SUPPRESSED_AT_UNIFIED_SEAMS'))
        rec.append(dict(group=group,axis=axis,geometry=ring_road,z=h,island=island,deck=ring_deck))
    for k,row in sm.items():
        if k in handled:continue
        rd=road_dict(by[k]);
        if rd['z'] is None:continue
        groups[row['role']].append(b.profile_triangles(row['geometry'],rd,origin))
        if k in dm:groups['deck'].extend(b.deck_solid(dm[k]['geometry'],rd,origin))
    return groups,rec,report

def rebuilt_markings(rows,by,ground,ground_rings,elevated_records,junctions,origin):
    """Station strokes follow continuous curves. Ring lanes are whole closed loops;
    real intersection mouths can interrupt ordinary lane strokes, not way seams."""
    from .r2 import road_dict
    ring_ids=set();marks=[];tri=[];ring_mark_count=0;outside=0.
    ring_specs=[dict(group=g,axis=a,geometry=s,z=0.) for g,a,s,i in ground_rings]+[r for r in elevated_records if 'group' in r]
    for rec in ring_specs:
        group,axis,shape,h=rec['group'],rec['axis'],rec['geometry'],rec['z'];ring_ids.update(group);n=int(np.median([r.lanes for r in group.values()]));width=float(np.median([r.width_m for r in group.values()]));inside=Polygon(axis)
        for k in range(1,n):
            offset=-width/2+width*k/n;contour=inside.buffer(offset,quad_segs=12).boundary;stroke=poly(contour.buffer(.065,quad_segs=6).intersection(shape.buffer(-.14))).simplify(.006,preserve_topology=True)
            if stroke.area<.01:continue
            rid=next(iter(group));marks.append(dict(road_id=rid,marking_id=f'RING:{rid}:{k}',role=by[rid].structure_role,source='CONTINUOUS_CLOSED_RING_LANE',geometry=stroke));tri.append(b.mesh_triangles(stroke,lambda _:h+.035,origin));ring_mark_count+=1
    cores=[]
    for j in junctions:
        keys=json.loads(j['road_ids']);
        if len(keys)<3 or set(keys)&ring_ids:continue
        rs=[by[k] for k in keys];nid=j['node_id'];p=node_point(rs[0],nid);cores.append(p.buffer(min(6.,max(1.5,min(r.width_m for r in rs)*.55))))
    mask=union(cores);ringmask=union([r['geometry'] for r in ring_specs if r['z']==0.]);groundsafe=poly(ground.buffer(-.14).difference(mask).difference(ringmask));lookup={r['road_id']:r for r in elevated_records if 'road_id' in r}
    # Join adjacent compatible ground ways before calculating offsets. This
    # removes offset jumps at segmentation boundaries, without adding movements.
    motor={x['road_id']:x for x in rows if x['role']=='GROUND' and x['road_id'] not in ring_ids and by[x['road_id']].lanes>=2};inc=endpoint_incidence(by,{x['road_id'] for x in rows if x['role']=='GROUND'});seen=set();merged=set()
    for rid in sorted(motor):
        if rid in seen:continue
        stack=[rid];keys=[]
        while stack:
            k=stack.pop()
            if k in seen:continue
            seen.add(k);keys.append(k);r=by[k]
            for node in (ids(r)[0],ids(r)[-1]):
                neighbors=list(dict.fromkeys(inc[node]));
                if len(neighbors)!=2:continue
                for other in neighbors:
                    if other==k or other not in motor or other in seen:continue
                    q=by[other]
                    if q.lanes==r.lanes and abs(q.width_m-r.width_m)<2. and (q.name==r.name or (not q.name and not r.name and q.highway==r.highway)):stack.append(other)
        if len(keys)<2:continue
        axis=sh.line_merge(sh.union_all([by[k].geometry for k in keys]));
        if axis.geom_type!='LineString':continue
        shape=union(motor[k]['geometry'] for k in keys);safe=poly(shape.buffer(.3).intersection(groundsafe));line=curve(axis,1.,False,.65);n=int(by[rid].lanes);width=float(np.median([by[k].width_m for k in keys]));merged.update(keys)
        for k in range(1,n):
            stroke=poly(line.offset_curve(-width/2+width*k/n,quad_segs=8,join_style='round').buffer(.06,cap_style='flat',join_style='round').intersection(safe))
            stroke=poly(stroke.simplify(.008,preserve_topology=True));
            if stroke.area<.005:continue
            marks.append(dict(road_id=rid,marking_id=f'CORRIDOR:{rid}:{k}',role='GROUND',source='JOINED_COMPATIBLE_WAY_LANE',geometry=stroke));tri.append(b.mesh_triangles(stroke,lambda _:.035,origin))
    for row in rows:
        rid=row['road_id'];r=by[rid];n=int(r.lanes);rd=road_dict(r)
        if rid in ring_ids or rid in merged or n<2 or rd['z'] is None or row['geometry'].is_empty:continue
        shape=row['geometry'];safe=shape.buffer(-.14)
        if r.structure_role=='GROUND':safe=groundsafe.intersection(shape.buffer(.30))
        line=curve(r.geometry,1.,False,.65);width=float(r.width_m)
        for k in range(1,n):
            off=-width/2+width*k/n;offset=line.offset_curve(off,quad_segs=8,join_style='round');stroke=poly(offset.buffer(.06,cap_style='flat',join_style='round').intersection(safe))
            stroke=poly(stroke.simplify(.008,preserve_topology=True));
            if stroke.area<.005:continue
            outside+=stroke.difference(ground if r.structure_role=='GROUND' else shape).area;marks.append(dict(road_id=rid,marking_id=f'{rid}:{k}',role=r.structure_role,source='CURVED_STATION_LANE_STROKE',geometry=stroke))
            if r.structure_role=='GROUND':tri.append(b.mesh_triangles(stroke,lambda _:.035,origin))
            elif rid in lookup:
                ring=lookup[rid]['ring'];h=lookup[rid]['height']
                def adjust(p,z):
                    d=ring.distance(p);t=min(1.,d/15.);t=t*t*(3-2*t);return h+(z-h)*t+.035
                tri.append(b.profile_triangles(stroke,rd,origin,z_transform=adjust))
            else:tri.append(b.profile_triangles(stroke,rd,origin,.035))
    return marks,tri,outside,ring_mark_count
