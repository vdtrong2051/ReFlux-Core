# ReFlux — active GD2-E1 reconstruction instructions

Work on `gd2/rebuild`; the audited Cesium checkpoint is 6cdcfd0. Read `docs/development/REBUILD_A_EXECUTION.md`, `REBUILD_B_EXECUTION.md`, and `docs/development/GD2/E1/REPOSITORY_AUDIT.md` before modifying map or runtime modules.

R0 supplies multi-source candidate GIS data outside Git. R1 builds the reference district; R2–R5 generalize physical roads, structures, urban morphology and four-map compilation. R6 integrates traffic and B1–D2. SUMO owns traffic topology, legal movements, and vehicle state; do not use legacy SUMO lane ribbons as independent physical road evidence. The canonical physical GIS model and traffic model must agree on identity, coordinates and connection mapping. Distinguish sourced, inferred and unresolved geometry. R0 conditional acceptance is not surveyed ground truth.

Use CesiumJS + React/TypeScript/Vite, Python and SUMO/TraCI. No Godot dependency. Keep Command Center and B1–D2 contracts; no E2 redesign during E1. Preserve historical evidence and licenses; never delete still-referenced modules. Runtime maps, raw source data, cache and Evidence remain outside Git. Keep commits scoped; no automatic push, force reset or destructive clean. Report gate results using actual evidence, not test counts alone.
