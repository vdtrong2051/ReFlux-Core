import json
import unittest
from pathlib import Path
import numpy as np
from shapely.geometry import Polygon,Point
from shapely import union_all
from maps.road_model.junction_patch import JunctionPatch
from maps.native_compiler.scenario_remap import Remapper,policy_search,geometry_sample,projected_geometry_station
import xml.etree.ElementTree as ET


class JunctionHeightFieldTests(unittest.TestCase):
    def test_cached_graded_ports_produce_finite_continuous_partition(self):
        fixture=json.loads((Path(__file__).parents[1]/'fixtures/graded_junction_ports.json').read_text(encoding='utf8'))
        for row in fixture['cases']:
            with self.subTest(junction=row['junction']):
                ports=np.array(row['ports'])
                patch=JunctionPatch(ports,[(np.array(l['shape_xyz_m']),l['width_m']) for l in row['lanes']])
                np.testing.assert_allclose(patch.height(ports[:,:2]),ports[:,2],atol=1e-6)
                self.assertTrue(np.isfinite(patch.planes).all())
                self.assertLessEqual(patch.max_gradient,.20)
                tris=list(patch.triangles());polys=[Polygon(np.asarray(t)[:,:2]) for t in tris]
                total=sum(p.area for p in polys);merged=union_all(polys)
                self.assertAlmostEqual(total,merged.area,places=6)
                self.assertAlmostEqual(merged.area,patch.domain.area,places=6)

    def test_nonplanar_closed_sweep_preserves_semantic_hole(self):
        t=np.linspace(0.,2*np.pi,129);p=np.c_[10*np.cos(t),10*np.sin(t),.5*np.cos(t)]
        patch=JunctionPatch(p[::32],[(p,3.2)])
        self.assertFalse(patch.domain.covers(Point(0,0)))
        for tri in patch.triangles():
            self.assertFalse(Polygon(np.asarray(tri)[:,:2]).contains(Point(0,0)))

    def test_conflicting_shared_port_heights_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'shared junction port'):
            JunctionPatch([[0,0,0],[0,0,1]],[(np.array([[0,0,0],[1,0,0]]),3.2)])


class NativeScenarioRemapTests(unittest.TestCase):
    def test_route_search_keeps_restriction_history_and_uses_legal_detour(self):
        graph={'a':{'v'},'v':{'w'},'w':{'b','x'},'x':{'b'},'b':set()}
        policy={'rules':[{'id':'r','classes':['passenger'],'from_edges':['a'],'via_edge_groups':[['v','w']],'to_edges':['b']}]}
        self.assertEqual(policy_search(graph,policy,'passenger','a','b'),['a','v','w','x','b'])
        self.assertEqual(policy_search(graph,policy,'passenger','v','b'),['v','w','b'])

    def test_geometry_station_is_independent_of_logical_sumo_length(self):
        lane=ET.Element('lane',shape='0,0,0 3,0,4',length='100')
        np.testing.assert_allclose(geometry_sample(lane,2.5),[1.5,0.,2.])
        self.assertAlmostEqual(projected_geometry_station(lane,[1.5,0.]),2.5)

    def test_numeric_departure_maps_to_class_admitted_lane_at_source_station(self):
        from maps.native_compiler.native import read_net
        from pyproj import Transformer
        def network(new):
            root=ET.Element('net');ET.SubElement(root,'location',projParameter='EPSG:32649',netOffset='0,0')
            for eid,a,b,x in [('10','1','2',500000),('20','2','3',500100)]:
                edge=ET.SubElement(root,'edge',id=eid,**{'from':a,'to':b})
                if new and eid=='10':ET.SubElement(edge,'lane',id='10_0',index='0',shape=f'{x},1770000,0 {x+100},1770000,0',length='100',allow='bicycle')
                index='1' if new and eid=='10' else '0'
                ET.SubElement(edge,'lane',id=eid+'_'+index,index=index,shape=f'{x},1770000,0 {x+100},1770000,0',length='100',allow='passenger')
            ET.SubElement(root,'connection',**{'from':'10','to':'20','fromLane':'1' if new else '0','toLane':'0'})
            return read_net(root)
        old,new=network(False),network(True);project=Transformer.from_crs(32649,4326,always_xy=True)
        nodes={str(i):dict(zip(('lon','lat'),project.transform(499900+100*i,1770000))) for i in (1,2,3)}
        canonical={'nodes':nodes,'ways':[{'id':'10','nodes':['1','2'],'tags':{}},{'id':'20','nodes':['2','3'],'tags':{}}]}
        ledger={'nodes':{str(i):{'source':str(i)} for i in (1,2,3)},'way_nodes':{'10':['1','2'],'20':['2','3']}}
        mapper=Remapper(old,new,canonical,ledger,{'rules':[]});vehicle=ET.Element('vehicle',id='S00001',type='car',depart='0',departLane='0',departPos='26.24')
        route,proof=mapper.vehicle_placement(vehicle,['10','20'],['10','20'],'passenger')
        self.assertEqual(route,['10','20']);self.assertEqual(vehicle.get('departLane'),'1')
        self.assertAlmostEqual(float(vehicle.get('departPos')),26.24,places=3)
        self.assertEqual(vehicle.get('depart'),'0');self.assertEqual(vehicle.get('type'),'car')
        self.assertEqual(proof[0]['source_lane_id'],'10_0');self.assertEqual(proof[0]['target_lane_id'],'10_1')
