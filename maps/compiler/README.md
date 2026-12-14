# Compatibility compiler

Retained for R2 consumers and characterization tests. New S1 map builds use
`maps.native_compiler`; new render-only reconstruction uses `maps.geometry`
and `maps.urban_scene.reconstruct`. Do not delete this package until all
dependent consumers have been migrated and tested.
