# ReFlux-Core
Software-defined, Elastic and Resilient Traffic Infrastructure. S1: independent Urban Simulator (SUMO, Python, Godot) and Command Center (FastAPI, React, SQLite), read-only telemetry. S2 hardware later. No real actuation in GD0-C.

C1–C5 accepted and merged at PR #9 (`7d4bc2d21a890345653fb7fb528323bac575e277`); 305 Windows regression tests and all three integrated 600-tick load tiers passed. C6 is the final foundation candidate; its own Windows/CI evidence is required. Main release requires separate owner approval. Synthetic sandbox only.

Windows: `./reflux.ps1 setup`, `./reflux.ps1 demo`, `./reflux.ps1 status`, `./reflux.ps1 stop`. See [operations](docs/development/GD0/GD0-C/C5/OPERATIONS.md), [C6 acceptance](docs/development/GD0/GD0-C/C6/FOUNDATION_ACCEPTANCE.md), [current state](docs/development/CURRENT_STATE.md), [architecture](docs/architecture/GD0_C_ARCHITECTURE.md).
