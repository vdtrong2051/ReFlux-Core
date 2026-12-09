import unittest,tempfile,threading,urllib.request,urllib.error,struct,json
from pathlib import Path
import numpy as np
from PIL import Image
from pyproj import Transformer
from maps.physical import r5_final as f,r5_tiles as t,r5_final_binding as bind
class FinalTests(unittest.TestCase):
    def fixture(self,root):
        b=root/'m01';b.mkdir();tf=Transformer.from_crs(4979,4978,always_xy=True);xy=np.array([[108.185,16.065],[108.186,16.065],[108.186,16.066],[108.185,16.066]]);world=np.column_stack(tf.transform(xy[:,0],xy[:,1],np.zeros(4)));o=world.mean(0);tri=(world-o)[[[0,1,2],[0,2,3]]];w=t.Writer(b);w.add('a','terrain',o,{'#ded8c3':tri});w.add('a','roads',o,{'#343434':tri*.5});layers=w.finish();m=dict(id='m01',label='test',bbox=[108.185,16.065,108.186,16.066],focus=[108.1855,16.0655],layers=layers,default_hidden=[],fine_triangles=4,coarse_triangles=0,building_count=0);f.write(b/'map.json',m);w.files['map.json']=f.sha(b/'map.json');f.write(b/'CHECKSUMS.json',w.files);f.write(b/'R5_MAP_ACCEPTANCE.json',dict(status='COMPILED_MODEL_REVIEW_REQUIRED',tunnel_unresolved=[]));return b
    def test_overlay_preserves_base_and_glb_geometry(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);b=self.fixture(r);before={p.relative_to(b):f.sha(p) for p in b.rglob('*') if p.is_file()};out=r/'final';tex=r/'road.jpg';Image.new('RGB',(16,16),'#555555').save(tex);res=f.prepare_map(b,out,{'roads':tex});self.assertEqual(res['overview_triangles'],3200);self.assertEqual(res['texture_tiles'],1);self.assertEqual(before,{p.relative_to(b):f.sha(p) for p in b.rglob('*') if p.is_file()});j,data=f.parse_glb(out/'content/overview_lod/overview.glb');self.assertEqual(j['accessors'][2]['count']//3,3200);self.assertIn('KHR_materials_unlit',j['extensionsUsed']);idx=j['accessors'][2];self.assertLess(idx['max'][0],j['accessors'][0]['count']);self.assertEqual(f.read(out/'map.json')['layers']['overview_lod']['tiles'],1);self.assertFalse((out/'content/terrain/a.glb').exists());self.assertEqual(f.sha(out/'preview.png'),res['preview']['sha256']);self.assertEqual(f.read(out/'tilesets/roads.json')['root']['geometricError'],1e6)
    def test_bad_checksum_refused(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);b=self.fixture(r);(b/'content/roads/a.glb').write_bytes(b'bad');self.assertRaises(ValueError,f.prepare_map,b,r/'out')
    def test_hierarchy_does_not_change_content_nodes(self):
        leaf=dict(geometricError=8,content=dict(uri='x'),children=[dict(geometricError=0,content=dict(uri='y'))]);j=dict(geometricError=256,children=[dict(geometricError=64,children=[leaf])]);self.assertEqual(f.fix_hierarchy(j),2);self.assertEqual(leaf['geometricError'],8);self.assertEqual(leaf['children'][0]['geometricError'],0)
    def test_network_discovery_ambiguity_and_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);(r/'m01').mkdir();(r/'m02').mkdir();(r/'m01/network.net.xml').write_text('a');(r/'m01/copy.net.xml').write_text('a');(r/'m02/network.net.xml').write_text('b');(r/'m02/old.net.xml').write_text('c');n,rep=f.discover_networks([r],{'m01':None,'m02':None,'m03':None});self.assertIn('m01',n);self.assertNotIn('m02',n);self.assertEqual(rep['m02']['status'],'AMBIGUOUS');self.assertEqual(rep['m03']['status'],'MISSING')
    def test_binding_signal_and_internal_candidate(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);net=r/'network.net.xml';net.write_text('<net><location netOffset="-100,-200" projParameter="EPSG:32649"/><edge id="1"><lane id="1_0" index="0" length="90" shape="0,0 90,0"/></edge><edge id="2"><lane id="2_0" index="0" length="90" shape="100,0 190,0"/></edge><edge id=":j" function="internal"><lane id=":j_0" index="0" length="10" shape="90,0 100,0"/></edge><connection from="1" to="2" fromLane="0" toLane="0" via=":j_0" tl="tls" linkIndex="0"/></net>');profiles={};
            for i,a in [(1,100),(2,200)]:profiles[f'way/{i}']=dict(id=f'way/{i}',source_xy=[[a,200],[a+90,200]],axis_xy=[[a,200],[a+90,200]],station_m=[0,90],z_m=[4,4],width_m=7,role='GROUND')
            v=bind.finalize_binding(net,profiles,r);self.assertEqual(v['mapped'],2);self.assertEqual(v['internal_candidate_connectors'],1);self.assertEqual(v['signal_anchors'],1);self.assertEqual(v['external_candidate_coverage'],1)
    def test_audit_grade_and_cells(self):
        p={'way/1':dict(role='BRIDGE',station_m=[0,10],z_m=[0,5],source_xy=[[200000,1770000],[200010,1770000]],axis_xy=[[200000,1770000],[200010,1770000]],tags={'name':'Cầu thử'})};a=f.geometry_audit(p,{'tunnel_unresolved':['way/2']});self.assertEqual(a['status'],'REVIEW_REQUIRED');self.assertEqual(len(a['bridge_grade_over_12pct']),1);self.assertTrue(a['bridge_grade_over_12pct'][0]['affected_cells']);self.assertEqual(a['tunnel_unresolved'],['way/2']);self.assertFalse(a['geometry_rebuilt'])
    def test_server_overlay_fallback_etag_and_gzip(self):
        import importlib.util,gzip
        file=Path(__file__).resolve().parents[2]/'apps/urban-simulator/backend/web_simulator/r5_static.py';spec=importlib.util.spec_from_file_location('r5_static_final_test',file);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
        with tempfile.TemporaryDirectory() as d:
            r=Path(d);b=self.fixture(r);root=r/'overlay';f.prepare_map(b,root/'m01');f.write(root/'catalog.json',dict(maps=[dict(id='m01')]));front=r/'front';front.mkdir();(front/'index.html').write_text('hello');s=m.serve(front,root,0);thread=threading.Thread(target=s.serve_forever,daemon=True);thread.start();u=f'http://127.0.0.1:{s.server_port}/r5-data/m01/'
            try:
                with urllib.request.urlopen(u+'content/terrain/a.glb') as response: self.assertEqual(response.read(),(b/'content/terrain/a.glb').read_bytes());tag=response.headers['ETag']
                with self.assertRaises(urllib.error.HTTPError) as ex:urllib.request.urlopen(urllib.request.Request(u+'content/terrain/a.glb',headers={'If-None-Match':tag}))
                self.assertEqual(ex.exception.code,304)
                with urllib.request.urlopen(urllib.request.Request(u+'map.json',headers={'Accept-Encoding':'gzip'})) as response:self.assertEqual(json.loads(gzip.decompress(response.read()))['revision'],'R5-Finalization')
                with self.assertRaises(urllib.error.HTTPError) as ex:urllib.request.urlopen(u+'BASELINE.json')
                self.assertEqual(ex.exception.code,404)
            finally:s.shutdown();s.server_close();thread.join()
if __name__=='__main__':unittest.main()
