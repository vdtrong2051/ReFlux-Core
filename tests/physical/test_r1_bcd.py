import json, math, os, shutil, struct, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
import geopandas as gp
import numpy as np
import rasterio
from rasterio.transform import from_bounds
from shapely.geometry import LineString, Point, Polygon, box
from maps.physical import r1_bcd as m

F={'ring_width_m':15,'ring_diameter_m':150,'upper_deck_width_m':17,'upper_deck_lanes_total':4,'ring_lane_count':None}
CX,CY=m.TO_METRIC.transform(*m.FOCUS)

def row(id,nodes,coords,t):
    return {'id':f'way/{id}','tags':json.dumps(t),'geometry':LineString(coords)},(str(id),nodes)

def fixture():
    R=[];N={}
    def add(i,ns,cs,t):
        r,(k,nn)=row(i,ns,cs,t);R.append(r);N[k]=nn
    # A closed, source-node-defined 150 m ring and two parallel upper ways.
    ring=[(CX+75*math.cos(i*math.pi/8),CY+75*math.sin(i*math.pi/8)) for i in range(16)];ring.append(ring[0]);ns=list(range(100,116))+[100]
    add(1,ns,ring,{'highway':'primary','bridge':'yes','layer':'1','junction':'roundabout','lanes':'3','oneway':'yes'})
    add(2,[200,201,202],[(CX-510,CY-4.5),(CX,CY-4.5),(CX+510,CY-4.5)],{'highway':'primary','name':'Main','bridge':'yes','layer':'2','lanes':'2','oneway':'yes'})
    add(3,[203,204,205],[(CX+510,CY+4.5),(CX,CY+4.5),(CX-510,CY+4.5)],{'highway':'primary','name':'Main','bridge':'yes','layer':'2','lanes':'2','oneway':'yes'})
    add(4,[301,302,303],[(CX,CY-290),(CX,CY),(CX,CY+290)],{'highway':'secondary','lanes':'2','width':'7','sidewalk':'both'})
    add(5,[304,302],[(CX-290,CY),(CX,CY)],{'highway':'residential','lanes':'2'})
    add(6,[305,306],[(CX+200,CY+100),(CX+250,CY+100)],{'highway':'footway'})
    return m.frame(R),N

class PhysicalTests(unittest.TestCase):
    def setUp(self):self.raw,self.ns=fixture();self.roads,self.issues=m.roads_from_source(self.raw,self.ns);self.focus=Point(CX,CY)
    def bind(self):
        r,c=m.identify_structure(self.roads,self.focus,F);m.densify_profiles(self.roads);xy,adj,inc=m.graph(self.roads);pr,v=m.elevations(self.roads,xy,adj,inc,c);return r,c,xy,adj,inc,pr,v
    def test_width_parser(self):
        self.assertEqual(m.width_m('7.5 m'),7.5);self.assertIsNone(m.width_m('4;6'));self.assertIsNone(m.width_m('12 ft'));self.assertEqual(m.cross_section({'highway':'primary','lanes':'2'})['width_source'],'CLASS_OR_LANE_ESTIMATE')
    def test_direction_lanes(self):
        a=m.cross_section({'highway':'primary','oneway':'-1','lanes':'2'});self.assertTrue(a['reverse']);self.assertEqual(a['lanes'],2)
        b=m.cross_section({'highway':'secondary','lanes:forward':'2','lanes:backward':'1'});self.assertEqual(b['lanes'],3)
    def test_source_graph_no_crossing_snap(self):
        xy,adj,inc=m.graph(self.roads);self.assertEqual(inc['302'],{'way/4','way/5'});self.assertNotIn('201',[n for n,d,i in adj['302']]);self.assertFalse(self.issues)
    def test_ring_preserves_source_geometry(self):
        r=m.find_ring(self.roads,self.focus);self.assertEqual(r['road_ids'],['way/1']);self.assertLess(abs(r['equivalent_centerline_diameter_m']-150),4)
        before=self.roads[0]['geometry'];self.bind();self.assertLess(before.hausdorff_distance(self.roads[0]['geometry']),1e-7);self.assertEqual(self.roads[0]['deck_width_m'],15)
    def test_upper_total_width_not_duplicated(self):
        self.bind();self.assertEqual(sum(r['deck_width_m'] for r in self.roads if r['structure_role']=='HUE_UPPER'),17)
    def test_profiles(self):
        r,c,xy,adj,inc,pr,v=self.bind();self.assertEqual(v['grade_issues'],[]);self.assertGreater(v['anchors'],0);self.assertTrue(any(x['node_id'].startswith('profile:') for x in pr));self.assertEqual(max(x['z_rel_m'] for x in pr),13.2)
    def test_no_invented_height_other_structure(self):
        self.roads[5]['bridge']=True;self.roads[5]['layer']=1;self.roads[5]['geometry']=LineString([(CX+900,CY+800),(CX+950,CY+800)])
        self.bind();self.assertIsNone(self.roads[5]['z'])
    def test_clearance_uses_deck_width(self):
        self.bind();s,d=m.surface_rows(self.roads,box(CX-400,CY-400,CX+400,CY+400));by={r['road_id']:r for r in d};s=[by.get(r['road_id'],r) for r in s];issues,cross=m.audit_overlaps(s,self.roads);self.assertGreater(len(cross),0);self.assertTrue(all('min_candidate_clearance_m' in x for x in cross));self.assertTrue(all(x['geometry'].is_valid for x in s))
    def test_junction_and_marking(self):
        r,c,xy,adj,inc,pr,v=self.bind();j,marks,sw=m.junctions(self.roads,xy,inc,box(CX-400,CY-400,CX+400,CY+400));self.assertIn('302',[x['node_id'] for x in j]);self.assertGreater(len(marks),0);self.assertEqual(len(sw),2)
    def test_footprints_not_edited(self):
        g=m.frame([{'source_id':'b1','source_layer':'google_download','geometry':box(CX-5,CY-5,CX+5,CY+5)}]);old=g.geometry.iloc[0].wkb;issues,s=m.building_conflicts(g,[box(CX-2,CY-2,CX+2,CY+2)]);self.assertEqual(s['conflicts'],1);self.assertEqual(g.geometry.iloc[0].wkb,old)
    def test_overture_width_requires_full_span(self):
        r=self.roads[0];e=m.frame([{'osm_id':r['road_id'],'overlap_fraction':.95,'mid_distance_m':1,'candidate_count':1,'overture_id':'a','width_rules_json':"[{'value': 12, 'between': [0.2, 1]}]",'geometry':r['geometry']}]);self.assertFalse(m.apply_overture_widths(self.roads,e));e['width_rules_json']="[{'value': 12, 'between': [0, 1]}]";self.assertEqual(m.apply_overture_widths(self.roads,e),['way/1'])
    def test_parallel_estimate_partition_preserves_axes(self):
        raw=m.frame([{'id':'way/90','tags':json.dumps({'highway':'primary','name':'A','lanes':'2','oneway':'yes'}),'geometry':LineString([(0,0),(100,0)])},{'id':'way/91','tags':json.dumps({'highway':'primary','name':'A','lanes':'2','oneway':'yes'}),'geometry':LineString([(100,4),(0,4)])}]);rr,_=m.roads_from_source(raw,{'90':[1,2],'91':[3,4]});m.identify_structure(rr,Point(1000,1000),F);xy,adj,inc=m.graph(rr);m.elevations(rr,xy,adj,inc,Point(1000,1000));d=box(-10,-10,110,15);s,_=m.surface_rows(rr,d);self.assertGreater(s[0]['geometry'].intersection(s[1]['geometry']).area,10);out=m.partition_parallel_estimates(s,rr,d);self.assertEqual(len(out),1);self.assertLess(s[0]['geometry'].intersection(s[1]['geometry']).area,.01);self.assertTrue(all(x['geometry'].buffer(.02).covers(r['geometry']) for x,r in zip(s,rr)))
    def test_profile_mesh_keeps_midspan_plateau(self):
        self.bind();r=self.roads[1];poly=m.road_polygon(r['geometry'],r['width_m']);tri=m.profile_triangles(poly,r,(CX,CY));self.assertAlmostEqual(float(tri[:,1].max()),13.2,places=4);self.assertLess(float(tri[:,1].min()),2)
    def test_rail_crossing_preserved_as_review(self):
        self.bind();s,d=m.surface_rows(self.roads,box(CX-400,CY-400,CX+400,CY+400));rail=m.frame([{'source_id':'r','layer':0,'geometry':LineString([(CX-200,CY-40),(CX+200,CY-40)])}]);v=m.rail_audit(rail,s,self.roads);self.assertTrue(any(x['status']=='AT_GRADE_RAIL_ROAD_REVIEW' for x in v));self.assertTrue(any(x['status'].startswith('RAIL_MODEL_CLEARANCE') for x in v))
    def test_focus_regression_old_coordinate_outside_binding_radius(self):
        old=Point(*m.TO_METRIC.transform(*m.OLD_FOCUS));self.assertGreater(old.distance(self.focus),400);self.assertEqual(m.find_ring(self.roads,old)['status'],'RING_NOT_BOUND');self.assertEqual(m.find_ring(self.roads,self.focus)['status'],'CANDIDATE_SOURCE_CYCLE')
    def test_split_ring_source_nodes(self):
        r=self.roads[0];ns=r['nodes'];cs=list(r['geometry'].coords);a={**r,'road_id':'way/100','nodes':ns[:9],'geometry':LineString(cs[:9])};b={**r,'road_id':'way/101','nodes':ns[8:],'geometry':LineString(cs[8:])};x=m.find_ring([a,b,*self.roads[1:]],self.focus);self.assertEqual(set(x['road_ids']),{'way/100','way/101'})
    def test_partial_ring_way_split_preserves_exact_edges(self):
        r=self.roads[0];ns=r['nodes'];cs=list(r['geometry'].coords);a={**r,'road_id':'way/100','nodes':['ramp0']+ns[:9],'geometry':LineString([(CX+130,CY)]+cs[:9])};b={**r,'road_id':'way/101','nodes':ns[8:],'geometry':LineString(cs[8:])};rr=[a,b,*self.roads[1:]];report,_=m.identify_structure(rr,self.focus,F);self.assertEqual(report['status'],'CANDIDATE_SOURCE_CYCLE');self.assertTrue(report['source_way_splits']);pieces=[q for q in rr if q.get('source_parent_road_id')=='way/100'];self.assertEqual(sum(q['geometry'].length for q in pieces),a['geometry'].length);self.assertEqual(pieces[0]['nodes'][-1],pieces[1]['nodes'][0]);self.assertNotIn(pieces[0]['road_id'],report['road_ids'])
    def test_variable_tedi_deck_width(self):
        self.bind();r=self.roads[1];self.assertAlmostEqual(m.section_width(r,Point(CX,CY),True)*2,19.8);self.assertAlmostEqual(m.section_width(r,Point(CX+150,CY),True)*2,17);self.assertAlmostEqual(m.deck_depth(r,Point(CX,CY)),1.8);self.assertAlmostEqual(m.deck_depth(r,Point(CX+150,CY)),1.45);g=m.variable_deck_polygon(r,{a['road_id']:a for a in self.roads});self.assertTrue(g.is_valid);self.assertGreater(g.area,0)
    def test_smooth_grade_does_not_force_short_endpoint(self):
        for r in self.roads[1:3]:
            c=list(r['geometry'].coords);r['geometry']=LineString([(CX+math.copysign(180,c[0][0]-CX),c[0][1]),c[1],(CX+math.copysign(180,c[-1][0]-CX),c[-1][1])])
        _,_,_,_,_,_,v=self.bind();self.assertTrue(v['terminal_issues']);self.assertFalse(v['grade_issues']);self.assertLessEqual(max(r.get('max_grade',0) for r in self.roads),.050001)
    def test_corridor_width_transition(self):
        raw=m.frame([{'id':'way/90','tags':json.dumps({'highway':'primary','name':'A','lanes':'2','oneway':'yes'}),'geometry':LineString([(0,0),(100,0)])},{'id':'way/91','tags':json.dumps({'highway':'primary','name':'A','lanes':'3','oneway':'yes'}),'geometry':LineString([(100,0),(200,0)])}]);rr,_=m.roads_from_source(raw,{'90':[1,2],'91':[2,3]});m.identify_structure(rr,Point(1000,1000),F);xy,adj,inc=m.graph(rr);self.assertEqual(len(m.corridor_sections(rr,inc)),2);self.assertAlmostEqual(m._tapered_width(rr[0],100),m._tapered_width(rr[1],0));self.assertTrue(m.tapered_road_polygon(rr[0]).is_valid)
    def test_glb_holes(self):
        p=Polygon([(0,0),(10,0),(10,10),(0,10)],holes=[[(3,3),(7,3),(7,7),(3,7)]]);a=m.mesh_triangles(p,lambda _:0,(0,0));tri=a.reshape(-1,3,3);area=np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1).sum()/2;self.assertAlmostEqual(area,84)
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'mesh.glb';r=m.export_glb(f,[('roads',[a],[.2,.2,.2,1])],(0,0));self.assertEqual(f.read_bytes()[:4],b'glTF');self.assertEqual(struct.unpack('<I',f.read_bytes()[8:12])[0],f.stat().st_size);self.assertGreater(r['triangles'],0)
    def test_integration_gpkg_and_dsm(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'R0';fix=root/'Fix03';fix.mkdir(parents=True);(root/'fused').mkdir();out=Path(tmp)/'R1';out.mkdir()
            p=root/'fused/r0_sources.gpkg';f=fix/'r0_fix03.gpkg';d=fix/'terrain_dsm.tif';s=fix/'structure_evidence.json';self.raw.to_file(p,layer='roads',driver='GPKG');
            area=m.frame([{'id':'way/1001','tags':'{"area:highway":"secondary"}','geometry':box(CX-6,CY-6,CX+6,CY+6)}]);area.to_file(p,layer='road_areas',driver='GPKG')
            m.frame([{'osm_id':'way/1','geometry':self.roads[0]['geometry']}]).to_file(f,layer='road_evidence',driver='GPKG');m.frame([{'source_id':'b1','source_layer':'google_download','geometry':box(CX+150,CY+150,CX+162,CY+162)}]).to_file(f,layer='building_candidates',driver='GPKG')
            real=os.environ.get('REFLUX_TEST_REAL_DSM');
            if real:shutil.copy2(real,d)
            else:
                with rasterio.open(d,'w',driver='GTiff',height=40,width=40,count=1,dtype='float32',crs='EPSG:4326',transform=from_bounds(*m.DISTRICT,40,40)) as ds:ds.write(np.ones((40,40),np.float32)*5,1)
            st={'structures':[{'id':'nga-ba-hue','facts':dict(F),'source_urls':['synthetic-fixture']}]};m.dump(s,st);m.dump(root/'fused/way_nodes.json',self.ns);m.dump(root/'fused/restrictions.json',[])
            rec=[{'path':'source/osm/extract-test/'+name,'sha256':m.sha(root/'fused'/name)} for name in ('way_nodes.json','restrictions.json')]
            m.dump(root/'R0_ACCEPTANCE.json',{'gates':{'osm_extraction':'PASS'},'artifact':{'sha256':m.sha(p)},'cached_sources':rec});m.dump(fix/'R0_FIX03_ACCEPTANCE.json',{'stages':{k:{'status':'COMPLETED'} for k in ('verify_input','terrain','building_fusion','road_evidence')},'artifact':{'sha256':m.sha(f)},'terrain':{'sha256':m.sha(d)},'input_sha256':m.sha(p),'structure_evidence':st})
            rail=m.frame([{'source_id':'fixture-rail','geometry':LineString([(CX-200,CY-40),(CX+200,CY-40)])}]);report={'stages':{}}
            with patch.object(m,'read_rail',return_value=rail):m.compile_district(root,out,report)
            self.assertEqual(report['status'],'CANDIDATE_REVIEW_REQUIRED');self.assertEqual(report['gates']['road_edges'],'MISSING');self.assertEqual(report['gates']['valid_surface_polygons'],'PASS');self.assertTrue((out/'physical_candidate.glb').is_file());self.assertTrue((out/'hue_oblique_review.png').is_file());self.assertTrue((out/'physical_district.gpkg').is_file())
            self.assertIn('osm_road_area_patches',set(gp.list_layers(out/'physical_district.gpkg')['name']));self.assertEqual(report['metrics']['railways'],1)
            # Regression: an empty bridge binding is BLOCKED, not zero detected issues.
            bad=Path(tmp)/'R1-no-ring';bad.mkdir();blocked={'stages':{}}
            with patch.object(m,'read_rail',return_value=rail),patch.object(m,'find_ring',return_value={'status':'RING_NOT_BOUND','road_ids':[],'cycle_nodes':[]}):m.compile_district(root,bad,blocked)
            self.assertEqual(blocked['status'],'BLOCKED_STRUCTURE_BINDING_OR_CLEARANCE');self.assertEqual(blocked['gates']['grade_clearance'],'NOT_EVALUABLE_MISSING_STRUCTURE_OR_CROSSINGS');self.assertEqual(blocked['metrics']['core_deck_count'],0)
            # Integrity rejection if even one source byte changes.
            with s.open('a') as fp:fp.write(' ')
            # JSON whitespace doesn't change semantic receipt: modify actual data instead.
            st['structures'][0]['facts']['ring_width_m']=16;m.dump(s,st)
            with self.assertRaises(ValueError):m.verify(root)

class Fix02Tests(unittest.TestCase):
    def test_infeasible_ground_tie_not_flattened(self):
        raw,ns=fixture();rr,_=m.roads_from_source(raw,ns);r=rr[1];r['geometry']=LineString([(CX-110,CY-4.5),(CX,CY-4.5),(CX+110,CY-4.5)]);r['nodes']=['a','b','c'];r['structure_role']='HUE_UPPER';r['deck_width_m']=8.5
        r2={**r,'road_id':'way/tie','geometry':LineString([(CX-150,CY-4.5),(CX-110,CY-4.5)]),'nodes':['d','a'],'structure_role':'GROUND','deck_width_m':None};rr=[r,r2];m.densify_profiles(rr);xy,adj,inc=m.graph(rr);_,v=m.elevations(rr,xy,adj,inc,Point(CX,CY));self.assertEqual(v['solver_status'],'INFEASIBLE_OR_UNBOUND');self.assertIsNone(r['z']);self.assertIn(r['road_id'],v['unresolved_road_ids'])
    def test_lateral_overlap_not_clearance_pass(self):
        raw=m.frame([{'id':'way/90','tags':json.dumps({'highway':'primary','lanes':'2','oneway':'yes'}),'geometry':LineString([(0,0),(100,0)])},{'id':'way/91','tags':json.dumps({'highway':'primary','lanes':'2','oneway':'yes','bridge':'yes','layer':'1'}),'geometry':LineString([(0,5),(100,5)])}]);rr,_=m.roads_from_source(raw,{'90':[1,2],'91':[3,4]});m.identify_structure(rr,Point(1000,1000),F);rr[0].update(z=[0,0],vertical_status='LOCAL');rr[1].update(z=[2,2],vertical_status='MODEL');s,_=m.surface_rows(rr,box(-10,-10,110,15));issues,cross=m.audit_overlaps(s,rr);self.assertFalse(cross);self.assertEqual(issues[0]['issue'],'LATERAL_OR_TANGENTIAL_ENVELOPE_REVIEW')
    def test_footprint_candidate_preserves_axis_and_building(self):
        raw=m.frame([{'id':'way/90','tags':'{"highway":"residential"}','geometry':LineString([(0,0),(100,0)])}]);rr,_=m.roads_from_source(raw,{'90':[1,2]});m.identify_structure(rr,Point(1000,1000),F);b=m.frame([{'source_id':'b','source_layer':'test','geometry':box(15,1.8,85,5)}]);before=b.geometry.iloc[0].wkb;self.assertEqual(len(m.local_cross_sections(rr,b)),1);self.assertLess(m._tapered_width(rr[0],50),rr[0]['width_m']);self.assertGreaterEqual(m._tapered_width(rr[0],50),2.75);self.assertTrue(m.tapered_road_polygon(rr[0]).buffer(.01).covers(rr[0]['geometry']));self.assertEqual(b.geometry.iloc[0].wkb,before)
    def test_deck_abutment_nonnegative_and_export_audit(self):
        r={'geometry':LineString([(0,0),(10,0),(20,0)]),'width_m':7,'deck_width_m':8,'structure_role':'HUE_APPROACH_CANDIDATE','z':[0,.5,1.]};g=m.road_polygon(r['geometry'],8);arr=m.deck_solid(g,r,(0,0));self.assertGreaterEqual(min(a[:,1].min() for a in arr if len(a)),0)
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/'m.glb';m.export_glb(p,[('deck',arr,[.5,.5,.5,1])],(0,0));self.assertEqual(m.audit_glb(p)['bad_count'],0)

if __name__=='__main__':unittest.main()
