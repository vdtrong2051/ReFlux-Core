# License audit
Nguồn: `GD0A_source_evidence_20261128T062610Z.zip` (summary.json, files.tsv, symbols.tsv, manifests.json). Trạng thái tính đến 28/11/2026. Đây là static inventory/thiết kế, không phải kết quả build hoặc runtime.

| Repo | Giấy phép cấp repo | Bằng chứng | Quyết định |
|---|---|---|---|
| godot-demo-projects | MIT | LICENSE.md | REFERENCE / ADAPT candidate |
| full-stack-fastapi-template | MIT | LICENSE | REFERENCE |
| godot-road-generator | MIT | LICENSE | PLUGIN PoC candidate |
| traffic-sim | UNRESOLVED | Không thấy license cấp root trong inventory | REFERENCE only |
| godot-osm-city | MIT | LICENSE | ADAPT candidate |
| opencity | MIT | LICENSE | ADAPT candidate |
| UrbanFlow-AI | Apache-2.0 | LICENSE | ADAPT / REFERENCE candidate |
| traffic-viz | UNRESOLVED | Không thấy license cấp root trong inventory | REFERENCE only |
| sumo-web3d | EPL-2.0 | LICENSE | REFERENCE only |
| Traffic-Light-System | MIT | LICENSE | ADAPT candidate |
| FlowSyncAI | UNRESOLVED | Không thấy license cấp root trong inventory | REFERENCE only |
| smart-traffic-light-system | UNRESOLVED | Không thấy license cấp root trong inventory | REFERENCE only |

## Quy tắc
- MIT: giữ copyright và permission notice trong bản sao/phần đáng kể. Apache-2.0: giữ license, attribution, NOTICE nếu có, đánh dấu file thay đổi theo điều kiện giấy phép. EPL-2.0: chỉ reference trong phạm vi hiện tại, không phải cấm thương mại; xem nghĩa vụ phân phối trước khi đổi chiến lược.
- Traffic Sim có license third_party/clipper2, doctest, nlohmann nhưng không cấp quyền cho code ứng dụng. Traffic Viz nhắc EPL của Sidewalk Labs, không chứng minh license toàn repo. FlowSync AI và Smart Traffic Light System không có license root trong inventory. 4 repo này chỉ nghiên cứu ý tưởng/viết độc lập; không copy source, asset, test hoặc biểu đạt đặc thù.
- Godot demos có giấy phép asset theo từng file; OpenCity có CC0 Quaternius riêng; Road Generator có license riêng trong addon và GUT riêng. Kenney: cần kiểm tra file license local cho từng pack trước khi import sản phẩm. OSM data có nghĩa vụ ODbL/attribution riêng.
- 8/12 license cấp root xác minh; 4/12 unresolved được cách ly. Mọi L3 vẫn cần review source body, imports, NOTICE, nguồn gốc asset. Không có production copy được duyệt trong gói này.
