"""Compile real tagged tunnel candidates from cached R0; standalone geometry previews.
No georeferenced fixtures in production. If source approaches cannot bind, keep inventory.
"""
from pathlib import Path
import argparse, math, json, collections
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import Point,LineString,box
from shapely.ops import substring
from . import r3, r1_bcd as b, r1_ef as e
MOTOR={'primary','secondary','tertiary','trunk','motorway','residential','unclassified','service','primary_link','secondary_link','tertiary_link','trunk_link','motorway_link'}
def tags(x):return b.tags(x)
def is_tunnel(t):return t.get('highway') in MOTOR and str(t.get('tunnel','')).lower() not in ('','no','false','0','building_passage','culvert')
def choose_approach(point,inward,network,used,target=90.):
    # Grow outward through matching source endpoints only. No invented extension.
    pts=[np.asarray(point)];v=np.asarray(inward,dtype=float);v/=np.linalg.norm(v);length=0.;ways=[]
    for _ in range(15):
        candidates=[]
        for sid,g,t in network:
            if sid in used or sid in ways or is_tunnel(t) or t.get('bridge') in ('yes','viaduct') or g.length<.2:continue
            a=np.asarray(g.coords)[:,:2];rev=np.linalg.norm(a[-1]-pts[-1])<np.linalg.norm(a[0]-pts[-1]);a=a[::-1] if rev else a
            if np.linalg.norm(a[0]-pts[-1])>.20:continue
            d=a[1]-a[0];d/=np.linalg.norm(d);score=float(v@d)
            if score>.70:candidates.append((score,sid,a))
        if not candidates:break
        _,sid,a=max(candidates,key=lambda x:(x[0],x[1]));ways.append(sid);a[0]=pts[-1];line=LineString(a);take=min(target-length,line.length);seg=substring(line,0,take)
        if seg.geom_type!='LineString':break
        pts.extend(np.asarray(seg.coords)[1:]);length+=take;v=np.asarray(seg.coords[-1])-np.asarray(seg.coords[-2]);v/=np.linalg.norm(v)
        if length>=target-.01:break
    return (np.asarray(pts),length,ways)
def export_candidate(axis,aa,bb,width,out,meta):
    out.mkdir(parents=True,exist_ok=False);origin=np.asarray(axis.interpolate(.5,normalized=True).coords[0]);m=r3.tunnel_model(axis,width,5.2,(aa,bb));bounds=axis.buffer(22).bounds;ground=box(*bounds).difference(m['terrain_cut']);# separate terrain top avoids burying open approach
    terrain=np.concatenate([e.level(e.triangles(p),0.) for p in e.parts(ground)])
    colors={'road':[.18,.2,.23,1],'walls':[.62,.64,.63,1],'roof':[.58,.6,.59,1],'portals':[.7,.71,.7,1],'terrain':[.76,.74,.69,1]};groups=[(k,[r3.local(m[k],origin).reshape(-1,3)],colors[k]) for k in ('road','walls','roof','portals')];groups.append(('terrain',[r3.local(terrain,origin).reshape(-1,3)],colors['terrain']));mesh=b.export_glb(out/'tunnel_candidate.glb',groups,origin);qa=b.audit_glb(out/'tunnel_candidate.glb');e.need(qa['bad_count']==0,'tunnel mesh');profile=m['profile'];slope=float(np.max(abs(np.diff(profile[:,1])/np.diff(profile[:,0]))));e.write(out/'TUNNEL_ACCEPTANCE.json',dict(**meta,origin=origin.tolist(),approaches_m=[aa,bb],length_m=axis.length,depth_model_m=5.2,maximum_model_grade=slope,open_cut_area_m2=m['terrain_cut'].area,mesh=mesh,qa=qa));
    import matplotlib;matplotlib.use('Agg');import matplotlib.pyplot as plt
    fig,ax=plt.subplots(1,2,figsize=(12,4));x,y=axis.xy;ax[0].plot(x,y,color='#555b65',linewidth=3);gp.GeoSeries([m['terrain_cut']]).plot(ax=ax[0],color='#c1a77a',alpha=.7);ax[0].set_aspect('equal');ax[0].set_title('Open cut / covered axis');ax[1].plot(profile[:,0],profile[:,1],color='#263f58');ax[1].axhline(0,color='#888888');ax[1].axvspan(aa,axis.length-bb,alpha=.15,color='#555555');ax[1].set_title('Continuous model profile');ax[1].set_xlabel('Station (m)');ax[1].set_ylabel('Relative height (m)');fig.tight_layout();fig.savefig(out/'profile.png',dpi=130);plt.close(fig)
    return qa

def scan(r0,out):
    out.mkdir(parents=True,exist_ok=False);p=Path(r0)/'fused/r0_sources.gpkg';receipt=b.read(Path(r0)/'R0_ACCEPTANCE.json');expected=receipt.get('artifact',{}).get('sha256')
    # source R0 file already checked by caller if a receipt hash is supplied; report actual hash
    if not p.is_file():e.write(out/'R3_TUNNEL_INVENTORY.json',dict(status='R0_GPKG_NOT_PRESENT',candidates=[]));return
    if expected:e.need(e.digest(p)==expected,'R0 GPKG checksum mismatch')
    f=gp.read_file(p,layer='roads',where="tags LIKE '%tunnel%'").to_crs(32649);rows=[]
    for x in f.itertuples():
        t=tags(x.tags)
        if is_tunnel(t) and x.geometry.geom_type=='LineString':rows.append((str(x.id),x.geometry,t))
    inventory=[];remaining={a:(g,t) for a,g,t in rows};count=0
    while remaining:
        sid,(g,t)=remaining.popitem();group=[(sid,g,t)];endpoints=[Point(g.coords[0]),Point(g.coords[-1])];changed=True
        while changed:
            changed=False
            for k,(q,qt) in list(remaining.items()):
                if any(p.distance(Point(x))<.1 for p in endpoints for x in [q.coords[0],q.coords[-1]]) and (not t.get('name') or not qt.get('name') or t.get('name')==qt.get('name')):
                    group.append((k,q,qt));endpoints.extend([Point(q.coords[0]),Point(q.coords[-1])]);remaining.pop(k);changed=True
        ids=[x[0] for x in group];axis=sh.line_merge(sh.union_all([x[1] for x in group]));row=dict(source_way_ids=ids,name=t.get('name',''),status='UNRESOLVED_CONNECTED_TUNNEL',length_m=float(axis.length));inventory.append(row)
        if axis.geom_type!='LineString' or axis.is_ring or axis.length<8 or count>=8:continue
        # Read only nearby cached roads. Use the source CRS for spatial filtering.
        from pyproj import Transformer
        tr=Transformer.from_crs(32649,4326,always_xy=True);bounds=axis.buffer(145).bounds;lonlat=[tr.transform(bounds[i],bounds[j]) for i,j in ((0,1),(0,3),(2,1),(2,3))];bbox=(min(x[0] for x in lonlat),min(x[1] for x in lonlat),max(x[0] for x in lonlat),max(x[1] for x in lonlat))
        net=gp.read_file(p,layer='roads',bbox=bbox).to_crs(32649);network=[(str(x.id),x.geometry,tags(x.tags)) for x in net.itertuples() if x.geometry.geom_type=='LineString' and tags(x.tags).get('highway') in MOTOR];a=np.asarray(axis.coords)[:,:2];left,L,li=choose_approach(a[0],a[0]-a[1],network,set(ids));right,R,ri=choose_approach(a[-1],a[-1]-a[-2],network,set(ids+li));row.update(approaches_m=[L,R],approach_way_ids=li+ri)
        if min(L,R)<55:row['status']='APPROACH_NOT_LONG_ENOUGH';continue
        full=LineString(np.vstack([left[::-1],a[1:],right[1:]]));width=b.width_m(t.get('width')) or max(5.5,3.25*(b.lane_int(t.get('lanes')) or 2));row['status']='MODEL_PREVIEW_EXPORTED';count+=1
        try:export_candidate(full,L,R,float(width),out/f'Tunnel-{count:02d}',dict(source_way_ids=ids,approach_way_ids=li+ri,name=t.get('name',''),mode='SOURCE_AXIS_MODEL_NOT_SURVEYED'))
        except Exception as exc:row['status']='PREVIEW_ERROR';row['error']=str(exc)
    e.write(out/'R3_TUNNEL_INVENTORY.json',dict(status='CACHED_SOURCE_SCAN_COMPLETE',r0_gpkg_sha256=e.digest(p),tagged_ways=len(rows),groups=len(inventory),previews=sum(x['status']=='MODEL_PREVIEW_EXPORTED' for x in inventory),candidates=inventory))
def main():
    p=argparse.ArgumentParser();p.add_argument('--r0',type=Path);p.add_argument('--out',type=Path,required=True);p.add_argument('--fixture',action='store_true');a=p.parse_args()
    if a.fixture:export_candidate(LineString([(0,0),(90,0),(130,0),(220,0)]),90.,90.,8.,a.out,dict(mode='SYNTHETIC_TEST_NOT_GEOGRAPHIC',source_way_ids=[]))
    elif a.r0:scan(a.r0,a.out)
    else:raise ValueError('Specify --r0 or --fixture')
if __name__=='__main__':main()
