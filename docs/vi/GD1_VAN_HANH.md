# ReFlux GD1 — Cài đặt, vận hành và trình diễn

## 1. Chuẩn bị

Windows x64; Git; Python 3.12.10; SUMO 1.28.0 có tools/TraCI; Godot console 4.7.2.stable.official.ed1daf0bf; Node 24.18.0; npm 11.16.0; Chrome/Edge. Xem [hướng dẫn B09](05_HUONG_DAN_CAI_DAT.md). Cài các công cụ trước; `setup` dùng dependency lock, có thể cần mạng. Không quét PBF hay tạo lại GIS. Repo chứa tài nguyên đã nghiệm thu. Giữ runtime, SQLite, config, evidence ngoài Git.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\reflux.ps1 setup
.\reflux.ps1 doctor
py -3.12 scripts/verify_gd1_release.py
```

Chỉ chạy setup khi thiếu hoặc lệch dependency. Không tự ý sửa lock, nâng npm/Godot/SUMO. Nếu Godot hoặc SUMO không tìm thấy, cấu hình `REFLUX_GODOT_CONSOLE` và `SUMO_HOME` đúng vị trí hoặc config B09. Home mặc định `%LOCALAPPDATA%\ReFlux\<sha256 đường dẫn repo dạng lowercase, 12 ký tự>`; có thể dùng `REFLUX_HOME` trỏ ra ngoài repo. Không chia sẻ token hoặc dữ liệu SQLite.

## 2. Lệnh vận hành có thật

| Lệnh sau `.\reflux.ps1` | Ý nghĩa |
|---|---|
| doctor | Kiểm tra đúng toolchain và dependencies đã cài |
| setup | Chuẩn bị runtime và frontend |
| start | Khởi động hai cửa sổ, không tự start SUMO |
| demo | Mở hai cửa sổ, tự chạy sandbox |
| simulator / center | Chỉ mở phần được chọn |
| status | Trạng thái supervisor, process và telemetry |
| restart-center | Khởi động lại backend Command Center |
| stop | Dừng các tiến trình do supervisor sở hữu |
| diagnose / backup | Chẩn đoán / sao lưu theo launcher hiện hữu |
| test / benchmark | Bộ kiểm tra GD0 hiện hữu; không phải E quick gate |

Không có lệnh `reflux.ps1 verify`; dùng `py -3.12 scripts/verify_gd1_release.py`. Không dùng `benchmark` nếu chỉ muốn demo nhanh.

## 3. Trình diễn S1

Mở `start`, chọn kịch bản trong Simulator, bấm Bắt đầu. Command Center tự nhận canonical map và snapshot; kiểm tra trạng thái mới, số xe và tick. Có thể Pause/Resume, Stop rồi đổi bản đồ. Reset tạo run mới. Tắt thông tin hoặc dùng chế độ Trình diễn của từng app để tăng diện tích màn hình. Các lớp GIS, tốc độ/giới hạn làn, tín hiệu và phương tiện có thể bật/tắt; xem mục Phân tích và Thí nghiệm ở Command Center.

| Mã | Map ID | Trọng tâm |
|---|---|---|
| M01 | dn-urban-arterial | Hành lang trung tâm, nhu cầu tổng hợp |
| M02 | dn-hoaxuan-construction | Công trình, hạn chế lưu thông |
| M03 | dn-hanriver-event | Sông Hàn, phân luồng sự kiện |
| M04 | dn-tuyloan-incident | QL14B – Túy Loan, sự cố hành lang |

Chọn hồ sơ C2 tương ứng để chạy sự kiện theo mốc thời gian mô phỏng; không tuyên bố sự kiện thật đang xảy ra. Dashboard Thí nghiệm chứa dữ liệu đối chứng lưu trữ, không phải số liệu phiên live. Với phiên dài có thể xem kết quả đã tính sẵn thay vì đợi đủ thời gian sự kiện. Các UAV trong registry là cấu hình, không phải phương tiện bay thực.

## 4. Khắc phục lỗi

- `doctor` FAIL: đọc lỗi đầu tiên, sửa đúng toolchain; không đổi lock.
- Cổng bị chiếm: đóng phiên ReFlux do mình sở hữu hoặc cấu hình cổng khác; không kill tiến trình lạ.
- CC mất kết nối: kiểm tra `status`, dùng `restart-center` khi backend còn được supervisor quản lý; không reset SUMO chỉ để nối lại.
- Map không đúng: Stop, chọn lại bản đồ, kiểm tra map_id/revision/hash; không tự sửa canonical R2.
- Nếu phiên bất thường: `stop`, `diagnose`, lưu log và báo cáo; không xóa reservation hay thư mục active bằng phỏng đoán.
- Hiệu năng: giữ B09 và Balanced preset, không thay đổi chính sách GC D1-R2. 1.000 xe là mức đã nghiệm thu D2; không suy ra đảm bảo 2.000 xe thời gian thực.

## 5. Bàn giao

Clone đúng commit/tag đã được chủ dự án phát hành, xác minh manifest, setup/doctor, chạy demo. Không dùng branch đang phát triển nếu mục tiêu chỉ trình diễn. Không cài đặt EXE độc lập; đây là source release có toolchain pin. Kết quả native E được lưu ngoài repo trong Evidence có checksum.
