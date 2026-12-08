> **Tài liệu lịch sử GD0/GD1.** Không dùng hướng dẫn Godot hoặc CLI cũ trên nhánh gd2/rebuild. Xem [README hiện hành](../../README.md).

# 06. Hướng dẫn sử dụng

## Khởi động

| Lệnh PowerShell | Tác dụng |
|---|---|
| `.\reflux.ps1 simulator` | Chỉ mở Urban Simulator |
| `.\reflux.ps1 center` | Chỉ mở Command Center, standby nếu chưa có Simulator |
| `.\reflux.ps1 start` | Mở cả hai, người vận hành bắt đầu mô phỏng |
| `.\reflux.ps1 demo` | Mở cả hai và tự bắt đầu mô phỏng |
| `.\reflux.ps1 status` | Trạng thái phiên và tiến trình |
| `.\reflux.ps1 restart-center` | Khởi động lại backend, không reset SUMO |
| `.\reflux.ps1 stop` | Đóng phiên có quản lý |
| `.\reflux.ps1 backup` | Sao lưu registry/nhật ký SQLite |
| `.\reflux.ps1 diagnose` | Xuất log chẩn đoán; kiểm tra trước khi chia sẻ |

Urban Simulator cho phép chọn kịch bản, Start/Pause/Resume/Reset/Stop, camera và lớp hiển thị; chọn xe hoặc tín hiệu để xem thông tin. Command Center hiển thị bản đồ, dữ liệu xe, tín hiệu, registry và sự kiện. Nếu Simulator chưa chạy, chờ trạng thái kết nối; khi Stale/Offline không dựa vào dữ liệu cũ để điều hành.

![Giao diện điều hành khi chờ kết nối](../assets/screenshots/operator-standby.png)

## Bật quyền điều hành

1. Tạo IOC, ZONE, Edge Station và tác nhân trong Registry với quan hệ cha-con và capability đúng.
2. Có bản đồ đang kết nối. Mở **Điều hành**, tạo policy draft từ actor IDs, targets và constraints.
3. Người có quyền phê duyệt kiểm tra vùng, capability, hash bản đồ, giới hạn tốc độ/pha/lease. Lưu bản đã duyệt thành `d2-policy.json` trong runtime home ngoài repo.
4. Stop rồi start lại để supervisor chụp snapshot policy. Không sửa snapshot đang dùng. Không có policy hợp lệ thì chỉ quan sát/PROBE.
5. Chọn actor và đối tượng, đọc trạng thái trước khi gửi lệnh tác động. Xác nhận lệnh, kiểm tra kết quả và active lease. Dùng Restore để khôi phục, hoặc chờ lease hết hạn. Nếu UNKNOWN, đối soát đúng ID cũ.

![Command Center ở kích thước 1366 × 768](../assets/screenshots/command-center-1366.png)

Chỉ thao tác trên môi trường mô phỏng; quyền điều hành hiện là quyền nghiệp vụ trong máy cục bộ, không phải tài khoản xác thực UAV ngoài đời. Xem [an toàn](09_AN_TOAN_VA_PHUC_HOI.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
