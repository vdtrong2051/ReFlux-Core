import unittest,tempfile,copy
from pathlib import Path
from shapely.geometry import LineString,Polygon,mapping
from shapely.ops import transform
from pyproj import Transformer
from physical_contract import build,measure_width
from gis_sources import acquire,line_candidates
INV=Transformer.from_crs(32649,4326,always_xy=True).transform
X,Y=200000,1780000
def ll(x,y,z=None):
 p=list(INV(X+x,Y+y));return p if z is None else p+[z]
def polygon(x1,y1,x2,y2,z=None):
 return {'type':'Polygon','coordinates':[[ll(x,y,z) for x,y in [(x1,y1),(x2,y1),(x2,y2),(x1,y2),(x1,y1)]]]}
def fixture():
 g={'nodes':{'a':ll(0,0),'b':ll(10,0),'c':ll(20,0)},'edges':{},'adjacency':{'x':['y'],'y':[]}}
 r={'coordinate_reference':'EPSG:4326+Z_METRES','vertical_datum':'FIXTURE','nodes':[],'carriageways':[],'lanes':[],'connections':[]};s=['synthetic']
 for i,k in enumerate('abc'):
  row={'node_id':k,'xyz':ll(10*i,0,2),'type':'priority','sources':s}
  if k=='b':row['polygon']=polygon(9,-2,11,2,2)
  r['nodes'].append(row)
 for i,k in enumerate('xy'):
  a=i*10;b=a+10;g['edges'][k]={'from':'abc'[i],'to':'abc'[i+1],'ll':[ll(a,0),ll(b,0)],'xy':[(X+a,Y),(X+b,Y)],'name':'Test','level':0,'classes':['passenger']}
  r['carriageways'].append({'edge_id':k,'level':0,'shape_llz':[ll(a,0,2),ll(b,0,2)],'polygon':polygon(a,-2,b,2),'carriageway_width_m':4,'sources':s})
  r['lanes'].append({'edge_id':k,'index':0,'level':0,'classes':['passenger'],'shape_llz':[ll(a,0,2),ll(b,0,2)],'polygon':polygon(a,-1.75,b,1.75),'sources':s})
 # Join lane centers through junction, with explicit endpoints.
 r['lanes'][0]['shape_llz'][-1]=ll(9.5,0,2);r['lanes'][1]['shape_llz'][0]=ll(10.5,0,2)
 r['connections']=[{'from':'x','to':'y','from_lane':0,'to_lane':0,'classes':['passenger'],'shape_llz':[ll(9.5,0,2),ll(10.5,0,2)],'sources':s}]
 return g,r,{'synthetic':{'vertical_datum':'FIXTURE'}}
class PhysicalTest(unittest.TestCase):
 def test_measured_lane(self):
  g,r,s=fixture();c=build(g,r,s,'fixture');self.assertAlmostEqual(c['edges']['x']['lanes'][0]['width_m'],3.5,places=3)
 def test_missing_edge(self):
  g,r,s=fixture();r['carriageways'].pop();self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_reversed(self):
  g,r,s=fixture();r['lanes'][0]['shape_llz'].reverse();self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_level(self):
  g,r,s=fixture();r['lanes'][0]['level']=1;self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_missing_movement(self):
  g,r,s=fixture();r['connections']=[];self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_invalid_source(self):
  g,r,s=fixture();r['lanes'][0]['sources']=['nope'];self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_width_excess(self):
  g,r,s=fixture();r['carriageways'][0]['carriageway_width_m']=2;self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_z_mismatch(self):
  g,r,s=fixture();r['connections'][0]['shape_llz'][0][2]=5;self.assertRaises(ValueError,build,g,r,s,'fixture')
 def test_width_variation(self):
  p=Polygon([(0,-1),(10,-3),(10,3),(0,1)]);self.assertRaises(ValueError,measure_width,LineString([(0,0),(10,0)]),p)
 def test_gis_candidate(self):
  g,r,s=fixture();f={'type':'Feature','properties':{'objectid':1,'ten':'Test','dorong':'4'},'geometry':{'type':'LineString','coordinates':[ll(0,0),ll(20,0)]}};v=line_candidates(g,{'features':[f]});self.assertEqual(v[0]['status'],'UNIQUE_SPATIAL_CANDIDATE');self.assertEqual(v[0]['candidates'][0]['width_raw'],'4')
 def test_arcgis_ids_complete(self):
  def getter(url,p):
   if 'returnIdsOnly' in p:return {'objectIds':[1,2],'objectIdFieldName':'objectid'}
   if 'objectIds' in p:return {'type':'FeatureCollection','features':[{'type':'Feature','properties':{'objectid':int(i)},'geometry':{'type':'LineString','coordinates':[ll(0,0),ll(1,0)]}} for i in p['objectIds'].split(',')]}
   return {'geometryType':'esriGeometryPolyline','fields':[{'name':'objectid','type':'esriFieldTypeOID'}],'maxRecordCount':1}
  with tempfile.TemporaryDirectory() as d:self.assertEqual(acquire('https://fixture.invalid',[0,0,1,1],Path(d),getter)['count'],2)
 def test_arcgis_missing_ids_rejected(self):
  def getter(url,p):
   if 'returnIdsOnly' in p:return {'objectIds':[1,2],'objectIdFieldName':'objectid'}
   if 'objectIds' in p:return {'type':'FeatureCollection','features':[]}
   return {'geometryType':'esriGeometryPolyline','fields':[],'maxRecordCount':2}
  with tempfile.TemporaryDirectory() as d:self.assertRaises(ValueError,acquire,'https://fixture.invalid',[0,0,1,1],Path(d),getter)
 def test_workbench(self):
  from run_physical_gis import export_gpkg
  import fiona
  g,r,s=fixture()
  for k,e in g['edges'].items():e['segment']=k
  with tempfile.TemporaryDirectory() as d:
   p=export_gpkg(Path(d)/'test.gpkg',g,[],None)
   self.assertEqual(set(fiona.listlayers(p)),{'source_edges','source_nodes'})
   with fiona.open(p,layer='source_edges') as f:self.assertEqual(len(f),2)
 def test_native_readback_and_drift(self):
  from physical_native import readback
  import xml.etree.ElementTree as ET
  g,r,s=fixture();c=build(g,r,s,'fixture');net=ET.Element('net');ET.SubElement(net,'location',netOffset='0,0',projParameter='EPSG:32649')
  for k,v in c['edges'].items():
   el=ET.SubElement(net,'edge',id=k)
   for i,l in enumerate(v['lanes']):
    from physical_native import T,shp
    ET.SubElement(el,'lane',id=k+'_'+str(i),width=str(l['width_m']),allow=' '.join(l['classes']),shape=shp([(*T(*q[:2]),q[2]) for q in l['shape_llz']]))
  from physical_native import T,shp
  for k,v in c['junctions'].items():ET.SubElement(net,'junction',id=k,shape=shp([(*T(*q[:2]),q[2]) for q in v['shape_llz']]))
  self.assertEqual(set(readback(net,c)),{'x','y'})
  net.find('edge/lane').set('width','2.0');self.assertRaises(ValueError,readback,net,c)
if __name__=='__main__':unittest.main(verbosity=2)
