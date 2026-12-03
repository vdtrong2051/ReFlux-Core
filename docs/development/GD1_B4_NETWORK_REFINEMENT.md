# GD1-B4 — Network Refinement & Visual Foundation

## Scope
Four new r2 functional packages; r1 packages remain immutable. Catalog selects r2 for the same map ID/key. Input is the exact raw source archived at B1/B2/B3 (hash checked against original manifests). Reuse source snapshots, not new acquisition. B4 changes active transport network selection and camera depth; not full D1 urban world or calibrated demand. Historical event metadata is not active policy.

- M01: protect accepted major/structure/probe ways, include named study corridors and the complete eligible Trần Cao Vân source segments. Main candidate also includes major ways in original broad bbox. Optional bounded profile omits newly introduced nonpriority roads only. Preserve original source IDs, use native SUMO netconvert; source node incidence does not infer SUMO turns.
- M02/M03: protect accepted main network; named corridors, both bridge directions; paired normal and alternative fixed probes share OD edges, alternative avoids main bridge and uses alternate bridge. No closure actuation in B4.
- M04: widen western motorway envelope to follow actual diagonal alignment, require connected incoming north coverage at least 4 km and both interchange transitions, retain class restrictions. A geometric 4 km extent is not a validated traffic queue.
- All maps: local ways selected from previously accepted network through bounded source-node connector paths, not from a blanket buffer. Source incidence witnesses do not establish legal movement; route probes validated against explicit SUMO graph and conservative restriction ledger. C1 must evaluate broader OD coverage and demand, not assume every omitted residential road is unnecessary in reality. Known prior source way not represented in r1 is distinguished from newly removed required ways.
- `visual_roads.json` keeps source WGS84 context outside active traffic topology and Observer payload. Rendering this layer is deferred to D1/D2; it does not add lanes or inferred connectivity. Geometry repair preserves canonical topology; relative elevations only.
- Camera near/far: conservative AABB depth range recomputed on camera movement, all road vertices must be inside depth interval at overview/top. Close view clipping outside the selected view is intentional. No fixed 20 km far-plane constraint for large maps.

## Acceptance
Candidate build/native route smoke before mutation; full mesh/observer/viewer and class checks, existing targeted regressions, native Godot + Command Center screenshots and zero depth clipping at overview/top, clean owner lifecycle. Evidence records rejected candidates; successful map packages cached by kit and manifest hash. Precommit PASS is not GitHub merge. User owns commits, pushes and merge. L1 short probe timing is not sustained high-load acceptance.

## Deferred
D1: actual buildings, terrain, water, trees, visual-only roads, HLOD. D2: names/labels, aggregation/culling, navigation. C1: full OD matrices, demand class mix, B0 reference/calibrated distinction. C2: event closure and queue/incident metrics. No UAV authority or real-world traffic actuation.


## B4 resume: native lane near reversal
R2 render mesh uses bounded bevel joins only when the existing miter limit rejects a native lane. Canonical lane points, topology, SUMO XML, demand and revision remain unchanged. R1 continues using the strict original method. Near-reversal asphalt may self-overlap; this is a rendering approximation, not a correction of traffic geometry. M01 native smoke remains mandatory. M02/M03/M04 native proofs are reused only for exact package bytes and identical static preflight.
