import unittest,tempfile,json,struct
from pathlib import Path
import numpy as np
from shapely.geometry import box,LineString,Point
from maps.physical import r5,r5_tiles as t,r5_binding as bind,r1_bcd as b
class R5Tests(unittest.TestCase):
    def test_map_definitions(self):
        self.assertEqual(set(r5.MAPS),{'m01','m02','m03','m04'})
        for m in r5.MAPS.values():self.assertTrue(box(*m['bbox']).covers(Point(*m['focus'])))
    def test_cell_coverage(self):
        g=box(100,100,3400,2400);cs=list(r5.cells(g));self.assertAlmostEqual(sum(x.area for _,x in cs),g.area);self.assertEqual(len(cs),len(set(k for k,_ in cs)))
    def test_glb_axes_and_lod(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);w=t.Writer(p);tri=np.array([[[0.,0.,0.],[3,0,0],[0,3,0]],[[0.,0.,3.],[3,0,3],[0,3,3]]]);w.add('a','buildings',[1,2,3],{'#ffffff':tri},{'#ffffff':tri[:1]});layers=w.finish();b.dump(p/'map.json',dict(layers=layers,fine_triangles=2,coarse_triangles=1));w.files['map.json']=b.sha(p/'map.json');b.dump(p/'CHECKSUMS.json',w.files);self.assertEqual(t.verify(p)['glb_files'],2);self.assertEqual(layers['buildings']['coarse_triangles'],1)
            root=b.read(p/'tilesets/buildings.json')['root'];node=root['children'][0]['children'][0];self.assertEqual(node['transform'][12:15],[1.,2.,3.]);self.assertNotIn('transform',node['children'][0]);f=p/'content/buildings/a.glb';raw=f.read_bytes();n=struct.unpack_from('<I',raw,12)[0];j=json.loads(raw[20:20+n]);v=np.frombuffer(raw,dtype='<f4',count=9,offset=20+n+8).reshape(3,3);self.assertTrue(np.allclose(v,[[0,0,0],[3,0,0],[0,0,-3]]))
    def test_source_and_warp(self):
        a=b.frame([dict(id='way/12',tags='{"highway":"primary","lanes":"2"}',geometry=LineString([(0,0),(50,1),(100,0)]))]);r,issues=r5.road_records(a,{'12':['a','b','c']});self.assertFalse(issues);rows,warp=r5.make_roads(r);self.assertEqual(r[0].nodes,['a','b','c']);self.assertTrue(rows[0].geometry.is_valid);self.assertTrue(r[0].geometry.equals_exact(a.geometry.iloc[0],0))
    def test_binding_offset_and_internal(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);net=p/'test.net.xml';net.write_text('<net><location netOffset="-100,-200" projParameter="EPSG:32649"/><edge id="12#0"><lane id="12#0_0" length="100" shape="0,1 100,1"/></edge><edge id=":1" function="internal"><lane id=":1_0" length="3" shape="0,0 3,0"/></edge></net>');v={'way/12':dict(id='way/12',source_xy=[[100,200],[200,200]],axis_xy=[[100,202],[200,202]],station_m=[0,100],z_m=[4,6],width_m=7)};r=bind.bind_network(net,v,p/'r.json');self.assertEqual(r['mapped'],1);self.assertEqual(r['counts']['INTERNAL_JUNCTION_DEFERRED'],1);self.assertTrue(np.allclose(b.read(p/'r.json')['lanes'][0]['xyz_utm49n'],[[100,203,4],[200,203,6]]))
    def test_missing_network_crs(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);net=p/'test.net.xml';net.write_text('<net><location netOffset="0,0" projParameter="!"/></net>');self.assertRaises(ValueError,bind.bind_network,net,{},p/'out.json')
    def test_reference_checksum_rejects_corruption(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d);b.dump(p/'map.json',dict(layers={},fine_triangles=0,coarse_triangles=0));b.dump(p/'CHECKSUMS.json',{'map.json':'invalid'});self.assertRaises(ValueError,t.verify,p)
if __name__=='__main__':unittest.main()
