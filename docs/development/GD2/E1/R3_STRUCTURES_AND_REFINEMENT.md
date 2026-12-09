# ReFlux GD2-E1 R3 ApplyKit

Apply to `gd2/rebuild` after R2-Reconstruction. Use existing R0 Python and cached R0/R2 outputs. `Run-R3.ps1 -Repo <repo> -Setup <setup>` resolves R2 LATEST.json. No Git reset/commit, no download, no SUMO. Source writes limited to exact checksums or absent targets; backups outside repo. Build and screenshot on Windows are not yet tested here.

R3-A: bounded display-only near-straight road corrections; common seam vertex welding and elevated edge splits; lane marking reprojection; common UV phase and length-limited subdivision before terrain warping. Original source axes/topology remain unchanged; R6 must map display alignment to traffic geometry. Original per-way R2 surfaces and legacy diagnostics remain source/baseline evidence, not the refined render union.

R3-B: low-pass lower DSM envelope, bounded relative height field applied to the scene consistently; no surveyed ground DTM. Preserves Fix02 relative profiles; sampled final clearance does not certify all crossings. 2 of 56 model samples below 4 m; inherited unresolved crossings remain. Long-edge splitting is performed before height warping. Terrain and building appearance are still preliminary.

R3-C: 11 source-tagged water crossings restored with modeled short deck profiles. 56 candidate pier positions screened against all footprint, road, rail, water and sampled lower-deck geometry; railings built on exposed elevated pavement edges. Existing tower/cable concept retained, not as-built. 11 other grade ways unresolved. No structural engineering certification. Short bridge markings are not fully generalized.

R3-D: tunnel compiler with open cuts, covered road, retaining walls, portal header and profile; independent GLB preview. No tagged tunnels in Nga Ba Hue district. On Windows, `r3_tunnel_review` searches cached R0 source roads and binds actual adjacent approaches (up to 8 standalone previews); rejects insufficient source approaches. A failed scan is explicit in R3_RUN_ACCEPTANCE.json, not a hidden PASS. Real tunnel integration, cross-section constraints and distinctive bridges outside district remain for later map expansion. Fixture tested separately.

R3-E: uses existing Cesium static mode and camera/layers; under-bridge camera from sampled clearance. New railings and modeled supports visible by default. Browser runtime awaits Windows. 61/61 accumulated tests passed in replay environment; all 664 scene tiles validated, 616900 triangles. No full map or traffic runtime.

Output: `GD2-E/Evidence/E1/Reconstruction/R3/LATEST.json` and `R3_Run-*.zip` with Physical, Scene, Browser, TunnelReview and run acceptance. `-NoBrowser` compiles without browser. Do not mark R3 visually accepted until actual screenshots are reviewed. Keep existing R2 as rollback baseline.
