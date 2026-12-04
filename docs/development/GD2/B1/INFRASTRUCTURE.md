# GD2-B1 — Infrastructure Foundation

Baseline: `8f1c6a1585b83e9fba6355de45a20250765e3471` (GD1). Scope: shared configuration/compiler and pure state contracts. Acceptance requires actual R2 compiler/check evidence, then PR CI. No claim of live devices, FOV, AI or product UI in B1.

## Use and ownership

`python scripts/gd2b1_catalog.py --check` validates four generated `config/infrastructure/gd2-b1/m0*.json` sidecars using the existing `geometry_pipeline.map_packages.load_package` (including R2 manifest, repair ledger and native topology). `--write` creates absent sidecars and refuses differing existing ones. Treat all sidecars as modeled, not surveyed; map identity includes native network SHA256 and both existing map/geometry hashes. Config hash excludes its own field. No R2 edits, route edits, new SQLite tables, authority grants, control gateway changes, or extra processes. The existing registry is not automatically populated; `registry_id` is reserved/null until the reviewed C/E binding. No second mutable registry. C/E consumes the validated sidecar as map configuration; runtime observed state belongs to simulator device adapter.

## Placement policy

M01 3 stations/18 cameras/4 VMS; M02 and M03 each 2/12/3; M04 2/8/2. One logical docked four-role UAV group per station, common station anchor; `NOT_DEPLOYED`, no effective service link. Station cabinet uses station anchor (separate visual offsets in E1). Cameras ranked by named event ways, native controlled approach, fixed probe route frequency, then length; stable lane ID tie break. Select diverse positions at 100/50/20/0m spacing; no guarantee of a particular spacing if constraints force fallback. No geometry inferred connectivity. Stations chosen by farthest camera hubs; station ownership by closest hub is **configuration only**, not topology clustering (D2). VMS on a subset of camera target lanes; no compliance effects. All native TLS IDs must be retained and have incoming controlled lanes; no synthetic M04 signals. Coordinate frame SUMO east/north/up and heading clockwise from north. Lane station is horizontal geometric distance, not TraCI logical position. Modeled lateral offsets and height are not verified pole/sidewalk sites; E1 visual placement review and B2 visibility validation required. RGB-D/detector subtype reserved, no instantiated field-calibrated RGB-D. Sidecars compiled from accepted maps on local machine, not bundled fabricated IDs.

## State/contract

Nominal capability lists are not active capabilities. `DeviceHealth` starts UNKNOWN, rejects old sequence/sample/invalid health; recovery without a fresh sample does not imply observed. B1 returns zero active capabilities for every device (no live adapter). `VmsState` distinguishes desired and readback versions/message/ack; no application transport or authority to change signal timings. `disconnected()` retains historical readback and marks ACK unknown. Actual simulator readbacks and map/run identity envelope belong to C/E. No native owner calls, frontend API change or dependency change, so native runtime gate is N/A; targeted integration remains C/E.

## Evidence and coverage

Compiler report gives device counts, focus lane length, external lane length, nominal union/overlap/unassigned focus length. These are geometric lengths of declared segments only, not camera FOV, actual detection or entire traffic network coverage. Initial unique camera lane selection means no intentional overlap experiment; B2 creates controlled overlap fixtures/coverage. No cluster boundary reachability claim before D2. Test fixtures are synthetic and are not M00 native validation. Independent CSV dataset and AI remain R. Fixture tests check map identity, parent relation, duplicates, bad lane/position, role/capability, TLS binding, config hash, VMS and device state. Four real-map tests execute on the actual checkout via ApplyKit and CI. No hardware or vehicle-motion evidence in B1.

## Handoff to B2

Read `shared/infrastructure/catalog.py`, validated four sidecars and evidence `map-summary.json`. Reuse SUMO axes, horizontal geometric offsets, stable resource IDs and canonical hashes. B2 introduces actual FOV/masks/crossing/queue/observation contract; do not mistake nominal segments for visible coverage. Do not add sensor/AI to owner hot path without bounded adapter. Preserve the config-only vs readback distinction and no active UAV. No edits to GD1 release manifests.
