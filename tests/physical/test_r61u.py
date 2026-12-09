import unittest
import numpy as np
from shapely.geometry import LineString,box
from maps.physical import r61u as u


def p(k,xy,nodes,role='GROUND',width=6,oneway=False):
    a=np.asarray(xy,float);s=np.r_[0,np.cumsum(np.linalg.norm(np.diff(a,axis=0),axis=1))]
    return dict(id=k,source_xy=xy,axis_xy=xy,nodes=nodes,station_m=s.tolist(),z_m=[0]*len(s),width_m=width,role=role,tags={'highway':'residential'},oneway=oneway)

def lane(xy,ids=('1','2'),width=3.2):
    return dict(lane_id='1_0',edge_id='1',vehicle=True,internal=False,allow=['passenger'],disallow=[],ids=list(ids),length_m=LineString(xy).length,width_m=width,points=np.asarray(xy,float),index=0)

class Tests(unittest.TestCase):
    def test_source_chain(self):
        ps={'way/1':p('way/1',[[0,0],[20,0]],['a','b']), 'way/2':p('way/2',[[20,0],[40,0]],['b','c'])}
        r=u.SourceMatcher(ps).match(lane([[2,-1],[38,-1]]),2.1)
        self.assertIsNotNone(r);self.assertEqual(r['road_chain'],['way/1','way/2']);self.assertEqual(r['xyz_utm49n'][0][:2],[2.,-1.]);self.assertEqual(r['xyz_utm49n'][-1][:2],[38.,-1.])
    def test_no_xy_only_connection(self):
        ps={'way/1':p('way/1',[[0,0],[20,0]],['a','b']), 'way/2':p('way/2',[[20,0],[40,0]],['x','c'])}
        self.assertIsNone(u.SourceMatcher(ps).match(lane([[2,-1],[38,-1]]),2.1))
    def test_oneway_reverse(self):
        ps={'way/1':p('way/1',[[0,0],[40,0]],['a','b'],oneway=True)};ps['way/1']['tags']['oneway']='yes'
        self.assertIsNone(u.SourceMatcher(ps).match(lane([[38,0],[2,0]],('1',)),2.1))
    def test_no_spatial_guess(self):
        ps={'way/1':p('way/1',[[0,0],[40,0]],['a','b'])}
        self.assertIsNone(u.SourceMatcher(ps).match(lane([[2,0],[38,0]],('9',)),2.1))
    def test_width_bounds(self):
        ps={'way/1':p('way/1',[[0,0],[40,0]],['a','b'],width=5.5)};m=u.SourceMatcher(ps)
        self.assertIsNotNone(m.match(lane([[2,-1.6],[38,-1.6]],('1',)),2.1));self.assertIsNone(m.match(lane([[2,-1.6],[38,-1.6]],('1',)),3.2))
    def test_vehicle_width_not_lane_width(self):
        l=lane([[0,0],[10,0]]);self.assertAlmostEqual(u.envelope_width(l,{'passenger':1.8}),2.1)
        l['allow']=[];self.assertEqual(u.envelope_width(l,{'passenger':1.8}),3.2)
        l['allow']=['passenger'];self.assertIsNone(u.envelope_width(l,{'passenger':3.1}))
    def test_connector_preserves_shape_and_endpoints(self):
        a=np.array([[0,0,2],[10,0,2]]);b=np.array([[20,0,2],[30,0,2]])
        r=u.blend_connector([np.array([[11,0],[15,1],[19,0]])],a[-1],b[0]);self.assertIsNotNone(r);self.assertTrue(np.allclose(r[0][0],a[-1]));self.assertTrue(np.allclose(r[-1][-1],b[0]));self.assertGreater(r[0][1,1],0)
        self.assertIsNone(u.blend_connector([np.array([[50,0],[60,0]])],a[-1],b[0]))
    def test_ledger_missing_road_blocks(self):
        rows=[dict(id='way/1',geometry=LineString([[0,0],[10,0]]),tags={'highway':'residential'}),dict(id='way/2',geometry=LineString([[0,2],[10,2]]),tags={'highway':'footway'})]
        result=u.conservation(rows,{'way/1':p('way/1',[[0,0],[10,0]],['a','b'])},box(-1,-1,11,3),{'1':['a','b'],'2':['c','d']})
        self.assertEqual(result['counts']['MISSING_PHYSICAL_ROAD'],1);self.assertFalse(result['pass'])
    def test_ledger_geometry_regression(self):
        rows=[dict(id='way/1',geometry=LineString([[0,0],[10,0]]),tags={'highway':'residential'})];res=u.conservation(rows,{'way/1':p('way/1',[[0,0],[10,2]],['a','b'])},box(-1,-1,11,3),{'1':['a','b']});self.assertFalse(res['pass'])
    def test_acceptance_not_hardcoded(self):
        self.assertEqual(u.acceptance({'source':True,'route':True,'structure':True}),('R61U_PASS',0));self.assertEqual(u.acceptance({'source':True,'route':False}),('R61U_BLOCKED',2));self.assertEqual(u.acceptance({}),('R61U_BLOCKED',2))
if __name__=='__main__':unittest.main()

class IntegrationTests(unittest.TestCase):
    def test_fleet_not_assumed_complete(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as d:
            f=Path(d)/'r.rou.xml';f.write_text('<routes><vType id="car" vClass="passenger" width="1.8"/><route id="r" edges="1 2"/><vehicle id="v" type="car" route="r"/></routes>')
            widths,complete,routes,dyn=u.scenario_fleet([f]);self.assertTrue(complete);self.assertEqual(routes,[('1','2')]);self.assertEqual(dyn,0)
            l=lane([[0,0],[10,0]]);l['allow']=[];self.assertAlmostEqual(u.scenario_envelope(l,widths,complete),2.1);self.assertEqual(u.scenario_envelope(l,widths,False),3.2)
            f.write_text('<routes><vehicle id="v" type="unknown"/></routes>');self.assertFalse(u.scenario_fleet([f])[1])
    def test_restriction_at_shared_node(self):
        ps={'way/1':p('way/1',[[0,0],[10,0]],['a','b']),'way/2':p('way/2',[[10,0],[20,0]],['b','c'])};m=u.SourceMatcher(ps);a=dict(road_id='way/1',xyz_utm49n=[[0,0,0],[9,0,0]]);z=dict(road_id='way/2',xyz_utm49n=[[11,0,0],[20,0,0]])
        r={'tags':{'restriction':'no_straight_on'},'members':[{'type':'w','role':'from','ref':'1'},{'type':'w','role':'to','ref':'2'},{'type':'n','role':'via','ref':'b'}]};self.assertFalse(u.source_connection(m,a,z,u.restriction_index([r])));r['members'][-1]['ref']='other';self.assertTrue(u.source_connection(m,a,z,u.restriction_index([r])))
    def test_no_partial_chain(self):
        lanes={'a':{'internal':False},'b':{'internal':False},'x':{'internal':True},'y':{'internal':True}}
        c={'from_lane':'a','to_lane':'b','via':'x'};self.assertIsNone(u.via_chain(c,lanes,{}));self.assertEqual(u.via_chain(c,lanes,{'x':[{'to_lane':'b','via':'y'}],'y':[{'to_lane':'b'}]}),['x','y'])
    def test_missing_scope_is_not_measured_pass(self):
        self.assertEqual(u.acceptance({'source':True},['tunnel mesh not verified']),('R61U_INCOMPLETE_SCOPE',2))
