import copy
import tempfile
import unittest
import subprocess
import sys
import json
from pathlib import Path
from collections import Counter
from pyproj import Transformer
from test_gd2b1_infrastructure import fixture
from shared.infrastructure.catalog import compile_catalog,validate_catalog,digest
from shared.infrastructure.registry import build_registry,migration_ledger,true_to_grid,grid_to_true

class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.net=Path(self.tmp.name)/'network.net.xml'
        self.net.write_text('<net><location projParameter="+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs" netOffset="-200000,-1700000"/><connection from="R0" fromLane="0" tl="tls"/></net>')
        self.n=fixture();self.n.map.revision='r4'
        from shared.geospatial.coordinates import GeoReference
        self.n.map.georeference=GeoReference('+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs',(-200000,-1700000),(0,0,0))
        # Fixture lane IDs are deliberately independent of the native R0_0 form.
        self.net.write_text(self.net.read_text().replace('from="R0" fromLane="0"','from="L" fromLane="0"'))
        self.n.map.lane_index['L_0']=self.n.map.lane_index['L0']
        inv=Transformer.from_crs(32649,4326,always_xy=True)
        self.lonlat=inv.transform(200095,1700002)
        self.feature={'type':'Feature','id':'osm/node/1','geometry':{'type':'Point','coordinates':list(self.lonlat)},'properties':{'tags':{'man_made':'surveillance'},'source':'OSM','timestamp':'2026-12-01'}}
    def compile(self,features=None):
        registry=build_registry(features if features is not None else [self.feature],self.net,self.n)
        return compile_catalog(self.n,'m01',{'tls'},{'tls':{'L0'}},Counter({f'R{i}':1 for i in range(6)}),set(),[f'L{i}' for i in range(6)],(2,4,2),registry=registry)
    def test_observed_coordinate_is_used_by_catalog(self):
        d=self.compile();observed=[r for r in d['devices'] if r['provenance']=='OPEN_DATA_POSITION_INFERRED_MOUNT'];self.assertEqual(len(observed),1)
        row=observed[0];self.assertAlmostEqual(row['position_xyz_m'][0],95,places=6);self.assertAlmostEqual(row['position_xyz_m'][1],2,places=6)
        reg=d['geographic_registry']['devices'][row['registry_id']];self.assertEqual(reg['wgs84'],list(self.lonlat));self.assertEqual(reg['mount_height_m'],6);self.assertEqual(reg['heading_source'],'INFERRED_LANE_AIM');self.assertEqual(row['anchor']['height_m'],6)
    def test_numeric_roundtrip_not_accuracy(self):
        d=self.compile();obs=d['geographic_registry']['observations'][0];self.assertLess(obs['numeric_roundtrip_m'],.01);self.assertIsNone(obs['position_uncertainty_m']);self.assertEqual(obs['confidence'],'OPEN_DATA_NOT_SURVEYED')
    def test_no_invented_controller(self):
        f=copy.deepcopy(self.feature);f['properties']['tags']={'highway':'traffic_signals'}
        d=self.compile([f]);self.assertEqual(sum(r['subtype']=='TRAFFIC_LIGHT' for r in d['devices']),1)
        self.assertEqual(d['geographic_registry']['observations'][0]['controller_ids'],['tls'])
    def test_duplicate_observation_merged(self):
        d=self.compile([self.feature,self.feature]);self.assertEqual(d['geographic_registry']['classification_counts'],{'matched':1,'merged':1})
        self.assertEqual(sum(r['provenance']=='OPEN_DATA_POSITION_INFERRED_MOUNT' for r in d['devices']),1)
    def test_ambiguous_camera_level_is_not_automatically_bound(self):
        geom=self.n.map.lane_index['L1'].geometry
        geom.points=((0,0,8),(100,0,8));geom.sample=lambda s:(s,0,8)
        d=self.compile();obs=d['geographic_registry']['observations'][0]
        self.assertEqual(obs['status'],'conflict');self.assertIn('road levels',obs['reason'])
        self.assertFalse(any(r['provenance']=='OPEN_DATA_POSITION_INFERRED_MOUNT' for r in d['devices']))
    def test_registry_drift_rejected(self):
        d=self.compile();next(iter(d['geographic_registry']['devices'].values()))['wgs84'][0]+=.0001
        d['config_hash']=digest({k:v for k,v in d.items() if k!='config_hash'})
        with self.assertRaisesRegex(ValueError,'registry position drift'):validate_catalog(d,self.n,{'tls'},{'tls':{'L0'}})
    def test_numeric_certificate_tamper_rejected(self):
        d=self.compile();next(iter(d['geographic_registry']['numeric_certificate']['devices'].values()))['projected_sumo_xyz_m'][0]+=1
        d['config_hash']=digest({k:v for k,v in d.items() if k!='config_hash'})
        with self.assertRaisesRegex(ValueError,'certificate digest'):validate_catalog(d,self.n,{'tls'},{'tls':{'L0'}})
    def test_r4_cannot_silently_downgrade_to_modeled_r2_schema(self):
        d=self.compile();d.pop('geographic_registry');d.update(schema_version=1,config_revision='gd2-b1-r1');d['config_hash']=digest({k:v for k,v in d.items() if k!='config_hash'})
        with self.assertRaisesRegex(ValueError,'R4 requires a geographic registry'):validate_catalog(d,self.n,{'tls'},{'tls':{'L0'}})
    def test_runtime_validation_imports_no_gis_libraries(self):
        path=Path(self.tmp.name)/'catalog.json';path.write_text(json.dumps(self.compile()),encoding='utf8')
        script='''
import sys,json,importlib.abc
sys.path.insert(0,'tests/unit')
class NoGIS(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path,target=None):
        if fullname.split('.')[0] in ('pyproj','shapely'):raise RuntimeError('runtime GIS import: '+fullname)
sys.meta_path.insert(0,NoGIS())
from test_gd2b1_infrastructure import fixture
from shared.infrastructure.catalog import validate_catalog
from shared.geospatial.coordinates import GeoReference
n=fixture();n.map.revision='r4';n.map.georeference=GeoReference('+proj=utm +zone=49 +datum=WGS84 +units=m +no_defs',(-200000,-1700000),(0,0,0))
with open(sys.argv[1],encoding='utf8') as f:d=json.load(f)
validate_catalog(d,n,{'tls'},{'tls':{'L0'}})
assert 'shared.infrastructure.registry' not in sys.modules
print('STDLIB_RUNTIME_VALIDATION_PASS')
'''
        r=subprocess.run([sys.executable,'-c',script,str(path)],text=True,capture_output=True,timeout=20)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('STDLIB_RUNTIME_VALIDATION_PASS',r.stdout)
    def test_true_grid_roundtrip(self):
        tr=Transformer.from_crs(4326,32649,always_xy=True);inv=Transformer.from_crs(32649,4326,always_xy=True);x,y=tr.transform(*self.lonlat)
        for bearing in (0,90,180,270):
            grid=true_to_grid(tr,*self.lonlat,bearing);back=grid_to_true(inv,x,y,grid);self.assertLess(abs((back-bearing+180)%360-180),.001)
    def test_wgs84_reference_stays_fixed_across_offsets(self):
        a=build_registry([self.feature],self.net,self.n)['observations'][0]
        self.net.write_text(self.net.read_text().replace('-200000,-1700000','-199900,-1699800'))
        b=build_registry([self.feature],self.net,self.n)['observations'][0]
        self.assertEqual(a['wgs84'],b['wgs84']);self.assertAlmostEqual(b['sumo_xy_m'][0]-a['sumo_xy_m'][0],100,places=6);self.assertAlmostEqual(b['sumo_xy_m'][1]-a['sumo_xy_m'][1],200,places=6)
        self.assertLess(b['numeric_roundtrip_m'],.01)
    def test_migration_accounts_for_every_legacy_device(self):
        new=self.compile();old=copy.deepcopy(new);old['devices'].append(dict(old['devices'][0],device_id='removed-tls',subtype='TRAFFIC_LIGHT',native_tls_id='gone'))
        ledger=migration_ledger(old,new);self.assertEqual(len(ledger['rows']),len(old['devices']));self.assertEqual(ledger['rows'][-1]['action'],'retire')

if __name__=='__main__':unittest.main()
