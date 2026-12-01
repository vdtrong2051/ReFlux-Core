# Reference utilization — E1 candidate

| Source | Actual component | Method / status |
|---|---|---|
| Kenney Car Kit | sedan.glb, colormap.png, License.txt | Reused from C3-C1; B07 byte hashes |
| Kenney City Kit Roads | road-straight.glb, colormap.png, License.txt | Import pinned B07 sample; private decorative pads only |
| Kenney City Kit Suburban | building-type-a.glb, colormap.png, License.txt | Import pinned B07 sample; normalized buildings |
| Kenney City Kit Commercial | building-a.glb, colormap.png, License.txt | Import pinned B07 sample; normalized buildings |
| Kenney Prototype Kit | shape-cube.glb, colormap.png, License.txt | Import pinned B07 sample; bridge support visual |
| ReFlux C2/C3-B | coordinate transforms, strip/polygon triangulation | Reused product code |
| ReFlux C3-C2 | local asset-part collection/normalization pattern | Adapted product code for static batches |
| ReFlux C3-D | theme, workspace, control lifecycle | Extended product code |

All Kenney entries are conditional until local hydration, SHA256 verification and Godot import. Exact paths, hashes and attribution URL in `third_party/urban-world-assets.json`; B07 licenses included byte-for-byte. No extra source repository was cloned/copied into the product in E1.

GD0-A inventory consulted for `godot-osm-city` (assets/shaders/road_asphalt.gdshader, building_facade.gdshader, footpath.gdshader), `godot-road-generator` (addons/road-generator/nodes/road_container.gd, road_segment.gd), and existing OSM/traffic visualization candidates. These are inventory-level observations, not a source-level review or implementation reuse. Road Generator and general OSM processing remain deferred. Other repositories retained for later tasks. Author permission register applies; no unclear-license external code or assets redistributed by E1. No claim that every reference has been utilized.
