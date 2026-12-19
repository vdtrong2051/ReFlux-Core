# Cấu trúc mã nguồn
| Vị trí | Trách nhiệm |
|---|---|
| `core/simulation/` | Kernel, event bus, chủ sở hữu phiên và pipeline quan sát |
| `core/optimizer/` | Ước lượng trạng thái giao thông, phát hiện ùn tắc/sự cố, điều khiển tín hiệu, định tuyến động và vòng đời quyết định |
| `core/traffic/` | Mạng SUMO, scenario, adapter và trạng thái native |
| `core/perception/` | Cảm biến, quan sát, trạm gác và hợp nhất mẫu |
| `core/infrastructure/` | Catalog, trạng thái thiết bị |
| `core/graphs/`, `core/clusters/` | Đồ thị và cụm điều phối |
| `core/authority/`, `core/safety/` | Kiểm tra quyền, lease, readback và fallback |
| `adapters/websocket/` | REST và WebSocket local |
| `adapters/mqtt/` | Interface xuất quan sát; chưa có broker |
| `apps/` | Hai frontend, các backend hỗ trợ và module tương thích còn cần |
| `maps/` | Thuật toán bản đồ ứng viên cho B, không điều khiển SUMO |
| `scenarios/`, `config/` | Dữ liệu phiên và manifest |
| `scripts/s1/` | Công cụ chạy, kiểm thử và kiểm tra môi trường |
| `tests/` | Kiểm thử theo chức năng |

Không dùng tên phiên làm tên chức năng mới. Các helper còn được import để chạy regression hoặc kiểm chứng dữ liệu giữ lại đến khi có phương án thay thế; không có thư mục archive tài liệu.

`maps/canonical/` định nghĩa dữ liệu nguồn canonical, chuẩn hóa và kiểm kê migration; độc lập runtime. `config/maps/canonical_*` chứa cấu hình vùng, override và schema version 1.

`maps/native_compiler/` chuyển dữ liệu canonical đã nghiệm thu sang mạng SUMO qua bộ nhập OSM và Plain XML; kiểm tra topology, quyền phương tiện, kết nối, smoke và export native geometry. Không sửa kernel hoặc R2.

`maps/road_model/native_adapter.py` sửa cusp offset bằng splice cục bộ theo source axis có hướng; kiểm tra toàn bộ lane trước publication và chỉ sửa shape lỗi đã xác minh. Giữ endpoint và logical SUMO length để bảo toàn ngữ nghĩa vị trí/departPos; final native geometry là đầu vào hình học của scene. Overlap, loop nguồn mơ hồ và giao cắt khác cao độ phải bị từ chối.

`maps/urban_scene/` sinh scene từ native geometry, địa hình và footprint canonical. Preview Cesium local độc lập tại `apps/urban-simulator/frontend/public/map-preview/`; chưa thay viewer runtime R2.\n

AUD-B xác nhận ba application entrypoint:
Urban Simulator từ `apps/urban-simulator/frontend/`, Command Center từ
`apps/command-center/frontend/` và CSGT Web từ `apps/csgt-web/frontend/`.
`reflux.ps1` là launcher vận hành, backend native là source thực thi chính, còn
module D2/legacy chỉ giữ khi dependency audit hoặc test/provenance chứng minh
consumer. Thư mục build `dist/`, `node_modules/` và Python cache không thay thế
source entrypoint hoặc manifest.
B3-R: `surface.py` thực hiện overlay mặt đường theo cao độ; `recovery.py` kiểm toán scene bị từ chối và xuất đối chiếu native/before/after. Giữ nguyên mạng B2.

### B4-1: Map Engine and logical scenario layout
`maps/registry.py` resolves admitted map revisions from `config/maps/catalog.json`.
`maps/scenario_catalog.py` verifies the four logical scenario catalogs; protected
legacy paths remain unchanged. `maps/geometry/` owns constrained road and junction
construction; `maps/urban_scene/reconstruct.py` owns the scene revision pipeline.
The main local renderer is `public/map-preview/`. The B3 checkpoint runner and
legacy compiler/physical modules remain compatibility code, not the new pipeline.
M02 integration is B4-2; this change does not claim live SUMO integration.
### B4-2
Corridor union replaces raw junction fills in the active scene. `maps/geometry/corridor.py`, `maps/urban_scene/reconstruct.py` and `core/simulation/native_session.py` own model construction and native runtime. Scenario demand and event payloads moved to their canonical directories; legacy modules are removed only if their executable dependency audit permits.
# Execution ST-B

`scripts/s1/run_b4.py` là entry point được quản lý trong Git. `maps/execution/`
chứa orchestration, dependency identity, immutable stage store, typed snapshots
và acceptance contract. Dùng entry point trong Git cho các lần build.
Launcher `reflux.ps1 start -Mode native` gọi `scripts/s1/run_native_session.py`.
Catalog pin native và scene. `config/maps/coordination-registry.json` pin
đồ thị theo revision native, với đường dẫn tương đối dưới `Data/Compiled`.
Runtime chỉ ghi dữ liệu phiên vào `Data/Runs` và marker trong `Environment/config`.
Nguồn OSM và DEM nằm trong `Data/Sources`. Dùng Python chung trong
`Environment/python` cả khi chạy công cụ trích xuất PBF ở workspace tham chiếu.

Cache nằm ở `<setup>/Cache/Execution/<stage>/<input identity>/`. Receipt ghi
đúng input, implementation, phiên bản tool, output SHA-256, timing và số đối
tượng. Publication dùng rename cùng parent; artifact đã publish không bị ghi
đè. Journal ghi riêng FAIL/INTERRUPTED; resume xác minh checksum trước reuse.

Scene chia thành carriageways, junction domains, semantic domains, road surface
(triangulation và nhóm tile), road details, terrain, environment, publication/QA.
Snapshot JSON/WKB/NPY giữ thứ tự và float64; không deserialize mã thực thi.
Các thuật toán hình học vẫn ở module cũ. Helper `lane_audit`, `Index`, `verify`,
`compact_tile` và các đường compatibility còn consumer được giữ lại.

Python cũ trong `maps/compiler` và `maps/physical` đã retire sau audit consumer;
README/provenance và protected data vẫn giữ. ApplyKit A1/A2/B4-1 là công cụ
migration lịch sử, không phải dependency của runner hiện tại.

`maps/native_compiler/junction_height.py` tạo native derivative cục bộ từ height field JunctionPatch chung, đồng bộ via-node và export, kiểm semantic/clearance rồi smoke; không gọi netconvert. Physical junction ownership loại internal continuation nodes khỏi owner của incoming normal lanes. Partition semantic giữ grid mặc định và chọn union/clipping không snap cho level có polygon component mất coverage ở representative point khi snap.

`maps/road_model/continuous_surface.py` ghép các nút cùng cao độ qua normal edge ngắn hơn hoặc bằng bề rộng làn. Bộ dựng lần theo connection native để nối hai biên của tuyến xuyên nút, chuyển tiếp bề rộng theo tuyến và dùng miền quét của toàn bộ connector cùng các đoạn nối làm ràng buộc. Các miền cùng cao độ được hợp nhất trước khi chia tam giác. `junction_patch.py` tiếp tục dựng trường cao độ cho các nút có chênh cao. Scene từ pin `verified_native` dùng nguyên network và geometry đã xác minh.

`maps/road_model/port_surface.py` vá khe tại điểm nối làn cùng cao độ theo connection native và thu dần biên ở các làn ngoài kết thúc trước vòng xuyến. Bước semantic domains tiếp tục cắt các đảo nguồn trước khi chia tam giác.

`core/graphs/coordination.py` dựng đồ thị điều phối theo cạnh có hướng và lượt rẽ native. Các nhánh nhỏ chỉ rời đồ thị chính khi chúng bám vào một nút và mọi hành trình xuyên nhánh đều có lượt rẽ thay thế đã tồn tại cho từng loại xe. Các cạnh có ràng buộc lịch sử tuyến, nằm trên demand đã nạp, hoặc phục vụ đèn tín hiệu, vòng xuyến và công trình giao thông được bảo vệ. Cạnh và nút giữ nguyên ID native. Tuyến đã được admission có thể tách thành các đoạn điều phối và đoạn tiếp cận địa phương để khôi phục đúng thứ tự và OD.

### OC-04 Traffic Optimizer
`core/optimizer/` bổ sung `TrafficStateEstimator`, `CongestionDetector`, `CorridorCoordinator`, `AdaptiveSignalOptimizer`, `DynamicRouteOptimizer` và `TrafficOptimizerEngine` chạy đồng bộ trên owner thread qua `IntegratedKernel` và `SumoAdapter` duy nhất. Mọi đề xuất tín hiệu dùng `safe_successor` và `setPhaseDuration` có giới hạn min/max green và Readback; mọi định tuyến động bảo toàn OD, kiểm tra `LaneAccess` và `route_policy_violations`. API local qua `adapters/websocket/api.py` cung cấp `/api/v1/optimizer`, `/api/v1/optimizer/decisions`, `/api/v1/optimizer/mode`, `/api/v1/optimizer/decisions/{id}/approve` và `/reject`. `scripts/s1/run_oc04_experiments.py` chạy thí nghiệm đối chứng ghép cặp trên M01–M04.

### OC-05A Infrastructure Registry & UAV Foundation
`config/assets/asset_registry.json` hợp nhất nguồn asset 3D CC0-1.0 và đánh dấu `PLACEHOLDER_REQUIRED` cho model còn thiếu. `core/infrastructure/` mở rộng thêm `assets.py`, `registry.py` (`InfrastructureRegistry` 13 loại thiết bị, liên kết `native_tls_id` không trùng và kết nối trực tiếp thiết bị cố định tới `GUARD_STATION`), `uav.py` (state machine 11 trạng thái, kinematic/năng lượng theo `simulation_ms`, `GuardStation`, `StationResourceManager` với bàn giao nguyên tử), `contracts.py` (`CameraSensorContract`, `SignalActuatorContract`, `AdvisorySignContract`, `DeviceAuthorityPolicy`) và `runtime.py` (`InfrastructureRuntime`). `IntegratedKernel` và `/api/v1/infrastructure/*` cung cấp dữ liệu chạy đồng bộ trên một đồng hồ duy nhất.

### OC-05B Sensor, Actuator & UAV Behavioral Execution
`core/perception/native_observation.py` thực thi quan sát camera cố định/UAV theo FoV hình học và lưới không gian `VehicleGrid` (trả tổng hợp không lộ `vehicle_id`, tách `FIXED_SENSOR_OBSERVATION`/`UAV_SENSOR_OBSERVATION`/`UNAVAILABLE_OBSERVATION`) cùng cảm biến `LANE`/`EDGE`/`JUNCTION`/`VIRTUAL_DETECTOR` và `LaneCoverageIndex`. `core/infrastructure/uav.py` bổ sung năng lượng theo pha, kiểm tra dự trữ khứ hồi, waypoint/loiter, quản lý dock và fallback mất kết nối/pin yếu/hủy nhiệm vụ. `core/infrastructure/actuators.py` cung cấp `DeviceCommandBus`, `FixedSignalExecutor` (tái sử dụng `AdaptiveSignalOptimizer` + `safe_successor`), lease đèn tạm thời theo host TLS (`UNSUPPORTED_LOCATION` khi không có host), và `AdvisoryBoardManager` (vùng ảnh hưởng, `rho` xác định, đổi tuyến qua `LaneAccess`/`DynamicRouteOptimizer`). `core/infrastructure/assets.py` bổ sung `AssetResolver` portable; `adapters/websocket/api.py` mở rộng thêm `/api/v1/infrastructure/{observations,telemetry,commands,mission,signal,vms}`.

### OC-05C Distributed Resource Coordination
`core/infrastructure/coordination.py` bổ sung `ClusterStationBinder` (liên kết `cluster_id <-> station_id` tách biệt namespace, tận dụng `ClusterTopology` và `service_links`) và `DistributedMissionCoordinator` nối vòng khép kín `Observe -> Detect -> Allocate -> Dispatch -> Observe with UAV -> Optimize -> Execute -> Readback -> Recover` qua `InfrastructureRuntime.step_observe()`/`step_coordinate()` trên `IntegratedKernel` và `simulation_ms` duy nhất. Hỗ trợ phân cấp `IOC -> GuardStation -> COMMAND_UAV -> MEMBER_UAV` giữ liên kết trực tiếp cho thiết bị cố định, ưu tiên camera cố định khỏe, co giãn đội bay `IDLE <-> READY` theo hysteresis/cooldown, bàn giao nguyên tử 30s giữa trạm, tôn trọng chế độ `DISABLED`/`OBSERVE`/`MANUAL`/`AUTOMATIC`, và endpoint `GET /api/v1/infrastructure/coordination`.

### OC-06B Session, Authentication & Transport
`adapters/websocket/auth.py` bổ sung `SessionAuthStore` (ticket bootstrap một lần có thời hạn, cookie `HttpOnly` `SameSite=Strict`, `X-Reflux-CSRF`, kiểm tra loopback `Host`/`Origin`, 3 vai trò `OBSERVER < OPERATOR < ADMIN`, cấm auto-bootstrap `ADMIN`). `adapters/websocket/transport_v2.py` cung cấp `TransportV2Hub` (snapshot/delta/`base_seq`/`seq`/heartbeat/resync, kênh subscription theo chủ đề, hàng đợi event tin cậy tách khỏi frame hiển thị bị coalescing, cache serialize một lần cho snapshot trùng audience/channels). `shared/ui/sessionClient.ts` hợp nhất client REST/WS v2 dùng chung cho `/urban`, `/command`, `/preview/?live=1` và `/native-observation` mà không cần `prompt()`. `adapters/websocket/api.py` bổ sung `/api/v1/auth/*`, `/api/v1/catalog/maps`, `/api/v1/session/map-summary`, `/api/v1/events`, `/api/v1/audit`, `/api/v1/transport/stats` và giữ tương thích V1. `reflux.ps1` hỗ trợ `-OptimizerMode`, `-ReadOnly`, `-OpenBrowser`, `-ForceCleanStale`, kiểm tra xung đột cổng và chờ `/health`.

### OC-06C Urban Simulator & Desktop Application Mode
`adapters/websocket/auth.py` siết chặt đường bootstrap không ticket (chỉ cấp `OBSERVER`, không cấp `OPERATOR`/`ADMIN`) và bổ sung capability hẹp `session.lifecycle` (chỉ cấp qua ticket `ADMIN` cho `app="urban"`), cùng `POST /api/v1/auth/issue-bootstrap`, `POST /api/v1/session/speed` (`0.25x`–`8x` qua `Kernel.set_playback_rate`) và `POST /api/v1/session/switch-map` (hoán đổi nguyên tử qua `SessionService.swap_kernel`, không tạo kernel thứ hai). `scripts/s1/run_native_session.py` phục vụ `/scene/{rel:path}` động theo `ctx["scene"]`, bổ sung `/api/v1/catalog/profiles`, `/api/v1/scene/overlay-devices` và `/api/v1/events/scenario`. `reflux.ps1` hỗ trợ Edge/Chrome App Mode cô lập profile (`start -Desktop`, `open/close -App urban|command`, `-Detached`, `status`, `stop`). `apps/urban-simulator/frontend/src/` thay thế tester S1-A3 bằng ứng dụng React 6 màn hình (`App.tsx`, `cesium_engine.ts`, `tile_queue.ts`, `components/Screens.tsx`, `components/Icons.tsx`, `types.ts`, `theme.css`) gắn một `UrbanCesiumEngine` bền vững và đồng bộ WS v2. `scripts/s1/verify_oc06c_desktop.mjs` và `tests/unit/test_oc06c_desktop_and_security.py` kiểm chứng hành vi thực tế và bảo mật.

### OC-06C.Fix01 Product UI/UX, Localization & Map Rendering Refinement
`shared/ui/` bổ sung hệ thống thiết kế dùng chung cho cả Urban Simulator và Command Center (`tokens.css`, `icons.tsx` một bộ icon SVG chuẩn stroke `1.75`, `i18n.ts` từ điển `vi-VN`/`en-US`, `components.tsx` các component dùng chung). `apps/urban-simulator/frontend/vite.config.ts` cấu hình JSX `automatic` và alias `react` cho module trong `shared/ui/`. `scripts/s1/run_native_session.py` tách `signal_controllers_count`/`signal_heads_count`, kiểm tra `coordination-registry.json` cho cả 4 bản đồ, trích xuất `affected_lanes` từ `actions[]`, sinh preview SVG đường gốc (`/api/v1/catalog/preview/{map_key}.svg`), chọn preset camera vận hành cụ thể từng khu vực và đo timing từng bước `switch-map`. `apps/command-center/frontend/src/session_panel.tsx` bỏ ô nhập token thủ công, tự động xác thực tiếng Việt bằng `SessionClient`. `reflux.ps1` tắt hộp thoại dịch trình duyệt chỉ trong `Default\Preferences` của profile ReFlux.

### OC-06D Scenario & Map Studio, Event Management & Map-Switch Optimization
`core/simulation/static_cache.py` bổ sung `ImmutableStaticCache` (`STATIC_CACHE`, LRU 48 mục + memo hóa SHA-256 theo `(resolved_path, size, mtime_ns)`) giúp loại bỏ việc parse lặp lại `network.net.xml`/`native_geometry.json`/`native.graphs(net)` và băm lại tệp bất biến khi chuyển bản đồ trong `core/simulation/native_session.py` và `scripts/s1/run_native_session.py`. `core/simulation/scenario_studio.py` cung cấp `ScenarioStudioStore` (overlay kịch bản người dùng dưới `<setup>/Data/Scenarios/`, giữ bất biến kịch bản gốc, `config_hash` tái lập) và `EVENT_CAPABILITY_MATRIX` cho 9 loại sự kiện (`7 SUPPORTED`, `2 PARTIAL`). `core/simulation/event_manager.py` bổ sung `OperationalEventManager` theo đồng hồ mô phỏng duy nhất (`DRAFT -> SCHEDULED -> ACTIVE -> RESTORING -> RESTORED` cùng `CANCELLED`/`REJECTED`/`FAILED`), sổ cái hạn chế chồng lấp theo làn và kiểm tra readback TraCI. `scripts/s1/run_native_session.py` thêm khóa `switch_lock`, chuyển đổi có giao dịch (`PREPARING -> STOPPING_OLD_SESSION -> SYNCHRONIZING -> READY`), `/api/v1/cache/stats`, `/api/v1/session/switch-status`, `/api/v1/scenarios*`, `/api/v1/events/capabilities`, `/api/v1/events/managed*`, `/api/v1/map/objects`. `apps/urban-simulator/frontend/src/components/StudioPanels.tsx` thay thế hai màn hình thiết lập kịch bản và sự kiện trong `App.tsx`, hiển thị giai đoạn chuyển bản đồ thực tế từ backend. `scripts/s1/bench_oc06d_map_switch.py` và `scripts/s1/verify_oc06d_live.mjs` phục vụ đo hiệu năng và kiểm chứng đầu-cuối.

### OC-06E.1 Command Center Foundation & GIS Restoration
`apps/command-center/frontend/src/command_center.tsx`, `overview_gis.tsx` và `cc_ext.css` khôi phục khung giao diện GD1-D2 trên `SessionClient` dùng chung (WebSocket Transport V2, tự động bootstrap cookie `HttpOnly`, không còn nhập token thủ công) với cấu trúc 13 mô-đun tiếng Việt, chỉ dùng icon SVG (`shared/ui/icons.tsx` bổ sung `sliders` và `shield`), bản đồ GIS 2D hai lớp Canvas (hình học tĩnh cache một lần + telemetry sống), tìm kiếm/lọc/kiểm tra đối tượng và giữ nguyên toàn bộ tệp GD1-D2 gốc (`main.tsx`, `style.css`, `operations.tsx`, `map.tsx`). `scripts/s1/run_native_session.py` sửa `/api/v1/map/road-network` theo đúng định dạng tuple `road-lines.json` và bổ sung `GET /api/v1/gis/overview` (có cache, tách tâm bộ điều khiển đèn native qua `from_fromLane`/`via`/`junction`). `shared/ui/i18n.ts` bổ sung nhãn tiếng Việt cho toàn bộ enum `device_type` và `provenance`. `scripts/s1/verify_oc06e1_command_center.mjs` kiểm chứng đầu-cuối 4 bản đồ.

### OC-06E.2 Operational Command Center
Nối đủ 13 mô-đun Command Center tới backend thực qua các module TypeScript tách gọn trong `apps/command-center/frontend/src/` (`cc_types.ts`, `cc_charts.tsx`, `cc_modules_traffic.tsx`, `cc_modules_infra.tsx`, `cc_modules_ops.tsx`). `core/simulation/integrated.py` bổ sung bộ đếm phân tích lưu lượng chạy nhẹ trên owner thread duy nhất (`departed`/`arrived`, cửa sổ trượt 60s `flow_veh_per_h`, thời gian dừng ước lượng `v < 0,1 m/s`, `mean_travel_time_s`) cùng `traffic_analytics()`, `clusters_summary()` (`has_authoritative_polygons=false`, dữ liệu cạnh/đèn/trạm thật từ `OptimizerTopology` và `ClusterStationBinder`). `adapters/websocket/transport_v2.py` giữ ring buffer sự kiện tin cậy gần nhất (`recent_reliable`). `adapters/websocket/api.py` cưỡng chế `X-Reflux-Expected-Run-Id`/`X-Reflux-Expected-Map-Revision` (`409` + log `COMMAND_REJECTED`/`AUTH_REJECTED`), hợp nhất `/api/v1/audit` từ 5 nguồn, và bổ sung `/api/v1/traffic/analytics`, `/api/v1/clusters/summary`, `/api/v1/infrastructure/reconciliation` (tách rõ `scenario_devices`, `native_tls_controllers`, `derived_overlays_total` không gồm TLS, `oc05_registry_total` và `studio_config_only_overlays`). `scripts/s1/verify_oc06e2_operational.mjs` kiểm chứng trực tiếp 13 màn hình và RBAC/readback.

### OC-06E.3 CSGT Web & Integrated Acceptance
`core/simulation/field_ops.py` bổ sung `FieldOpsStore` (giới hạn bộ nhớ, gắn chặt `run_id`/`map_revision`, tách biệt rõ `FIELD_REPORT` khỏi ground truth SUMO và vòng đời nhiệm vụ `ASSIGNED -> ACKNOWLEDGED -> IN_PROGRESS -> COMPLETED/CANCELLED`) tích hợp vào `IntegratedKernel`, `/api/v1/field/*` và `/api/v1/audit` trên `adapters/websocket/api.py`. `apps/csgt-web/frontend/` (mount tại `/csgt`) là ứng dụng web responsive desktop/tablet/mobile gồm 6 màn hình tiếng Việt dùng icon SVG, tái sử dụng `shared/ui/sessionClient.ts` (`app="csgt"`), `icons.tsx`, `i18n.ts` và `node_modules` sẵn có (không cài thêm package). `scripts/s1/verify_oc06e3_stage_c.py` và `verify_oc06e3_stage_d.mjs` kiểm chứng đóng nợ E.2 và nghiệm thu tích hợp 3 ứng dụng trên M01–M04.
