import unittest
from spatial_reconcile import lanes,dimensions,published_components
class ReconcileTests(unittest.TestCase):
 def row(self,t=None,count=None,axis=None):
  t=t or {};return {'same_axis_direction_ids':axis or ['a'],'fresh_osm_evidence':[{'way':'1','direction':'forward','tags':t,'oneway':t.get('oneway'),'count':count,'width':None}]}
 def auth(self,parts=None,total=21):return [{'record_no':'1','status':'CANDIDATE','width':{'parts_m':parts,'total_m':total}}]
 def test_split_pair(self):
  a=dimensions(self.row({'oneway':'yes'},3),self.auth([10.5,10.5]),[{'edge':'b'}])[0];self.assertEqual(a['directional_width_m'],10.5);self.assertEqual(a['width_m'],21)
 def test_divided_scalar_not_double(self):self.assertIsNone(dimensions(self.row({'oneway':'yes'},3),self.auth(),[{'edge':'b'}])[0]['directional_width_m'])
 def test_split_unpaired_not_assigned(self):self.assertEqual(dimensions(self.row({'oneway':'yes'},3),self.auth([10.5,10.5]),[]),[])
 def test_shared_total_not_directional(self):self.assertIsNone(dimensions(self.row(axis=['a','b']),self.auth(),[])[0]['directional_width_m'])
 def test_oneway_width(self):self.assertEqual(dimensions(self.row({'oneway':'yes'},3),self.auth(total=10.5),[])[0]['directional_width_m'],10.5)
 def test_lane_hypothesis_separate(self):self.assertEqual(lanes(self.row({'lanes':'6'}))[:2],(None,3))
 def test_no_guess_odd(self):self.assertEqual(lanes(self.row({'lanes':'5'}))[:2],(None,None))
 def test_reported(self):self.assertEqual(lanes(self.row({'oneway':'yes','lanes':'3'},3))[:2],(3,None))
 def test_bridge_scope(self):
  r={'name':'Cầu Trần Thị Lý','flags':['is_bridge'],'level':1};p=published_components(r)[0];self.assertEqual(sum(p['lane_widths_m']),11.25);self.assertEqual(p['deck_total_m'],p['carriageway_total_m']+p['median_m']+2*p['sidewalk_each_m']);r['flags']=[];self.assertEqual(published_components(r),[])
 def test_bridge_alias_not_surface(self):self.assertFalse(published_components({'name':'Đường Trần Thị Lý','flags':[],'level':0}))
 def test_highway_unknown(self):self.assertFalse(dimensions(self.row(),[],[]))
if __name__=='__main__':unittest.main(verbosity=2)
