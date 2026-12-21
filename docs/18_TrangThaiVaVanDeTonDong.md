# Trạng thái và vấn đề tồn đọng

ST-B execution architecture đã hoàn tất local: B01–B09 PASS theo Evidence
`_setup_ReFlux/Evidence/S1/ST-B/LATEST.json`. Đã có runner Git, stage cache,
checksum resume/recovery và checkpoint scene; retire 46 file Python không còn
consumer thực thi. Một lỗi exception compatibility trong lần regression 972
tests đã được sửa và xác nhận lại bằng 29 native tests + 20 execution tests.
Integration, preservation và JavaScript checks PASS. Full regression không
chạy lần hai. Chưa có CI từ xa cho thay đổi chưa commit này.

ST-C tiếp nhận geometry/lane/topology/movement từ baseline hiện có. ST-B không
dựng lại M01/M02 và không xác nhận acceptance B4. Acceptance B4 cố định T01–T10;
full historical device remap, stress profiles, full event/readback, GPU
optimization, soak và full browser synchronization nằm trong backlog tích hợp,
không được ghi PASS thay cho kiểm thử. Corridor/B3/mesh helpers còn consumer
được giữ và nêu rõ trong RETAINED_LEGACY.json.

Baseline A2: `f2a8fc8bed828fc4f5f8ea0cbebd510fdf61a166`. A1 và A2 đã nghiệm thu local và push. A3 đã nghiệm thu local 36/36; log và kết quả chi tiết xem Evidence/S1/A3. G0 chưa đóng cho tới khi CI từ xa được xác minh đúng commit.

| Hạng mục | Trạng thái / xử lý |
|---|---|
| Bốn map R2, 816 thiết bị mô hình | Dữ liệu nền; không phải map 3D cuối |
| Pipeline quan sát, graph, cluster | Kiểm thử native A3 |
| Policy mutation | Fixture; R2 giới hạn điều hành |
| Hình học bản đồ, OSM/GIS/terrain | B |
| Điều phối thích ứng | C |
| UAV và mission | D |
| UI sản phẩm | E |
| License phân phối, hiệu năng, nghiên cứu | F |
| Helper cũ còn dependency | Chỉ giữ phần cần cho chức năng/kiểm thử; thay tiếp theo phạm vi B/E |

Không công bố kết quả thực địa hoặc hiệu quả chưa đo. Các quyết định còn hiệu lực được phản ánh trong tài liệu kiến trúc, dữ liệu và phân quyền; lịch sử truy xuất qua Git, không sao chép các báo cáo cũ vào docs.

### Mốc G0 và B1
G0 `e9e965bc5e83abe19bdf9ead7429e5ef8d0428a0` đã có CI xanh trên main và s1/restructure theo bàn giao 13/12/2026. Mã B1 thiết lập nền canonical; trạng thái nghiệm thu xác định bằng Evidence/S1/B1/LATEST.json và checkpoint, không suy từ việc mã tồn tại. Native compiler, geometry, remap hoàn chỉnh và UI thuộc B2–B5.

### B1 và B2
B1 local Verify 17/17 tại 20261213T070015698600Z, commit `33584182e0567ab327c4033c3c994696cb897156` CI 4/4 theo kiểm tra từ xa. B2 M01 native compiler và geometry export: trạng thái nghiệm thu xác định từ Evidence/S1/B2/LATEST.json. Không suy PASS từ việc tồn tại mã; B3 mesh, B4/B5 remap và các policy động vẫn theo roadmap.

### B2 và B3
B2 local 19/19 tại 20261213T090359878082Z, commit `a86dadf1eae1312aa17288fda292f140a20b58f4` CI 4/4. B3 scene M01 và preview: trạng thái xác định theo Evidence/S1/B3. Không coi replay probe là tích hợp live kernel; B4/B5 remap, E1 UI hoàn chỉnh và policy động tiếp tục theo roadmap.\n
B3 run 20261213T092417604112Z technical PASS nhưng geometry bị người dùng từ chối. B3-R chỉ đóng sau duyệt ảnh cùng revision/hash. Không chuyển sang B4 trước visual acceptance.


### S1-B3 checkpoint — CONDITIONAL PASS (visual debt accepted)

- 14/14 technical gates; 110/110 source regression; 52 camera and 3 pose QA.
- Native `native-m01-structure-9ed15d01ae5a47749c96` and scene `scene-m01-final-1d4b553df063e26f0313` are pinned in `scripts/s1/b3_final/README.md`.
- SUMO smoke 33/33, zero collisions and teleports; 2,312 pose samples and
  198,153 lane samples checked. The final pass reused the verified SUMO run.
- Visual geometry is NOT certified: junction distortion, irregular
  roundabouts, holes, rough road/ramp boundaries and fragmented mesh remain
  as GEO-01 through GEO-05; presentation quality is GEO-06.
- Proceed to B4 with these known limitations. No further B3 visual-only
  rebuild is required. The original local evidence remains outside Git.

### S1-B4-1 source implementation
B3 remains conditional PASS with accepted visual debt. B4-1 introduces a
native-constrained reconstruction candidate, a common map entry point and
logical scenario catalogs. Local acceptance must verify M01 scene and preserve
native SHA-256, G0 paths, lane samples, crossings and FCD. GEO-01--06 remain open
until the corresponding visual defects are checked. M02 runtime and native
scenario remap are B4-2, not claimed here.
### B4-2 implementation
B4-2 requires M01 visual acceptance, actual native M02 compilation and live TraCI evidence. Synthetic native probe demand and modeled lane sensors are not a calibrated R2 demand or device remap. Pending native lane evidence, unresolved visual issues and retained legacy dependencies are reported, not certified by source tests.

### OC-04 Traffic Optimizer
`core/optimizer/` triển khai ước lượng trạng thái giao thông native, phát hiện ùn tắc/sự cố có persistence và hysteresis, điều khiển đèn thích ứng (`safe_successor` + `setPhaseDuration`), định tuyến động bảo toàn OD (`LaneAccess` + `route_policy`), phối hợp hành lang và vòng đời quyết định (`DISABLED`/`OBSERVE`/`MANUAL`/`AUTOMATIC`) cùng fallback an toàn trên owner thread duy nhất. Trạng thái nghiệm thu và kết quả đối chứng M01–M04 được lưu ngoài Git tại `_setup_ReFlux/Evidence/S1/OC-04/`. Tồn đọng kỹ thuật đã ghi nhận: (a) trên M04 `highway-event`, nút cổ chai vật lý tại điểm quay đầu một làn `1417985452 -> 1417985453`, nhu cầu 2400 xe (3600 xe/h) một OD, và nhánh rẽ thay thế nằm cách nút sự cố 5 chặng nên điều phối cục bộ 2 chặng không tự phá nghẽn; (b) các đoạn xử lý TraCI nặng trên mạng lớn thỉnh thoảng vượt ngưỡng timeout 250 ms và tự động kích hoạt fallback rồi phục hồi sạch ở chu kỳ kế tiếp.

### OC-05A Infrastructure Registry & UAV Foundation
Hoàn tất kiểm toán 3 workspace, hợp nhất `config/assets/asset_registry.json`, xây dựng `InfrastructureRegistry`, mô hình trạng thái UAV/trạm gác, các contract cảm biến/tín hiệu/VMS và tích hợp `InfrastructureRuntime` đồng bộ trên `IntegratedKernel` và `/api/v1/infrastructure/*` mà không đổi Design System GD1-D2 hay bản đồ đóng băng.

### OC-05B Sensor, Actuator & UAV Behavioral Execution
Hoàn tất thực thi hành vi camera/cảm biến (cố định & UAV, không lộ danh tính xe, offline/stale), hành vi bay/năng lượng/dock/fallback UAV, điều khiển đèn cố định & đèn tạm thời qua host TLS, VMS/directional board với `rho` xác định và đổi tuyến thật qua SUMO (`LaneAccess` + OC-04), cùng `AssetResolver` portable và API mở rộng. Tồn đọng kỹ thuật ghi nhận cho OC-05C/OC-06: (1) mô hình camera hiện tại dùng hình học ngang không có che khuất 3D hay luồng video; (2) vị trí đèn tạm thời không có native host TLS trả `UNSUPPORTED_LOCATION` do bảo vệ `network.net.xml`; (3) 8 loại tài nguyên 3D vẫn đang ở trạng thái `PLACEHOLDER_REQUIRED` chờ OC-06; (4) điều phối bốn cấp (OC-05C) và giao diện Command Center sản phẩm (OC-06) giữ nguyên ở các phiên sau.

### OC-05C Distributed Resource Coordination
Hoàn tất bộ điều phối tài nguyên phân tán (`core/infrastructure/coordination.py`) và tích hợp vòng khép kín trên `IntegratedKernel` / `InfrastructureRuntime` / `/api/v1/infrastructure/coordination` với 81/81 targeted tests PASS, smoke khép kín SUMO trên M01 có phản hồi `UAV_SENSOR_OBSERVATION` thực tế, và smoke tương thích M01–M04. Tồn đọng kỹ thuật chuyển giao cho OC-05D/OC-06: (1) `TrafficStateEstimator` giữ nguyên nguồn đo SUMO độc lập theo hợp đồng nghiệm thu (phản hồi UAV dùng để theo dõi khoảng trống quan sát và ghi nhận trong telemetry/mission thay vì ghi đè estimator); (2) giới hạn 2-hop rerouting M04, 8 asset `PLACEHOLDER_REQUIRED`, và tích hợp giao diện Command Center sản phẩm giữ cho các phiên tiếp theo.

### OC-05D Integrated System Verification
Hoàn tất kiểm chứng tích hợp toàn hệ OC-05 (`scripts/s1/run_oc05d_verification.py`): 237/237 targeted tests OC-04 & OC-05A/B/C PASS (`failures=0, errors=0, skipped=0`), xác minh cả 5 khoảng trống bằng chứng (UAV quan sát 3 mẫu xe đang di chuyển thực tế trên M01, vòng đời đầy đủ `TAKEOFF -> ... -> READY` và giải phóng `mis-creq-00001`, giải thích sự kiện fallback `COMPUTATION_TIMEOUT > 250ms` tự phục hồi sau `+0.1s`, điều khiển đèn cố định M01 readback `40.0s -> 45.0s` và VMS M03 ghép cặp `rho=0.0`/`rho=1.0`), đối chứng M01/M02/M03 và smoke M04 3s. Các hạn chế ghi nhận cho OC-06: (1) `completed_request.uav_feedback` chỉ lưu mẫu `ON_MISSION` cuối thay vì tổng hợp đỉnh/danh sách mẫu; (2) `TrafficOptimizerEngine` không tiêu thụ trực tiếp `uav_feedback` (giữ cách ly nguồn SUMO theo hợp đồng); (3) các đợt `COMPUTATION_TIMEOUT > 250ms` thoáng qua trên mạng lớn tạm bỏ qua bước đề xuất của chu kỳ đó trước khi tự phục hồi ở tick sau; (4) giữ nguyên các hạn chế OC-04/OC-05B (2-hop M04, không có đèn tạm không host TLS, không che khuất 3D/video, 8 asset `PLACEHOLDER_REQUIRED`).

### OC-06B Session, Authentication & Transport
Hoàn tất bootstrap tự động qua cookie `HttpOnly` + `X-Reflux-CSRF`, RBAC 3 cấp (`OBSERVER`/`OPERATOR`/`ADMIN`), WebSocket Transport V2 (`snapshot`/`delta`/`base_seq`/resync/event tin cậy), client dùng chung `shared/ui/sessionClient.ts`, API thống nhất và launcher `reflux.ps1` mở rộng. Đã build xanh cả hai frontend, benchmark sống M01 với 2 client WS v2 (`snap_max=150,037 B`, `delta_mean=33,632.8 B`, `reconnect=63.0 ms`), smoke M02–M04, và regression 74/74 sau khi chạy cô lập lại 1 timeout khởi động 15s ở `test_optimizer_runtime_api`. Hạn chế còn lại: `psutil` chưa cài trong môi trường chung nên `backend_cpu_pct`/`backend_rss_mb` trả `null`; `/api/v1/config/overlays` trả `501 UNSUPPORTED` chờ OC-06E; thiết kế lại giao diện `/urban` (OC-06C/D) và khôi phục 13 màn hình `/command` (OC-06E) giữ đúng phạm vi phiên sau.

### OC-06C Urban Simulator & Desktop Application Mode
Hoàn tất chế độ ứng dụng desktop độc lập bằng Microsoft Edge Chromium App Mode (`Profiles\UrbanSimulator` & `Profiles\CommandCenter`, `--disable-extensions`, không ảnh hưởng trình duyệt cá nhân, đóng/mở độc lập và chống mở trùng), siết bảo mật C8 (bootstrap không ticket chỉ trả `OBSERVER`, ticket một lần qua `#bt=` tự xóa khỏi URL, capability hẹp `session.lifecycle` cho `urban`), giao diện React 6 màn hình Urban Simulator tích hợp một `UrbanCesiumEngine` bền vững (`M01`–`M04`, xe/đèn/UAV/thiết bị sống qua WS v2, `switch-map` nguyên tử, `speed` `0.25x`–`8x`, Inspector/Pick), cùng ảnh chụp thực tế. Hạn chế chuyển giao sang OC-06D/E/F/H: (1) Command Center (`/command`) vẫn giữ shell kỹ thuật cũ `main.tsx` (có ô nhập token) chờ khôi phục GD1-D2 ở OC-06E; (2) 8 nhóm asset hạ tầng dùng marker proxy `PLACEHOLDER` chờ OC-06F; (3) Event Manager và Replay & Results đang ở chế độ chỉ đọc chờ OC-06D/H; (4) một số bước chuyển đổi M02/M04 trên máy dev mất ~49–59s và chụp ảnh nền `cmdPage` trong script Playwright timeout khi cửa sổ mất focus (tối ưu hiệu năng thuộc OC-06H).

### OC-06C.Fix01 Product UI/UX, Localization & Map Rendering Refinement
Đã khắc phục toàn bộ 12 vấn đề UI từ OC-06C: chuẩn hóa `shared/ui/` (design tokens, bộ icon SVG duy nhất `0` vi phạm, từ điển `vi-VN`/`en-US` `190` mục), Việt hóa giao diện, tắt hộp thoại dịch trình duyệt chỉ trong profile ReFlux, bỏ ô nhập token thủ công trên Command Center, tách `Bộ điều khiển đèn` vs `Đầu đèn tín hiệu`, sửa cờ điều phối M01–M04 từ `coordination-registry.json`, hiện làn ảnh hưởng M02 từ `actions[]`, giữ UAV `READY` ở mặt đất (`0.0 m`) và ẩn nhãn chồng chéo, đặt preset camera vận hành gần cho cả 4 bản đồ (thấy rõ Ngã ba Huế 3 tầng, cầu Hòa Xuân, sông Hàn, hành lang Túy Loan), bổ sung la bàn + thước tỷ lệ + biểu đồ SVG số xe thực tế, giảm thời gian chuyển đổi M02 (`59.0s -> 42.7s`, `-27.6%`), M03 (`26.2s -> 22.9s`, `-12.6%`), M04 (`49.0s -> 44.0s`, `-10.2%`). Phần còn lại chờ OC-06D/E/F/H: thumbnail SVG lấy mẫu 1.000/900 đoạn nên chưa vẽ kín toàn bộ mạng, `resolve_prepare_ms` + `kernel_swap_ms` (SUMO init) chiếm ~41s trên M02/M04, minimap tổng quan chưa bật thêm context WebGL, và 8 nhóm asset hạ tầng vẫn là proxy `PLACEHOLDER`.

### OC-06D Scenario & Map Studio, Event Management & Map-Switch Optimization
Hoàn tất Scenario Studio (CRUD kịch bản tùy chỉnh tách biệt khỏi kịch bản gốc bất biến, `config_hash`, hộp thoại xác nhận khi thay phiên đang chạy), Operational Event Manager (9 loại sự kiện: `7 SUPPORTED`, `2 PARTIAL` trung thực, chọn/xem trước đối tượng không gian 3D, sổ cái hạn chế chồng lấp theo làn và kiểm tra readback TraCI), và tối ưu vòng đời chuyển bản đồ bằng `ImmutableStaticCache` (LRU 48 + SHA-256 memo hóa theo `(path, size, mtime_ns)`). Đo đối chứng có SUMO trên M01–M04 cho thấy median warm switch giảm `32,006.5 ms -> 14,170.5 ms` (`-55.7%`, phần `resolve+build` ấm giảm `96.1%–98.7%` còn `0.51–0.66 s`) và median cold switch giảm `48,154.8 ms -> 43,837.1 ms` (`-9.0%`). Kiểm chứng tự động đạt `21/21` unit tests, `1/1` live transport, `17/17` live E2E checks qua Edge GUI + TraCI (đã sửa lỗi `DeviceRecord.health` cho `camera_failure` và gỡ nhãn giai đoạn khỏi UI/API), `104/104` protected hashes, dọn sạch `sumo_procs=0` và cổng `8767`. Tồn đọng ngoài phạm vi OC-06D: tối ưu lạnh khởi tạo SUMO (`sumo_start_ms` nay chiếm 80–92% warm switch), phương sai M04 lạnh khi giữ cache 4 mạng lớn trong RAM, Command Center GD1-D2 (`OC-06E`), 8 nhóm asset 3D `PLACEHOLDER_REQUIRED` (`OC-06F`), `emergency_vehicle` preemption và `adverse_weather` động học đầy đủ, cùng phát lại dài hạn/xuất báo cáo (`OC-06H`).

### OC-06E.1 Command Center Foundation & GIS Restoration
Hoàn tất khôi phục khung giao diện GD1-D2 cho Command Center trên nền Session V2 (`SessionClient` dùng chung, tự động xác thực `HttpOnly`), bản đồ GIS 2D hai lớp Canvas với đầy đủ 4 bản đồ (`m01`: `561` TLS / `313` thiết bị, `m02`: `587` TLS / `244` thiết bị, `m03`: `420` TLS / `236` thiết bị, `m04`: `294` TLS / `23` thiết bị), hiển thị hạ tầng tĩnh ở trạng thái `READY`, đồng bộ xe và đèn sống trong `RUNNING`, chống chồng nhãn trên bản đồ, 13 mục điều hướng tiếng Việt dùng icon SVG duy nhất, giữ nguyên `main.tsx`/`style.css`/`operations.tsx`/`map.tsx` gốc. Kiểm chứng đạt `19/19` live checks (`0` 404, `0` WS timeout, `0` console/page error, reconnect `349 ms`), `15/15` unit test JS, `12/12` targeted Python tests, `107/107` protected hashes và dọn sạch sau dừng. Hạn chế còn lại chuyển giao sang `OC-06E.2`/`OC-06F`/`OC-06H`: (1) các mô-đun vận hành đầy đủ (Phân tích, Giám sát camera, Điều hành, IOC, Trạm gác, Đội UAV, Phân vùng, Sự kiện, Thí nghiệm, Nhật ký) hiện chỉ đọc hoặc giữ chỗ trung thực chờ `OC-06E.2`; (2) `infrastructure.json` chưa có polygon vùng cụm (`clusters: []`), chỉ hiển thị `service_links_count` trung thực; (3) metric hàng đợi/chờ tổng hợp trên WS v2 overview chưa được đẩy ở phiên này nên hiển thị `—` thay vì số giả; (4) thời gian chuyển đổi nguội + dựng GIS lần đầu (`M02 ~50.2s`, `M03 ~31.5s`, `M04 ~57.2s`) chờ tối ưu khởi tạo SUMO/cache ở `OC-06H`; (5) một lần dừng ở lượt chạy lỗi trước đó trả cảnh báo chưa xác nhận, lượt chạy sạch hiện tại `STOP_EXIT=0` và giải phóng hoàn toàn cổng `8767`.

### OC-06E.2 Operational Command Center
Hoàn tất kết nối cả 13 mô-đun Command Center tới backend thực (Tổng quan, Phân tích giao thông với chuỗi thời gian giới hạn 180 mẫu, Giám sát camera tổng hợp, Điều hành/Tối ưu, IOC 4 cấp, Trạm gác, Đội UAV, Phân vùng, Hạ tầng đối soát 1:1, Sự kiện, Thí nghiệm 29 kịch bản, Nhật ký hợp nhất, Cài đặt). Đối soát chính xác 4 bản đồ: `m01` (`313 + 289 TLS + 9 overlay = 611`), `m02` (`244 + 371 + 6 = 621`), `m03` (`236 + 212 + 6 = 454`), `m04` (`23 + 294 + 6 = 323`). Kiểm chứng đạt `22/22` live checks (`operator_mode=403`, `observer_mission=403`, `stale_run=409`, `stale_rev=409`, `admin_manual=200`, `uav_mission=200 TAKEOFF`, `event_submit=200 ACTIVE -> RESTORED`, `0` 404, `0` WS timeout, `0` page error, `STOP_EXIT=0`, `sumo_procs=0`, `port_8767=0`), `15/15` JS unit, `12/12` `test_oc06*.py`, `15/15` optimizer/registry/actuator/coordination unit tests và `108/108` protected hashes. Lưu ý còn lại: (1) chưa phát sinh đề xuất tối ưu `PROPOSED` tự nhiên trong phiên smoke ngắn M01 `normal` 14s / M02 6 step (luồng duyệt/từ chối/quá hạn được xác minh bằng unit test `test_optimizer_lifecycle_and_safety`, chưa click thực tế trên SUMO sống); (2) `clusters` trả `has_authoritative_polygons=false` (không vẽ đa giác giả); (3) CSGT Web (`OC-06E.3`), camera ảo/Camera Wall & 8 nhóm asset 3D (`OC-06F`), tối ưu hóa dẫn động cảm biến (`OC-06G`), và replay/đa-seed (`OC-06H`) giữ đúng phạm vi phiên sau.

### OC-06E.3 CSGT Web & Integrated Acceptance
Đã đóng toàn bộ nợ kỹ thuật từ `OC-06E.2` và hoàn tất CSGT Web responsive 6 màn hình (`/csgt`) dùng chung một backend/kernel/đồng hồ với Urban Simulator và Command Center: **Stage C** trên `m01 peak` (`4x`) xác minh đề xuất `dec-000002` `PROPOSED -> APPROVED -> EXECUTED` với TraCI readback `next_switch_s: 39.3 == expected_next_switch_s: 39.3`, chống duyệt trùng `409`, từ chối đề xuất thứ 2, TLS `1333246117` + VMS `EXECUTED` ngay lượt đầu, và phân tách chuẩn RBAC vs CSRF vs `409` stale identity. **Stage D** xác minh tích hợp cả 3 ứng dụng chung `run_id`, vòng đời báo cáo `FIELD_REPORT` & nhiệm vụ hiện trường phản chiếu live sang `/api/v1/audit` của Command Center, responsive desktop/tablet/mobile (`390×844` không tràn ngang), tương thích & cô lập sạch M01→M04 (`0` 404, `0` WS timeout, `0` page error), `109/109` protected hashes và dọn sạch `sumo_procs=0`, cổng `8767`. Còn lại chuyển giao theo lộ trình: camera ảo/Camera Wall & 8 nhóm asset 3D (`OC-06F`), tối ưu hóa dẫn động cảm biến (`OC-06G`), replay/đa-seed & tối ưu tốc độ chuyển đổi nguội (`OC-06H`).

### OC-06E-FinalFix Technical Debt Closure & Hardening
Đã đóng `TD-E11` (phạm vi `area_scope`, capability `field.operate`, `CROSS_AREA_FORBIDDEN` `403`, chống giả mạo `assigned_to`), `TD-E12` (hết hạn nhiệm vụ theo đồng hồ mô phỏng `TASK_EXPIRED`/`TASK_ALREADY_EXPIRED` `409`, chống trùng ID & chuyển trạng thái sai), `TD-E15` (`apps/csgt-web/frontend` độc lập hoàn toàn với `package-lock.json`, `tsc --noEmit && vite build` `621 ms` và thêm vào `.github/workflows/frontend-ci.yml`). Kiểm chứng sống `m01 peak` xác nhận phê duyệt thật `dec-000002` ngay trên UI CSGT Web (`Phê duyệt dec-000002: EXECUTED.`, `csgt-m01-ui`, TraCI readback `next_switch_s: 37.7 == expected_next_switch_s: 37.7`), nhận log live trên Command Center, `cross_area` `403/403/403`, `expired/dup/bad_transition` `409/409/409`, `15/15` Python `test_oc06*.py`, `110/110` protected hashes và shutdown sạch (`sumo_procs=0`, cổng `8767`). `TD-E13` giảm từ `5` lỗi HTTP `409` còn `1` race in-flight duy nhất lúc `switch-map` (`zero_409_in_ready_state=true`, `0` 404, `0` page error; không tắt cảnh báo console hay nới lỏng 409 backend). Sẵn sàng chuyển sang `OC-06F`.

### OC-AUD-B Repository & Workspace Consolidation
Kiểm toán phụ thuộc đã quét 727 tệp mã/cấu hình và ghi nhận 9,732 cạnh static
dependency, không phát hiện source hoặc asset nào đủ bằng chứng để xóa bắt buộc
trong phạm vi AUD-B. Các entrypoint, backend, module D2 nghiên cứu, `d2-gis`,
historical script, test và asset GIS vẫn là consumer hoặc bằng chứng provenance,
nên giữ ở trạng thái ACTIVE/SHARED_DEPENDENCY/RESEARCH_REQUIRED/HISTORICAL_REQUIRED
hoặc UNCERTAIN theo manifest AUD-B thay vì đổi sang DEAD.

AUD-B đã dọn cache Python/pytest, thư mục `.work-*` tạm của execution cache và
log/npm temporary; không dọn bản đồ compiled, evidence research, runtime
dependencies, SUMO tools, profile trình duyệt hoặc reference implementation
chưa xác nhận redundant. Ba build frontend và 28 targeted Python tests cộng
15 Command Center Node tests đã PASS. Baseline 110/110 protected hashes giữ
nguyên SHA-256. Kết quả chi tiết, inventory trước/sau và cleanup manifest nằm
ngoài Git tại `_setup_ReFlux/Evidence/S1/OC-AUD-B/`.

### TD-E14 và các khoản nợ chưa đóng
`TD-E14` được đánh giá là tài liệu checkpoint và shutdown cleanup; checkpoint
AUD-B, evidence, process check và protected-hash verification thay thế tài liệu
không đầy đủ cũ. Các khoản nợ chưa đóng không được ghi là CLOSED:

- `AUD-C`: frontend HTTP 403/409 handling trong map transitions và đồng bộ map
  revision chéo application.
- `OC-06F`: surveillance rendering, camera models, occlusion và dedicated 3D assets.
- `OC-06G`: sensor-driven optimization, authoritative corridor validation,
  integrated actuator expiration, emergency/weather behavior và M04 coordination
  limitations.
- `OC-06H`: performance, memory, replay và map-switch latency/cold-start.
- `OC-06I`: product acceptance.
- `OC-07`: multi-seed experiments, baseline comparisons, ablation và statistical analysis.

### OC-AUD-C Frontend and Legacy Status
OC-AUD-C xác nhận entrypoint production và các consumer legacy theo dependency
thực tế. Command Center production entrypoint là `apps/command-center/frontend/src/command_center.tsx`;
Urban Simulator production renderer là `apps/urban-simulator/frontend/src/cesium_engine.ts`.
Các module không còn entrypoint/test/launcher consumer và không phải nguồn D2
GIS đã được đánh dấu DEAD_CONFIRMED và loại bỏ trong phạm vi OC-06F.1;
`transport.ts` và `contracts.ts` được giữ là SHARED_DEPENDENCY vì test consumer
còn truy cập chúng. `public/map-preview/viewer.js`, Godot và D2 datasets được giữ.

OC-06F.1 đã hoàn tất nền asset: registry xác nhận 23/23 loại tài nguyên có
representation model hoặc procedural, thay thế các placeholder 8 loại bằng
giao diện hình học nhận diện được; 6 GLB Kenney được publish dưới
`/assets/infra/kenney/` với CC0-1.0, SHA-256 và provenance. Urban Cesium renderer
dùng hợp đồng registry cho model URL, transform, attachment và fallback.
