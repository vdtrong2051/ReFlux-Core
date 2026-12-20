# Quy tắc làm việc với ReFlux

Tài liệu này là chính sách canonical cho mọi agent làm việc trong ReFlux (OpenCode, Antigravity, GitHub Copilot); không tạo tệp chỉ dẫn riêng khác trừ khi công cụ chủ yếu cầu và khi đó phải trỏ về đây. Chi tiết Reference-First: `E:\1_BigProject\_reference_ReFlux\REUSE_POLICY.md`.

## 1. Nguồn sự thật và môi trường

- Trước khi sửa mã nguồn, đọc `docs/04_CauTrucMaNguon.md`, `docs/15_HuongDanPhatTrien.md`, `docs/18_TrangThaiVaVanDeTonDong.md` và tài liệu đặc tả liên quan trực tiếp đến nhiệm vụ.
- Repository chính: `E:\1_BigProject\ReFlux`.
- Môi trường chạy, dữ liệu biên dịch và Evidence: `E:\1_BigProject\_setup_ReFlux`.
- Kho mã nguồn, dữ liệu, asset và tài liệu tham khảo: `E:\1_BigProject\_reference_ReFlux`.
- Dùng môi trường chung đã cài đặt. Không tự tạo environment, cài lại dependency, nâng cấp gói hoặc tải lại tài nguyên nếu bản tương thích đã tồn tại.
- Không tự đổi map revision, checksum, seed, hình học đã bảo vệ hoặc thêm owner TraCI. Mọi mô phỏng SUMO phải tuân thủ kiến trúc điều phối hiện hành.
- Không sửa, xóa hoặc commit bên trong các repository tham khảo; chỉ ghi tài liệu registry tại thư mục gốc `_reference_ReFlux`.

## 2. Reference-First — Bắt buộc tra cứu trước khi xây dựng

Điểm tra cứu: `RESOURCE_INDEX.md` (theo giai đoạn), `RESOURCE_REGISTRY.json` (đường dẫn, commit, giấy phép, phân loại, giai đoạn đích), `PHASE_RESOURCE_MAP.md` (ứng dụng và giới hạn), `AGENT_SKILL_MAP.md` (kỹ năng agent). Không quét lại toàn bộ kho reference sau mỗi thay đổi nhỏ.

Quy trình bắt buộc trước khi triển khai tính năng mới hoặc refactor lớn:

1. **Kiểm tra implementation hiện có của ReFlux** (mã, asset, dependency, test liên quan).
2. **Truy vấn resource registry** theo giai đoạn/nhiệm vụ để lấy ứng viên.
3. **Mở và kiểm tra tệp nguồn/tài liệu thật** tại đường dẫn đã đăng ký; không kết luận từ tên tệp hoặc README.
4. **Ưu tiên tái sử dụng:** `REUSE_EXISTING` → `REUSE_REFERENCE` → `ADAPT_REFERENCE`; chỉ dùng `BUILD_NEW` khi các lựa chọn trên không phù hợp về chức năng, độ tin cậy, hiệu năng, giấy phép hoặc chi phí tích hợp, và ghi rõ lý do. Nếu không có ứng viên phù hợp, ghi `NO_SUITABLE_REFERENCE` cùng lý do rồi tiếp tục triển khai; không chặn toàn bộ phiên.

Tám nhóm thư mục tham khảo:

- `01-environment`: framework và thư viện nền (FastAPI, Pydantic, Uvicorn).
- `02-urban-simulator`: Cesium, glTF, glTF-Blender-IO, glTF-Sample-Assets, 3D Tiles.
- `03-sumo-integration`: SUMO/TraCI, sumo-web3d, traffic-viz, UrbanFlow-AI, networkx, osmnx, pyproj, shapely.
- `04-command-center`: dashboard/UI (React, Vite, TypeScript, ECharts) và ứng dụng điều khiển giao thông mẫu.
- `05-assets`: bộ asset 3D CC0 (kenney).
- `06-testing`: Playwright, pytest.
- `07-agent-skills`: `101-percent-of-astra-6.3`, `awesome-gpt-6.3-astra`.
- `08-datasets`: danh mục dữ liệu công khai; dữ liệu OSM local nằm tại gốc `_reference_ReFlux`.

### REFERENCE_USAGE bắt buộc trong báo cáo

Mọi báo cáo triển khai phải có mục `REFERENCE_USAGE` với các dòng sau (ghi `none` kèm ứng viên đã kiểm tra nếu trống):

- `INSPECTED`: đường dẫn thật đã mở/kiểm tra.
- `REUSED`: tài nguyên dùng nguyên trạng kèm giấy phép/attribution.
- `ADAPTED`: tài nguyên được điều chỉnh và các tệp ReFlux đích.
- `REJECTED_WITH_REASON`: ứng viên bị loại và lý do (giấy phép, dependency chưa cài, lệch phiên bản, kiến trúc, phạm vi).
- `BUILT_NEW`: phần tự xây và lý do không có ứng viên phù hợp.

Không tuyên bố đã tái sử dụng nếu thiếu thay đổi implementation tương ứng và bằng chứng kiểm chứng.

## 3. Tái sử dụng an toàn

- Tài nguyên tham khảo không được ghi đè kiến trúc ReFlux, dữ liệu được bảo vệ hoặc hợp đồng API hiện có.
- Không sao chép nguyên một repository, framework hoặc bản demo vào runtime khi chỉ cần một module hay asset.
- Kiểm tra license, provenance, dependency, định dạng, dung lượng và hiệu năng trước khi tích hợp. Mã GPL/EPL, giấy phép chưa rõ (`UNVERIFIED`), giấy phép từng model hoặc dữ liệu ngoài chưa được duyệt chỉ được đọc tham khảo, không sao chép.
- Repo dạng danh mục, recipe hoặc skill chỉ là nguồn dẫn; phải kiểm tra tài nguyên gốc trước khi sử dụng. Không chạy script cài đặt của upstream, không đổi cấu hình agent toàn cục, không đưa multi-agent orchestration vào ReFlux.
- Giữ attribution và metadata khi giấy phép yêu cầu; OSM dùng ODbL 1.0 kèm "© OpenStreetMap contributors".
- Không nhầm giả định mô phỏng, dữ liệu tổng hợp, chỉ số từ demo hoặc baseline nước ngoài với dữ liệu đo thực tế của Đà Nẵng.
- Chi tiết tiêu chí phân loại và yêu cầu giấy phép: `_reference_ReFlux/REUSE_POLICY.md`.

## 4. Phương pháp thực thi

- Mỗi nhiệm vụ phải xác định mục tiêu, phạm vi, điều kiện hoàn thành và phép kiểm chứng cụ thể ngay từ đầu; ghi rõ giả định thay vì bịa số liệu/đường dẫn.
- Chỉ sửa các tệp cần thiết. Ưu tiên tích hợp vào implementation đang hoạt động.
- Không xây dựng framework, adapter, fallback hoặc implementation song song nếu không có nhu cầu kỹ thuật được xác minh.
- Đổi tên test theo hành vi; không xóa, mock hoặc nới điều kiện nghiệm thu để tạo kết quả PASS.
- Với refactor: xác định hành vi hiện tại và kiểm thử trước/sau, mỗi lượt một chủ đề; loại bỏ implementation cũ khi đã chứng minh không còn dependency. Không tự thêm alias/shim nếu chưa được giao.
- Không tự tạo phiên Fix mới, mở rộng nhiệm vụ, rebuild bản đồ hoặc chạy lại toàn bộ thực nghiệm đã nghiệm thu khi không có lý do kỹ thuật.

## 5. Kiểm chứng và Evidence

- Chỉ đánh dấu `PASS` nếu phép kiểm chứng thực tế đã chạy trong môi trường thật và có kết quả tương ứng. Sử dụng `PASS`, `FAIL`, `PARTIAL`, `NOT_VERIFIED`, `BLOCKED` đúng bằng chứng.
- Kiểm tra mã nguồn, đường chạy runtime và Evidence; không dùng báo cáo tự khai làm bằng chứng duy nhất. Ghi rõ phạm vi chưa được kiểm chứng.
- Kiểm chứng có mục tiêu: chỉ chạy các kiểm thử liên quan trực tiếp đến dependency bị ảnh hưởng (ví dụ `-m unittest discover -s tests/unit -p '<pattern>' -v`); không chạy lại full regression sau thay đổi nhỏ. Nghiệm thu tích hợp đầy đủ thực hiện tại gate được chỉ định.
- Phân biệt unit test, mock test, integration test, browser test và thực nghiệm SUMO.
- Giữ nguyên baseline protected hashes; không tạo baseline mới sau khi sửa để che thay đổi.
- Lưu Evidence, log và script tạm có ích tại `_setup_ReFlux/Evidence/S1/<task>/`. Không tạo báo cáo từng Fix trong Git.
- Không lưu mã nguồn cũ trong thư mục archive hoặc tạo các bản backup trùng lặp trong repository.

## 6. Quản lý phiên và bàn giao

- Khi bắt đầu, kiểm tra Git status, HEAD, nhiệm vụ đang thực hiện và checkpoint nếu có; không làm lại hạng mục đã hoàn thành và có bằng chứng hợp lệ.
- Phiên dài phải cập nhật checkpoint tăng dần sau mỗi nhóm công việc hoàn thành; ghi các tệp đã thay đổi, phép kiểm thử và bước tiếp theo.
- Lệnh dài phải có timeout, log và tiến độ terminal; không dùng stdout pipe có thể bị giữ mở bởi backend detached.
- Ghi nhận lỗi lặp và nguyên nhân đã xác định để phiên sau không tái diễn.
- Không tự commit, push, reset, revert, stash hoặc xóa dữ liệu người dùng khi chưa được giao.
- Khi kết thúc, báo cáo ngắn: thay đổi thực tế, tài nguyên tái sử dụng (`REFERENCE_USAGE`), kết quả kiểm thử, tồn đọng, phạm vi chưa kiểm chứng và đường dẫn Evidence.
- Nếu quota hết giữa phiên, giữ nguyên thay đổi có ích và để lại hướng dẫn tiếp tục, không khởi động lại toàn bộ công việc.

## 7. Ranh giới kỹ thuật ReFlux

- SUMO/TraCI là nguồn trạng thái mô phỏng giao thông; UI, camera và UAV không được tự tạo trạng thái giao thông trái với kernel.
- Phân biệt dữ liệu Ground Truth, dữ liệu cảm biến quan sát, dữ liệu ước lượng và dữ liệu không khả dụng.
- Không tự cấp quyền, nới RBAC hoặc bỏ qua kiểm tra session/map revision để xử lý lỗi giao diện.
- Bảo toàn các scenario M01–M04, identity, native network, scene và artifact checksum đã được nghiệm thu.
- Ưu tiên tính đúng hình học và khả năng chạy SUMO; không đặt yêu cầu độ chính xác kích thước ngoài phạm vi đặc tả.
- Tối ưu hiệu năng phải dựa trên phép đo trước/sau, không chỉ dựa trên nhận định hoặc số liệu từ demo bên ngoài.
