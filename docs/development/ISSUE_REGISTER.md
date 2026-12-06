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

C4-B Fix03 accepted `71fd865beaf05db8b56edea6ecceebdc13baf26c`, PR #8 merged at `99e767f44e9b271819fbabef92834c0ee51a822f`; Windows evidence `GD0C4B_evidence_PASS_20261202T051035997901Z.zip`. RF-009/RF-012 C4 scope passed; RF-013/014/015/016 accepted for synthetic C4 target (all 600 ticks delivered/drawn, p95 Canvas 57.23 ms / SUMO 69.09 ms at 1000, no false stale, first-attempt PASS all loads). C5 independently repeats lifecycle and benchmark. RF-001/002 remain open for supervisor lifecycle gate; RF-003 editor-only exit diagnostics C6, RF-004/008/011 actual corridor GD1, RF-005 public redistribution review C6, RF-007 connector writes local Git fallback. RF-006/010 historical C3 evidence to reconcile at C6; no blanket closure. RF-017: C5 managed Windows Job, active shutdown, port/restart/backup/diagnostic gates pending; portable unit tests alone do not close.

RF-017 C5 Fix02: locked setup and 294 tests PASS; standalone CC shutdown PASS; simulator stop failed at implicit Job PID enumeration although explicit owned Job count reached zero. Fix03 removes window enumeration, adds session-scoped cooperative stop and owner readiness, retains exit/TraCI/Job gates. New Windows acceptance required.
Fix03 also bypasses the Windows venv redirector (CPython 3.12 spawn pattern), attests actual interpreter PID, prefix, version and explicit Job membership before executing targets; new Windows acceptance must verify membership and zero processes at shutdown.

## C5 accepted / C6 reconciliation
C5 actual Windows accepted at `487f5a45577cfa89e0a07073dbb1ee18a0db6b83`, PR #9 merged at `7d4bc2d21a890345653fb7fb528323bac575e277`, CI success 46823037275. Evidence `GD0C5_evidence_PASS_20261202T060520175772Z.zip`: 305 tests, all three integrated workloads and zero managed Job leaks/forced shutdown. RF-001/002/017 accepted for C5 tested local lifecycle; C6 independently repeats. RF-003 no resource-leak warnings in reviewed C5 import logs; C6 checks new logs and runtime trend, not blanket editor certification. RF-004 synthetic geometry only; real topology GD1. RF-006 synthetic target accepted, peak demand GD1. RF-010 historical operator visual source must be retained (not inferred from performance). RF-005 asset/license inventory and owner source-license choice separate; no unlicensed reference copy approved. RF-008/011 remain GD1. RF-007 local Git fallback. C6 exact-version dependency advisory and long-run load review pending; new failures recorded in external C6 stage evidence.

RF-018 C6 initial eight stages accepted on unchanged C5 baseline; soak failed at tick 3742 (yield teleport), trace stale at tick 1999; archive checksum export failed. Fix01 test-only fixture, headless validation and bounded diagnostics; original stage evidence retained by exact hash. Windows soak and archive acceptance pending.

C6 accepted PR #10 and Windows evidence `GD0C6_evidence_PASS_20261202T072427874610Z.zip`; RF-018 passed in scoped expanded synthetic soak and corrected archive export. No real-corridor claim. RF-019: C6 temporary candidate commits entered integration; identical accepted source trees verified, histories reconciled by merge PR #10. D1 kit must never push from a disposable workspace; no remote mutation before explicit checkpoint approval, explicit refspecs only, immutable C6/main refs checked. Exact original C6 triggering command not established. D1 command channel is local desktop trust, not production multi-user authentication; D2 formal authority/interlocks pending.

D1 Windows and Git accepted PR #11. RF-019 branch isolation verified in D1 evidence; no force push. D2 candidate RF-020: validate actual native signal progression, lane permission readback, owner-provisioned delegation, lease and backend heartbeat recovery. Local trusted desktop actor selection is not separate identity authentication. Real-world safety certification, adaptive optimization and rerouting are out of scope.

D2 Fix01 accepted: Windows exclusive-file handoff, native lifecycle and 14/14 SUMO gates. D3 new local browser adapter and presentation require fresh tests; no physical device identity, real corridor, independent traffic safety certification, or route advisory in this checkpoint.

D3 accepted PR #13. RF-021 Node 24 reporter mismatch in D3 kit fixed by explicit TAP; D2 Fix01 native file handoff accepted. RF-022 two D3 browser log hashes differ from raw stage records; archive checksums valid, exact cause unconfirmed. E exports raw/exported redaction map. RF-004/008/011 real corridor and RF-005 source license remain open; device authentication and independent field safety certification deferred. E short headless stability is not 30-minute control soak.

RF-021 — E Windows PASS; export redaction provenance resolves E archive log hash discrepancies (does not retroactively root-cause D3). E CI push 46921794155 stopped at Python 3.12.10 unavailable on Ubuntu 26.04. Release correction pins Ubuntu 24.04; verify CI before promotion. No runtime or lock change. Real-corridor geometry/demand/LOD, source license, and physical identity remain open.


GD2-B1 candidate: actual R2 sidecars must pass local compiler/check and PR CI; configured positions are not surveyed sites, nominal target union is not FOV. B2 validates visibility and C/E owns device transport/readback and operational isolation. No new native runtime path or dependency.


GD2-B2 candidate: geometry FOV/range/grade model and explicit masks are modeled, not field calibration or ray-traced visibility. Native M01 fixed-probe and detector fixture gates pending until external evidence. Cross-camera fusion, UNKNOWN/STALE operational projection and worker integration remain C; exact traffic-control benefits not claimed.


GD2-C candidate: aggregate-only fusion is conservative, partial overlap cannot be exactly split without identity/association; no global SUMO IDs. Latest-only transport does not guarantee every intermediate fault event. Actual physical device heartbeat and field accuracy not established. Existing GUI uses legacy diagnostic until E2; new operational API separate. Native owner + CC acceptance pending.


GD2-D1 candidate: modeled road notices derived from approved local GD1-C2 plan and explicit native scheduler phase, not independent road sensing. Class closure replay is distinct from native speed-cap integration. Storage proxy is not receiving capacity; no signal or advisory authority grant. Fix01 addresses native bootstrap RESYNC with retained validated layout, staged readiness and reconnect diagnostics. Full two-app 1000-vehicle benchmark pending E/F.


GD2-D2 candidate: disconnected residual components retained explicitly; balanced frontier trades more native cut edges for more balanced eligible lane counts. No inferred movement flow or receiving flow; boundary endpoint visibility limited and proxy only. GraphService shared, full two-GUI performance still pending E/F. No actuation or physical station delivery claim.


GD2-E1 candidate: visual offsets for co-located configured assets are display-only; no field accuracy, ray-traced occlusion or deployed UAV claim. VMS blank modeled readback; no message/vehicle behavior actuation. New local simulation fault envelope on private owner socket only. Native Godot smoke pending; camera optical view optional deferred; E2/F own full two-GUI performance and operational data isolation.

E1 Fix02: Fix01 native functional/render checks passed; owner step P95 131.663 ms exceeds 100 ms. Prepared layout reuse before Start and per-map profiling added; cause not conclusively established, Windows retest pending.

## GD2-E1 R4 checkpoint — 2026-12-06

- RF-023 — R4 renderer/identity integration: resolved technically in working tree. Native short-edge offset reversal is rendered with bounded union without double asphalt; self-crossing junction rings have a render-only repair ledger. All four meshes and official Godot map switches passed. Canonical native shape/topology is preserved; physical verification remains separate.
- RF-024 — Large R4 wire payloads: resolved technically by 1MiB ordered pages, SHA256 and ACK, bounded 128MiB assembly, unchanged 8MiB message limit. Actual Godot/observer/CC loopback checks passed. Initial float ACK and JSON fixture numeric-array defects were found and corrected; failed attempts remain in evidence.
- RF-025 — R4 initial/switch preparation timeout: resolved by bounded prelaunch preparation of four immutable scenes, removing each cached entry when selected. No running freshness/FPS/owner budget was lowered. Final native NORMAL four-map timing and lifecycle gates passed.
- RF-026 — Physical data confidence remains open: 114 width/count conflicts, 380 mixed-level source nodes, 147 native warnings, inferred relative elevation/mounts/portal dimensions and footprint conflicts have ledgers. No surveyed-width/clearance/mount accuracy or terrain DTM claim. No speculative connection/controller was added to force a count.
- RF-027 — Resource benchmark scope: timing gates passed at NORMAL/60s/map/1280×720, peak 51 GUI vehicles. CPU% by map and GPU utilization NOT_MEASURED/NOT_AVAILABLE; lifetime owner/Godot RAM counters are reported. Headless peak 2,258 is not a GUI stress result. E2/F two-GUI/1,000 workload and field traffic calibration remain outside this checkpoint.
- RF-028 — Native route history: resolved technically. Four-map/four-class guarded setRoute, live closure/reroute/readback/restore and 68 motorway motorcycle negative native queries passed. Explicit reroute action latency 1.484–3.515s is functional evidence, not a 100ms owner-step guarantee during rerouting.
- RF-029 — R4 CC runtime migration: live four-map owner→Observer WS→CC perception/graph/cluster/boundary API checks passed, including fault recovery and canonical membership/cut conservation. Cold layout bootstrap can reconnect before readiness; observed reconnects are disclosed, not suppressed. No claim of zero reconnect, two-GUI stress, or real device delivery.
