# Rà soát giao diện sản phẩm

Rà soát trên bốn ảnh D3 đã nghiệm thu (hash trong ACCEPTED_PROVENANCE.json), không phải đánh giá usability có người dùng độc lập. D3 responsive pass bốn kích thước 1150×680, 1280×720, 1366×768, 1920×1080.

| Khu vực | Quan sát | Hướng xử lý |
|---|---|---|
| Simulator | Bản đồ 3D nằm giữa, thanh điều khiển và inspector hai bên; đếm xe và FPS rõ | Giữ bố cục; hình học đô thị thực GĐ1 |
| Command Center | Trạng thái kết nối, bản đồ và panel điều hành tách rõ; trạng thái chờ và mất kết nối có cảnh báo | Giữ thiết kế; không nhầm dữ liệu stale với dữ liệu live |
| Kết quả lệnh | Hiện payload JSON ở inspector sau phiên; khó đọc với người không kỹ thuật | Cải thiện tóm tắt kết quả ở giai đoạn UX chức năng |
| Policy | Cảnh báo chưa phê duyệt; form khi chưa có bản đồ bị vô hiệu hóa | Giữ interlock; hướng dẫn policy trong tài liệu sử dụng |
| Responsive | Sidebar/panel có cuộn ở màn hình nhỏ | Giữ, kiểm tra preflight E |

Ảnh `command-center.png` là ảnh sau benchmark, mất kết nối có chủ đích, không phải trạng thái đang chạy. Hai ảnh standby không có bản đồ là trạng thái đúng. Ảnh Simulator thể hiện fixture synthetic, không phải Đà Nẵng. Không thay đổi UI tại E; kết quả tự động E được lưu ngoài repo. Không kết luận về toàn bộ thao tác hoặc mức hài lòng chỉ từ screenshot.
