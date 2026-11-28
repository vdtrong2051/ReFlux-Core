# GD0-B — Technology validation
Run in external setup sandbox, not product repo; first verify environment and license/source gate for any copied addon. Proposed thresholds are engineering targets, not measurements.
| PoC | Input | PASS evidence |
|---|---|---|
| B01 | Godot executable original + simple scene | GUI + headless exit 0, record renderer/GPU and FPS 60s |
| B02 | Python 3.12 venv + SUMO 1.28 synthetic network | 100 steps, vehicle IDs/positions, clean close, no orphan SUMO; import path/version recorded |
| B03 | Godot WebSocket client + simulator minimal server | receive snapshot, show 1 vehicle/TLS; orientation known vectors; reconnect |
| B04 | Vite React/TS + FastAPI | build success, live telemetry, disconnected indicator, no external service |
| B05 | Two independent backends + 1 mock TLS | valid request ACK/result, invalid/expired/duplicate rejected or dedup, no unsafe phase; restart/reconnect snapshot |
| B06 | Road addon 0.9.5 + synthetic lane shapes | editor import, generated mesh, 4 junctions test candidate; mapping tolerance proposed 0.25 m lane center on test shapes; fallback native mesh if fails |
| B07 | Kenney 1 sample each of 5 packs | verify local license; import, scale/orientation/material; no missing textures |
| B08 | Both apps + SUMO/Godot concurrently | 200 vehicles target; 1080p >=30 FPS median over 60s, p95 frame time <=50ms target, report RAM/CPU, lag/drop rate; 500 stress optional |
| B09 | Package/dependency lock | clean venv install, pip check, npm ci/build, frozen resolved versions, evidence log |

Order B01–B04, B05, B06–B07, B08–B09. If addon fails, do not block entire architecture: select native lane mesh and document ADR. If engine performance fails, reduce asset draw calls/instancing before changing engine. GD0-C only after mandatory PoCs and architecture decision. GD0-D formal protocol, GD0-E acceptance T0.1–T0.6 and negative tests. S1 simulated only; no claims of traffic safety certification.
