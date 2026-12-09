import unittest
from maps.physical import r61u_section as s

class TestSection(unittest.TestCase):
    def test_shift_symmetric(self):
        rows=[s.Section('a',[0,20],[-1.6,-1.6],2.8,False),s.Section('b',[0,20],[1.6,1.6],2.8,False)]
        shifts=s.solve_section(6,rows)
        self.assertIsNotNone(shifts)
        self.assertLessEqual(abs(-1.6+shifts['a'])+1.4,3.000001)
        self.assertGreaterEqual(3.2+shifts['b']-shifts['a'],2.8-1e-6)
    def test_infeasible_shared_narrow(self):
        self.assertIsNone(s.solve_section(2.7,[s.Section('a',[0,20],[-1,-1],2.8,False),s.Section('b',[0,20],[1,1],2.8,False)]))
    def test_lock(self):
        self.assertIsNone(s.solve_section(5.6,[s.Section('a',[0,20],[-1.6,-1.6],2.8,True),s.Section('b',[0,20],[1.6,1.6],2.8,False)]))
    def test_disjoint_segments(self):
        shifts=s.solve_section(3.2,[s.Section('a',[0,10],[0,0],2.8,False),s.Section('b',[11,20],[0,0],2.8,False)])
        self.assertIsNotNone(shifts)
    def test_ambiguous_order(self):
        self.assertIsNone(s.solve_section(6,[s.Section('a',[0,20],[-1,1],2.8,False),s.Section('b',[0,20],[1,-1],2.8,False)]))
    def test_class_permissions(self):
        self.assertFalse(s.allowed({'allow':['passenger'],'disallow':[]},'bus'))
        self.assertFalse(s.allowed({'allow':[],'disallow':['all']},'bus'))
        self.assertTrue(s.allowed({'allow':[],'disallow':['truck']},'bus'))
    def test_no_implicit_class_change(self):
        # Individually reachable pairs but no continuous lane path for this class.
        edges={'a':{'0':'a0'},'b':{'0':'b0','1':'b1'},'c':{'0':'c0'}}
        lanes={k:{'allow':['passenger'],'disallow':[],'internal':False} for k in ['a0','b0','b1','c0']}
        links={('a','b'):[('a0','b0',[])],('b','c'):[('b1','c0',[])]}
        self.assertFalse(s.route_path(('a','b','c'),'passenger',edges,lanes,links))
    def test_all_gates(self):
        self.assertEqual(s.decision({'a':True,'b':None}),'EVIDENCE_MISSING')
        self.assertEqual(s.decision({'a':True,'b':False}),'FAIL')
        self.assertEqual(s.decision({'a':True,'b':True}),'PASS')
        self.assertEqual(s.decision({}),'EVIDENCE_MISSING')

class TestEndpointChain(unittest.TestCase):
    def test_chain_across_endpoint_and_curved_way(self):
        from test_r61u import p,lane
        ps={'way/1':p('way/1',[[0,0],[20,0]],['a','b']), 'way/2':p('way/2',[[20,0],[25,2],[40,2]],['b','c'])}
        m=s.EndpointChains(ps)
        l=lane([[3,-1],[18,-1],[24,1],[37,1]],width=3.2)
        q=m.match(l,2.1)
        self.assertIsNotNone(q);self.assertEqual(q['road_chain'],['way/1','way/2'])
    def test_no_endpoint_id_no_chain(self):
        from test_r61u import p,lane
        ps={'way/1':p('way/1',[[0,0],[20,0]],['a','b']), 'way/2':p('way/2',[[20,0],[40,0]],['q','c'])}
        self.assertIsNone(s.EndpointChains(ps).match(lane([[3,-1],[37,-1]]),2.1))

class TestLedger(unittest.TestCase):
    def test_nonroad_semantics(self):
        from shapely.geometry import LineString,box
        records=[dict(id='way/1',tags={'waterway':'canal','tunnel':'culvert'},geometry=LineString([(0,0),(1,1)])),dict(id='way/2',tags={'highway':'residential','waterway':'canal'},geometry=LineString([(0,0),(1,1)])),dict(id='way/3',tags={},geometry=LineString([(0,0),(1,1)]))]
        x=s.source_ledger(records,{},box(-1,-1,2,2),{})
        self.assertEqual(x['counts']['NON_ROAD_INFRASTRUCTURE'],1)
        self.assertEqual(x['counts']['MISSING_PHYSICAL_ROAD'],1)
        self.assertEqual(x['counts']['UNCLASSIFIED_SOURCE_FEATURE'],1)
        self.assertFalse(x['pass'])

class TestNetworkPermissions(unittest.TestCase):
    def test_lane_change_permission_witness(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from maps.physical import r6_binding as b
        with TemporaryDirectory() as d:
            p=Path(d);n=p/'network.net.xml';r=p/'r.rou.xml'
            xml='<net><location netOffset="0,0" projParameter="EPSG:32649"/><edge id="a"><lane id="a0" index="0" length="10" shape="0,0 10,0"/></edge><edge id="b"><lane id="b0" index="0" length="30" shape="10,0 40,0" CHANGE/><lane id="b1" index="1" length="30" shape="10,3 40,3"/></edge><edge id="c"><lane id="c0" index="0" length="10" shape="40,3 50,3"/></edge><connection from="a" to="b" fromLane="0" toLane="0"/><connection from="b" to="c" fromLane="1" toLane="0"/></net>'
            r.write_text('<routes><vType id="car" vClass="passenger"/><route id="r" edges="a b c"/><vehicle id="v" type="car" route="r"/></routes>')
            for change,expected in [('',True),('changeLeft="bus"',False)]:
                n.write_text(xml.replace('CHANGE',change));l,e,c=b.parse_network(n);x=s.network_class_proof(n,[r],l,e,c);self.assertEqual(x['pass'],expected);self.assertEqual(x['direct_lane_witness'],0)
