import unittest, tempfile,xml.etree.ElementTree as ET
from pathlib import Path
import numpy as np
from maps.compiler.common import norm,match,fields
from maps.compiler.extract import select,export_osm
from maps.compiler.geometry import build,FWD,INV,derivative,hermite,horizontal_segment,check_crossings
from maps.compiler.native import graph,route_pool,allowed
from maps.compiler.surfaces import ribbon
from maps.compiler.event_engine import EventEngine
import random
class TestCompiler(unittest.TestCase):
    def test_names(self):
        self.assertTrue(match({'name':'Đường Hoàng Văn Thụ'},'Hoàng Văn Thụ'))
        self.assertEqual(norm('Điện Biên Phủ'),'dien bien phu')
    def test_hierarchy(self):
        reg={'roads':['Hoàng Văn Thụ']}
        self.assertTrue(select({'highway':'primary_link','lanes':'1'},reg))
        self.assertTrue(select({'highway':'residential','name':'Hoàng Văn Thụ'},reg))
        self.assertFalse(select({'highway':'service','name':'Hẻm'},reg))
        self.assertFalse(select({'highway':'tertiary','name':'A','oneway':'yes','lanes':'1'},reg))
        self.assertFalse(select({'highway':'primary','access':'private'},reg))
    def test_protobuf(self):
        self.assertEqual(dict(fields(b'\x08\xac\x02\x12\x03abc')),{1:300,2:b'abc'})
        with self.assertRaises(ValueError):list(fields(b'\x12\x03a'))
    def test_c1_vertical(self):
        L=180;u=np.linspace(0,L,1000)
        z=hermite(0,6.5,0,0,L,u);d=derivative(0,6.5,0,0,L,u)
        self.assertAlmostEqual(z[0],0);self.assertAlmostEqual(z[-1],6.5);self.assertAlmostEqual(d[0],0);self.assertAlmostEqual(d[-1],0);self.assertLess(max(abs(d)),.065)
    def test_horizontal_bound(self):
        a=np.array([0.,0.]);b=np.array([20.,0.]);u=np.linspace(0,20,21)
        p=horizontal_segment(a,b,np.array([1.,1.]),np.array([1.,-1.]),u)
        self.assertTrue(np.allclose(p[0],a));self.assertTrue(np.allclose(p[-1],b));self.assertLessEqual(max(abs(p[:,1])),.751)
    def test_global_grade_and_shared_endpoints(self):
        x,y=FWD.transform(108.18,16.06)
        # ground approaches, two ramp chains, plateau deck, source IDs retained.
        pts=[0,50,100,150,200,250,300,350,400,450,500,550,600]
        nodes={}
        for i,a in enumerate(pts,1):
            lon,lat=INV.transform(x+a,y);nodes[str(i)]={'lon':lon,'lat':lat,'tags':{}}
        def way(id,ids,t):
            return {'id':id,'nodes':[(i,nodes[str(i)]['lon'],nodes[str(i)]['lat']) for i in ids],'tags':t}
        ways=[way(1,[1,2],{'highway':'primary'}),way(2,[2,3,4,5],{'highway':'primary_link','layer':'1'}),way(3,[5,6,7,8,9],{'highway':'primary','bridge':'yes','layer':'1'}),way(4,[9,10,11,12],{'highway':'primary_link','layer':'1'}),way(5,[12,13],{'highway':'primary'})]
        z,s,r=build({'nodes':nodes,'ways':ways})
        self.assertLessEqual(r['max_grade'],.067)
        self.assertGreater(z[7],6)
        self.assertEqual(s[2][-1],s[3][0])
        self.assertEqual(s[3][-1],s[4][0])
        self.assertGreater(r['structure_anchor_count'],0)
    def test_crossing_gate(self):
        def way(i,lv):return {'id':i,'tags':{'highway':'primary','layer':str(lv)},'nodes':[(i*10,0,0),(i*10+1,0,0)]}
        a=way(1,0);b=way(2,1)
        s={1:[(10,108.18,16.06,0),(11,108.184,16.06,0)],2:[(20,108.182,16.058,6.5),(21,108.182,16.062,6.5)]}
        r=check_crossings({'ways':[a,b]},s);self.assertEqual(r['count'],1);self.assertFalse(r['failures'])
        s[2]=[(20,108.182,16.058,1),(21,108.182,16.062,1)]
        self.assertTrue(check_crossings({'ways':[a,b]},s)['failures'])
    def test_ribbon(self):
        a=ET.Element('lane',index='0',shape='0,0,0 100,0,0',width='3.5')
        b=ET.Element('lane',index='1',shape='0,3.5,0 100,3.5,0',width='3.5')
        tris,paths=ribbon([a,b])
        area=sum(abs(np.cross(t[1]-t[0],t[2]-t[0])[2])/2 for t in tris)
        self.assertAlmostEqual(area,700,places=4)
    def test_class_graph(self):
        root=ET.fromstring('<net><edge id="a"><lane index="0" length="100" allow="passenger"/></edge><edge id="b"><lane index="0" length="100" allow="passenger motorcycle"/></edge><connection from="a" to="b" fromLane="0" toLane="0"/></net>')
        g,_=graph(root,'passenger');self.assertTrue(g.has_edge('a','b'))
        g,_=graph(root,'motorcycle');self.assertFalse(g.has_edge('a','b'))
    def test_event_readback(self):
        class L:
            s=15.
            def getMaxSpeed(self,i):return self.s
            def getAllowed(self,i):return []
            def getDisallowed(self,i):return []
            def setMaxSpeed(self,i,s):self.s=s
        class C:lane=L()
        e=EventEngine(C(),{'case':'urban','start_s':5,'end_s':15,'actions':[{'lane_id':'a','kind':'speed_cap','speed_mps':5}]},'event')
        e.advance(0);e.advance(5);self.assertEqual(e.phase,'ACTIVE');self.assertEqual(C.lane.s,5)
        e.advance(15);self.assertEqual(e.phase,'RESTORED');self.assertEqual(C.lane.s,15)

    def test_m01_structure_identification(self):
        from maps.compiler.corrections import hue
        import math
        lon,lat=108.18,16.06
        nodes={}
        for i in range(12):
            a=2*math.pi*i/12
            nodes[str(i+1)]={'lon':lon+.00065*math.cos(a),'lat':lat+.00065*math.sin(a),'tags':{}}
        for i,(x,y) in enumerate([(-.002,0),(.002,0),(0,-.002),(0,.002),(-.002,.00005),(.002,.00005)],13):
            nodes[str(i)]={'lon':lon+x,'lat':lat+y,'tags':{}}
        def way(i,refs,t):
            return {'id':i,'nodes':[(r,nodes[str(r)]['lon'],nodes[str(r)]['lat']) for r in refs],'tags':t}
        ways=[way(1,list(range(1,13))+[1],{'highway':'primary','layer':'1','junction':'roundabout','name':'Ngã ba Huế','lanes':'2'}),
              way(2,[13,14],{'highway':'primary','layer':'2','bridge':'yes','oneway':'yes'}),
              way(3,[18,17],{'highway':'primary','layer':'2','bridge':'yes','oneway':'yes'})]
        ways.extend(way(4+j,[r,n],{'highway':'primary_link','layer':'1'}) for j,(r,n) in enumerate([(13,7),(14,1),(15,10),(16,4)]))
        data={'nodes':nodes,'ways':ways}
        report=hue(data)
        self.assertEqual(report['ring_ways'],[1])
        self.assertEqual(ways[0]['tags']['lanes'],'4')
        self.assertEqual(ways[0]['tags']['width'],'15.0')
        self.assertEqual(len(report['flyover_ways']),2)
        self.assertEqual(len(report['ramps']),4)
    def test_package_hash_gate(self):
        from maps.compiler.packages import verify
        from maps.compiler.common import write,sha,EXPECTED_MD5,REV,REGIONS
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)/'m01';folder.mkdir()
            files=['network.net.xml','scenario.json','simulation.sumocfg','demand.rou.xml','canonical.json','road_surfaces.json','event_metadata.json']
            for name in files:(folder/name).write_text(name)
            m={'schema_version':2,'key':'m01','map_id':REGIONS['m01']['id'],'revision':REV,'source':{'md5':EXPECTED_MD5,'replication':4992},'files':{n:sha(folder/n) for n in files}}
            write(folder/'manifest.json',m)
            self.assertEqual(verify(folder)['key'],'m01')
            (folder/'network.net.xml').write_text('changed')
            with self.assertRaises(ValueError):verify(folder)


    @staticmethod
    def _source(coords,specs):
        x,y=FWD.transform(108.18,16.06)
        nodes={}
        for i,(a,b) in enumerate(coords,1):
            lon,lat=INV.transform(x+a,y+b)
            nodes[str(i)]={'lon':lon,'lat':lat,'tags':{}}
        ways=[]
        for wid,refs,tags in specs:
            ways.append({'id':wid,'nodes':[(i,nodes[str(i)]['lon'],nodes[str(i)]['lat']) for i in refs],'tags':tags})
        return {'nodes':nodes,'ways':ways}
    def test_short_transition_between_nominal_decks(self):
        # Regression: original solver locks the inner nodes to 6.5 and 13
        # metres; transition too short for 3.9% secant cap -> HiGHS infeasible.
        data=self._source([(v,0) for v in [0,10,20,30,40,45,55,65,75,85]],[
            (1,[1,2,3,4,5],{'highway':'primary','layer':'1','bridge':'yes'}),
            (2,[5,6],{'highway':'primary_link','layer':'2'}),
            (3,[6,7,8,9,10],{'highway':'primary','layer':'2','bridge':'yes'})])
        z,shapes,report=build(data)
        self.assertEqual(report['hard_nominal_anchor_count'],0)
        self.assertLessEqual(report['max_grade'],.065001)
        self.assertGreater(z[8],z[3])
        self.assertEqual(shapes[1][-1],shapes[2][0])
        self.assertEqual(shapes[2][-1],shapes[3][0])
    def test_actual_crossing_is_hard_constraint(self):
        data=self._source([(-100,0),(0,0),(100,0),(0,-100),(0,-10),(0,10),(0,100)],[
            (1,[1,2,3],{'highway':'primary'}),
            (2,[4,5,6,7],{'highway':'primary','bridge':'yes','layer':'1'})])
        z,shapes,report=build(data)
        self.assertEqual(report['crossings']['count'],1)
        self.assertGreaterEqual(report['crossings']['minimum_m'],4.249)
        self.assertFalse(check_crossings(data,shapes)['failures'])
    def test_ring_is_level_and_clearance_retained(self):
        data=self._source([(-50,-50),(50,-50),(50,50),(-50,50),(-100,0),(100,0),(0,-100),(0,100)],[
            (1,[1,2,3,4,1],{'highway':'primary','layer':'1','junction':'roundabout'}),
            (2,[5,6],{'highway':'primary'}),
            (3,[7,8],{'highway':'primary','layer':'2','bridge':'yes'})])
        data['structures']={'ring_nodes':[1,2,3,4]}
        z,shapes,report=build(data)
        self.assertLess(max(z[i] for i in (1,2,3,4))-min(z[i] for i in (1,2,3,4)),1e-6)
        self.assertGreaterEqual(report['crossings']['count'],3)
        self.assertGreaterEqual(report['crossings']['minimum_m'],4.249)
    def test_duplicate_coordinates_not_inconsistent_heights(self):
        data=self._source([(0,0),(10,0),(10,0),(20,0)],[
            (1,[1,2,3,4],{'highway':'primary'})])
        z,shapes,report=build(data)
        self.assertAlmostEqual(z[2],z[3])


    def test_resume_processes_every_map_even_on_failure(self):
        from maps.compiler import build as runner
        from maps.compiler.common import REGIONS,write,read
        from unittest.mock import patch
        import sys
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)
            source={'md5':'fixture'}
            extraction={}
            for key,region in REGIONS.items():
                extraction[key]={'selected_ways':1}
                write(out/key/'source.json',{'map':key,'map_id':region['id'],'nodes':{'1':{'lon':0,'lat':0},'2':{'lon':1,'lat':1}},'ways':[{'nodes':[[1,0,0],[2,1,1]]}],'report':extraction[key]})
            write(out/'ACCEPTANCE.json',{'status':'FAIL','source':source,'extraction':extraction,'maps':{}})
            with patch.object(sys,'argv',['build','--pbf','fixture','--out',str(out),'--resume']),patch.object(runner,'verify_pbf',return_value=source),patch.object(runner,'sumo_home',return_value=None),patch.object(runner,'extract',side_effect=AssertionError('unexpected extraction')),patch.object(runner,'hue',return_value={}),patch.object(runner,'geometry',side_effect=ValueError('fixture fail')) as geom:
                with self.assertRaises(SystemExit) as cm:runner.main()
                self.assertEqual(cm.exception.code,1);self.assertEqual(geom.call_count,4)
            actual=read(out/'ACCEPTANCE.json')
            self.assertEqual(set(actual['maps']),set(REGIONS));self.assertTrue(actual['resumed_extraction'])
            self.assertEqual(actual['status'],'FAIL')
            self.assertFalse(actual['gates']['all_four_native'])
            self.assertTrue(all(x['stage']=='geometry' for x in actual['maps'].values()))

    def test_prepared_geometry_integrity(self):
        from maps.compiler.build import use_prepared
        from maps.compiler.common import sha,write
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);folder=root/'target';folder.mkdir()
            package=root/'prepared'/'m01';package.mkdir(parents=True)
            (folder/'source.json').write_text('actual source')
            write(package/'corrections.json',{'structure':None,'vertical':{'max_grade':.065}})
            for name in ('roads.osm','canonical.json'):(package/name).write_text(name)
            write(package/'receipt.json',{'status':'GEOMETRY_EXPORT_PASS','map':'m01','source_sha256':sha(folder/'source.json'),'pbf_sha256':'test','files':{n:sha(package/n) for n in ('roads.osm','canonical.json','corrections.json')}})
            self.assertEqual(use_prepared(folder,'m01',{'sha256':'test'},root/'prepared')[1],{'max_grade':.065})
            (package/'roads.osm').write_text('tampered')
            with self.assertRaises(ValueError):use_prepared(folder,'m01',{'sha256':'test'},root/'prepared')
            (folder/'source.json').write_text('different')
            with self.assertRaises(ValueError):use_prepared(folder,'m01',{'sha256':'test'},root/'prepared')

    def test_mixed_native_shape(self):
        from maps.compiler.surfaces import shape
        a=shape('0,0 10,0,1.5 20,0 30,0,3 40,0')
        self.assertEqual(a.shape,(5,3))
        self.assertEqual(a[:,2].tolist(),[0,1.5,0,3,0])
        self.assertEqual(shape('0,0 1,1',6.5)[:,2].tolist(),[6.5,6.5])
        self.assertEqual(shape('0,0 1,1,6.5',6.5)[:,2].tolist(),[0,6.5])
        with self.assertRaises(ValueError):shape('0,0,0,1')

    def test_mixed_carriageway(self):
        from maps.compiler.surfaces import ribbon
        a=ET.Element('lane',index='0',shape='0,0 50,0,2 100,0',width='3.5')
        b=ET.Element('lane',index='1',shape='0,3.5 50,3.5,2 100,3.5',width='3.5')
        tris,paths=ribbon([a,b])
        self.assertTrue(tris)
        self.assertAlmostEqual(sum(abs(np.cross(t[1]-t[0],t[2]-t[0])[2])/2 for t in tris),700,places=4)

    def test_event_candidate_must_have_route(self):
        from maps.compiler.native import graph,choose_event
        root=ET.Element('net')
        # Longest named edge is isolated; the shorter edge is connected.
        for id,length in [('1',1500),('2',90),('3',100),('4',100),('5',100)]:
            edge=ET.SubElement(root,'edge',id=id,name='Main' if id in ('1','2') else 'Other')
            ET.SubElement(edge,'lane',id=id+'_0',index='0',length=str(length),speed='15')
        for a,b in [('3','2'),('2','4'),('4','5'),('5','3')]:
            ET.SubElement(root,'connection',{'from':a,'to':b,'fromLane':'0','toLane':'0'})
        G,E=graph(root,'passenger');source={'ways':[{'id':1,'tags':{'name':'Main'}},{'id':2,'tags':{'name':'Main'}}]}
        edge,lane,act,focus,target=choose_event(root,'urban',['Main'],source,{'passenger':(G,E)},{'passenger':[('3','2','4','5')]})
        self.assertEqual(target['target_edge'],'2')
        self.assertTrue(all('2' in p for p in focus['passenger']))

    def test_through_route_no_tree_overlap(self):
        import networkx as nx
        from maps.compiler.native import through_routes
        g=nx.DiGraph()
        for i in range(5):g.add_node(str(i),length=100)
        for a,b in [('0','1'),('1','2'),('2','0'),('2','3'),('3','4')]:g.add_edge(a,b,weight=100)
        paths=through_routes(g,'2')
        self.assertTrue(paths)
        self.assertTrue(all('2' in p and len(set(p))==len(p) and all(g.has_edge(a,b) for a,b in zip(p,p[1:])) for p in paths))

    def test_native_via_rights(self):
        from maps.compiler.native import graph
        root=ET.fromstring('<net><edge id="a"><lane id="a_0" index="0" length="100"/></edge><edge id="b"><lane id="b_0" index="0" length="100"/></edge><edge id=":i" function="internal"><lane id=":i_0" index="0" length="1" disallow="truck"/></edge><connection from="a" to="b" fromLane="0" toLane="0" via=":i_0"/></net>')
        self.assertTrue(graph(root,'passenger')[0].has_edge('a','b'))
        self.assertFalse(graph(root,'truck')[0].has_edge('a','b'))
        self.assertFalse(graph(root,'passenger',blocked=['a_0'])[0].has_edge('a','b'))

    def test_reuse_native_without_recompile(self):
        from maps.compiler.build import native_network
        from maps.compiler.common import sha
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as td:
            folder=Path(td)
            (folder/'roads.osm').write_text('<osm/>')
            (folder/'network.net.xml').write_text('<!-- Eclipse SUMO netconvert 1.28.0 <osm-files value="roads.osm"/> --><net><location/><edge id="a"/></net>')
            (folder/'netconvert.log').write_text("Success.\n")
            previous={'compiler_version':'grade-v3-real','maps':{'m01':{'stage':'demand'}}}
            with patch('maps.compiler.build.compile_native',side_effect=AssertionError('unexpected NetConvert')):
                root,report=native_network(folder,None,previous,'m01',sha(folder/'roads.osm'))
                self.assertEqual(report['origin'],'reused_previous_import')
                self.assertTrue((folder/'native_import.json').is_file())
                root,report=native_network(folder,None,None,'m01',sha(folder/'roads.osm'))
                self.assertEqual(report['origin'],'reused_previous_import')

if __name__=='__main__':unittest.main()
