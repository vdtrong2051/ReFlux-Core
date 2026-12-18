import unittest
from types import SimpleNamespace as NS
from core.simulation.native_scenario import search,legal_path,ScheduledClosure,NativeLaneSensors
class Lane:
 def __init__(self):self.a=[];self.d=["truck"]
 def getAllowed(self,i):return self.a
 def getDisallowed(self,i):return self.d
 def setAllowed(self,i,a):self.a=list(a);self.d=[]
 def setDisallowed(self,i,d):self.d=list(d);self.a=[]
class TestNativeScenario(unittest.TestCase):
 def test_denied_origin_keeps_reachable_destination_before_zone_fallback(self):
  from maps.native_compiler.scenario_remap import Remapper
  from unittest.mock import Mock
  remap=Remapper.__new__(Remapper)
  remap.route_cache={};remap.route_audit=[];remap.endpoint_ledger=[]
  remap.route=Mock(side_effect=ValueError('denied'))
  remap.policy={'rules':[]}
  remap.lane_access=NS(route_status=lambda path,cl:dict(valid=True))
  remap.endpoints=lambda edge,cl,end,zone=False: (
   [('near',None),('far',None)] if not end else [('alt',None)] if zone else [('dest',None)])
  remap.graphs={'truck':{'near':{'alt'},'far':{'dest'},'alt':set(),'dest':set()}}
  self.assertEqual(remap.admitted_route(['old','dest'],'truck'),['far','dest'])
  remap.graphs['truck']['far'].clear()
  self.assertEqual(remap.admitted_route(['other','dest'],'truck'),['near','alt'])

 def test_returning_way_uses_adjacent_occurrence_in_travel_order(self):
  from maps.native_compiler.scenario_remap import Remapper
  from shapely.geometry import LineString
  from xml.etree.ElementTree import Element
  remap=Remapper.__new__(Remapper)
  remap.axis={'w':LineString([(0,0),(1,0),(1,2),(2,2),(1,0)])}
  length=remap.axis['w'].length
  remap.stations={'w':{'a':[1.,length],'b':[3.]}}
  remap.point=lambda *args:(1,0)
  net={'normal':{'e':Element('edge',{'from':'b','to':'a'})}}
  self.assertEqual(remap.span(net,'e','w','forward',True),(3.,length))
  self.assertEqual(remap.span(net,'e','w','backward',True),(length-3.,length-1.))

 def test_same_od_detour(self):
  g={"a":{"b","c"},"b":{"d"},"c":{"d"},"d":set()}
  self.assertEqual(search(g,"a","d",{"b"}),["a","c","d"])
  self.assertTrue(legal_path(g,{"rules":[]},"passenger",["a","c","d"]))
 def test_unreachable(self):
  self.assertIsNone(search({"a":{"b"},"b":set()},"a","b",{"b"}))
 def test_closure_restores_preexisting_permissions(self):
  lane=Lane();ev=ScheduledClosure(NS(lane=lane),{"lane_id":"a_0","classes":["passenger"],"start_s":3,"end_s":10})
  ev.advance(3);self.assertEqual(ev.phase,"ACTIVE");self.assertEqual(set(lane.d),{"truck","passenger"})
  ev.advance(10);self.assertEqual(lane.d,["truck"]);self.assertEqual(ev.phase,"RESTORED")
  ev.advance(11);self.assertEqual(len(ev.audit),2)
 def test_modeled_sensor_no_vehicle_ids(self):
  ctx=dict(session_id="s",run_id="r",map_id="m",map_revision="x",map_hash="a",geometry_hash="b",tick=1,step_ms=500)
  sensors=NativeLaneSensors(ctx,["lane"],[])
  snap=NS(engine=NS(vehicles=[NS(lane_id="lane",vehicle_id="secret-v",speed_mps=0.)],unavailable=[],signals=[]))
  sensors.update(ctx,snap)
  d=sensors.summary();self.assertEqual(d["traffic"][0]["halting_count"],1);self.assertNotIn("secret-v",str(d))
  sensors.update(ctx|{"tick":2},NS(engine=NS(vehicles=[],unavailable=["x"],signals=[])))
  self.assertEqual(sensors.summary()["status"],"UNAVAILABLE")
 def test_remapped_camera_retains_device_identity_and_observes_only_its_range(self):
  ctx=dict(session_id="s",run_id="r",map_id="m",map_revision="x",map_hash="a",geometry_hash="b",tick=1,step_ms=500)
  catalog={'devices':[{'device_id':'original-camera','subtype':'CCTV_CAMERA','lane_segment_refs':[{'lane_id':'lane','start_m':0.,'end_m':4.}]}]}
  sensors=NativeLaneSensors(ctx,['lane'],[],catalog,{'lane':[[0,0,0],[10,0,0]]})
  vehicles=[NS(lane_id='lane',vehicle_id='private-a',speed_mps=2.,position_sumo=(2.,0.,0.)),NS(lane_id='lane',vehicle_id='private-b',speed_mps=8.,position_sumo=(8.,0.,0.))]
  sensors.update(ctx,NS(engine=NS(vehicles=vehicles,unavailable=[],signals=[])))
  row=sensors.summary()['traffic'][0]
  self.assertEqual(row['device_id'],'original-camera');self.assertEqual(row['count'],1);self.assertEqual(row['speed_mps'],2.)
  self.assertNotIn('private-a',str(sensors.summary()));self.assertNotIn('private-b',str(sensors.summary()))
if __name__=="__main__":unittest.main()
