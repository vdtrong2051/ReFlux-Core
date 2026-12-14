# Map Engine

The map registry is `config/maps/catalog.json`, consumed by `maps.registry`.
`canonical/` owns source topology; `native_compiler/` owns SUMO import and
geometry-only structure recovery. `geometry/` owns render-only lane and junction
reconstruction, surface validation and binary tile optimization.
`urban_scene/` owns terrain, environment, scene publication, replay and preview.
`maps.urban_scene.reconstruct.build_scene` is the explicit-input scene builder;
it must receive an immutable, verified native revision. It never invokes
netconvert or starts SUMO when recorded native FCD is supplied.

`compiler/` and `physical/` are compatibility implementations used by existing
R2 tools and regression. They are not dependencies of the B4 reconstruction
entry point. Do not delete them without auditing consumers. Protected R2
scenario packages are still at their original paths.

Source dimensions are model constraints, not survey truth. B4-1 must preserve
native network, lane sample coverage, FCD positions, separated surfaces and
protected islands. A browser automation PASS is not visual approval.
