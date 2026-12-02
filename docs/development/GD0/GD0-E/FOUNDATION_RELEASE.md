# GĐ0 — Foundation release

D3 accepted and merged PR #13; feature `ebef4c401c0ce1a50a41a5bc34760b92243d3e4c`, integration `ea31fd7950e183fb00c45ed79b5a0c7f17a2ab80`, tree `8db22616e4d9115589cf2bd827eeac91fb1c455a`. Five D3 CI workflows succeeded. E changes docs and acceptance tooling only; no product runtime or B09 changes.

E Windows acceptance completed on the exact accepted tree; freeze and main promotion require successful release CI/PR. Fresh E gates: regression and locked environment, documentation link/image provenance, static audit, existing D3 browser preflight and benchmark, 180-second headless SUMO/D1/D2 stability. No 30-minute repeat. C6 long soak and D2 signal/lane native acceptance retained, with their original scopes. The headless run does not prove long-term memory stability or rendering under 3-minute control. Owner approved promotion of the accepted foundation to main; retain GD0 as the immutable historical branch.

See [Vietnamese documentation](../../../vi/README.md) for reader-facing documentation (path relative to this file: four levels to docs, see root README). E measured results and source provenance are recorded in [performance baseline](PERFORMANCE_BASELINE.json) and [accepted provenance](ACCEPTED_PROVENANCE.json).

Windows E: 461/461 tests; 12/12 stages; UI 600/600 ticks, 1,000 vehicles; headless 1,800 ticks, 180.03 seconds, 12/12 gates. PR #14 merged at `8fb02c6ac98cdaa931d7072ff1da5407af96cedd`. Original E push CI run 46921794155 failed before tests because Ubuntu 26.04 lacked Python 3.12.10; release CI pins Ubuntu 24.04 without changing B09. This release correction is documentation/CI only; no new runtime acceptance is claimed for a different product implementation.
