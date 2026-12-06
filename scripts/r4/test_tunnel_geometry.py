"""GIS-environment tests for modeled cutaway structures, not field dimensions."""
import math,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
from shapely.geometry import LineString,box
from scripts.gd1d1_compile import Meshes,Terrain,emit_tunnel_cutaway

class TunnelGeometry(unittest.TestCase):
    def test_native_xyz_frames_keep_clearance_and_provenance(self):
        terrain=Terrain((-10,-10,20,30),[],[],None,None,8)
        lanes=[]
        for i,x in enumerate((3.5,0.)):
            pts=[(x,0.,-6.5),(x,20.,-5.5)]
            lanes.append(('edge',f'lane{i}',i,3.5,pts,LineString([p[:2] for p in pts]),False))
        mesh=Meshes();result=emit_tunnel_cutaway(mesh,lanes,terrain,'edge','source-structure')
        self.assertEqual(result['portals'],2);self.assertEqual(result['retaining_wall_segments'],2)
        self.assertEqual(result['physical_status'],'NOT_MEASURABLE')
        self.assertFalse(result['native_geometry_changed'])
        self.assertEqual(result['portal_geometry'][0]['modeled_soffit_z_m'],-1.5)
        self.assertEqual(result['portal_geometry'][1]['modeled_soffit_z_m'],-.5)
        self.assertTrue(all(math.isfinite(x) for values in mesh.bins.values() for x in values))

    def test_cutaway_removes_ground_without_flattening_native_floor(self):
        terrain=Terrain((0,0,4,4),[],[],None,None,2,[box(.5,.5,3.5,3.5)])
        mesh=Meshes();terrain.emit(mesh,[])
        area={}
        for (level,_,_),values in mesh.bins.items():
            total=0.
            for i in range(0,len(values),18):
                a,b,c=[(values[j],values[j+2]) for j in (i,i+6,i+12)]
                total+=abs((b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0]))/2
            area[level]=area.get(level,0.)+total
        self.assertAlmostEqual(area['detail'],7.)
        self.assertAlmostEqual(area['overview'],7.)
        self.assertEqual(terrain.at(2,2),-.45)

if __name__=='__main__':unittest.main(verbosity=2)
