# 09. An toàn và phục hồi

| Rủi ro | Cơ chế hiện có |
|---|---|
| Lệnh phiên cũ | Session/Run/Map identity và TTL |
| Trùng lệnh | Ledger trong phiên, journal và digest |
| Vượt quyền | Policy snapshot, capability và vùng |
| Xung đột | Lease tối đa 30 giây, giới hạn đối tượng đồng thời |
| Đóng làn không an toàn | Kiểm tra làn trống và hướng thay thế |
| Chuyển pha nguy hiểm | Chỉ yêu cầu tiến theo native program, clearance và xanh tối thiểu |
| Mất heartbeat | Phục hồi lease, fallback latched |
| Lỗi readback | Rollback; nếu không thể phục hồi thì dừng phiên |
| Mất telemetry | Stale/Offline; không coi dữ liệu cũ là trạng thái mới |

Heartbeat mặc định trong fixture 400 ms, timeout policy 1–5 giây. Không dùng heartbeat để gia hạn lease tự động. Người vận hành phải kiểm tra trạng thái thực trước khi yêu cầu IOC restore. Policy mới cần dừng và khởi động phiên quản lý. Guide/Scout chỉ đọc trong phạm vi hiện tại; không có quyền bay.

## An ninh

Thiết kế loopback cho desktop tin cậy, credential giữa tiến trình, same-origin adapter cho browser. Không cung cấp xác thực danh tính độc lập mỗi UAV, TLS từ xa hoặc phân quyền đa người dùng hoàn chỉnh. Không mở cổng công khai. Không chia sẻ file policy, access credential hoặc database nội bộ. Cơ chế signal interlock dựa chương trình SUMO gốc, chưa phải conflict matrix độc lập đã chứng nhận. Không sử dụng hệ thống để điều khiển đường thật.

Kết quả kiểm thử là bằng chứng có phạm vi, không đảm bảo không bao giờ xảy ra lỗi. Xem [kiểm thử](10_KIEM_THU_VA_HIEU_NANG.md) và [D2 control](../development/GD0/GD0-D/D2/CONTROL.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
