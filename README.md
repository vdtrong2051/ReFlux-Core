# ReFlux-Core
Software-defined, Elastic and Resilient Traffic Infrastructure. S1: independent Urban Simulator (SUMO, Python, Godot) and Command Center (FastAPI, React, SQLite). C6 foundation accepted and merged at PR #10; D1 candidate adds a separate local command channel for non-actuating probes only. Real traffic actuation and authority are D2; S2 hardware later. Synthetic maps only. Main requires owner approval.

Windows: `./reflux.ps1 setup`, `./reflux.ps1 demo`, `./reflux.ps1 status`, `./reflux.ps1 stop`. See [D1 protocol](docs/development/GD0/GD0-D/D1/PROTOCOL.md), [operations](docs/development/GD0/GD0-C/C5/OPERATIONS.md), [current state](docs/development/CURRENT_STATE.md), [architecture](docs/architecture/GD0_C_ARCHITECTURE.md).

D1 accepted (PR #11); D2 candidate adds opt-in simulator-local policy and guarded SUMO actuation. See [D2 control](docs/development/GD0/GD0-D/D2/CONTROL.md). No policy file means D1 read-only behavior. D3 owns operational UI.

D3 adds the local operational workspace; see [D3 operations](docs/development/GD0/GD0-D/D3/WORKSPACE.md). D3 acceptance pending until Windows evidence and CI.
