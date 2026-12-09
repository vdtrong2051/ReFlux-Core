import unittest,tempfile,json,math
from pathlib import Path
import numpy as np
from shapely.geometry import LineString,box
from PIL import Image
from maps.physical import r5_final as f,r5_tiles as t,r6_structure as st,r6_binding as b,r6_infrastructure as inf,r6_overlay as ov

def profile(id,pts,z,nodes,role='GROUND',width=9,highway='primary',tags=None):
    a=LineString(pts);s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(np.asarray(pts),axis=0),axis=1))];return dict(id=id,source_xy=pts,axis_xy=pts,station_m=s.tolist(),z_m=z,nodes=nodes,role=role,width_m=width,tags=dict(highway=highway,**(tags or {})))

class R61Tests(unittest.TestCase):
    def test_bridge_shared_endpoint_and_grade(self):
        p={'way/1':profile('way/1',[[0,0],[50,0],[100,0]],[0,15,10],['a','b','c'],'BRIDGE'), 'way/2':profile('way/2',[[100,0],[150,0],[200,0]],[18,5,0],['c','d','e'],'BRIDGE'), 'way/3':profile('way/3',[[-10,0],[0,0]],[0,0],['x','a']), 'way/4':profile('way/4',[[200,0],[210,0]],[0,0],['e','y'])}
        change,q=st.repair_bridges(p);self.assertFalse(q['blocked_components']);self.assertEqual(len(change),2);self.assertLessEqual(st.max_grade(change['way/1']),.120001);self.assertLessEqual(st.max_grade(change['way/2']),.120001);self.assertLessEqual(abs(change['way/1']['z_m'][-1]-change['way/2']['z_m'][0]),.030001);self.assertEqual(p['way/1']['z_m'],[0,15,10])
    def test_impossible_clearance_blocked(self):
        p={'way/1':profile('way/1',[[0,0],[5,0],[10,0]],[0,5,0],['a','b','c'],'BRIDGE'), 'way/2':profile('way/2',[[-5,0],[0,0]],[0,0],['x','a']), 'way/3':profile('way/3',[[10,0],[15,0]],[0,0],['c','y']), 'way/4':profile('way/4',[[5,-8],[5,8]],[0,0],['z','w'])}
        ch,qa=st.repair_bridges(p);self.assertFalse(ch);self.assertEqual(len(qa['blocked_components']),1)
    def test_grade_crossing_feasible(self):
        p={'way/1':profile('way/1',[[0,0],[50,0],[100,0]],[0,1,0],['a','b','c'],'BRIDGE'), 'way/2':profile('way/2',[[50,-8],[50,8]],[0,0],['z','w'])};ch,qa=st.repair_bridges(p);self.assertAlmostEqual(ch['way/1']['z_m'][1],4.71,places=4);self.assertEqual(qa['crossing_constraints'],1)
    def test_tunnel_classification(self):
        p={'way/1':profile('way/1',[[0,0],[10,0]],[0,0],['a','b'],'TUNNEL',tags={'tunnel':'building_passage'}),'way/2':profile('way/2',[[0,1],[20,1]],[0,0],['c','d'],'TUNNEL',tags={'tunnel':'yes'})};a=st.tunnel_audit(p,{},list(p));self.assertEqual(a['unresolved_count'],2);self.assertEqual(a['rows'][0]['status'],'NON_DRIVABLE_OR_PASSAGE_REVIEW');self.assertEqual(a['rows'][1]['status'],'NEEDS_CONNECTED_PORTAL_RECONSTRUCTION')
    def test_bind_exact_offset_and_width_conflict(self):
        p={'way/1':profile('way/1',[[100,200],[200,200]],[0,0],['a','b'],width=8)};p['way/1']['axis_xy']=[[100,202],[200,202]];binder=b.Binder(p)
        lane=dict(lane_id='1_0',edge_id='1',length_m=100,vehicle=True,allow=[],disallow=[],internal=False,ids=['1'],points=np.array([[100,201],[200,201]]),width_m=3.2)
        r=binder.match(lane);self.assertEqual(r['status'],'SOURCE_BOUND_CANDIDATE');self.assertAlmostEqual(r['xyz_utm49n'][0][1],203);lane['points'][:,1]=204;self.assertEqual(binder.match(lane)['status'],'WIDTH_CONFLICT');lane['ids']=[];lane['points'][:,1]=201;self.assertEqual(binder.match(lane)['status'],'SPATIAL_CANDIDATE_REVIEW')
    def test_network_route_and_internal(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);n=p/'network.net.xml';n.write_text('<net><location netOffset="-100,-200" projParameter="EPSG:32649"/><edge id="1"><lane id="1_0" index="0" length="90" shape="0,0 90,0"/></edge><edge id="2"><lane id="2_0" index="0" length="90" shape="100,0 190,0"/></edge><edge id=":j" function="internal"><lane id=":j_0" length="10" shape="90,0 100,0"/></edge><connection from="1" to="2" via=":j_0" tl="t" linkIndex="0" dir="s"/></net>');profiles={f'way/{i}':profile(f'way/{i}',[[x,200],[x+90,200]],[4,4],[str(i),str(i+2)]) for i,x in [(1,100),(2,200)]};rows,lanes,edges,con,err=b.reconcile(n,profiles);self.assertEqual(rows['1_0']['status'],'SOURCE_BOUND_CANDIDATE');self.assertEqual(rows[':j_0']['status'],'INTERNAL_CANDIDATE_SURFACE_REVIEW');self.assertEqual(rows[':j_0']['xyz_utm49n'][0],rows['1_0']['xyz_utm49n'][-1]);(p/'test.rou.xml').write_text('<routes><route id="r" edges="1 2"/></routes>');self.assertEqual(b.route_audit(p,edges,rows)['required_motor_lane_candidates'],2)
    def test_infrastructure_opposite_cameras_static_board(self):
        x,y=202000,1776000;profiles={};rows={};lanes={};cons=[]
        for i,(a,c) in enumerate([([x-50,y],[x-8,y]),([x+50,y],[x+8,y]),([x,y-50],[x,y-8]),([x,y+50],[x,y+8])]):
            k=f'way/{i+1}';lid=str(i)+'_0';profiles[k]=profile(k,[a,c],[5,5],['x'+str(i),'y'+str(i)]);rows[lid]=dict(status='SOURCE_BOUND_CANDIDATE',role='GROUND',road_id=k,xyz_utm49n=[[*a,5.06],[*c,5.06]]);lanes[lid]=dict(edge_id=str(i),index=0);cons.append(dict(tl='J',from_lane=lid,to_lane='out',linkIndex=str(i),dir='s'))
        r,missing=inf.fixtures(rows,lanes,cons,profiles,box(x-100,y-100,x+100,y+100));self.assertEqual(len(r),4);self.assertFalse(missing)
        for p in r:self.assertEqual((p['cameras'][0]['yaw_deg']-p['cameras'][1]['yaw_deg'])%360,180);self.assertEqual(p['sign']['type'],'STATIC_DIRECTION_BOARD');self.assertFalse(p['sign']['electronic'])
        with tempfile.TemporaryDirectory() as d:
            layers,hashes,n=inf.mesh(r,d);self.assertEqual(n,8);self.assertGreater(layers['traffic_infrastructure']['triangles'],0);self.assertTrue(all(f.sha(Path(d)/k)==v for k,v in hashes.items()))
    def test_copy_on_write_overview_and_bounds(self):
        from test_r5_final import FinalTests
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);base=FinalTests().fixture(p);old=p/'old';f.prepare_map(base,old);target=p/'r61';_,meta,manifest,n=ov.copy_overlay(old,target);oldpath=old/'tilesets/overview_lod.json';before=f.sha(oldpath);r=ov.refresh_overview(target,meta,manifest);self.assertEqual(r['triangles'],3200);self.assertEqual(f.sha(oldpath),before);self.assertEqual(r['metadata']['before'][0],0);self.assertEqual(r['metadata']['after'][0],1e6)
    def test_cell_merge_preserves_unaffected_content(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);old=p/'old';new=p/'patch';out=p/'out';out.mkdir();tri=np.array([[[0,0,0],[1,0,0],[0,1,0]]],float)
            def make(root,keys,delta):
                w=t.Writer(root)
                for k in keys:w.add(k,'roads',[1,2,3],{'#ffffff':tri+delta})
                ls=w.finish();f.write(root/'map.json',dict(layers=ls));return ls,w.files
            ls,files=make(old,['a','b'],0);make(new,['a'],2);meta={'layers':ls}
            for name in files:ov.link(old/name,out/name)
            before=f.sha(old/'content/roads/a.glb');b0=f.sha(old/'content/roads/b.glb');r=ov.merge_cells(out,meta,files,new,['a'],{});self.assertEqual(f.sha(old/'content/roads/a.glb'),before);self.assertEqual(f.sha(out/'content/roads/b.glb'),b0);self.assertNotEqual(f.sha(out/'content/roads/a.glb'),before);self.assertEqual(meta['layers']['roads']['triangles'],2);self.assertEqual(r['roads']['added_fine'],1)
    def test_surface_mesh_xy_and_z(self):
        from maps.physical import r6_surface as surf
        tri=np.array([[[0.,0,2],[10,0,2],[0,10,2]],[[0.,0,7],[10,0,7],[0,10,7]]]);pts=np.array([[1,1,2],[1,1,7],[1,1,4],[20,20,2]],float);x=surf.check_points(tri,pts);self.assertTrue(np.allclose(x[:3],[0,0,2]));self.assertTrue(np.isinf(x[-1]))
    def test_compile_override_and_merge_real_compiler_fixture(self):
        from maps.physical import r5,r1_bcd as b
        import rasterio
        from rasterio.transform import from_origin
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);key='191_1735';i,j=map(int,key.split('_'));x=i*r5.CELL+512;y=j*r5.CELL+512
            dsm=root/'terrain.tif'
            with rasterio.open(dsm,'w',driver='GTiff',width=128,height=128,count=1,dtype='float32',crs='EPSG:32649',transform=from_origin(x-640,y+640,10,10)) as ff:ff.write(np.full((128,128),10.,np.float32),1)
            raw=b.frame([dict(id='way/1',tags='{"highway":"primary","lanes":"2","width":"8"}',geometry=LineString([(x-80,y-20),(x+80,y-20)])),dict(id='way/2',tags='{"highway":"secondary","lanes":"2","width":"8","bridge":"yes","layer":"1"}',geometry=LineString([(x-80,y+25),(x+80,y+25)]))]);g=b.frame([]);build=b.frame([dict(source_id='b1',source_layer='fixture',height_m=6.,geometry=box(x-20,y-55,x-10,y-45))]);conf=dict(label='fixture',bbox=[*b.TO_GEO.transform(x-110,y-90),*b.TO_GEO.transform(x+110,y+90)],focus=list(b.TO_GEO.transform(x,y)),events=['fixture']);nodes={'1':['1','2'],'2':['3','4']};base=root/'base';patch=root/'patch';final=root/'final';out=root/'overlay'
            r5.compile_map('m01',conf,raw,build,g,g,g,nodes,dsm,base);f.prepare_map(base,final);pr=f.read(base/'road_profiles.json');change=dict(pr['way/2'],z_m=(np.asarray(pr['way/2']['z_m'])+1).tolist());rep=r5.compile_map('m01',conf,raw,build,g,g,g,nodes,dsm,patch,probe_cells=[key],profile_overrides={'way/2':change});self.assertEqual(rep['status'],'PROBE_ONLY');self.assertEqual(f.read(patch/'road_profiles.json')['way/2']['z_m'],change['z_m']);_,meta,manifest,_=ov.copy_overlay(final,out);original=f.sha(base/f'content/roads/{key}.glb');audit=ov.merge_cells(out,meta,manifest,patch,[key],{});self.assertIn('roads',audit);self.assertEqual(f.sha(base/f'content/roads/{key}.glb'),original);self.assertNotEqual(f.sha(out/f'content/roads/{key}.glb'),original);self.assertTrue(all(f.sha(out/k)==v for k,v in manifest.items()));self.assertEqual(ov.refresh_overview(out,meta,manifest)['triangles'],3200)
if __name__=='__main__':unittest.main()
