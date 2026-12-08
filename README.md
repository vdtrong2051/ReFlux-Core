# ReFlux Core — GD2-E1 reconstruction

Urban Simulator: React/TypeScript/Vite + CesiumJS, Python backend and SUMO/TraCI. Command Center: React/TypeScript/Vite + FastAPI/SQLite; B1–D2 contracts retained. No Godot dependency in the active product.

## Current development (`gd2/rebuild`)
- R0: multi-source GIS candidate dataset, conditional acceptance (external Evidence).
- R1-A: Cesium checkpoint `6cdcfd0`, frontend build and seven backend web tests passed. R1-B/C/D is next: reference physical map, roads, Ngã ba Huế prototype. R1-E/F: urban morphology and static Cesium review.
- R2–R5: generalize physical roads, structures, urban morphology, and four-map compilation. R6: SUMO and B1–D2 reintegration. No E2 redesign yet.

The legacy REBUILD-A native compiler and REBUILD-B web compiler remain runnable baseline paths until replacement is verified. Do not treat their mesh geometry as surveyed road boundaries.

## Runtime
Use the external locked environment (`REFLUX_PYTHON`, `REFLUX_MAP_ROOT`, `REFLUX_WEB_ROOT`, `SUMO_HOME`). Run `./reflux.ps1 doctor`, `./reflux.ps1 test`, `./reflux.ps1 build-maps --pbf ... --out ...`, `./reflux.ps1 verify-maps --out ...`, `./reflux.ps1 simulator`, or `./reflux.ps1 command-center`. The existing REBUILD-B environment.ps1/runtime.json remains supported. Static review: `./reflux.ps1 simulator --review m01` (legacy baseline, no vehicles).

Raw PBF, external GIS sources, compiled map packages, caches and Evidence stay outside Git. See [repository audit and ownership](docs/development/GD2/E1/REPOSITORY_AUDIT.md), [current architecture](docs/architecture/SYSTEM_ARCHITECTURE.md) and [technology stack](docs/architecture/TECH_STACK.md). [Vietnamese GD0/GD1 documentation](docs/vi/README.md) is historical, not the active launch guide.
