# Trạng thái và vấn đề tồn đọng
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
