# Active compatibility note — GD2-E1

C2 contract below is historical and retained for traffic frame compatibility. `sumo_to_godot`/`godot_to_sumo` name a legacy local-axis transform still used by Cesium adapters; they do not require Godot. R1–R5 physical GIS geometry is a separate source-backed model; never reinterpret lane shape as independently surveyed road boundary.

# C2 map and coordinate contract v1
The derived map is an immutable transport snapshot of SUMO network topology and separately sourced OSM footprints. SUMO stays authoritative; no runtime state is written into this map. Identity is scoped by (map_id, revision, entity type, source ID); source lane/edge IDs are not renamed. Revision is supplied by the publisher; content_hash is SHA256 of normalized deterministic JSON (not a cryptographic signature). A publisher must never reuse a revision for a changed hash. List order of entities is canonicalized; vertex and lane shape order remains significant.

## Coordinate spaces
- Geographic: WGS84 lon/lat degrees, height separately. Importer must supply exact projection adapter derived from SUMO `<location>` metadata. C2 supplies an interface and checks CRS identity; no geographic accuracy claim.
- Projected: east/north/up metres, before SUMO netOffset. SUMO adds netOffset in XY; TraCI coordinates already include it. `sumo = projected + offset`, inverse subtracts it. Heights use a shared vertical reference recorded by the later importer; fixture uses relative heights.
- Map geometry: SUMO metric (x,y,z). Godot: `(x-ox,z-oz,-(y-oy))` using render origin in SUMO coordinates. 1 Godot unit = 1 m. Heading clockwise from north maps to negative Godot yaw for model forward -Z; asset-specific yaw/pivot offsets belong to renderer.
- `Polyline.sample` uses horizontal geometric station, not SUMO logical `lanePosition`; keep `sumo_length_m` separately. C3 must use getPosition3D or validated station mapping and verify vehicle front/pivot offset.
- Layer tags are not metres. No automatic road connections at spatial crossings. The C2 fixture contains disconnected crossing at z=0 and z=6 and a continuous ramp. Actual Ngã Ba Huế elevations and tunnel topology remain GĐ1 work.

## Data and validation
`MapDefinition` validates types, finite numbers, unique IDs per entity type and references, nonzero lane horizontal segments, positive width/speed/logical length, explicit connections and internal via lanes. Connections mirror the importer-supplied graph, not a path planner. C3/GĐ1 must validate physical junction connectivity and multi-via sequences against SUMO; no inferred connections. Building footprint v1 supports simple unclosed outer rings only; no holes/multipolygons or topology repair. C2 checks distinct vertices and nonzero area, not self-intersections. JSON Schema is structural; Python parser enforces additional semantics. A separate exact CRS adapter, full OSM/SUMO importer, junction polygons/mesh, traffic-light links, robust polygon validation and renderer are not implemented in C2.

## Spatial index
Uniform XY grid over lane bounding boxes expanded by half width; query returns sorted candidate IDs filtered by 3D AABB. Conservative candidates, not precise mesh intersections or route eligibility. Uses fixed cell size in metres and capped assignments/query sizes. Large-scale performance and chunk sizing must be measured in C3/GĐ1. No global mutable app state or database dependency.
