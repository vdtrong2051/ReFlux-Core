# Đặc tả hệ thống ReFlux S1

Phiên bản 1.1 — Yêu cầu đích của S1; không phải xác nhận tất cả chức năng đã hoàn thành. Tài liệu này hợp nhất yêu cầu sản phẩm đã thống nhất ngày 13/12/2026. Trạng thái triển khai xem [18](18_TrangThaiVaVanDeTonDong.md), kiến trúc hiện tại xem [03](03_KienTrucHeThong.md), lộ trình và điều kiện phát hành xem [17](17_LoTrinhPhatTrien.md).

# 1. Định nghĩa sản phẩm và phạm vi

## 1.1. Bài toán và giá trị

ReFlux bổ sung năng lực điều hành theo nhu cầu (Traffic Infrastructure on Demand). Hệ thống phân biệt thiếu năng lực thông hành với thiếu năng lực quan sát, chỉ dẫn, tín hiệu hoặc chỉ huy. Khi đường quá tải, ReFlux phối hợp lượng xe đi vào và sức tiếp nhận phía trước; khi hạ tầng thiếu năng lực điều hành, hệ thống huy động tài nguyên mặt đất hoặc UAV. Không giả định UAV có thể tự làm tăng sức chứa vật lý của đường.

Vòng điều hành chuẩn: phát hiện → đánh giá GT/GI/R → mở nhiệm vụ → phân bổ tài nguyên → đề xuất phương án → phê duyệt hoặc thực thi trong quyền đã cấp → kiểm tra an toàn → đo phản hồi → hiệu chỉnh → thu hồi và báo cáo.

## 1.2. Sản phẩm đầu ra

| Mã | Hạng mục | Đầu ra S1 bắt buộc |
|---|---|---|
| P01 | Urban Simulator | Đô thị 3D, giao thông, hạ tầng, UAV, sự kiện, camera và replay; chạy trực tiếp hoặc offline |
| P02 | Command Center | IOC, station, command agent, giám sát, điều phối, phê duyệt, tiếp quản và nhật ký |
| P03 | CSGT Web | Giao diện responsive trên điện thoại/máy tính; dùng cùng backend, không có app native riêng |
| P04 | Research Lab | Chạy đối chứng headless, dữ liệu thô, phân tích thống kê, biểu đồ và báo cáo |
| P05 | Scenario & Map Studio | CLI và giao diện biên tập 2D tối thiểu; tạo gói bản đồ, thiết bị, sự kiện, nhu cầu |
| P06 | Demo Package | Kịch bản preset, replay, video ngắn, báo cáo trước–sau, launcher và hướng dẫn |

P01 và P02 là hai ứng dụng chính, có thể mở trên hai màn hình nhưng chia sẻ cùng phiên mô phỏng. P03–P05 là các giao diện/phân hệ của cùng nền tảng, không phải ba sản phẩm độc lập. P06 là gói phát hành, không phải engine thứ hai.

## 1.3. Phân định phiên bản

| Phiên bản phần mềm | Phạm vi | Quan hệ với sản phẩm vật lý |
|---|---|---|
| S1 | Mô phỏng chức năng đầy đủ bốn vai UAV, bốn cấp, bốn map; chào hàng và nghiên cứu | Minh họa V1–V3, không chứng minh năng lực bay thực |
| S2 | Nâng fidelity, hiệu chỉnh dữ liệu, kết nối sa bàn | Hỗ trợ prototype và tích hợp V1/V2 |
| S3 | SITL/HIL chuyên sâu, kết nối phần cứng kiểm chứng | Hỗ trợ UAV/dock V2–V3 |
| V1 | Phần mềm điều phối, người duyệt, đèn hiện hữu; prototype | Mốc thương mại theo hồ sơ NEO-UP |
| V2 | UAV, dock, thay ca và tích hợp thực địa | Phụ thuộc dữ liệu, quyền, thiết bị |
| V3 | Mạng trạm, Signal/Guide và điều phối mở rộng | Sau kiểm định phù hợp |

S1 phải mô phỏng đủ khả năng kiến trúc đích, không yêu cầu hoàn thành sa bàn hoặc xin quyền kết nối tủ đèn thật để phát hành. S2 không thay thế cam kết Q1/2027 về sa bàn trong hồ sơ; nhóm cần quản lý cam kết đó ở một luồng riêng.

## 1.4. Quy ước yêu cầu

MUST/P0: bắt buộc cho S1; P1: bắt buộc trước bản chào hàng chính thức, có thể hoàn thiện sau vòng lõi; P2: ngoài S1. Mỗi ID yêu cầu phải có bài kiểm thử hoặc kiểm tra trực quan tương ứng. Tất cả ngưỡng kỹ thuật mới được ghi là đề xuất; chỉ tiêu hồ sơ là mục tiêu nghiên cứu, không phải kết quả đã đạt.

# 2. Hợp nhất ba tài liệu và quyết định kiến trúc

## 2.1. Căn cứ và quyền ưu tiên

| Nguồn | Vai trò | Nội dung phải bảo toàn |
|---|---|---|
| [A] ISSCEI, mục 2–5 | Tầm nhìn công nghệ | Bốn cấp, GT/GI/R, Command UAV, bốn chế độ, an toàn, WEFE, đối chứng |
| [B] NEO-UP, I.2, II, III, phụ lục | Sản phẩm/thị trường | Công trình và cụm điểm nóng, CSGT quyết định, V1–V3, lợi ích bên mua, chi phí và KPI |
| [C] Bản số hóa 13/12 | Đề xuất kỹ thuật | Bốn map, UC01–16, tài nguyên repo, nguồn hình học chung, nghiên cứu, demo |
| [D] ReFlux-Core | Hiện trạng code | Runtime, contracts, perception, đồ thị, cụm, asset, các công cụ map |

Khi xung đột: giữ mục tiêu công nghệ của [A], ranh giới thương mại của [B], chọn giải pháp kỹ thuật theo đặc tả này thay cho phương án chưa phù hợp trong [C]. Không sửa nội dung hồ sơ chính thức nếu chưa được nhóm đồng ý.

## 2.2. Nhật ký quyết định đề xuất

| ID | Điểm chưa thống nhất | Quyết định S1 |
|---|---|---|
| ADR-01 | Tầm nhìn rộng và thị trường hẹp | Nền tảng chung; demo ưu tiên công trình Hòa Xuân; mở rộng bằng cấu hình |
| ADR-02 | UAV quyết định hay CSGT quyết định | Command Agent sinh phương án trong quyền được cấp; CSGT duyệt ngoài chính sách tự động |
| ADR-03 | V2/V3 mới có một số UAV | S1 mô phỏng đủ vai; version mô phỏng độc lập version vật lý |
| ADR-04 | Bản đồ 3D và SUMO phát triển riêng | Canonical Map chuẩn hóa nguồn; mesh lưu thông sinh từ mạng native sau netconvert |
| ADR-05 | Godot/Cesium | CesiumJS là renderer S1 duy nhất; giữ asset/GIS, ngừng Godot runtime |
| ADR-06 | Bus MQTT cho mọi dữ liệu | Chung schema, khác transport; in-process, WebSocket, gateway, MQTT adapter |
| ADR-07 | Safe successor cũ và Max-pressure | Giữ interlock, mở rộng executor với đồ thị chuyển pha hợp lệ |
| ADR-08 | Demo có UAV nhưng không tách được đóng góp | B0–B4, B4-đất và ablation; không cho controller đọc truth |
| ADR-09 | Mọi gate chạy toàn bộ 4 map | Vertical slice một map trước; kiểm tra 4 map tại mốc tích hợp và release |
| ADR-10 | 18 ngày, 14 tuần và Q1/2027 | Kế hoạch 14 tuần tham chiếu, nghiệm thu theo năng lực; không tái dùng lịch cũ máy móc |
| ADR-11 | An ninh, quảng cáo, sạt lở | Ngoài S1; giữ khả năng mở rộng kiến trúc, không làm tính năng riêng |
| ADR-12 | Chỉ tiêu kinh tế và giao thông | Tách lợi ích xã hội khỏi chi phí trực tiếp khách hàng; chưa có dữ liệu thì không tính ROI khẳng định |

Các quyết định trên là đề xuất cần được duyệt cùng tài liệu. Đặc biệt ADR-04 phải được chứng minh bằng nút giao nhiều tầng trước khi áp dụng diện rộng.

# 3. Kiến trúc hệ thống và ranh giới dữ liệu

## 3.1. Kiến trúc logic

```text
       IOC / Command Center / CSGT Web
                   | quyền, phê duyệt
          Station Agent / Mission Manager
                   | giao nhiệm vụ
          Command Agent / Traffic Optimizer
                   | phương án
       Authority + Journal + Safety Executor
                   | lệnh hợp lệ / readback
SUMO <--> Simulation Kernel <--> UAV / Dock / Field / Events
  |                 |                    |
  +------ Truth ----+---------- Perception adapter
                    |                 |
        Renderer / Metrics       GT / GI / R / Clusters
                    |
          Replay / Research / Reports
```

Simulation Kernel quản lý một đồng hồ mô phỏng. SUMO sở hữu trạng thái phương tiện, làn và tín hiệu native. UAV simulation sở hữu trạng thái bay/pin. Hạ tầng simulation sở hữu trạng thái thiết bị ảo. Station và Command Agent chỉ nhận observation, thông tin nhiệm vụ và readback được cấp quyền, không đọc trực tiếp trạng thái toàn tri.

## 3.2. Phân cấp nghiệp vụ

| Cấp | Thành phần | Quyền và trách nhiệm |
|---|---|---|
| 4 | IOC | Đặt mục tiêu vùng, chính sách, ngân sách, điều phối trạm, tiếp quản |
| 3 | Station | Hợp nhất quan sát, phân bổ UAV/dock, quản lý tài nguyên và tiếp quản cục bộ |
| 2 | Command UAV | Chỉ huy chiến thuật trong phạm vi lease; sinh phương án và phân nhiệm |
| 1 | Field | Signal, Guide, Scout/Support, camera, detector, VMS, tủ đèn; thực thi/readback |

CSGT là tác nhân con người có quyền duyệt, từ chối hoặc tiếp quản theo chính sách; không bị coi là UAV cấp 1. Agent có thể chạy trên cùng máy nhưng không được vượt quyền truy cập theo vai trò.

## 3.3. Ranh giới triển khai

| Khối | Công nghệ/chức năng | Ràng buộc |
|---|---|---|
| Lõi | Python modular monolith | Không import renderer hoặc SDK IoT |
| Giao thông | SUMO/TraCI; libsumo tùy khả năng tương thích | Một chủ sở hữu kết nối cho mỗi run |
| Đô thị 3D | CesiumJS, React/TypeScript | Chỉ đọc snapshot và gửi intent |
| Điều hành | FastAPI, React/TypeScript | Không gọi TraCI trực tiếp |
| Điều phối | Max-pressure, đồ thị, rule-based allocation | Dữ liệu quan sát; không cần LLM API |
| Kết nối | WebSocket, gateway, MQTT adapter | Version hóa hợp đồng; MQTT cho thiết bị/HIL |
| Lưu trữ | SQLite, Parquet/CSV | Journal bền vững; thí nghiệm tách khỏi UI |

ARC-01 MUST: chạy cùng một scenario qua live và headless với cùng logic nghiệp vụ. ARC-02 MUST: mọi thay đổi tín hiệu đi qua một executor; môi trường/sự kiện có quyền riêng và không giả danh controller. ARC-03 MUST: có phân cách run_id và map_revision, không trộn frame hoặc command giữa các phiên. ARC-04 MUST: trạng thái stale, unknown và unavailable phải hiển thị rõ; không thay bằng số 0 giả.

# 4. Đặc tả bản đồ số — Canonical Digital Map

## 4.1. Pipeline và nguồn sự thật

```text
PBF / GIS / khảo sát -> Normalize + Overrides -> Canonical Map
                                             -> SUMO Plain XML
                                             -> netconvert + kiểm tra
                                             -> Final native network
                                                |-> Lane/junction mesh
                                                |-> Runtime + routes
Canonical Map -> Bridge/tunnel/terrain/buildings + devices
                      |-> Scene Package + geo transform
Final native network + Scene Package + Scenario -> Map release
```

Topology nguồn gồm đường có hướng, node, lane, connector, quyền phương tiện và phân tầng. Native network sau netconvert là chuẩn cuối cho lane shape, connector, movement và vị trí xe. Mesh mặt đường dùng cùng lane/junction đã biên dịch. Cấu trúc cầu/hầm phải tương thích cao độ và đường native; nếu sửa tuyến làm thay đổi đường lưu thông, phải sửa tại canonical/override và biên dịch lại. Không dùng runtime nearest-road snapping hoặc phép chiếu sang mạng đường khác.

## 4.2. Các lớp dữ liệu bắt buộc

| Lớp | Nội dung | Cách cập nhật |
|---|---|---|
| L0 Geography | CRS, origin, extent, địa hình, mặt nước | Tách theo revision GIS |
| L1 Road topology | Way, node, hướng, lớp cầu/hầm, restriction | Nguồn OSM + override |
| L2 Lane geometry | Lane, connector, junction, stop line, elevation | Native network sau compile |
| L3 Structures | Deck, ramp, tunnel, portal, barrier, pier | Theo L1/L2 và dữ liệu địa phương |
| L4 Urban morphology | Footprint, height, texture, cây, cảnh quan | LOD; không tác động topology |
| L5 Infrastructure | Camera, detector, đèn, VMS, station | Catalog có provenance |
| L6 UAV operation | Dock, vùng hoạt động, FOV, giới hạn mô hình | Cấu hình nhiệm vụ |
| L7 Operational | Cluster, OD, nhu cầu, sự kiện | Scenario package độc lập |

Quy định dữ liệu: mỗi đối tượng có ID ổn định, nguồn, revision, trạng thái measured/inferred/synthetic. Lưu cả source_id và native_id; quan hệ 1:n khi way bị chia. Không giả định 816 thiết bị catalog đều là thiết bị thực địa. Chỉ cập nhật mapping một lần ở bước compile/migration; không binding xe tại runtime.

## 4.3. Yêu cầu và nghiệm thu bản đồ

| ID | Yêu cầu MUST | Kiểm tra nghiệm thu |
|---|---|---|
| MAP-01 | Trích xuất khu vực có chọn lọc, giữ đường cần thiết và buffer OD | Kiểm tra ranh giới, danh sách tuyến, portal và khả năng tới đích |
| MAP-02 | Hướng, turn restriction, quyền từng loại xe đúng mô hình | Route legality theo loại xe; không kết nối giả |
| MAP-03 | Nút giao nhiều tầng, cầu/hầm không bị nối sai | Kiểm tra 3D + topology từng tầng; xe qua ramp/portal đúng |
| MAP-04 | Đường và connector hiển thị từ network cuối | Tất cả lane/connector đang dùng trong kịch bản có mesh tương ứng; không có xe unbound bị ẩn |
| MAP-05 | Tọa độ thống nhất, cao độ hợp lý | Round-trip CRS/origin; sample pose tại đầu/cuối làn, connector và ramp |
| MAP-06 | Hình thái đô thị dễ nhận diện | Review trực quan theo điểm mốc, nhà san sát hợp lý, đường không xuyên nhà; cảnh quan không làm đổi routing |
| MAP-07 | Thiết bị đặt đúng làn/vùng phục vụ | Kiểm tra signal movement, vị trí camera, FOV và dock; phân biệt thực/ước lượng |
| MAP-08 | Bản đồ build tái lập | Manifest có nguồn, cấu hình, network hash, scene hash và tool version |
| MAP-09 | Nhu cầu/sự kiện/catalog cũ remap đúng | Đối chiếu OD, route, số lượng thiết bị, target sự kiện; danh sách mapping lỗi rõ ràng |
| MAP-10 | Preview không cần chạy xe | Chụp ảnh định sẵn các góc, kiểm tra lớp/cầu/hầm; smoke test xe là bước riêng |

Chuẩn nghiệm thu chỉ có hai trọng tâm: hình học đúng với mô hình và SUMO chạy đúng mạng. Không yêu cầu sai số đo đạc thực địa đến milimet. Ngưỡng hình học cụ thể (khoảng hở, sai lệch mesh) được chọn theo bề rộng làn, kích thước xe và độ phân giải mô hình, công bố trong test profile; không tự đặt ngưỡng vô nghĩa. Không PASS nếu một lỗi ảnh hưởng topology hoặc xe đi xuyên bề mặt còn tồn tại.

## 4.4. Bốn bản đồ và chất lượng hiển thị

| Map | Địa điểm | Phạm vi/đặc điểm nghiệm thu |
|---|---|---|
| M01 | Ngã ba Huế | Nút nhiều tầng, ramp, đường tiếp cận và các nút tín hiệu liên quan; test kỹ thuật đầu tiên |
| M02 | Hòa Xuân | Cụm công trình, rào chắn, đường vòng, camera/dock; vertical slice thương mại đầu tiên |
| M03 | Sông Hàn | Trục đô thị, cầu, phân luồng DIFF, luồng dân cư và sự kiện |
| M04 | Túy Loan/QL14B | Cao tốc, kết nối, điểm sự cố, ưu tiên cứu hộ, nút không đèn |

Tất cả map phải có đầy đủ phạm vi mô phỏng đã chọn. Dùng vùng chi tiết cao ở điểm nóng, LOD ngoài vùng chính. Kiểm tra nguồn giấy phép OSM/GIS/asset trước phát hành công khai. Không tái tải nguồn hoặc rebuild bốn map nếu chỉ thay đổi cảnh quan một map.

# 5. Đặc tả lõi giao thông và điều phối

## 5.1. Các yêu cầu chức năng

| ID | Hạng mục MUST | Tiêu chí nghiệm thu |
|---|---|---|
| TRF-01 | Một runtime sở hữu SUMO; start/pause/resume/step/reset/stop | Không orphan process; reset run sạch; cùng session không có owner thứ hai |
| TRF-02 | Xe máy, ô tô, bus, tải, xe ưu tiên; mixed traffic | Tuyến hợp lệ theo class; tham số rõ, không tuyên bố hiệu chỉnh khi chưa có số đếm |
| TRF-03 | Sự kiện đóng/hạn chế làn, speed, rào chắn, phục hồi | Thực thi đúng target/thời điểm, readback và phục hồi tương thích tình trạng đường |
| TRF-04 | Vòng perception theo nhịp; độ trễ, lỗi và missing | Observation không chứa truth frame; dữ liệu quá hạn không được dùng như mới |
| TRF-05 | GT(t), GI(t), R(t), phân cụm, trao đổi sức tiếp nhận | Đồ thị phản ánh thay đổi thiết bị/đường; không mất directed cut |
| TRF-06 | Max-pressure và kiểm soát spillback | Chọn pha hợp lệ theo observation; trường hợp downstream đầy không xả thêm máy móc |
| TRF-07 | Signal Plan Executor | Chuyển pha qua clearance, kiểm tra ma trận conflict, min-green, journal và readback |
| TRF-08 | VMS/Guide, tỷ lệ tuân thủ rho và độ trễ tau | Chỉ tác động nhóm xe tuân thủ; cùng seed tái lập; route vẫn hợp lệ |
| TRF-09 | Mô hình ưu tiên cứu hộ | Không cho pha xung đột; đo thời gian xe ưu tiên và ảnh hưởng xe thường |
| TRF-10 | Fallback và phục hồi | Mất kết nối hoặc lease hết hạn khóa lệnh mới; giữ cấu hình hợp lệ với sự kiện |

## 5.2. Thuật toán và giới hạn quyền

V1/S1 dùng Max-pressure trên movement đã cho phép, xét chênh lệch hàng chờ upstream/downstream, lưu lượng bão hòa và năng lực tiếp nhận. Chọn pha có áp lực cao trong tập pha hợp lệ; chống starvation và giới hạn thời gian xanh. Không tạo chuỗi màu đèn tùy ý. Bổ sung trọng số ưu tiên và fairness có cấu hình, ghi rõ trong manifest.

Hàm mục tiêu theo ISSCEI: J = wT·JT + wU·JU + wI·JI. Các thành phần được chuẩn hóa: chi phí giao thông, UAV và tái cấu hình. S1 dùng hàm để xếp hạng phương án hữu hạn, không yêu cầu giải tối ưu toàn cục hoặc huấn luyện RL. Giá trị trọng số và chính sách cần được công bố theo mỗi thí nghiệm.

## 5.3. Executor và chế độ vận hành

| Mode | Hành vi | Điều kiện chuyển |
|---|---|---|
| Manual | Người có quyền gửi intent trực tiếp | Có thể tiếp quản mọi lúc; vẫn phải qua safety |
| Assisted | Agent đề xuất, CSGT duyệt | Plan còn hạn, đúng revision và quyền |
| Semi-auto | Tự thực thi trong envelope đã được cấp | Ngoài envelope → chờ duyệt; stale → fallback |
| Fallback | Khóa phương án mới, duy trì hoặc chuyển cấu hình an toàn | Khôi phục sau kiểm tra dữ liệu/quyền và xác nhận phù hợp |

Lớp an toàn không được tắt ở Manual hoặc khi mất kết nối. safe_successor hiện tại chỉ là nền; cần mở rộng để thực thi phương án linh hoạt mà không bypass interlock. Với mạng không có đèn, dùng baseline không can thiệp và cơ chế phân luồng/quan sát thích hợp; không tạo TLS giả chỉ để chạy đối chứng.

# 6. Đặc tả UAV, trạm và cơ chế chỉ huy

## 6.1. Mô hình UAV S1

| Vai trò | Chức năng mô phỏng bắt buộc |
|---|---|
| Command UAV | Hợp nhất observation được cấp, chọn phương án, giao nhiệm vụ và handover |
| Scout/Support UAV | Camera di động, bù điểm mù, khảo sát và thay phiên/chuyển tiếp mô hình |
| Guide UAV | Chỉ dẫn hướng đi và cảnh báo; tác động thông qua mô hình tuân thủ |
| Signal UAV | Thiết bị tín hiệu cơ động ảo; cùng safety executor, chỉ hoạt động trong cấu hình mô phỏng phù hợp |

Tác nhân UAV gồm ID, role, capability, vị trí 3D, vận tốc, heading, năng lượng, mission, station, lease, trạng thái link và camera. Dùng động học điểm, tiêu hao theo trạng thái bay, FOV động và giới hạn thời tiết. Không mô phỏng khí động học chi tiết ở S1, không dùng model pin để tuyên bố thời lượng bay thực tế.

## 6.2. Vòng đời và quy tắc phân nhiệm

Standby → Assigned → Takeoff → Transit → On Mission → Return → Dock → Charging → Standby. Handover có thể diễn ra khi đang On Mission; trạng thái Fault, Link Lost, Weather Hold và Aborted phải được xử lý riêng. Station chọn UAV theo capability, ETA, pin còn lại, năng lực dock, quyền, phạm vi và chi phí nhiệm vụ. Nếu không có tài nguyên phù hợp, yêu cầu hỗ trợ hoặc dùng hạ tầng mặt đất; không tự sinh UAV ngoài catalog.

## 6.3. Yêu cầu chức năng

| ID | Yêu cầu MUST | Kiểm tra nghiệm thu |
|---|---|---|
| UAV-01 | Mô phỏng đủ 4 vai, position/pin/mission cập nhật | Các vai thực hiện nhiệm vụ có tác động đúng mô hình, không chỉ animation |
| UAV-02 | Station phát hiện thiếu capability qua R(t) | Thiếu quan sát → Scout; thiếu chỉ dẫn → Guide; tránh huy động thừa |
| UAV-03 | FOV di động, coverage và observation | UAV thay đổi góc nhìn thì coverage thay đổi; điểm mù có thể được bù |
| UAV-04 | Fleet scheduler, dock, sạc, ngưỡng pin | Không vượt số dock/thiết bị; mission có thời gian và energy log |
| UAV-05 | Command Agent độc lập logic và quyền | Chỉ nhận dữ liệu hợp lệ trong phạm vi; vị trí compute cấu hình được (air/ground) |
| UAV-06 | Handover không có hai chủ quyền | Lease cũ hết hiệu lực trước lease mới; lệnh cũ bị từ chối |
| UAV-07 | Mất mạng và thời tiết bất lợi | Không triển khai UAV khi policy không cho; station tiếp quản hoặc fallback |
| UAV-08 | Guide/Signal tác động qua adapter hợp lệ | Đo ảnh hưởng route/phase; không ghi trực tiếp trạng thái màu đèn |
| UAV-09 | Kịch bản B4-đất | Giữ thuật toán/tài nguyên/quyền như B4, thay nơi xử lý và mô hình liên lạc |

# 7. Đặc tả giao diện sản phẩm

## 7.1. Urban Simulator

| ID | Chức năng | Nghiệm thu |
|---|---|---|
| UI-01 | Chọn map, scenario, baseline, seed; điều khiển thời gian | Start/pause/resume/replay hoạt động; UI phản ánh run hiện hành |
| UI-02 | 3D địa hình, đường, nhà, xe, đèn, UAV, dock, sự kiện | Hiển thị đủ đối tượng ở vùng trọng tâm; cùng tọa độ và trạng thái native |
| UI-03 | Camera orbit, pan, zoom, top-down, follow UAV/xe, preset | Dễ thao tác bằng chuột/bàn phím; không giới hạn vào fixed pan |
| UI-04 | Layer heatmap, lane queue, coverage, GT/GI/R, cluster, event | Bật/tắt độc lập, legend rõ, phân biệt truth display và observation |
| UI-05 | Before/after và replay offline | Hai cấu hình cùng input/seed; phát lại đúng timeline, không cần SUMO |
| UI-06 | Chụp cảnh QA/demo | Preset góc nhìn, export ảnh hoặc capture, không buộc chạy giao thông |

## 7.2. Command Center và giao diện CSGT

| ID | Màn hình | Chức năng bắt buộc |
|---|---|---|
| CC-01 | Overview/Traffic | Bản đồ 2D, điểm nóng, KPI, hàng chờ và sức tiếp nhận |
| CC-02 | Infrastructure | Camera, đèn, VMS, detector, tuổi dữ liệu, readback |
| CC-03 | Stations | Trạng thái cụm, dock, tài nguyên, ranh giới và yêu cầu hỗ trợ |
| CC-04 | Fleet | UAV, nhiệm vụ, pin, coverage, ETA, thay phiên |
| CC-05 | Mission & Command | Timeline, actor, phương án, lý do, confidence, tác động dự kiến |
| CC-06 | Approvals/CSGT | Duyệt, từ chối, yêu cầu sửa, dừng/tiếp quản; quyền và expiry hiển thị |
| CC-07 | Digital Graph | GT/GI/R, biên cụm, thiếu capability, trạng thái liên kết |
| CC-08 | Analytics/Research | KPI live và kết quả nghiên cứu tách biệt; truy xuất seed và cấu hình |
| CC-09 | Reports | Nhật ký nhiệm vụ, quyết định, lệnh, lỗi, export |

Các màn hình phải dùng được theo vai trò, không nhất thiết là chín tab độc lập. UI ưu tiên tiếng Việt, ít thao tác, nhãn rõ, đơn vị đo nhất quán. Người không biết code phải có thể mở demo và phê duyệt kịch bản. CSGT Web chỉ cần hiện tình huống, phương án, thời hạn, tác động, nút duyệt/từ chối và tiếp quản; không lặp lại toàn bộ IOC.

# 8. Kịch bản, Scenario Studio và chào hàng

## 8.1. Ma trận kịch bản

| Mã S1 | Kịch bản từ [C] | Map | Năng lực trình diễn |
|---|---|---|---|
| SC-01 | K2 — Cao điểm | M01 | Điều phối liên nút, Max-pressure, B0/B1/B2 |
| SC-02 | K1/K1b — Công trình | M02/M04 | Đóng làn, sức tiếp nhận, Command + Scout, phương án phân luồng |
| SC-03 | K3 — DIFF | M03 | Cấm/hạn chế tuyến, Guide, VMS, luồng đến/rời/đi xuyên |
| SC-04 | K4a/b/c — Sự cố | M01/M02/M03 | Hỏng đèn, ngập, điểm mù, mất link, fallback |
| SC-05 | K5/K7 — Cứu hộ/cao tốc | M04/M01 | Ưu tiên, xác minh, cảnh báo đuôi hàng chờ |
| SC-06 | K6 — Điều tiết tạm | M04 | Signal UAV ảo, nút chưa có đèn, safety |
| SC-07 | K9 — Điều hành vùng | M01–M04 | Nhiều trạm/cụm, điều phối IOC; các map độc lập nếu không nối topology |

K8/an ninh đô thị ngoài S1. Các biến thể dùng chung một engine và các event template, không tạo code fork riêng. SC-02 M02 là vertical slice đầu tiên cho sản phẩm; SC-01 M01 là bài kiểm tra topology nhiều tầng.

## 8.2. Ma trận ca sử dụng và truy vết

| UC theo [C] | Nội dung | Yêu cầu liên quan |
|---|---|---|
| UC01–02 | Phát hiện, xác định thiếu năng lực | TRF-04/05, UAV-02, CC-01 |
| UC03–04 | Triển khai UAV, hợp nhất và đề xuất | UAV-01/03/05, TRF-06 |
| UC05–06 | Phê duyệt, thực thi | CC-05/06, TRF-07/08 |
| UC07–08 | Đo lại, phối hợp biên | TRF-04/05/06, CC-07 |
| UC09–10 | Thay ca, mất kết nối | UAV-04/06/07, TRF-10 |
| UC11–12 | Tiếp quản, thu hồi và đóng nhiệm vụ | CC-06/09, UAV-04 |
| UC13–14 | Ưu tiên cứu hộ, thời tiết | TRF-09, UAV-07 |
| UC15–16 | Báo cáo, tích hợp cụm mới | RES-01–05, STU-01–03 |

## 8.3. Scenario & Map Studio

STU-01 MUST: nhập map package, chọn vùng, cấu hình nhu cầu/OD, seed, thời lượng và sự kiện bằng schema version hóa; kiểm tra route/target trước chạy. STU-02 MUST: bố trí thiết bị, trạm, dock và vùng phục vụ; có preview 2D và trạng thái provenance. STU-03 MUST: xuất preset có manifest, có thể chạy trực tiếp, batch và replay. Mục tiêu tích hợp một cụm mới dưới một tuần của [C] chỉ là mục tiêu đo thử; không cam kết khi chưa biết chất lượng dữ liệu đầu vào.

## 8.4. Demo chào hàng và gói cấu hình

| Phút | Nội dung demo Hòa Xuân (đề xuất 10 phút) |
|---|---|
| 0–2 | Hiện trạng B0 cùng sự kiện công trình; cho thấy hàng chờ lan truyền |
| 2–4 | Station xác định thiếu quan sát; Command và Scout triển khai |
| 4–6 | Phương án phối hợp nút, downstream capacity, lý do và phê duyệt trên điện thoại |
| 6–8 | Thực thi an toàn, VMS; theo dõi thay đổi và đo lại |
| 8–9 | Thay ca, mất mạng hoặc tiếp quản; kiểm tra tính liên tục |
| 9–10 | So sánh B0/B2/B4, báo cáo kết quả và giả định chi phí |

Bản demo 20 phút theo [C] có thể mở rộng phần báo cáo và thảo luận. Bốn hình thức: live, replay offline, video 2–3 phút, sa bàn/HIL ở luồng riêng. Gói Ground (điều phối đất), Mobile (Command/Scout), Station (dock/thay phiên), Extended (Signal/Guide, liên trạm) là preset chào hàng đề xuất, không phải bảng giá đã duyệt.

# 9. Nghiên cứu, chỉ tiêu và phương pháp đối chứng

## 9.1. Định nghĩa baseline

| Mã | Cấu hình | Ràng buộc đối chứng |
|---|---|---|
| B0 | Đèn cố định hoặc không can thiệp tại map không đèn | Cùng sự cố, nhu cầu và thời lượng |
| B1 | Đèn thích ứng từng nút | Controller cục bộ, không trao đổi liên cụm |
| B2 | Điều phối cụm mặt đất | Max-pressure, quan sát cố định, xét sức tiếp nhận |
| B3 | B2 + UAV quan sát | Không thay quyền quyết định; cô lập giá trị quan sát |
| B4 | ReFlux | Command Agent, phân nhiệm, approval, guidance và handover theo profile |
| B4-đất | Chỉ huy mặt đất | Cùng thuật toán, tài nguyên, quyền, approval và nhiệm vụ; thay nơi compute/link |

Các kịch bản không đèn chỉ áp dụng baseline có ý nghĩa; báo N/A cho cấu hình không tương thích. B2–B1 không tự động chứng minh tác dụng riêng của phối hợp nếu thuật toán khác nhau: cần ablation giữ thuật toán và thay riêng trao đổi biên. B4–B3 là hiệu quả gói tính năng, không quy toàn bộ cho Command UAV. Thêm B4 có/không VMS, có/không thay ca, có/không giới hạn link; cố định biến còn lại.

## 9.2. Yêu cầu nghiên cứu và KPI

| ID | Chỉ tiêu | Phương pháp / mức mục tiêu |
|---|---|---|
| RES-01 | Thời gian chờ, hành trình, queue cực đại | So B0 cùng sự cố: giảm ≥15%, ≥10%, ≥20% (mục tiêu [A/B]) |
| RES-02 | Phát hiện và tính phương án | ≤10 s phát hiện vật cản khi có dữ liệu; ≤5 s tính toán (tách duyệt và clearance) |
| RES-03 | An toàn, ổn định, UAV | 0 pha xung đột; spillback, coverage, thời gian tiếp quản, Wh/nhiệm vụ, tỷ lệ hoàn thành |
| RES-04 | Tái lập thí nghiệm | Seed, map/scenario/controller hash, commit, version, dữ liệu thô, report sinh tự động |
| RES-05 | Hiệu quả khách hàng/WEFE | Nhiên liệu/CO2 và điện UAV; chi phí trực tiếp từ dữ liệu bên mua; không quy đổi tùy tiện |

Metric contract: waitingTime, duration, timeLoss, queue theo lane/detector phải ghi đơn vị và cách tổng hợp; báo cả số xe khởi hành, hoàn thành, chưa hoàn thành, teleport và throughput để tránh thiên lệch do chỉ tính xe đã đến. Dùng cùng horizon, warm-up, cách xử lý censored trips và ràng buộc an toàn. Đo queue theo định nghĩa nhất quán, không trộn số xe dừng với mét hàng chờ.

## 9.3. Thiết kế thống kê và chi phí chạy

Giữ mạng, nhu cầu, sự cố, seed, thời lượng và quy tắc an toàn. Thay controller hoặc biến mục tiêu: nhu cầu, rho/tau, độ trễ phê duyệt, link loss, pin, số UAV, vị trí dock và thời tiết. Khuyến nghị tối thiểu 20 seed ghép cặp cho tổ hợp chính theo [C], CI 95%, paired t-test hoặc Wilcoxon khi phù hợp, báo effect size và số mẫu. Mục tiêu nửa CI < 2% cần được chốt lại với nhóm sau pilot variance; không chạy vô hạn nếu chưa đạt. Chạy smoke 1–3 seed ngắn khi phát triển, chạy chính thức headless theo ma trận đã đăng ký trước. Khi có số đếm thực tế, hiệu chỉnh nhu cầu và kiểm định GEH theo mục tiêu [C] (GEH < 5 tại ít nhất 85% điểm đếm), ghi rõ độ phủ dữ liệu.

## 9.4. Báo cáo khách hàng và giả định kinh tế

NEO-UP sử dụng giá tham chiếu 150 triệu đồng/tích hợp, 80 triệu đồng/cụm/năm, 10 triệu đồng/ca tối đa 4 giờ. Với 66 ca trong 3 tháng, tổng tham chiếu trước VAT là 880 triệu đồng (150 tích hợp + 50 hạ tầng bên mua + 20 phần mềm + 660 UAV). Ngưỡng lợi ích trực tiếp 10 triệu/ca khi nền đã chi trả; nếu triển khai mới, 880/66 ≈ 13,33 triệu/ca trước chi phí khác. Đây là giả định trong hồ sơ, không phải giá thị trường đã xác minh.

Báo cáo phải tách: (a) giờ phương tiện, nhiên liệu, phát thải, năng lực phục hồi; (b) giờ gián đoạn thi công tránh được, nhân sự tăng cường tránh được, thuê thiết bị/phân luồng tránh được. Nhập đơn giá khách hàng, không cộng trùng; nếu thiếu chứng từ thì ghi chưa xác định. Chỉ ra B4 có/không có lợi hơn B2, không cam kết tiết kiệm khi chưa đo.

# 10. Hợp đồng dữ liệu, API và phi chức năng

## 10.1. Hợp đồng dữ liệu tối thiểu

| Schema | Trường bắt buộc theo thiết kế |
|---|---|
| EventEnvelope | schema_version, event_id, run_id, map_id, map_revision, tick, simulation_ms, producer, payload |
| MapManifest | CRS/origin, extent, network/scene hash, source refs, build version, mapping revision |
| TrafficFrame | run identity, vehicle/lane/signal state, native pose, counters |
| Observation | device/station ID, observed_at, coverage, confidence, aggregate lane state, stale_after |
| Mission | mission_id, region, objective, actor, resources, state, timestamps |
| UAVState | actor_id, role, pose, battery, mission_id, link, dock, capability |
| Plan | plan_id, mission_id, issuer, zone, actions, reason, confidence, expiry, policy_hash, revision |
| Approval | plan_id/revision, approver, decision, time, reason, expiry |
| Command/Readback | command_id, target, authority/lease, action, state, result, applied_at |
| ExperimentManifest | map/scenario/config/seed hashes, commit, engine version, metric definitions |

Đây là schema khái niệm cần triển khai trong S1-A; giữ tương thích contract_v1 khi có thể. Mọi envelope cần phân biệt thời gian mô phỏng và thời gian thực. Lease trong headless dùng đồng hồ xác định theo mô phỏng; chế độ live/HIL có liveness theo đồng hồ đơn điệu thực, không tự kéo dài quyền chỉ vì pause.

## 10.2. Luồng giao tiếp và API đề xuất

| Interface | Trách nhiệm | Nhịp/kiểu |
|---|---|---|
| Session API | start, pause, resume, step, reset, stop | REST command; idempotent khi thích hợp |
| Map/Scenario API | catalog, manifest, package, validate | REST đọc/biên tập có kiểm tra |
| Telemetry WS | traffic frame, UAV state, device snapshot | Mục tiêu 10 Hz; backpressure/drop frame cũ |
| Observation bus | observation, graph, cluster projection | 1–5 giây mô phỏng |
| Mission/Plan API | mở nhiệm vụ, plan, approve/reject, takeover | Theo sự kiện, journal bền vững |
| Optimization loop | điều phối cụm và vùng | 30–60 s; 5/30 phút theo chính sách |
| Experiment API/CLI | submit, status, cancel, artifact | Job độc lập với renderer |
| MQTT adapter | thiết bị ảo/vật lý và sa bàn | Topic version hóa, ACK/readback, timeout |

Topic HIL dùng namespace `reflux/{map}/{run}/...` hoặc tương đương để chống trộn phiên; giữ loại topic obs, mission, plan, approval, cmd, device/status của [C]. Frame nội bộ không bắt buộc qua MQTT. Lệnh không được giữ retained để phát lại ngoài ý muốn; journal và ID chống trùng, kiểm tra expiry/revision/role/target tại gateway.

## 10.3. Yêu cầu phi chức năng

| ID | Yêu cầu | Nghiệm thu đề xuất |
|---|---|---|
| NFR-01 | Offline-first | Chạy demo không internet sau cài đặt; asset/map local; không API bắt buộc |
| NFR-02 | Hiệu năng | Mục tiêu ≥30 FPS ở cấu hình demo tham chiếu, realtime factor ≥1 khi live 1x; đo p50/p95 theo map, tải xe và preset |
| NFR-03 | Phục hồi | Không treo khi reset, mất link; process đóng sạch; replay vẫn mở được |
| NFR-04 | An toàn logic | Không xung đột pha; từ chối lệnh sai quyền, stale, trùng hoặc sai run; takeover được kiểm thử |
| NFR-05 | Bảo mật | Local-only mặc định; LAN CSGT dùng xác thực và phân quyền; không commit secret; TLS khi triển khai ngoài môi trường demo |
| NFR-06 | Tái lập | Lock dependency, manifest, seed và phiên bản; output nghiên cứu không nhúng cứng UI |
| NFR-07 | Dữ liệu/giấy phép | Provenance, attribution OSM, kiểm tra giấy phép asset; không dữ liệu định danh không cần thiết |
| NFR-08 | UX và bảo trì | Launcher, preset, lỗi có nguyên nhân; log giới hạn; thao tác chính không cần CLI |

FPS và realtime factor là ngưỡng đề xuất cần hiệu chỉnh sau benchmark trên Windows 11/Ryzen AI 7 350/Radeon 860M; không tự coi là đã đạt. Không giảm chất lượng hình học để đạt FPS; dùng LOD, caching, instancing và giảm chi phí cập nhật.
