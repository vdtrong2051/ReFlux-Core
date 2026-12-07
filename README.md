# ReFlux Core — rebuild architecture (GD2-E1)

A: Fresh PBF → canonical roads → native SUMO network → road surface package.
B: React + CesiumJS Urban Simulator.
C: infrastructure/perception/graph/cluster integration and E1 acceptance.

Run the REBUILD-A kit with the verified original PBF and SUMO 1.28.0.
Runtime map files, raw inputs, caches, and evidence stay outside Git.
Set REFLUX_PYTHON and REFLUX_MAP_ROOT as printed by the installer.

Commands: `./reflux.ps1 doctor`, `./reflux.ps1 build-maps --pbf ... --out ...`,
`./reflux.ps1 test`, `./reflux.ps1 verify-maps --out ...`.
Command Center retains its existing frontend/API during A; no E2 redesign.

## REBUILD-B
Load the external REBUILD-B/environment.ps1 and run `./reflux.ps1 simulator`. See docs/development/REBUILD_B_EXECUTION.md.
