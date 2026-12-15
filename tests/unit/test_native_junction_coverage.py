import copy,json,unittest
from pathlib import Path
import numpy as np
from maps.native_compiler.junction_height import correct
from maps.road_model.junction_patch import geometry_clusters,JunctionPatch
from maps.road_model.network_surface import partition_tiles,plane_triangles
from maps.urban_scene.mesh import RoadIndex

class NativeJunctionCoverageTests(unittest.TestCase):
 def test_source_fields_and_subgrid_partition_cover_all_known_samples(self):
  geo=json.loads((Path(__file__).parents[1]/'fixtures/native_junction_coverage.json').read_text(encoding='utf8'))
  changes,report=correct(geo,['4071043925','6038357855','8403916473'])
  for l in geo['lanes']:
   if l['id'] in changes:l['shape_xyz_m']=changes[l['id']]
  clusters=geometry_clusters(geo);indices={}
  for jid,c in clusters.items():
   patch=JunctionPatch(list(c['ports'].values()),[(np.array(l['shape_xyz_m']),l['width_m']) for l in c['lanes'].values()]);idx=RoadIndex()
   triangles=list(patch.triangles()) if not patch.flat else [t for key,p in partition_tiles([(jid,patch.level,patch.domain)]) for t in plane_triangles(p,key[0])]
   for t in triangles:idx.add(t)
   indices[jid]=idx
   for lane in c['lanes'].values():
    for a,b in zip(lane['shape_xyz_m'],lane['shape_xyz_m'][1:]):
     q=(np.array(a)+b)/2
     self.assertLess(abs(float(patch.height(q[None,:2])[0])-q[2]),1e-6)
  for sample in geo['samples']:
   jid=next(j for j,c in clusters.items() if sample['lane'] in c['lanes']);q=sample['xyz'];c=clusters[jid]
   patch=JunctionPatch(list(c['ports'].values()),[(np.array(l['shape_xyz_m']),l['width_m']) for l in c['lanes'].values()]);z=float(patch.height(np.array([q[:2]]))[0])
   self.assertTrue(any(abs(h-z)<=.15 for h in indices[jid].heights(*q[:2])),sample['lane'])
 def test_complete_corrected_inventory_survives_domain_checkpoint(self):
  from maps.road_model.network_surface import NetworkSurface
  from maps.execution.scene import physical_state,restore_physical
  geo=json.loads((Path(__file__).parents[1]/'fixtures/native_junction_coverage.json').read_text(encoding='utf8'))
  changes,_=correct(geo,['4071043925','6038357855','8403916473'])
  for l in geo['lanes']:
   if l['id'] in changes:l['shape_xyz_m']=changes[l['id']]
  physical=NetworkSurface(geo,{'rings':[]},None)
  cold=list(physical.triangles());row=json.loads(json.dumps(physical_state(physical)));restore_physical(physical,row);warm=list(physical.triangles())
  np.testing.assert_array_equal(cold,warm)
  idx=RoadIndex()
  for t in warm:idx.add(t)
  for lane in geo['lanes']:
   if not lane['internal']:continue
   for a,b in zip(lane['shape_xyz_m'],lane['shape_xyz_m'][1:]):
    q=(np.array(a)+b)/2
    self.assertTrue(any(abs(h-q[2])<=.15 for h in idx.heights(*q[:2])),lane['id'])
