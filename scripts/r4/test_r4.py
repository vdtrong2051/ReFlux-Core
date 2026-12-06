import unittest, tempfile, json
from pathlib import Path
from reconcile import norm,numeric,width,osm_evidence,T,authority_paths
from compile_network import require_contract,write_plain
from native_core import Graph,xml

class TestR4(unittest.TestCase):
 def test_numeric(self):self.assertEqual(numeric('10,5 m'),10.5);self.assertIsNone(numeric('6-10'))
 def test_split_width(self):self.assertEqual(width('2 x 10.5'),{'total_m':21.0,'parts_m':[10.5,10.5]});self.assertIsNone(width('3.5 & 6'))
 def test_alias(self):self.assertEqual(norm('Đường 2/9 (L=3,821km)'),norm('Đường 2 Tháng 9'))
 def test_no_width_fallback(self):self.assertIsNone(width(''));self.assertIsNone(width('unknown'))
 def test_osm_no_lane_inference(self):
  pts=[(108.2,16.05),(108.201,16.05)];e={'xy':[T(*p) for p in pts],'ways':['1']};w={'1':{'geometry':[dict(lon=a,lat=b) for a,b in pts],'tags':{'lanes':'4','width':'14'},'version':2}};a=osm_evidence(e,w)[0];self.assertIsNone(a['count']);self.assertEqual(a['width']['total_m'],14)
 def test_osm_direction(self):
  pts=[(108.2,16.05),(108.201,16.05)];e={'xy':[T(*p) for p in pts],'ways':['1']};w={'1':{'geometry':[dict(lon=a,lat=b) for a,b in pts],'tags':{'oneway':'yes','lanes':'3','width:lanes':'3.5|3.2|3.1'},'version':2}};a=osm_evidence(e,w)[0];self.assertEqual(a['count'],3);self.assertEqual(a['lane_widths_m'],[3.5,3.2,3.1])
 def test_osm_far_rejected(self):
  e={'xy':[T(108.2,16.05),T(108.201,16.05)],'ways':['1']};w={'1':{'geometry':[{'lon':108.3,'lat':16.05},{'lon':108.301,'lat':16.05}],'tags':{'lanes':'4'}}};self.assertEqual(osm_evidence(e,w),[])
 def graph(self):
  nodes={'a':[108.2,16.05],'b':[108.201,16.05],'c':[108.202,16.05]};edges={}
  for k,u,v in [('x.f','a','b'),('y.f','b','c')]:edges[k]={'segment':k,'heading':'forward','from':u,'to':v,'ll':[nodes[u],nodes[v]],'xy':[T(*nodes[u]),T(*nodes[v])],'length':107,'classes':['passenger','motorcycle'],'speed':12,'class':'primary','name':'','level':0,'ways':[]}
  return {'edges':edges,'nodes':nodes,'adjacency':{'x.f':['y.f'],'y.f':[]},'rules':[]}
 def contract(self):
  def row():return {'geometry_status':'EVIDENCE_RECONCILED','sources':['TEST_FIXTURE'],'carriageway_width_m':6.8,'lanes':[{'width_m':3.5,'classes':['passenger']},{'width_m':3.3,'classes':['motorcycle']}]}
  return {'edges':{'x.f':row(),'y.f':row()},'connections':[{'from':'x.f','to':'y.f','from_lane':i,'to_lane':i,'classes':[c],'sources':['TEST_FIXTURE']} for i,c in enumerate(['passenger','motorcycle'])]}
 def test_reject_missing_edge(self):
  g=self.graph();c=self.contract();del c['edges']['y.f'];self.assertRaises(ValueError,require_contract,g,c)
 def test_reject_unknown_width(self):
  g=self.graph();c=self.contract();c['edges']['x.f']['lanes'][0]['width_m']=None;self.assertRaises(ValueError,require_contract,g,c)
 def test_reject_excess_width(self):
  g=self.graph();c=self.contract();c['edges']['x.f']['carriageway_width_m']=3;self.assertRaises(ValueError,require_contract,g,c)
 def test_reject_missing_class_movement(self):
  g=self.graph();c=self.contract();c['connections'].pop();self.assertRaises(ValueError,require_contract,g,c)
 def test_plain_width_permission(self):
  with tempfile.TemporaryDirectory() as p:
   write_plain(Graph(self.graph()),self.contract(),[],Path(p));r=xml(Path(p)/'edges.edg.xml');e=r.find('edge');self.assertEqual([float(l.get('width')) for l in e.findall('lane')],[3.5,3.3]);self.assertEqual([l.get('allow') for l in e.findall('lane')],['passenger','motorcycle']);self.assertTrue(e.get('name'))
if __name__=='__main__':unittest.main(verbosity=2)
