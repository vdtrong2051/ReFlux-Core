# GD0-C6 — Final foundation acceptance contract

**CANDIDATE, not runtime PASS.** Baseline C5 PR #9 merge `7d4bc2d21a890345653fb7fb528323bac575e277`. No product runtime, UI, dependency lock or data ownership changes. C6 is audit, test tooling and documentation. The external candidate-tree-bound evidence and subsequent GitHub CI establish acceptance. A PASS from a disposable clone is not a main merge or a real-world deployment approval.

## Responsibilities

| Actor | Work | Output |
|---|---|---|
| ChatGPT | Targeted source review, code/test implementation, exact manifest, offline tests, interpret evidence and review blockers | Apply Kit, audit notes, final evidence review |
| Windows operator | Stop own prior managed ReFlux if running, sync integration, execute one `run.ps1`; approve COMMIT/PUSH only after gates | Clean-clone, actual Windows stage reports and evidence ZIP |
| Automation | Fresh remote clone, candidate tree comparison, exact B09 install, audit, negative network probes, 305 legacy tests + new C6 tests, managed lifecycle, real SUMO tests, 30-minute soak, diagnostics | PASS/FAIL/NOT_RUN and hashes, no fake PASS |
| GitHub | Portable original CI plus C6 tests/static checks on PR | Successful CI, PR review/merge |
| Project owner | Approve PR merge; decide own source licensing and main release separately | Approval, no automated main merge |
| Codex | Not used by default; independent review optional with separate authorization | NOT RUN unless separately requested |

## Stage gates

1. Remote integration clone at pinned SHA, no pre-existing venv/node_modules/database/Godot cache; apply exact candidate Git blobs to disposable local commit. Setup/doctor B09, build, no tracked modifications. Native tools only inherited. The clone commit is not pushed; final feature commit tree must match.
2. Inventory all tracked paths, Python AST syntax/import boundaries, high-confidence tracked credential signatures, assets/installed package license evidence, exact public package advisories via OSV, negative local API/WS probes. Missing metadata or any exact-version advisory requires review; no auto-upgrade. Source license choice and distribution approval are owner decisions. Local trust is not remote authentication.
3. Fresh 305 regression tests, TypeScript/build/asset checks and 22 C6 portable tests. Fresh C5 managed acceptance and C4-B automatic functional acceptance. Prior visual confirmation retained because UI code unchanged.
4. Actual integrated C4-B 200/500/1000 vehicles, 600 ticks, all existing thresholds. Fresh C4-A actual SUMO/FastAPI slow-observer benchmark; no Godot/browser FPS inferred from this test.
5. Ten real managed demo start/stop cycles, five backend restarts during one run, five distinct actual SUMO owner resets (headless reset harness), no forced shutdown, no process/port leak. C5 test also covers sentinel, backup/restore and duplicate/port checks.
6. Soak: 1000 active vehicles by tick 10 through tick 18000, 10 Hz, simultaneous Godot, FastAPI and Chromium, deterministic legal extended routes, no safety override. Actual wall-clock first-to-last duration 1798–1810s. All 600-tick windows: receipt/draw loss <=5%, p95 receipt/draw <=250 ms, p95 owner step <=100 ms, final tick delivered/drawn; browser FPS median >=30 and p95 frame <=50 ms overall. No false stale or identity/signal mismatch. Existing 600-tick Godot FPS gates remain; soak does not collect per-frame Godot timings. Browser probe drained every 5s in Fix01, with CDP isolated in a dedicated event-loop thread and trace disk writes off the owner loop; compact signal hash oracle; all chunks retained. A hidden page invalidates a run only when owner and receipt gates remain valid; no fabricated ticks. Soak is not a real-city demand simulation.
7. Whole explicit Windows Job private bytes: samples every 10s, >=24 valid samples each at minutes 5–10 and 25–30 and >=120 post-warm-up. Median growth <= max(20% of early median, 256 MiB) AND linear trend <=16 MiB/min. These are engineering screening thresholds, not proof of no leaks; includes bounded test instrumentation. Zero descendants after clean shutdown.
8. Evidence integrity and tree match; no commit while any gate fails. CI after push must succeed before PR merge.

Original C6 resume policy: reuse only hash-verified stages for identical candidate and environment. Fix01 exception is a narrowly scoped, verified migration of the eight previously passed groups because only C6 test tooling/docs changed; fresh targeted static audit and 12 targeted unit tests are mandatory. Advisory evidence is dated to the original run and is not a fresh advisory query. Invalid/failed stages rerun in new attempt directories; no blanket deletion. If failure is real (e.g. gridlock/teleport in long fixture), report and review, never silently reduce 1000 vehicles or disable safety.

See external `suite_report.json`, `clean_clone.json`, stage-result files and raw runtime evidence for measured outcomes. Not yet a final release certificate. Main approval remains separate.

## Fix01 scope
Original C6 eight completed stages are retained with exact prior raw local record hashes and environment fingerprint. Only Fix01 targeted tests/static audit and the failed soak are run. Dedicated scaled synthetic perimeter-cycle fixture, bounded headless 18000-tick qualification, and exact fixture hash attestation before/after GUI soak. The 600-tick original-city benchmark is separate, unchanged. No change to 1 s active stale threshold or SUMO teleport/safety.
