# GD2-E1 repository ownership audit — R1 baseline

Audited checkpoint: `6cdcfd000535ee84f1e82eec5cb4048961603d49` (`gd2/rebuild`), 341 tracked blobs; 432 tree entries including directories. No tracked .gd/.tscn renderer. R0 external evidence remains conditional; this cleanup does not change GIS geometry or business behavior.

| Module/path | Disposition | Reason |
|---|---|---|
| scripts/reflux_process.py | Keep Owned/Job; remove ManagedGuiControl | Old Godot control protocol; verify zero remaining code references |
| shared/foundation/configuration.py, config/engine.example.json | Remove after reference guard | Godot-required legacy validator, not active launcher; migrate test to actual runtime config |
| config/runtime.example.json | Update | Active Command Center config supports observer_port, center_port, sumo_home |
| .gitattributes, .gitignore | Update | Retired paths, duplicate rules, external data protection |
| third_party/kenney-car-kit.json | Update active destination; verify pinned blob hashes | Assets relocated to frontend |
| third_party/urban-world-assets.json, REFERENCE_MANIFEST.json, locks/gd0-b | Historical; keep unchanged | Provenance / license / evidence, not active installation |
| .github/workflows/web-integration-ci.yml | Add Urban build | Previous CI built only Command Center |
| apps/urban-simulator/frontend and backend/web_simulator | Keep | Cesium UI, live/static owners |
| maps/compiler/web_geometry.py, web_overview.py, web_details.py, web_native_repair.py, web_elevation.py, web_structures.py, web_environment.py, web_scene_assets.py, web_audit.py | Keep as baseline until R1–R5 replacement accepted | Old geometry/rendering methods; external REBUILD-B entrypoints may invoke them even without direct imports. Replace method, not blindly delete. |
| maps/compiler/build.py, common.py, extract.py, geometry.py, native.py, surfaces.py, corrections.py, packages.py, integration.py, event_engine.py, infrastructure.py | Keep through R6 | Native traffic package and integration baseline |
| shared/geospatial/coordinates.py, render_stream/, urban_world/ | Keep compatibility | Legacy axes used by signal placement and frame adapters, no Godot executable |
| scripts/owner_memory.py, owner_pacing.py | Retain with regression tests; revisit R6 | Legacy pacing/memory utilities not confirmed active; useful performance baseline |
| scripts/run_urban_simulator.py | Keep; remove external REBUILD-B path fallback only after R1 package contract | Existing launch path still used |
| apps/command-center/frontend/public/d2-gis/*.json | Keep for r2 compatibility; replace with revision-bound map data at R6/E2 | cartography.ts loads only map_revision r2, files are historical map snapshots, not R0 data |
| shared/infrastructure/, perception/, graphs/, clusters/, contracts/ and Command Center | Keep | B1–D2 business contracts and E2 baseline |
| docs/development/GD0, GD1 reports, docs/vi, historical ADRs | Keep, label historical | Release evidence; avoid rewriting historical results |

## R1 boundaries
- R1-B/C/D: canonical physical map, road and junction polygons, Ngã ba Huế prototype; separate from SUMO native geometry.
- R1-E/F: footprint-based urban morphology, Cesium static review. Assets decorate rather than replace real footprints.
- R2–R5 generalize to all maps. R6 rebind map-dependent B1–D2 artifacts and traffic. No premature deletion of native/legacy runtime before replacement passes.

CI checks source correctness and production builds; independent reference geometry and browser/native acceptance remain separate. No map regeneration, downloads, long vehicle tests, branch creation, push or merge in this cleanup.
