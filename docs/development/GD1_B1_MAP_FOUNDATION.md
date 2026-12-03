# GĐ1-B1 — Map Foundation (ứng viên)

## Chạy sản phẩm
Sau Apply Kit và nghiệm thu Windows, chạy `reflux.ps1 start` bằng quy trình B09 hiện hữu. Trong Urban Simulator chọn **M01 · Đà Nẵng**, bấm Bắt đầu. Dừng phiên trước khi đổi sang Sandbox M00; Command Center nhận map/run hiện tại qua observer. M01 không cấp quyền điều khiển D2. Không kết nối bất kỳ đèn hoặc camera thật nào.

## Phạm vi
M01 `dn-urban-arterial/r1`, 645 OSM way đường bộ, 9.114 SUMO lane, 142 chương trình đèn. Mức L1: mạng đường, hình học nhiều tầng tương đối, 6 hành trình xe con cố định, đèn từ SUMO. Không phải B0 đã hiệu chỉnh, không có footprint công trình thật, không phải công cụ chỉ đường. M00 và tất cả baseline fixture giữ nguyên. Mọi cảnh quan nâng cao ở D1, demand/đèn cố định đối chứng ở C1, scenario ở C2.

## Package
`scenarios/<map_id>/<revision>/manifest.json` bind file SHA256, source, id/revision, quality/scope. Đường dẫn cấu hình và các XML input được whitelist. Catalog đọc package địa phương đã xác minh, không tải dữ liệu lúc chạy. SUMO là authority; `MapDefinition` giữ mọi ID; `PointConnector` đặc biệt chỉ cho native internal lane 0,10m có đúng hai điểm 3D trùng nhau, không cho phép polyline thường suy biến. Geometry render được làm gọn số thập phân, không thay canonical hash. Observer vẫn 8 MiB; payload Godot được đo trước khi chọn.

OSM © OpenStreetMap contributors, ODbL 1.0; manifest và `LICENSE.md` giữ attribution. Dataset có giấy phép riêng, không cấp giấy phép cho code ReFlux. Source extract và native network trước sửa lưu trong Apply Kit/reference. Dữ liệu địa lý không được gọi là đo thực địa. Cao độ là ước lượng tương đối, tối ưu giới hạn dốc, 44 điểm kiểm tra tách tầng, không DEM. Làn `1282715053_0` bỏ điểm nội bộ gây đảo hướng; giữ endpoint và logical length. Chi tiết trong `elevation.json`. Không tăng giới hạn Observer, không xóa internal lane.

5 relation rẽ via-way/conditional/exception chưa được SUMO hiện hữu xử lý đầy đủ; mọi way liên quan bị loại khỏi demand fixed B1. Không có route ngẫu nhiên/reroute, không cấp operator actuation. Khi C1 bổ sung demand cần giải quyết restriction policy trước khi mở rộng phạm vi. RF-004/RF-008/RF-005 không đóng vô điều kiện. Nếu yêu cầu B1 network tổng quát đủ mọi restriction và surveyed Z thì checkpoint còn blocker dữ liệu. Không tuyên bố nghiệm thu đủ khi chưa có native evidence.

## Acceptance
`python scripts/verify_gd1b1.py --output <thư mục ngoài repo>` trong môi trường B09 chạy static/native/live. Driver kit kiểm tra exact raw blob của GD0, apply feature branch, targeted unit tests, frontend test/typecheck/build, native headless 6 chuyến, native Godot + CC browser switch M01→M00→M01, map/run/hash đồng nhất, process cleanup. CI GD1 kiểm chứng unit test mới trên ubuntu-24.04/Python 3.12.10. Không rerun soak 30 phút; Windows native smoke là điều kiện cần trước commit. Commit/PR/merge chỉ sau owner review evidence. Không ghi trạng thái GD1 COMPLETE trước CI/merge.
