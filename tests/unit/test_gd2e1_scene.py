import unittest,math,copy
from types import SimpleNamespace as NS
from shared.visualization.scene import interval_points,overlap_intervals,build_scene,visual_health,validate_fault,OFFSETS,service_polyline,DECLARED_SERVICE_END_TOLERANCE_M
from test_gd2d1_graphs import graph_fixture
from test_gd2c_perception import packet,wire
from shared.clusters.model import ClusterTopology
from shared.infrastructure.catalog import CAPS

class Geom:
    def __init__(self,points):self.points=tuple(points);self.ss=[0.];[self.ss.append(self.ss[-1]+math.dist(a[:2],b[:2])) for a,b in zip(points,points[1:])]
    def stations(self):return self.ss
    def sample(self,s):
        for i in range(len(self.ss)-1):
            a,b=self.ss[i:i+2]
            if a<=s<=b:
                t=(s-a)/(b-a);return tuple(x+(y-x)*t for x,y in zip(self.points[i],self.points[i+1]))
        raise ValueError(s)

class Tests(unittest.TestCase):
    def setUp(self):
        self.l,self.e,self.t,self.n=graph_fixture();self.n.map.lane_index={x.lane_id:NS(geometry=Geom(x.geometry.points)) for x in self.n.map.lanes};self.n.map.georeference=NS(sumo_to_godot=lambda p:(p[0]-5,p[2]-1,7-p[1]));self.c=ClusterTopology(self.t,2)
        for id,r in self.t.devices.items():
            cam=self.l.cameras.get(id);r.update(position_xyz_m=list(cam.position) if cam else [10.,20.,0.],heading_deg=cam.heading_deg if cam else 0.,pitch_deg=25. if cam else 0.,fov_h_deg=90. if cam else None,range_m=75. if cam else None,sample_period_ms=1000 if cam else None,capability_set=list(CAPS[r['subtype']]),native_tls_id=None,anchor={'height_m':6.} if cam else None)
        self.scene=build_scene(self.n,self.t,self.c);self.w=wire(self.l,packet(self.l,self.e));self.s={'run_id':'run','tick':10,'status':'RUNNING'}
    def test_clip_curved(self):self.assertEqual(interval_points(Geom([(0,0,0),(0,10,3),(10,10,4)]),5,15),[(0.,5.,1.5),(0,10,3),(5.,10.,3.5)])
    def test_declared_service_rounding_real_r2(self):
        L=0.20248456731311645;g=Geom([(0,0,0),(L,0,0)])
        n=NS(map=NS(lane_index={'295408468#2_2':NS(geometry=g)},georeference=NS(sumo_to_godot=lambda p:p)))
        r=dict(lane_id='295408468#2_2',start_m=0.,end_m=0.202485,source='B1_DECLARED_SERVICE',capability='SIGNAL')
        before=dict(r);self.assertEqual(service_polyline(n,r)[-1],[round(L,5),0.,0.]);self.assertEqual(r,before)
    def test_declared_service_rejects_real_overflow(self):
        g=Geom([(0,0,0),(1,0,0)])
        with self.assertRaises(ValueError):interval_points(g,0,1.000002,end_tolerance=DECLARED_SERVICE_END_TOLERANCE_M)
    def test_fov_precision_not_relaxed(self):
        g=Geom([(0,0,0),(1,0,0)])
        with self.assertRaises(ValueError):interval_points(g,0,1.00000045)
    def test_empty_clipped_interval_rejected(self):
        g=Geom([(0,0,0),(1,0,0)])
        with self.assertRaises(ValueError):interval_points(g,1,1.00000045,end_tolerance=DECLARED_SERVICE_END_TOLERANCE_M)
    def test_build_scene_declared_service(self):
        lid='L';L=self.n.map.lane_index[lid].geometry.stations()[-1]
        r=dict(resource_id='station1',capability='SIGNAL',lane_id=lid,start_m=0.,end_m=L+0.00000045,source='B1_DECLARED_SERVICE')
        self.t.links.append(r);result=build_scene(self.n,self.t,self.c)
        self.assertEqual(len(result['relations']['station1']),1)
        self.assertEqual(r['end_m'],L+0.00000045)
    def test_overlap_unique(self):self.assertEqual(overlap_intervals({'a':{'L':[(0,5),(4,9)]},'b':{'L':[(6,10)]}}),{'L':((6,9),)})
    def test_overlap_touch_not_area(self):self.assertEqual(overlap_intervals({'a':{'L':[(0,5)]},'b':{'L':[(5,8)]}}),{})
    def test_canonical_positions(self):
        d=next(x for x in self.scene['devices'] if x['device_id']=='cam1');self.assertEqual(d['position'],[-5.,5.,7.]);self.assertEqual(d['ground_position'],[-5.,-1.,7.])
    def test_display_offsets(self):
        d=next(x for x in self.scene['devices'] if x['device_id']=='uav');self.assertEqual(d['display_offset'],list(OFFSETS['SCOUT_UAV']));self.assertNotEqual(d['position'],d['display_position'])
    def test_fov_heading(self):
        v=self.scene['cameras']['cam1']['fov'][9];self.assertAlmostEqual(v[0],-5);self.assertAlmostEqual(v[2],-68)
    def test_counts(self):self.assertEqual(self.scene['counts']['lanes'],5);self.assertEqual(self.scene['counts']['cameras'],2);self.assertEqual(sum(x['member_count'] for x in self.scene['clusters']),5)
    def test_blind(self):self.assertAlmostEqual(sum(r['end_m']-r['start_m'] for r in self.scene['blind'])+self.scene['nominal_m'],self.scene['eligible_m'])
    def test_health(self):self.assertAlmostEqual(visual_health(self.scene,self.w,self.s)['available_m'],self.scene['nominal_m'])
    def test_stale(self):self.assertEqual(visual_health(self.scene,self.w,dict(self.s,tick=31))['available_m'],0)
    def test_run_mismatch(self):self.assertFalse(visual_health(self.scene,self.w,dict(self.s,run_id='old'))['valid'])
    def test_map_mismatch(self):
        w=copy.deepcopy(self.w);w['identity']['map_hash']='bad';self.assertFalse(visual_health(self.scene,w,self.s)['valid'])
    def test_uav_never_active(self):self.assertEqual(visual_health(self.scene,self.w,self.s)['devices']['uav']['state'],'NOT_DEPLOYED')
    def test_station_fault(self):
        w=wire(self.l,[],11,2,faults={'station1':'LINK_OFFLINE','station2':'LINK_OFFLINE'});p=visual_health(self.scene,w,dict(self.s,tick=11));self.assertEqual(p['available_m'],0);self.assertEqual(p['devices']['cam1']['state'],'LINK_OFFLINE')
    def test_pause(self):self.assertEqual(visual_health(self.scene,dict(self.w,status='PAUSED'),dict(self.s,status='PAUSED'))['available_m'],self.scene['nominal_m'])
    def test_stop(self):self.assertEqual(visual_health(self.scene,self.w,dict(self.s,status='STOPPED'))['available_m'],0)
    def msg(self):return dict(kind='gd2_fault',request_id='1',device_id='cam1',fault='LINK_OFFLINE',run_id='run',map_hash=self.scene['identity']['map_hash'])
    def test_fault_valid(self):self.assertEqual(validate_fault(self.msg(),self.s,self.scene),('cam1','LINK_OFFLINE'))
    def test_fault_invalid_run(self):
        with self.assertRaises(ValueError):validate_fault(dict(self.msg(),run_id='old'),self.s,self.scene)
    def test_fault_uav(self):
        with self.assertRaises(ValueError):validate_fault(dict(self.msg(),device_id='uav'),self.s,self.scene)
    def test_fault_extra(self):
        with self.assertRaises(ValueError):validate_fault(dict(self.msg(),command='signal'),self.s,self.scene)
    def test_fault_stopped(self):
        with self.assertRaises(ValueError):validate_fault(self.msg(),dict(self.s,status='STOPPED'),self.scene)
    def test_fault_unknown(self):
        with self.assertRaises(ValueError):validate_fault(dict(self.msg(),device_id='alien'),self.s,self.scene)
class PreparedLoaderTests(unittest.TestCase):
    def setUp(self):
        from shared.visualization.scene import PreparedSensorLoader
        from shared.perception.live import Job
        self.l,self.e,_,_=graph_fixture();self.prepared=PreparedSensorLoader(self.l,self.e)
        i=self.l.identity;self.job=Job('RUNNING',i['map_id'],i['map_revision'],i['map_hash'],i['geometry_hash'],'new-run',0)
    def test_identity_rebound(self):
        l,e=self.prepared(self.job,'new-session');self.assertEqual(l.identity['run_id'],'new-run');self.assertEqual(e.identity,l.identity);self.assertEqual(l.identity['session_id'],'new-session');self.assertEqual(l.profile_hash,self.l.profile_hash)
    def test_fresh_engine_each_run(self):
        l,e=self.prepared(self.job,'s');e.last=99;e.stats['packets']=20
        from dataclasses import replace
        l2,e2=self.prepared(replace(self.job,run_id='next'),'s');self.assertIsNot(e,e2);self.assertEqual(e2.last,-1);self.assertEqual(e2.stats['packets'],0);self.assertEqual(l2.identity['run_id'],'next');self.assertIs(e2.index,e.index)
    def test_wrong_map_rejected(self):
        from dataclasses import replace
        with self.assertRaises(ValueError):self.prepared(replace(self.job,map_hash='bad'),'s')
    def test_wrong_geometry_rejected(self):
        from dataclasses import replace
        with self.assertRaises(ValueError):self.prepared(replace(self.job,geometry_hash='bad'),'s')
    def test_static_template_unchanged(self):
        old=dict(self.l.identity);self.prepared(self.job,'s');self.assertEqual(self.l.identity,old);self.assertIsNone(self.prepared.layout.graph_network)
    def test_invalid_run_rejected(self):
        from dataclasses import replace
        with self.assertRaises(ValueError):self.prepared(replace(self.job,run_id=''),'s')
if __name__=='__main__':unittest.main()
