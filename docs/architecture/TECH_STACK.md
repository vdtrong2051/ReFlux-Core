# Tech stack — active GD2-E1

| Layer | Current stack | Role |
|---|---|---|
| Urban Simulator | CesiumJS 1.133.0, React 19.0.0, TypeScript 5.7.3, Vite 6.1.0 | Offline-capable local browser visualization |
| Traffic | SUMO 1.28.0 + TraCI | Authoritative traffic runtime |
| Backend | Python 3.12 target, FastAPI/Uvicorn | Local simulator and Command Center APIs |
| GIS | Osmium, NumPy, SciPy, Shapely, PyProj; external R0 environment for GeoPackage/DEM | Physical-source reconstruction and traffic map compilation |
| Command Center | Existing React/TS/Vite frontend, SQLite backend | Operations and telemetry; E2 pending |
| Checks | unittest, TypeScript/Vite build; Playwright Core 1.51.1 for Urban review | Separate build, data and runtime gates |

Use `locks/rebuild-a/requirements.txt` and each frontend package-lock for current product builds. R0 processing has its own external environment; do not silently merge it into product dependencies. GD0-B lock is historical provenance, not the active dependency lock. Godot is retired. Do not infer surveyed ground truth or benchmark acceptance from library selection.
