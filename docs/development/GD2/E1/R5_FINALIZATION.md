# ReFlux R5-Finalization — ApplyKit

## Scope and evidence

Uses the completed R5 Fix03 `Maps` tree from `GD2-E/Evidence/E1/Reconstruction/R5/Fix03/LATEST.json`. No R0 download, no full cell compilation, no SUMO simulation. No Git reset, commit or push. Original map data are read-only: the Finalization overlay references unchanged GLBs by checksum and writes only new metadata, overview LOD, and optionally textured road/sidewalk GLBs. Keep the original Fix03 map tree intact; the overlay is not portable without it.

P1/P2: explicit overview terrain LOD from existing mesh (3,200 triangles per map, texture from plan-view projection), prioritized lazy layer metadata, detail only when approaching or choosing a detailed camera, corrected contentless hierarchy traversal, cache validation and HTTP gzip for JSON. Full detailed view at overview is available via the **Chi tiết 3D** button; far LOD intentionally shows building footprints as raster, not extruded buildings. Detail geometry remains available at UAV, street, top and landmark views. First preview, rendered geometry and settled state are separate measures. Existing GLBs unchanged except textured copies in overlay. No Meshopt/Draco or tile merging implemented.

P3: use actual existing asphalt/paving JPEG if found under frontend `public/assets/visual_v2` or `dist/assets/visual_v2`; restore UV in UTM49N on road/sidewalk copies, preserving POSITION/NORMAL values exactly. Other materials unchanged. Missing textures reported, not generated or silently substituted. Textured copies take additional disk space, no full mesh duplication. Optional `-NoTextures` skips that work, starting a fresh run.

P4: picks source-road-backed street camera and creates named bridge/tunnel camera presets; audits existing bridge grade and unresolved tunnels, lists affected cell IDs. **Does not rebuild high-grade bridge/hole geometry or create landmark models**. These cannot be corrected by merely adjusting merged GLBs without risking continuity or clearances; no claim that those gates pass. Existing R4 reference kept separately. Source named structures are camera targets, not new models.

P5: discover network from `_setup_ReFlux/REBUILD-B/runtime.json` (data path), `REFLUX_MAP_ROOT`, then bounded project/setup search. Prefer configured exact `mXX/network.net.xml`; fallback only when a map has one distinct network checksum. Optional `-Networks` accepts JSON object of exact m01–m04 network paths. Runs existing source-ID lane binding and adds conservative internal connector and signal stop-line candidates, with bridge/tunnel review flags; does not certify clearance against detailed geometry, remap all GD2 sensors/UAVs, or run SUMO. Missing or ambiguous inputs are reported. No random network selection.

P6: browser audit checks real `tileVisible` events, nonzero memory, correct active representation and canvas pixels before timing; screenshots, 4 views per map, moving camera FPS, repeated map switches. Browser cache remains enabled. Performance thresholds are objectives; runtime/geometry/binding acceptance are separate. A successful exit means overlay and visual runtime completed, not all P4/P5 gates passed.

## Windows execution

```powershell
$repo='E:\1_BigProject\ReFlux'
$setup='E:\1_BigProject\_setup_ReFlux'
powershell -NoProfile -ExecutionPolicy Bypass -File .\Run-R5Final.ps1 -Repo $repo -Setup $setup
```

Resume with `-Resume` using the same inputs; no completed overlay is rebuilt if checksums match. Baseline and output overrides: `-Baseline <Maps path>`, `-Out <folder>`. `-NoBrowser` is diagnostic only. `-Networks <json path>` optionally supplies four explicit networks; example `{"m01":"E:/path/m01/network.net.xml",...}` (provide real paths). Runner does not install npm/Python packages. It requires current R0 venv and frontend dependencies already present from Fix03. Original Fix03 source changes accepted only if their checksums match, modified files backed up under `Backup`.

Result `GD2-E/Evidence/E1/Reconstruction/R5/Finalization/LATEST.json` points to overlay root, report and compact evidence archive. Send `R5_Final_Evidence_*.zip`, not R0 or entire map tree. `R5_FINAL_REVIEW_REQUIRED` = overlays and runtime check completed, physical review still required. `R5_FINAL_PARTIAL` = some overlay or browser did not complete. `EXECUTION_FAILED` = preflight/build error. Review `NETWORK_DISCOVERY.json`, per-map `R5_FINAL_MAP.json`, `R5_FINAL_GEOMETRY.json`, and `R5_JUNCTION_SIGNAL_BINDING.json` if available.

## Verified here

97 cumulative Python tests pass with NumPy scalar deprecation warnings raised as errors. TSX transpilation and Node syntax check pass; full Windows Vite build and Cesium browser not executed here because the user's installed node_modules and complete map data are not available. Actual reference R4 scene (18,136 footprints, 1,097,653 detailed triangles from local replay) and actual R5 Mẹ Nhu subset (1,054 footprints, 47,563 detailed triangles) successfully postprocessed. Reference 1,086 checked source files; test texture in subset is a synthetic JPEG only for UV preservation validation. No measured Windows load speed claim. Real M01–M04 metadata and previous reports inspected; full map GLBs remain on user's computer. See `LOCAL_VALIDATION.json` and `TEST_LOG.txt`.
