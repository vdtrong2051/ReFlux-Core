# Hướng dẫn phát triển
Git branch `s1/restructure` dùng cho S1; không merge main khi chưa đóng G0. Dùng config môi trường chung. Runner hiện tại nằm trong Git; ApplyKit cũ chỉ giữ provenance. Không commit PBF, cache, node_modules, .venv, SQLite runtime, token. Sau Verify PASS, người dùng kiểm tra diff và quyết định commit/push; agent không tự commit/push.

Python snake_case, class PascalCase, type hint cho interface công khai, UTF-8, LF đối với mã mới. TypeScript camelCase, React PascalCase. Ưu tiên hàm ngắn, dependency có chủ sở hữu rõ, không để UI tạo SUMO connection. Test tên theo chức năng, không mang tên phiên. Không xóa bài test chỉ vì fail; đổi test khi tính năng đã bị thay thế, có kiểm chứng hành vi mới. Tài liệu cập nhật ngay khi thay đổi API hoặc module.

## CLI execution B4 sau ST-B

Chạy từ repository bằng Python chung; không cài môi trường mới và không cần
HEAD checkpoint B3. Các ví dụ execute bên dưới dành cho phiên build được phép;
nghiệm thu ST-B chỉ dùng fixture và verify artifact hiện có.

```powershell
$python = 'E:\1_BigProject\_setup_ReFlux\Environment\python\Scripts\python.exe'
& $python scripts/s1/run_b4.py --help
& $python scripts/s1/run_b4.py graph
& $python scripts/s1/run_b4.py contract
& $python scripts/s1/run_b4.py execute --map m02 --stage native_import --run E:\1_BigProject\_setup_ReFlux\Evidence\S1\ST-C\m02-import
& $python scripts/s1/run_b4.py resume --checkpoint E:\1_BigProject\_setup_ReFlux\Evidence\S1\ST-C\m02-import\checkpoint.json
& $python scripts/s1/run_b4.py verify --artifact E:\1_BigProject\_setup_ReFlux\Data\Compiled\native-m01-structure-9ed15d01ae5a47749c96
```

`--setup <path>` là tham số trước subcommand. `execute --map m01|m02 --stage`
hỗ trợ source_model, osm_materialization, native_import, native_compilation,
structure_recovery, native_geometry, carriageways, junction_domains,
semantic_domains, road_surface, road_details, terrain, environment,
scene_manifest, camera_qa, scenario_remap, simulation. Stage yêu cầu chạy qua
prerequisite, tái dùng checkpoint đã xác minh và dừng tại boundary được yêu cầu.
Mỗi run cố định map/stage; dùng run directory khác khi đổi yêu cầu. Resume
đọc request.json, kiểm tra receipt SHA-256 rồi tiếp tục cùng input identity.
Boundary bên trong builder ghi INTERRUPTED cho work chưa publish; boundary
đã hoàn thành được ghi PASS trong checkpoint của runner.

`migrate` chỉ xác nhận relocation ST-A đã hoàn thành và ghi marker một lần,
kiểm tra protected checksum ở mọi lần gọi. Không chạy trong execute/resume.
Nếu còn layout cũ, lệnh báo rõ cần dùng migration riêng; không tự áp payload.
`verify` chỉ đọc checksum, không thực thi geometry hay SUMO.

`scenario_remap` là lệnh opt-in cho derive lịch sử, thuộc backlog tích hợp;
`simulation` mặc định chỉ chạy core admitted native probes qua owner hiện có.
Không tự chạy stress, full event/readback, soak hay full browser sync.
Camera QA dùng `REFLUX_QA_DEVICE_ID` để pin GPU/driver; thiếu identity thì QA
chạy mới, không ảnh hưởng cache native/roads/scene.

`acceptance --results <json> --output <json>` nhận đúng T01–T10, trả exit 1
nếu chưa đủ PASS. Kết quả do kiểm thử thực tế cung cấp; contract không tự suy
ra PASS từ cache hit. Sáu hạng mục backlog giữ DEFERRED, không tính PASS.

Khi thêm dependency, khai báo recipe và input/tool/parameter ảnh hưởng thật
trong `maps/execution/identity.py`; không hash toàn package. Test targeted:
`& $python -m unittest discover -s tests/unit -p 'test_execution_*.py' -v`.
Full unit regression chỉ chạy sau khi hoàn thành thay đổi.

`execute --native-input <pin.json>` tiếp nhận native structure đã duyệt theo
`revision` và `manifest_sha256`, đối chiếu canonical/tool identity rồi chỉ sửa
shape lỗi và chạy smoke mới. Dùng cho boundary `native_geometry` hoặc scene;
không regenerate movement/access/TLS bằng netconvert. Pin và checksum pin được
giữ trong request/resume; receipt cũ không bị sửa. Khi build scene từ artifact
này, giữ cùng `--native-input` và dùng run directory mới. Recipe private
`native_adoption` khai báo helper/serializer thật, không thêm gate nghiệm thu.

Pin native-input hỗ trợ mode `junction_height` với danh sách source junction đã xác minh: chỉ sửa Z connector và chèn mẫu collinear tại biên simplex, giữ logical length/traffic semantics; publish revision mới và chạy SUMO smoke. Mode `verified_native` tiếp nhận nguyên artifact đã xác minh manifest/index/tool/canonical, không chạy lại offset/ring repairs. Dừng ở `native_geometry` trước build scene nếu được yêu cầu.

## Scene và mạng điều phối

Chạy từng phiên từ thư mục gốc bằng `./reflux.ps1 start -Mode native -Map m01`
hoặc `./reflux.ps1 start -Mode native -Map m02`. Mở URL Urban, nhập Urban
token in ở terminal và nhấn start. Dùng `./reflux.ps1 status` và
`./reflux.ps1 stop` ở terminal khác. Mặc định launcher vẫn chạy R2.

Native dùng probe từ smoke/route_inventory.json và cảm biến mô hình trên làn
native. Chế độ này không kích hoạt công trình hay nạp demand R2. M03/M04
cần revision native được duyệt. Giữ registry trong
`Audit/OC-01A-20261216T062954284932Z` dưới setup và các tệp VB-Final
được registry tham chiếu. SUMO chạy network.net.xml đầy đủ. Viewer dùng
scene theo catalog. Với Urban token, `GET /api/v1/coordination?edge=ID&vehicle_class=passenger`
trả ID phiên, hash mạng, ánh xạ cạnh và các cạnh kế tiếp theo lớp xe.
Khi định tuyến vẫn cần kiểm tra ràng buộc lịch sử tuyến.

Chạy từ thư mục repo bằng PowerShell. Chọn một map, pin native đã xác minh của map đó và thư mục kết quả mới.

```powershell
$setup = 'E:\1_BigProject\_setup_ReFlux'
$python = Join-Path $setup 'Environment\python\Scripts\python.exe'
$map = 'm01' # đổi thành m02 để dựng M02
$evidence = Join-Path $setup 'Evidence\S1\ST-C'
$pin = Join-Path $evidence "RoadSurfaceFinal\final\$map-native-pin.json"
$out = Join-Path $evidence ("Coordination-" + $map + '-' + (Get-Date -Format yyyyMMdd-HHmmss))
$run = Join-Path $out 'scene'
$coordination = Join-Path $out 'coordination'
& $python scripts/s1/run_b4.py --setup $setup execute --map $map --stage scene_manifest --native-input $pin --run $run
& $python scripts/s1/build_coordination.py --setup $setup --native-input $pin --out $coordination
$revision = Get-Content -Raw (Join-Path $run 'scene\revision.json') | ConvertFrom-Json
& $python -m maps.urban_scene.server --workspace (Get-Location).Path --scene $revision.directory --coordination $coordination --port 8773
```

Mở `http://127.0.0.1:8773/?coordination=1`. Cả ba chế độ đều giữ mặt đường và vạch kẻ. Traffic Network làm nổi bật tim đường giữ lại trong mạng điều phối. Main Roads làm nổi bật các cấp L1 và L2. Full Network hiển thị mặt đường không có lớp làm nổi bật. Viewer vẫn tải tile scene theo camera và SUMO dùng nguyên network đã pin. Để trở về scene đối chứng, dùng đường dẫn scene cũ ở tham số `--scene`.

`network.json` xuất cạnh, nút, lượt rẽ, quyền loại xe và bảng nhánh địa phương. `report.json` ghi các tuyến mẫu, tính liên thông và thời gian định tuyến theo số cạnh. Với OD ở nhánh địa phương, tìm tuyến hợp lệ trên native rồi dùng `project_route` để lấy từng đoạn theo thứ tự. Dùng nguyên tuyến native khi chạy SUMO. Số nút theo cấp có thể trùng tại giao lộ nối hai cấp. Cột tổng đếm ID duy nhất.

```powershell
& $python -m unittest discover -s tests/unit -p 'test_coordination_network.py' -v
& $python -m unittest discover -s tests/unit -p 'test_road_port_seams.py' -v
& $python -m unittest discover -s tests/integration -p 'test_execution_preflight.py' -v
```
