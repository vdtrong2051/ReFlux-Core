# ReFlux R5 Fix03 — scalar compatibility and exact-cell probe

Fix02 tunnel repairs preserved. Terrain.__call__ now returns a Python float for (2,) and an ndarray with the leading dimensions for (...,2). Four scalar call sites corrected; strict NumPy deprecation gate added. Runtime versions recorded. No package updates, no new source acquisition, no SUMO.

## Run on Windows
Extract this archive to GD2-E/R5_Fix03 and enter ReFlux_R5_Fix03. Run .\Run-R5.ps1 -ProbeOnly first: actual R0 data, only the four previously failed grid cells, after preparing regional road profiles. It skips browser and reference conversion. The probe checks camera samples for M01–M03 and bridge clearance samples for M04. Probe status R5_PROBE_PASS is NOT full map acceptance. The full runner prioritizes those four cells and prints per-cell completion. Full run: .\Run-R5.ps1. Resume only a Fix03 full run with unchanged inputs. No cell checkpoint reuse from Fix02 (incomplete maps). Probe output R5/Fix03-Probe and full output R5/Fix03 are separate.

## Local verification
90 tests PASS with NumPy scalar deprecation warnings as errors (NumPy 2.3.5, SciPy 1.17.0). Four synthetic fixtures within exact failed cell IDs run camera, bridge clearance, pier base, scenario anchors, tiles integrity. Real-data Me Nhu subset replay with an injected invalid polygon also passes. Full Windows R0 and actual failed cell geometries are not available locally; run ProbeOnly to validate them. No commit/push.
