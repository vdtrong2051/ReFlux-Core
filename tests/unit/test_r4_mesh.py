"""R4 native short-edge offset regression; no native topology edits."""
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT/'apps/urban-simulator/backend')]
from geometry_pipeline.mesh import strip, surface, build_geometry

# Native M01/M03 lane c2b5c717-31f3-45bd-a5ee-c8a4b95da01e.0.f_0.
REVERSAL = ((4760.803544,5317.596938,0.),
            (4761.468126,5314.601962,0.),
            (4760.680203,5318.152780,0.))

class Reference:
    def sumo_to_godot(self,p): return p[0],p[2],-p[1]

class R4Mesh(unittest.TestCase):
    def network(self,junction):
        lane=SimpleNamespace(lane_id='native-reversal',road_id='edge',geometry=SimpleNamespace(points=REVERSAL),width_m=3.5)
        m=SimpleNamespace(revision='r4',map_id='test-r4',georeference=Reference(),lanes=[lane],road_index={'edge':SimpleNamespace(internal=False)},content_hash=lambda:'canonical-map')
        return SimpleNamespace(map=m,junction_shapes=(('junction',junction),),geometry_hash=lambda:'canonical-geometry')

    def test_native_reversal_is_bounded_and_keeps_source(self):
        original = tuple(REVERSAL)
        with self.assertRaisesRegex(ValueError,'Reversal'):
            strip(REVERSAL,3.5)
        triangles = strip(REVERSAL,3.5,bounded_joins=True,union_overlap=True)
        mesh = surface('lane','native-regression',triangles,Reference())
        self.assertEqual(REVERSAL,original)
        self.assertGreaterEqual(len(triangles),4)
        for vertex in mesh['vertices']:
            self.assertTrue(all(math.isfinite(v) for v in vertex))
        self.assertTrue(all(abs(math.dist(n,(0,0,0))-1)<1e-9 and n[1]>0 for n in mesh['normals']))
        # Bounded bevel vertices cannot create long miter spikes.
        for triangle in triangles:
            for p in triangle:
                self.assertLessEqual(min(math.dist(p,q) for q in REVERSAL),1.75+1e-9)

    def test_reversal_union_covers_surface_once(self):
        triangles=strip(REVERSAL,3.5,bounded_joins=True,union_overlap=True)
        from geometry_pipeline.mesh import cross2
        # Independently computed native strip polygon union, with the small
        # bounded outside bevel retained. Original quads cover ~23.47m² twice.
        self.assertAlmostEqual(sum(abs(cross2(*t))/2 for t in triangles),12.73015591,places=6)
        exact=strip(((0.,0.,0.),(10.,0.,0.),(0.,0.,0.)),3.,bounded_joins=True,union_overlap=True)
        self.assertEqual(sum(abs(cross2(*t))/2 for t in exact),30.)
        legacy=strip(((0.,0.,0.),(10.,0.,0.),(0.,0.,0.)),3.,bounded_joins=True)
        self.assertEqual(sum(abs(cross2(*t))/2 for t in legacy),60.)

    def test_zero_length_is_rejected_even_in_repair_mode(self):
        with self.assertRaisesRegex(ValueError,'Zero-length'):
            strip(((0.,0.,0.),(0.,0.,1.)),3.5,bounded_joins=True)

    def test_r4_boundary_repair_preserves_identity_and_native_vertices(self):
        bow=((0.,0.,1.),(2.,2.,2.),(0.,2.,3.),(2.,0.,4.))
        n=self.network(bow);result=build_geometry(n)
        self.assertEqual(n.junction_shapes,(('junction',bow),))
        self.assertEqual(result['geometry_hash'],'canonical-geometry')
        self.assertEqual(result['map_hash'],'canonical-map')
        self.assertEqual(result['map_revision'],'r4')
        repair=result['render_junction_repairs'][0]
        self.assertEqual(repair['crossing_reversals'],1)
        self.assertEqual(set(repair['permutation']),set(range(4)))
        self.assertEqual(len(result['surfaces']),2)

    def test_r4_nonrepairable_boundary_is_not_silently_accepted(self):
        n=self.network(((0.,0.,0.),(4.,0.,0.),(4.,4.,0.),(2.,0.,0.),(0.,4.,0.)))
        with self.assertRaisesRegex(ValueError,'non-simple'):
            build_geometry(n)

if __name__ == '__main__': unittest.main()
