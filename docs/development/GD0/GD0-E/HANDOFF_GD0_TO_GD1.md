# Bàn giao GĐ0 sang GĐ1 (có điều kiện)

Chỉ bắt đầu GĐ1 sau khi E PASS, CI SUCCESS và PR merge. Duy trì B09, canonical map, single SUMO owner, observer/command boundary, policy snapshot và managed process lifecycle. Không thay đổi main nếu chưa phê duyệt.

GĐ1: xác minh hành lang khoảng 5,4 km, nguồn OSM/DEM, quyền sử dụng, CRS, net offset, chiều cao, topology nhiều tầng, giao cắt, demand và tuyến thay thế. Tạo fixture từ dữ liệu có provenance; không tự suy ra lưu lượng cao nhất. Nghiệm thu hình học, kết nối làn, map hash, đường dốc, hiệu năng hai UI và traffic safety. Chưa triển khai UAV vật lý, tự động phân cụm hay tối ưu nếu chưa có kế hoạch chức năng riêng.

Nguồn nền tảng: [tài liệu tiếng Việt](../../../vi/README.md), [provenance](ACCEPTED_PROVENANCE.json). RF-004/008/011 vẫn mở cho bản đồ thực. RF-005 quyết định giấy phép phát hành còn mở. D3 log hash mismatch chưa root-caused. D1–D3 local desktop authority không phải xác thực thiết bị thực. E evidence phải lưu ngoài repo, không ghi token/DB.
