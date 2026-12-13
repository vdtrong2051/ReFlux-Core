# ReFlux S1

ReFlux is a local traffic infrastructure simulation. SUMO owns native movement; the S1 session kernel serializes lifecycle and all actuation. Urban Simulator and Command Center connect to one service, with separate truth and observation views. This A2 foundation does not represent finished map rendering, sensor fusion, optimization or UAV flight.

Windows: reuse the environment installed by S1-A1 at the external setup root. From the repository:

```powershell
.\reflux.ps1 -Map m02
```

The launcher prints distinct local tokens. Open `http://127.0.0.1:8767/urban/` and `/command/` with their respective tokens. The A2 panels expose session connectivity and controls, not final product UI. Run headless with `-Headless 600`. Do not use the previous Godot launcher as the S1 runtime. All run outputs live outside Git.

See [S1 specification](docs/development/S1/MASTER_SPECIFICATION.md), [architecture](docs/architecture/SYSTEM_ARCHITECTURE.md), [testing](docs/development/TESTING.md), and [current state](docs/development/CURRENT_STATE.md). The A1 baseline and historic commits preserve prior development history. GIS and map algorithms are candidates for S1-B; do not use R6 geometry reconciliation in the S1 runtime.
