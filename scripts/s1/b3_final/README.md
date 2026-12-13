# S1-B3 checkpoint — conditional acceptance

The current M01 source baseline is a render-only finishing candidate over the
geometry-only SUMO recovery. All 14 local technical gates and 110 tests passed;
visual defects remain and are explicitly accepted for continuation to B4.

- Native revision: `native-m01-structure-9ed15d01ae5a47749c96`.
- Scene revision: `scene-m01-final-1d4b553df063e26f0313`.
- Native network SHA-256: `8c269b36d747cfebaf7a24c8fce0ed7976c89d3d29af12f49339f3e71ce836db`.
- Native manifest SHA-256: `46b546a4e789fa84245611a33b5daf81d53b63a219bb028c259aa2d02a26d242`.
- Scene manifest SHA-256: `5c9ddb629f0240982fda51a8bfeffd33d0cb3c9b2d46e6b9ee68d3d4144f5cdb`.
- Technical evidence SHA-256: `af251761ee1f586b661f2da1b600a114ee43992aaf4286996b94790fcd868e71`.
- Local evidence run: `20261213T171516405536Z`.

`maps/native_compiler/structure_{profile,candidate}.py` and `maps/urban_scene/`
contain the verified StructureRecovery implementation. Original B2 core files
are intentionally unchanged. This directory preserves the exact tested
FinalKit finishing implementation, renderer and QA sources, without generated
maps, screenshots or logs. `run_final.py` is the historical M01-specific
driver with pre-checkpoint baseline pins; run the existing local setup kit
for the accepted revision's preview. It is not a generic map compiler.
B4 should consume the canonical modules and extract map-specific driver pins
into configuration rather than duplicating the overlay.
`public/map-preview/` remains the earlier compatibility preview; the final
renderer is `preview/` here.

Run from the repository root using the existing shared Python:
`python scripts/s1/b3_final/verify.py`

Visual debt (not certified): distorted junctions and roundabouts, residual
holes and rough boundaries, ramp transitions, fragmented mesh and limited
presentation quality. The existing native topology, access rules, TLS and
route admission guard must remain intact. B4 may proceed without reopening
B3 for visual-only defects. No physical survey accuracy is claimed.
