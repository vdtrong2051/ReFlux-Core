# Current state — C6 foundation candidate
C1–C5 COMPLETE & MERGED. C5 commit `487f5a45577cfa89e0a07073dbb1ee18a0db6b83`; PR #9 merge `7d4bc2d21a890345653fb7fb528323bac575e277`; PR CI success 46823037275. Actual Windows evidence `GD0C5_evidence_PASS_20261202T060520175772Z.zip`: 305/305, real 200/500/1000 simultaneous 600-tick load tiers, zero drop, 1000 vehicles p95 Canvas 38.89 ms / SUMO step 40.33 ms, explicit Job attestation and zero orphan/forced exits, independent/combined startup, backup/restore, restart recovery. C4 visual acceptance retained.

C6 adds audit/acceptance tooling and docs only, no product/core or lock change. C6 Windows clean clone, security/asset/dependency review, repeated lifecycle, full regression, long synthetic soak and fresh CI are pending; PASS is established by external evidence bound to the exact candidate tree and subsequent GitHub PR. GD0-D command lifecycle and GD1 actual corridor remain out of scope. Main unchanged until owner approval.

C6 Fix01: initial eight groups passed on original candidate, soak failed; retained evidence must be verified against original stage and runtime fingerprints. New targeted unit/static audit and soak remain pending.

## C6 accepted / D1 candidate
C6 PR #10 merged at `701b8dffaf1ddcdea45e5bd88927ea627d492648`, accepted tree `95c94740b9843cf9747606ece0c56a0e7452b008`, feature `dcc8b45daa0680cd3294b2f4207d990606830df1`; CI 46838091574 and 46838091691 success. Windows `GD0C6_evidence_PASS_20261202T072427874610Z.zip`: 339/339, 18,000 ticks, 1000 vehicles, zero receipt/draw drop, false stale, teleport, collision or forced exit; synthetic expanded soak fixture. Historical C6 pending text above is superseded by this acceptance. D1 candidate: separate local command gateway, immutable contract, bounded retries/queues, durable journal, read-only PROBE. Windows/CI D1 pending. D2 owns traffic mutation and authority. Main unchanged.

## D1 accepted / D2 candidate
D1 PR #11 merge `752d4d081d488d5d58d59a835e945393447f1ece`; feature `f916c118fa37d77fd481bd4197a0a3579391c56b`; CI success 46894026601, 46894026659, 46894026468. Windows Evidence `GD0D1_evidence_PASS_20261202T133622866559Z.zip`: 368 tests, 20 actual PROBE, p95 ACK 29 ms and decision 47 ms, zero forced/orphan processes. D2 adds opt-in local delegated policy, native-program signal timing, guarded lane changes and bounded lease fallback. Windows D2 runtime acceptance pending; D3 UI and real corridor deferred.

D2 accepted at 9a231051131bce371d57a7f1ba8cda78ef469ec7, PR #12 merged fc5983a114b359572c20f9c909b9f945b437d985; 423 accumulated tests and 14/14 live gates. D3 candidate: operator workspace, policy draft (no activation), current lease presentation and integrated 1000-vehicle benchmark pending.

## D3 accepted / E release candidate
D3 PR #13 merged `ea31fd7950e183fb00c45ed79b5a0c7f17a2ab80`, feature `ebef4c401c0ce1a50a41a5bc34760b92243d3e4c`, 5/5 CI success, 452/452 Windows tests and 600/600 integrated UI ticks at 1000 vehicles. E documentation and short integrated acceptance pending external Evidence and CI. No runtime or lock change. Main unchanged.

## GĐ0-E Windows accepted / foundation release
E PR #14 merge `8fb02c6ac98cdaa931d7072ff1da5407af96cedd`; Windows PASS 461/461, 12/12 stages, 600/600 UI ticks at 1000 vehicles, 1800 headless ticks at 1000 vehicles. Evidence `GD0E_evidence_PASS_20261202T155543194020Z.zip`; accepted tree `34d89729324627f7f58ba93fac35d05c1dccab0e`. Original E push CI 46921794155 failed at setup-python on Ubuntu 26.04; release correction pins Ubuntu 24.04, updates documents, and requires CI success before promotion to main. Owner approved main promotion and retaining only main/GD0 after verifying ancestry. GD1 follows release; real-corridor limitations remain.


## GD2-B1 infrastructure candidate
Map-bound modeled device sidecars and pure health/VMS contracts; GD1 baseline retained. Acceptance is determined by external B1 precommit evidence and subsequent PR CI. B2/C/E integration, active UAV, perception and AI remain pending.


## GD2-B1 merged / B2 candidate
B1 PR #26 merged `8c4c5d23d8617e5e2f9c9f3cc795c43490f6ab6d`, Windows 23/23 unit and 4/4 R2, 816 configured entities; integration push infrastructure CI 47273656286 success. B2 adds shared virtual sensor engine, coverage and aggregate observation contract. Local native evidence and PR CI determine acceptance; operational transport/Station Agent and integrated performance remain C/E/F.


## GD2-B2 merged / C candidate
B2 PR #27 merged `ef96cde2e7d260b8558b5c06e261f5170d2c8b29`; B1/B2 postmerge CI success, Windows 40/40 B2 unit, 4/4 R2, native M01 and E1/E2 passed. C candidate adds worker, separate perception transport and operational API, logical Station Agents, fusion and fault/recovery. Windows headless integration and PR CI pending; E2 UI and E/F two-app 1000 load pending.


## GD2-C merged / D1 candidate
C PR #28 merged `8c85344000070aaedf4a5450fcb8ece710084cd5`; B1/B2/C postmerge CI success (47339707789/47339707863/47339707809); Windows C 35/35 unit, 4/4 layout, 21/21 native. D1 Fix01 candidate adds map-bound traffic/infrastructure graphs, sparse R(t), criticality, modeled event notice and read-only graph API. Native D1 and CI pending. D2 partition and E UI remain deferred.


## GD2-D1 merged / D2 candidate
D1 PR #29 merged `73ef1b258cdd69de38eff9237a443b374f306b5f`; Windows Fix01 131/131 regression, 4/4 maps, 19/19 native and postmerge CI success. D2 candidate: deterministic topology clusters, explicit directed cuts, scoped endpoint exchange and cluster API. Windows D2 and CI pending. E1/E2 remain deferred.


## GD2-D2 merged / E1 candidate
D2 PR #30 merged `132006b60ed3dfecca4bac6cfe7a36749b39b021`; Windows 169/169 regression, 4/4 maps, 20/20 native and five postmerge workflows successful. E1 candidate: Godot GD2 device meshes, geometry overlays, local modeled fault controls and native readback. Windows GUI smoke and CI pending; E2 operational frontend and F two-GUI stress remain deferred.

## GD2-E1 R4 execution checkpoint — 2026-12-06

Working-tree implementation on `gd2/e1-urban-simulator`, exact HEAD `cbb7c553fd14954f90d5e0d6b92cfaf0f0eeb21a`; no commit/push/merge. Existing dirty R4 files were retained and integrated. R1/R2 replay remains available; explicit R4 product entrypoint is `scripts/run_simulator_ui.py --manual --revision r4 --output <external-directory>`.

Four official R4 packages preserve 31,332 source edges, 49,576 external lanes and 448 locked OD. All 32 profiles validate; six paired events ran all 12 native arms through original horizons, with actuation/readback/restoration and clean shutdown. Four native Godot scenes, camera input/focus/map switch, camera/station fault recovery and captures passed. NORMAL 60 seconds/map, 1280×720, 100ms ticks: median 59.96–60.00 FPS, frame P95 17.843–17.956ms, owner-step P95 7.346–11.408ms. Peak in this GUI workload was 51 vehicles; it is not 1,000 simultaneous/two-GUI evidence. Headless highway event separately reached 2,258 vehicles. Affected regression: GD2 202/202, R4 31/31, demand/event R2 41/41; suites overlap.

R4 geographic registry uses source CCTV candidate coordinates and explicit inferred mounts/aim; 816 legacy logical entities are accounted for in migration to 183, including 63 real native TLS controllers. Mesh bounded union/junction repair, revision-aware GIS, bridge fascia and modeled tunnel cutaways/portals/retaining walls are installed. Paged map transport retains the 8MiB message limit. No dependency installation or lock change.

Final external evidence destination: `E:\1_BigProject\_setup_ReFlux\GD2-E\R4\Evidence\FINAL_20261206T104155Z`. Release status is determined by its `FINAL_ACCEPTANCE.json`, not this document. Field widths, road furniture, structural clearances and terrain remain INFERRED/NOT_MEASURABLE; no physical acceptance or E2/GD3 promotion is asserted. CPU benchmark-window percentages/GPU utilization were not captured; lifetime RAM counters and exact timing scope are disclosed in evidence. CI is NOT RUN for this uncommitted checkpoint.

Final live CC API verification also passed 4/4 maps at 40 native ticks/map: Observer WebSocket, perception identity/coverage, graph hash, complete canonical cluster membership/cuts, boundary scope/unknown-flow semantics, TLS readback and camera/station loss/restore. Bootstrap reconnects occurred while layouts loaded and are retained in logs; zero-reconnect is not claimed. Final status: **E1_TECHNICALLY_READY**, not E1_ACCEPTED (15 technical gates, four inferred, one not measurable; physical acceptance remains unestablished). Product launchers opt into an atomic four-manifest R4 activation; explicit R2 replay remains unchanged.
