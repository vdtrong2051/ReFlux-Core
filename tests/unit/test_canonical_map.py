from __future__ import annotations
import copy, importlib.util, tempfile, unittest, xml.etree.ElementTree as ET
from pathlib import Path
from maps.canonical import model, migration, geo, sources

HASH='a'*64
REGION={'key':'m01','id':'fixture','bbox':[108.,16.,108.01,16.01],'focus':[108.005,16.005],'roads':['Điện Biên Phủ']}
EMPTY={'schema_version':1,'changes':[]}

def fixture():
    points=[(108.001,16.005),(108.004,16.005),(108.009,16.005),(108.004,16.001),(108.004,16.009),(108.005,16.006),(108.008,16.006)]
    nodes={str(i):{'lon':x,'lat':y,'tags':{}} for i,(x,y) in enumerate(points,1)}
    ways=[{'id':'10','nodes':['1','2','3'],'tags':{'highway':'primary','name':'Điện Biên Phủ','lanes':'3','maxweight':'15','hgv:conditional':'no @ (06:00-08:00)'}}, {'id':'11','nodes':['4','2','5'],'tags':{'highway':'primary','bridge':'yes','layer':'1','oneway':'-1','lanes':'2'}},{'id':'12','nodes':['6','7'],'tags':{'highway':'residential','access':'destination','lanes':'1'}}, {'id':'13','nodes':['2','6'],'tags':{'highway':'primary_link','layer':'0','oneway':'yes'}}]
    rel={'id':'100','tags':{'type':'restriction','restriction:conditional':'no_left_turn @ (08:00-09:00)','except':'bus'},'members':[{'type':'w','ref':'10','role':'from'},{'type':'n','ref':'2','role':'via'},{'type':'w','ref':'11','role':'to'}]}
    return {'nodes':nodes,'ways':ways,'relations':[rel],'missing_locations':[]}

class CanonicalTests(unittest.TestCase):
    def data(self,raw=None):return model.canonicalize(raw or fixture(),REGION,HASH,EMPTY)
    def test_deterministic_source_identity(self):
        a=fixture();b=copy.deepcopy(a);b['ways'].reverse(); b['nodes']=dict(reversed(list(b['nodes'].items())))
        self.assertEqual(model.digest(self.data(a)),model.digest(self.data(b)));self.assertEqual(model.validate(self.data(a))['roads'],4)
    def test_reverse_oneway_lane_and_conditional_access(self):
        d=self.data(); way={w['id']:w for w in d['ways']}; self.assertEqual(way['11']['directions'],['backward']); self.assertEqual(way['11']['lanes']['backward'],2); self.assertIsNone(way['10']['lanes']['forward']); self.assertEqual(way['10']['access_intent']['maxweight'],'15');self.assertIn('hgv:conditional',way['10']['access_intent']); self.assertIn('12',way)
        self.assertTrue(all(e['direction']=='backward' for e in d['edges'] if e['source_way']=='11'))
    def test_shared_node_does_not_generate_false_grade_connection(self):
        d=self.data(); j=next(j for j in d['junctions'] if j['source_node']=='2');self.assertEqual(j['state'],'RAMP_TRANSITION_REVIEW');self.assertEqual(j['connectors'],[])
        raw=fixture();raw['ways']=[w for w in raw['ways'] if w['id']!='13'];j=next(j for j in self.data(raw)['junctions'] if j['source_node']=='2');self.assertEqual(j['state'],'GRADE_CONFLICT_REVIEW')
    def test_intersection_without_shared_id_not_connected(self):
        a=fixture();a['nodes']['8']={**a['nodes']['2']};a['ways'][1]['nodes'][1]='8';d=self.data(a);self.assertFalse(any({'10','11'}<=set(j['way_ids']) for j in d['junctions']))
    def test_restriction_members_and_exceptions(self):
        d=self.data();r=d['restrictions'][0];self.assertEqual(r['state'],'COMPLETE_INTENT');self.assertEqual(r['tags']['except'],'bus');self.assertIn('restriction:conditional',r['tags']);a=fixture();a['relations'][0]['members'][1]['ref']='999';self.assertEqual(self.data(a)['restrictions'][0]['state'],'INTERNAL_REVIEW')
    def test_override_is_scoped_and_raw_immutable(self):
        a=fixture();before=model.digest(a);change={'source_sha256':HASH,'way_id':'10','key':'lanes','before':'3','after':'4','reason':'fixture','reference':'test','confidence':'MODELED'};d=model.canonicalize(a,REGION,HASH,{'schema_version':1,'changes':[change]});self.assertEqual(d['ways'][0]['lanes']['total'],4);self.assertEqual(model.digest(a),before)
        with self.assertRaises(ValueError):model.canonicalize(a,REGION,'b'*64,{'schema_version':1,'changes':[change]})
        with self.assertRaises(ValueError):model.canonicalize(a,REGION,HASH,{'schema_version':1,'changes':[{**change,'before':'9'}]})
    def test_full_crossing_not_bbox_false_positive(self):
        self.assertTrue(model.intersects([(-1,.5),(2,.5)],(0,0,1,1)));self.assertFalse(model.intersects([(-1,.1),(.1,2)],(0,0,1,1)))
    def test_named_road_not_alley(self):
        self.assertFalse(model.name_matches({'name':'Kiệt 304 Điện Biên Phủ'},'Điện Biên Phủ'));self.assertTrue(model.name_matches({'name':'Đường Điện Biên Phủ'},'Điện Biên Phủ'))
    def test_old_native_id_candidates(self):
        e=ET.fromstring('<edge id="-123#2"><lane id="-123#2_0"><param key="origId" value="123 456"/></lane></edge>');self.assertEqual(migration.source_ids(e),['123','456'])
    def test_bad_reference_rejected(self):
        d=self.data();d['edges'][0]['native_ids']=['fake'];self.assertRaises(ValueError,model.validate,d)
    def test_crs_round_trip(self):
        p=geo.projection(REGION);self.assertEqual(p['projected_crs'],'EPSG:32649');self.assertGreater(p['local_origin_projected_m'][0],0)
    @unittest.skipUnless(importlib.util.find_spec('osmium'),'osmium unavailable in sandbox')
    def test_real_osmium_reader_on_small_osm(self):
        xml='''<osm version="0.6" generator="fixture"><node id="1" lat="16.005" lon="108.001" version="1"/><node id="2" lat="16.005" lon="108.009" version="1"/><way id="10" version="1"><nd ref="1"/><nd ref="2"/><tag k="highway" v="primary"/><tag k="name" v="Điện Biên Phủ"/></way></osm>'''
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'fixture.osm';p.write_text(xml,encoding='utf-8');raw=sources.extract(p,{'m01':REGION})['m01'];self.assertEqual(len(raw['ways']),1);self.assertEqual(model.validate(self.data(raw))['roads'],1)

if __name__=='__main__':unittest.main()
