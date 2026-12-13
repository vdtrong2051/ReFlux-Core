# S1-A1 migration matrix
| Source | Decision | A1 action |
|---|---|---|
| GD2 integration / GD0–GD1 core | KEEP | Base commit unchanged; preserve runtime/contracts/journal, all scenarios, catalog, perception, graph, cluster, tests |
| E1 shared/geospatial/route_guard.py | EXTRACT | Dependency-free source restriction algorithm for B1 |
| E1 GIS R4 / old R4 scenarios | ARCHIVE | Remain on pinned E1 branch; no copy of obsolete compiled map data; original integration GIS R2 retained |
| Rebuild apps/urban-simulator/frontend | EXTRACT | Source, locked build, assets and receipts; candidate only, no server |
| Rebuild maps/ | EXTRACT/REFACTOR | Source package and offline reference algorithms, including old binding code only for audit; B1/B2 replace compiler orchestration |
| Rebuild locks/rebuild-a/requirements.txt | EXTRACT | Reference; do not install GIS stack before needed |
| Rebuild web_simulator/r62_runtime.py, server | RETIRE/REPLACE | Not imported; A2 owns common kernel |
| Godot legacy source | RETIRE from S1 | Keep baseline source for regression and extraction until replacement; no new Godot environment or execution in A1 |
| Command Center frontend | KEEP/EXTEND | Build existing locked frontend |
| Historical external evidence | LOST/NOT REQUIRED | New smoke evidence only |
| Raw PBF/GIS/terrain | RECOVER in B1 | Source receipts and revisioned shared data; no forced old snapshot |

No wholesale merge. Exact source pins and file hashes generated in MIGRATION_MANIFEST.json. Asset receipts are not a substitute for legal release review.
