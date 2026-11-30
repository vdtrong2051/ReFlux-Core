# C3-B candidate
Baseline aa42c4c. Native geometry builder, real C3-A network fixture derived from evidence (generation comment removed), separate synthetic elevation fixture, Godot preview project, local live gate and regression CI. No additional dependencies. Candidate until Windows evidence and visual review + CI and PR merge.

## Fix01
Windows evidence GD0C3B_evidence_FAIL_20261130T172246250580Z: 77 unit tests and L01–L08 passed; L09 rejected padded Godot AABB 6.00001001358032 m while source vertex span was exactly 6 m. Validate exact fixture source span (1e-9 m absolute) and all three engine AABB extents against source bounds (0.0001 m absolute). Add six regression tests. Runtime must be rerun; no geometry or engine changes.
