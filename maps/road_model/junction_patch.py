"""Continuous junction height fields constrained by actual shared native ports.

Domains come from complete legal movement sweeps. Convex hulls are used only
for interpolating port elevations, never as paved junction boundaries.
"""
from __future__ import annotations
from collections import defaultdict
import numpy as np
from scipy.spatial import Delaunay, QhullError
from shapely.geometry import LineString, Point, Polygon, MultiPoint
from shapely.ops import nearest_points
from shapely import union_all


def shape(lane):
    return np.array([list(map(float,p.split(',')))+( [0.] if len(p.split(','))==2 else []) for p in lane.get('shape').split()])


class JunctionPatch:
    def __init__(self,ports,lanes):
        ports=np.asarray(ports,dtype=float)
        if ports.ndim!=2 or ports.shape[1]!=3 or not len(ports) or not np.isfinite(ports).all():raise ValueError('invalid junction ports')
        if not lanes or any(width<=0 or not np.isfinite(p).all() for p,width in lanes):raise ValueError('invalid junction lane geometry')
        groups=defaultdict(list)
        for p in ports:groups[tuple(np.round(p[:2],6))].append(float(p[2]))
        if any(max(z)-min(z)>1e-4 for z in groups.values()):
            raise ValueError('incompatible elevations at a shared junction port')
        self.ports=np.array([(*xy,sum(z)/len(z)) for xy,z in sorted(groups.items())])
        self.domain=union_all([LineString(p[:,:2]).buffer(width/2,cap_style='flat',join_style='round',quad_segs=8) if len(p)>1 else Point(p[0,:2]).buffer(width/2) for p,width in lanes])
        if self.domain.is_empty or not self.domain.is_valid:raise ValueError('invalid swept junction domain')
        xy=self.ports[:,:2];z=self.ports[:,2]
        self.flat=float(np.ptp(z))<1e-7
        if self.flat:
            self.level=float(z[0]);self.max_gradient=0.;return
        center=xy.mean(axis=0);_,singular,v=np.linalg.svd(xy-center,full_matrices=False)
        if len(xy)<3 or len(singular)<2 or singular[1]<1e-6:
            direction=v[0];station=(xy-center)@direction;order=np.argsort(station)
            def initial(q):return np.interp((q-center)@direction,station[order],z[order])
        else:
            base=Delaunay(xy-center);hull=MultiPoint(xy).convex_hull
            base_faces=[Polygon(xy[t]) for t in base.simplices]
            def initial(q):
                values=[]
                for point in q:
                    nearest=np.array(nearest_points(hull,Point(point))[0].coords[0])
                    simplex=int(base.find_simplex(nearest-center,tol=1e-8))
                    if simplex<0:simplex=min(range(len(base_faces)),key=lambda i:base_faces[i].distance(Point(nearest)))
                    transform=base.transform[simplex];uv=transform[:2]@(nearest-center-transform[2])
                    weights=np.clip(np.r_[uv,1-uv.sum()],0.,1.);weights/=weights.sum()
                    values.append(weights@z[base.simplices[simplex]])
                values=np.asarray(values)
                return values
        # Sweep boundaries constrain paving, not elevation. Inserting every
        # rounded buffer vertex beside a hard port creates spurious slivers.
        # Extend the port field with a containing box; clip its faces to the
        # actual swept domain when tessellating.
        x,y,u,v=self.domain.bounds;pad=max(width for _,width in lanes)
        boundary=np.array([[x-pad,y-pad],[u+pad,y-pad],[u+pad,v+pad],[x-pad,v+pad]])
        vertices=np.unique(np.round(np.r_[xy,boundary],8),axis=0)
        elevations=initial(vertices)
        if not np.isfinite(elevations).all():raise ValueError('nonfinite junction elevation solve')
        # Native ports are hard constraints, including millimetre-scale mouths.
        lookup={tuple(q):i for i,q in enumerate(vertices)}
        for p in self.ports:elevations[lookup[tuple(np.round(p[:2],8))]]=p[2]
        self.origin=vertices.mean(axis=0)
        self.vertices=vertices;self.z=elevations;self.mesh=Delaunay(vertices-self.origin)
        triangles=vertices[self.mesh.simplices]
        u=triangles[:,1]-triangles[:,0];v=triangles[:,2]-triangles[:,0]
        dz=elevations[self.mesh.simplices][:,1:]-elevations[self.mesh.simplices][:,:1]
        det=u[:,0]*v[:,1]-u[:,1]*v[:,0]
        if (np.abs(det)<1e-16).any():raise ValueError('degenerate junction height simplex')
        gx=(dz[:,0]*v[:,1]-dz[:,1]*u[:,1])/det
        gy=(u[:,0]*dz[:,1]-v[:,0]*dz[:,0])/det
        c=elevations[self.mesh.simplices][:,0]-gx*triangles[:,0,0]-gy*triangles[:,0,1]
        self.planes=np.c_[gx,gy,c]
        if not np.isfinite(self.planes).all():raise ValueError('nonfinite junction height planes')
        self.max_gradient=float(np.linalg.norm(self.planes[:,:2],axis=1).max(initial=0.))

    def height(self,xy):
        xy=np.asarray(xy,dtype=float)
        if self.flat:return np.full(len(xy),self.level)
        simplex=self.mesh.find_simplex(xy-self.origin,tol=1e-7)
        if (simplex<0).any():raise ValueError('junction height query outside modeled patch')
        coeff=self.planes[simplex]
        return np.sum(xy*coeff[:,:2],axis=1)+coeff[:,2]

    def triangles(self):
        from .network_surface import polygons,plane_triangles
        if self.flat:
            yield from plane_triangles(self.domain,self.level)
            return
        for indices,plane in zip(self.mesh.simplices,self.planes):
            clipped=self.domain.intersection(Polygon(self.vertices[indices]))
            for poly in polygons(clipped):
                for tri in plane_triangles(poly,0.):
                    yield tuple((x,y,float(plane[0]*x+plane[1]*y+plane[2])) for x,y,_ in tri)


def native_clusters(net):
    """Bind full via chains to their actual incoming source junction."""
    clusters={}
    for c in net['connections']:
        a=net['byindex'][c.get('from'),c.get('fromLane')];b=net['byindex'][c.get('to'),c.get('toLane')]
        jid=net['normal'][c.get('from')].get('to');row=clusters.setdefault(jid,{'ports':{},'lanes':{}})
        row['ports'][a.get('id'),True]=shape(a)[-1];row['ports'][b.get('id'),False]=shape(b)[0]
        via=c.get('via');seen=set()
        while via:
            if via in seen or via not in net['lanes']:raise ValueError('broken cluster via chain')
            seen.add(via);lane=net['lanes'][via];row['lanes'][via]=lane
            edge,index=net['lane_edge'][via];link=net['internal_connections'].get((edge,index,c.get('to'),c.get('toLane')))
            if link is None:raise ValueError('incomplete cluster via chain')
            via=link.get('via')
    return clusters


def geometry_clusters(geo):
    lanes={l['id']:l for l in geo['lanes']}
    byindex={(l['edge'],str(l['index'])):l for l in geo['lanes']}
    # Internal continuation nodes may repeat incoming normal lane IDs. Physical
    # ownership belongs to the external source junction, not that via node.
    incoming={lid:j['id'] for j in geo['junctions'] if j.get('type')!='internal' for lid in j.get('inc_lanes',[]) if lid in lanes and not lanes[lid]['internal']}
    internal={(c['from'],c['fromLane'],c['to'],c['toLane']):c for c in geo['connections'] if c['from'].startswith(':')}
    clusters={}
    for c in geo['connections']:
        if c['from'].startswith(':'):continue
        a=byindex[c['from'],c['fromLane']];b=byindex[c['to'],c['toLane']]
        row=clusters.setdefault(incoming[a['id']],{'ports':{},'lanes':{},'edges':set()})
        row['ports'][a['id'],True]=a['shape_xyz_m'][-1];row['ports'][b['id'],False]=b['shape_xyz_m'][0]
        row['edges'].update((a['edge'],b['edge']))
        via=c.get('via');seen=set()
        while via:
            if via in seen or via not in lanes:raise ValueError('broken geometry via chain')
            seen.add(via);lane=lanes[via];row['lanes'][via]=lane
            link=internal.get((lane['edge'],str(lane['index']),c['to'],c['toLane']))
            if link is None:raise ValueError('incomplete geometry via chain')
            via=link.get('via')
    return clusters


def audit_fields(net):
    rows=[]
    for jid,row in native_clusters(net).items():
        ports=list(row['ports'].values())
        if not ports:continue
        values=np.r_[np.array(ports)[:,2],*[shape(l)[:,2] for l in row['lanes'].values()]]
        if np.ptp(values)<1e-7:continue
        try:
            patch=JunctionPatch(ports,[(shape(l),float(l.get('width','3.2'))) for l in row['lanes'].values()])
            delta=0.
            for lane in row['lanes'].values():
                p=shape(lane);delta=max(delta,float(np.max(np.abs(patch.height(p[:,:2])-p[:,2]))))
            rows.append({'status':'SOLVED','junction':jid,'ports':len(ports),'internal_lanes':len(row['lanes']),'domain_area_m2':patch.domain.area,'maximum_gradient':patch.max_gradient,'maximum_native_z_change_m':delta})
        except (ValueError,QhullError,np.linalg.LinAlgError) as exc:
            rows.append({'status':'FAIL','junction':jid,'error':str(exc),'port_xyz_m':np.array(ports).tolist(),'lanes':[{'id':l.get('id'),'width':float(l.get('width','3.2')),'shape_xyz_m':shape(l).tolist()} for l in row['lanes'].values()]})
    return rows


def apply_native_fields(root):
    """Resolve shared junction surfaces before SUMO validation and meshing."""
    from maps.native_compiler.native import read_net
    net=read_net(root);updates={};rows=[]
    junctions={j.get('id'):j for j in root.findall('junction')}
    for jid,row in native_clusters(net).items():
        ports=list(row['ports'].values())
        if not ports:continue
        values=np.r_[np.array(ports)[:,2],*[shape(l)[:,2] for l in row['lanes'].values()]]
        if np.ptp(values)<1e-7:continue
        patch=JunctionPatch(ports,[(shape(l),float(l.get('width','3.2'))) for l in row['lanes'].values()])
        if patch.max_gradient>.20+1e-7:raise ValueError('junction surface grade exceeds 20%: '+jid)
        error=0.
        for lid,lane in row['lanes'].items():
            p=shape(lane);heights=patch.height(p[:,:2])
            if not np.isfinite(heights).all():raise ValueError('nonfinite native junction grade')
            error=max(error,float(np.max(np.abs(heights-p[:,2]))));p[:,2]=heights
            value=' '.join(','.join(f'{v:.6f}' for v in q) for q in p)
            lane.set('shape',value);updates['lane',lid]={'shape':value}
            if lid in junctions and junctions[lid].get('type')=='internal':
                j=junctions[lid];attrs={'z':f'{heights[0]:.6f}'}
                if j.get('shape'):
                    q=shape(j);q[:,2]=patch.height(q[:,:2]);attrs['shape']=' '.join(','.join(f'{v:.6f}' for v in pt) for pt in q)
                j.attrib.update(attrs);updates['junction',lid]=attrs
        rows.append({'junction':jid,'ports':len(ports),'complete_via_lanes':len(row['lanes']),'maximum_gradient':patch.max_gradient,'maximum_z_adjustment_m':error,'domain_area_m2':patch.domain.area})
    return updates,{'graded_junctions':len(rows),'patches':rows,'scope':'same-grade junction height field from exact normal-lane ports; complete via chains; no XY or traffic-semantic edits'}
