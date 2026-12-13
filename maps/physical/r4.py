"""R4 corridor alignment and occupancy on a private R3 copy."""
import argparse, collections, json, shutil
from pathlib import Path
import numpy as np
import geopandas as gp
import shapely as sh
from shapely.geometry import LineString
from . import r1_ef as e, r1_bcd as b, r2, r3

class CorridorAlignment:
    def __init__(self,roads,old_warp=None):
        self.entries=[];self.records=[];groups=collections.defaultdict(list)
        for r in roads:
            if r.highway not in ('primary','trunk','secondary','tertiary') or not r.name or r.structure_role not in ('GROUND','HUE_UPPER','HUE_APPROACH_CANDIDATE') or json.loads(r.tags).get('junction')=='roundabout':continue
            a=np.asarray(r.geometry.coords)[:,:2];a=old_warp.transform(a) if old_warp is not None and r.structure_role=='GROUND' else a
            L=np.linalg.norm(a[-1]-a[0]);
            if L<3 or L/r.geometry.length<.985:continue
            groups[(r.name.removeprefix('Đường '),r.structure_role)].append((r,a))
        for key,items in groups.items():
            edges=collections.defaultdict(list);links=collections.defaultdict(list)
            for i,(r,a) in enumerate(items):
                for end in (0,-1):edges[tuple(np.round(a[end],1))].append((i,end))
            for ends in edges.values():
                for i,end in ends:
                    a=items[i][1];u=a[1]-a[0] if end==0 else a[-2]-a[-1];u=u/max(np.linalg.norm(u),1e-9);candidates=[]
                    for j,jend in ends:
                        if i==j:continue
                        c=items[j][1];v=c[1]-c[0] if jend==0 else c[-2]-c[-1];v=v/max(np.linalg.norm(v),1e-9)
                        if u@v<-.965:candidates.append((float(u@v),j))
                    if candidates:links[i].append(min(candidates)[1])
            seen=set()
            for i in range(len(items)):
                if i in seen:continue
                stack=[i];comp=[];seen.add(i)
                while stack:
                    j=stack.pop();comp.append(j)
                    for k in links[j]:
                        if k not in seen and j in links[k]:seen.add(k);stack.append(k)
                pts=np.concatenate([items[j][1] for j in comp]);c=pts.mean(0);_,_,vh=np.linalg.svd(pts-c,full_matrices=False);u=vh[0];n=np.array([-u[1],u[0]]);s=(pts-c)@u;lat=(pts-c)@n;L=np.ptp(s)
                if L<55 or not .12<=np.max(abs(lat))<=3.4:continue
                ss,ind=np.unique(np.round(s,4),return_inverse=True);vv=np.bincount(ind,weights=lat)/np.bincount(ind)
                if len(ss)<3:continue
                w=max(items[j][0].width_m for j in comp)/2+1.5;self.entries.append((c,u,n,ss,vv,w));self.records.append(dict(name=key[0],role=key[1],road_ids=json.dumps([items[j][0].road_id for j in comp]),length_m=float(L),max_deviation_m=float(np.max(abs(lat))),geometry=LineString([c+ss[0]*u,c+ss[-1]*u])))
        self.tree=sh.STRtree([x['geometry'].buffer(en[5]+9) for x,en in zip(self.records,self.entries)])
    def transform(self,points):
        p=np.asarray(points,float);flat=p.reshape(-1,2);d=np.zeros_like(flat);wtotal=np.zeros(len(flat))
        if not self.entries:return p.copy()
        pairs=self.tree.query(sh.points(flat),predicate='intersects')
        for k in np.unique(pairs[1]):
            ix=pairs[0,pairs[1]==k];c,u,n,s,v,w=self.entries[k];q=flat[ix]-c;st=q@u;lat=q@n;off=np.interp(st,s,v);dist=np.abs(lat-off);weight=r3.smoothstep((w+7-dist)/7)*r3.smoothstep((st-s[0]+5)/12)*r3.smoothstep((s[-1]+5-st)/12);d[ix]+=weight[:,None]*np.clip(-off,-2.4,2.4)[:,None]*n;wtotal[ix]+=weight
        return (flat+d/np.maximum(wtotal,1)[:,None]).reshape(p.shape)
    def geometry(self,g):return sh.transform(g,self.transform)

def compile_r4(src,dsm,out):
    src,dsm,out=map(Path,(src,dsm,out));r,m=e.load_source(src,dsm);e.need((src/'R3_ACCEPTANCE.json').is_file(),'R3 required');out.mkdir(parents=True,exist_ok=False)
    for f in src.iterdir():
        if f.is_file() and f.suffix in ('.json','.gpkg','.glb'):shutil.copy2(f,out/f.name)
    p=out/'physical_district.gpkg';layer=lambda n:gp.read_file(p,layer=n);roads=list(layer('source_roads').itertuples(index=False));build=layer('building_context_candidates');o=np.asarray(m['origin_utm49n']);warp=CorridorAlignment(roads,r3.Straightening(roads));ground=layer('ground_render_union').geometry.iloc[0];print('[R4-A] corridor candidates',len(warp.records),flush=True)
    groups={k:r3.xy(t,o) for k,t in e.glb_triangles(src/'physical_candidate.glb')};concept={k:r3.xy(t,o) for k,t in e.glb_triangles(src/'structure_concept.glb')};max_shift=0.;moved=0
    for g in (groups,concept):
        for k,t in g.items():
            q=warp.transform(t[:,:,:2]);shift=np.linalg.norm(q-t[:,:,:2],axis=2);max_shift=max(max_shift,float(shift.max(initial=0)));moved+=int((shift>1e-5).sum());t[:,:,:2]=q;e.need(np.all(r3.area3(t)>1e-10),'alignment invalid triangle '+k)
    ground=r2.poly(warp.geometry(ground));e.need(ground.is_valid and not ground.is_empty,'invalid render surface');r2.save(p,'ground_render_union',[dict(geometry=ground)])
    if warp.records:r2.save(p,'r4_corridor_alignment',warp.records)
    markings=r3.align_markings(groups)
    def export(path,g):return b.export_glb(path,[(k,[r3.local(t,o).reshape(-1,3)],[.5,.52,.54,1] if k in ('deck','concept_piers','concept_railings') else [.2,.23,.25,1]) for k,t in g.items()],o)
    mesh=export(out/'physical_candidate.glb',groups);export(out/'structure_concept.glb',concept);qa=b.audit_glb(out/'physical_candidate.glb');cq=b.audit_glb(out/'structure_concept.glb');e.need(qa['bad_count']==0 and cq['bad_count']==0,'GLB audit failed');e.write(out/'GLB_AUDIT.json',qa);e.write(out/'R3_STRUCTURE_GLB_AUDIT.json',cq)
    meta=e.read(out/'structure_concept.json');meta.update(mesh_qa=cq,mesh=dict(triangles=cq['triangles'],materials=len(cq['groups']),sha256=cq['sha256']));e.write(out/'structure_concept.json',meta)
    print('[R4-B] occupancy using final mesh',flush=True);rail=r2.union(g.buffer(1.5,cap_style='flat') for g in layer('railway_context').geometry);water=r2.union(layer('water_context').geometry);sw=r2.union(layer('sidewalk_candidates').geometry);unknown=r2.union(x.geometry for x in layer('road_surface_candidates').itertuples() if x.role=='OTHER_GRADE_SEPARATED')
    records,overlays,stats,reasons,dupes=r2.occupancy(build,ground,out/'physical_candidate.glb',rail,water,sw,unknown,o,out/'structure_concept.glb');r2.save(p,'r2_occupancy_inventory',records);r2.save(p,'building_road_conflicts',overlays);e.write(out/'R2_OCCUPANCY.json',[{k:v for k,v in x.items() if k!='geometry'} for x in records]);e.write(out/'R4_DUPLICATE_CANDIDATES.json',dupes)
    rr=e.read(out/'R2_ACCEPTANCE.json');rr.update(building_classes=stats,review_buildings=len(overlays),clean_model_candidates=len(build)-len(overlays));e.write(out/'R2_ACCEPTANCE.json',rr)
    m['mesh']=mesh;m['render_policy']='R4 shared corridor alignment, model geometry';e.write(out/'physical_scene_manifest.json',m);r['layers']['building_road_conflicts']=len(overlays);r['gates']['r4_alignment']='MODEL_VISUAL_REVIEW';r['gates']['r4_clearance']='INHERITED_R3_NEEDS_REVIEW_AFTER_XY_WARP'
    for name in ['physical_district.gpkg','physical_candidate.glb','physical_scene_manifest.json','source_topology.json','structure_concept.glb','continuous_upper_profiles.json']:
        f=out/name;r['artifacts'][name]={'sha256':e.digest(f),'bytes':f.stat().st_size}
    e.write(out/'R1_BCD_ACCEPTANCE.json',r);check=layer('building_context_candidates');e.need(list(check.source_id)==list(build.source_id) and all(a.equals_exact(c,0) for a,c in zip(check.geometry,build.geometry)),'source footprints changed');e.need(e.digest(src/'source_topology.json')==e.digest(out/'source_topology.json'),'topology changed');report=dict(status='R4_PHYSICAL_MODEL_REVIEW_REQUIRED',source_roads=len(roads),footprints=len(build),corridors=len(warp.records),corridor_way_count=sum(len(json.loads(x['road_ids'])) for x in warp.records),max_shift_m=max_shift,moved_vertex_occurrences=moved,markings=markings,mesh_triangles=mesh['triangles'],building_classes=stats,review_buildings=len(overlays),duplicate_pairs=len(dupes),source_topology_unchanged=True,source_footprints_unchanged=True,clearance='R3 inherited, not fully revalidated');e.write(out/'R4_ACCEPTANCE.json',report);print(report,flush=True);return report

def main():
    p=argparse.ArgumentParser();p.add_argument('--r3',type=Path,required=True);p.add_argument('--dsm',type=Path,required=True);p.add_argument('--out',type=Path,required=True);a=p.parse_args();compile_r4(a.r3,a.dsm,a.out)
if __name__=='__main__':main()
