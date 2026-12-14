# Retired compiler provenance

ST-B retired the Python implementation after checking ST-A's import, dynamic
call, launcher, config, CI and external ApplyKit inventory. The only outside
code references were synthetic dependency-audit fixtures and retired A1/B4-1
migration tooling. Historical manifests retain the original paths and hashes.
Active builds use `maps.native_compiler` and `maps.urban_scene.reconstruct`.
