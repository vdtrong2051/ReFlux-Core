# Open issues
| ID | Severity | Description | Gate |
|---|---|---|---|
| RF-001 | P1 | B08 WebSocket graceful shutdown timeout / CancelledError | C5/C6 must resolve |
| RF-002 | P1 | B04 reconnect after intentional shutdown | C4/C5 |
| RF-003 | P1 | B06 six headless editor exit resource diagnostics | C3/C6 measure; block if runtime leak |
| RF-004 | P0 | coordinate mapping tested only straight eastbound; overpasses unverified | C2/C3 before real map |
| RF-005 | P1 | 4 repositories: user-confirmed author permission for clone and attributed assets, no direct code; public redistribution rights still require confirmation | before any import |
| RF-006 | P1 | B08 simple 200-car scene; C3-C1 16-car live smoke passed; C3-C2 200/500/1000 paired benchmark pending; not real corridor | C3/GD1 benchmark |
| RF-007 | P1 | connector write 403 | local Git / web fallback; do not retry loop |
| RF-008 | P1 | no verified local demand/peak ranking or elevation ground truth | GD1 |
| RF-009 | P1 | SQLite integration and new test dependencies not validated | C4/C5 |
| RF-010 | P1 | Kenney sedan actual front orientation not independently established in C3-C1 overview images | C3-C2 close camera + operator confirmation; fix if reversed |
| RF-011 | P1 | Chunked renderer capacity/cache retention and LOD on arbitrary city maps not verified | GD1 after representative map |

Fix01: Original live run reached only 180 vehicles maximum at all load tiers (10 at tick 10); other gates passed. Fixture was invalid as scalability evidence. Front-to-back 24 m slots, zero departure speed, deterministic speed factor and eager insertion preserve SUMO safety checks. Mandatory headless 600-tick preflight checks exact count from tick 10, no arrivals/collisions/teleports/unavailable states. Model-local 180-degree correction based on screenshot; repeat front inspection. No benchmark thresholds lowered. Re-run Windows acceptance before checkpoint.

C4-A candidate: RF-012 — observer feed/SQLite/API runtime gates A01–A16 require actual Windows evidence; no closure inferred from offline tests. RF-009 remains open pending exact B09 install and SQLite roundtrip. C4-B owns browser workspace and simultaneous-rendering benchmark.

C4-A accepted f39bd1b1d0156c13181322b86d40313d461fb8ae (locked Windows evidence; 22 C4-A tests, isolated SQLite roundtrip, observer lifecycle and actual SUMO). RF-009 / RF-012 C4-A gate passed; broader lifecycle still C5. RF-013 — 1000-car C4-A p95 SUMO step 91.33ms and client delivery 458.91ms; C4-B must independently verify simultaneous rendering and browser receipt/draw <=250ms, no lowering gate. RF-014 — C4-B product dependency install/TS/Vite/Windows UI and integrated benchmark pending; candidate only. No claims about real corridor or operational UAVs.

RF-015 — C4-B 200-car benchmark FAIL: 518/600 drawn, 81 consecutive missing ticks and 8.2s rAF interruption; receipt/draw p95 and Godot passed. Fix01 removes active CDP work, adds receipt/visibility diagnostics and direct redraw, requires fresh Windows benchmark.

RF-015 follow-up: Fix01 600/600 receipts, 514/600 draws, hidden 8.679s. Fix02 isolates browser and invalidates only verified hidden-overlap attempts when independent receipt/owner checks pass; bounded retries, no gate lowering. Two paused-to-stale transitions in prior manual state history are not yet root-caused; automatic functional acceptance checks sustained healthy pause.

RF-016 — Fix03 candidate: Fix02 actual 200/500 PASS; 1000 delivered/drew all 600, but tick-zero stale; first step 1113.15ms. Explicit observer initialization marker and bounded 3s startup synchronization (not fresh). Steady 1s stale and 3s offline remain; actual startup, deliberate fault/recovery and all full benchmark gates pending. No manual UI repeat; prior visual source retained.
