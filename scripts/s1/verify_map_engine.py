"""Source-only Map Engine characterization and reconstruction regression."""
import sys
import unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/"tests/unit")]
old=("test_native_compiler","test_urban_scene","test_structure_recovery","test_finishing","test_native_inventory")
def run(names,expected=None):
    groups=[unittest.defaultTestLoader.loadTestsFromName(n) for n in names]
    if any(g.countTestCases()==0 for g in groups):raise SystemExit("empty test module")
    suite=unittest.TestSuite(groups)
    count=suite.countTestCases()
    if expected is not None and count != expected:
        raise SystemExit(
            f"test inventory differs: {names}; "
            f"expected={expected}; discovered={count}"
        )
    r=unittest.TextTestRunner(verbosity=2).run(suite)
    if not r.wasSuccessful() or r.testsRun!=count or r.skipped:raise SystemExit(1)
    return r.testsRun
if __name__=="__main__":
    a=run(old,113)
    b=run(("test_map_reconstruction",),14)
    c=run(("test_corridor_engine",),11)
    d=run(("test_b1_provenance",),5)
    print(f"MAP_ENGINE_REGRESSION={a+b+c+d}; B3={a}; B4_1={b}; B4_2={c}; B1_provenance={d}",flush=True)
    e=run(("test_tcprr_native_adapter","test_tcprr_network_surface","test_tcprr_road_model","test_tcprr_source_model"))
    f=run(("test_junction_height_fields",))
    g=run(("test_dependency_audit",))
    print(f"TCPRR_REGRESSION={e}; JUNCTION_HEIGHT_AND_REMAP={f}; DEPENDENCY_AUDIT={g}",flush=True)
