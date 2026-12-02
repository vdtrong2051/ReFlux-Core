# ReFlux-Core
Software-defined, Elastic and Resilient Traffic Infrastructure. S1 contains independent Urban Simulator (SUMO, Python, Godot) and Command Center (FastAPI, React, SQLite), joined by a read-only telemetry channel. S2 hardware later; no real actuation in GD0-C.

C1–C4 merged to `gd0-c/integration` at PR #8, C4-B actual Windows integrated 200/500/1000 vehicle benchmarks passed; synthetic sandbox, not a real Da Nang corridor. Main is unchanged until approved stage merge. C5 managed developer tooling is a candidate until new Windows acceptance.

See [runtime operations](docs/development/GD0/GD0-C/C5/OPERATIONS.md), [current state](docs/development/CURRENT_STATE.md), [Git workflow](docs/development/WORKFLOW.md), and [architecture](docs/architecture/GD0_C_ARCHITECTURE.md). On Windows, `./reflux.ps1 setup`, then `./reflux.ps1 start`; see the operations guide for exact B09 tools and external runtime state.
