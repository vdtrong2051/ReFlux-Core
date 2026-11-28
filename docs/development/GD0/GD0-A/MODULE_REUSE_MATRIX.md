# Module reuse matrix
Nguồn: `GD0A_source_evidence_20261128T062610Z.zip` (summary.json, files.tsv, symbols.tsv, manifests.json). Trạng thái tính đến 28/11/2026. Đây là static inventory/thiết kế, không phải kết quả build hoặc runtime.

| Repo | Chiến lược |
|---|---|
| godotengine/godot-demo-projects | REFERENCE / ADAPT candidate |
| fastapi/full-stack-fastapi-template | REFERENCE |
| TheDuckCow/godot-road-generator | PLUGIN PoC candidate |
| czoka/traffic-sim | REFERENCE only |
| 808baul/godot-osm-city | ADAPT candidate |
| webgl-games/opencity | ADAPT candidate |
| TheAndreyZakharov/UrbanFlow-AI | ADAPT / REFERENCE candidate |
| jeroenvanriel/traffic-viz | REFERENCE only |
| sidewalklabs/sumo-web3d | REFERENCE only |
| GitCript1c/Traffic-Light-System | ADAPT candidate |
| adityatawde9699/FlowSyncAI | REFERENCE only |
| truongNgn/smart-traffic-light-system | REFERENCE only |

L1: Godot, SUMO, Python, FastAPI, React, Vite, SQLite, pytest, Vitest. L2: road addon và Kenney sau PoC/license check. L3: module projection/camera/SUMO helper/telemetry bus sau source review. L4: tự triển khai từ phương pháp. L5: ReFlux protocol, clock, authoritative runtime, safety interlock, command lifecycle, authority/cluster/UAV/fallback nghiệp vụ. Không import cả repo. Không phụ thuộc folder references khi sản phẩm chạy.
