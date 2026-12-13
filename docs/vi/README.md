# ReFlux S1 — Hướng dẫn vận hành nền tảng

Chạy từ workspace bằng `./reflux.ps1 -Map m02` trong PowerShell. Dùng môi trường chung A1 ở `_setup_ReFlux/Environment`, không tạo môi trường riêng. Launcher in hai token local; truy cập `/urban/` và `/command/` tại cổng 8767. A2 chỉ có màn hình kiểm tra session, chưa có mô hình 3D hoàn chỉnh. Chạy không giao diện bằng `-Headless 600`.

Kiến trúc: [System Architecture](../architecture/SYSTEM_ARCHITECTURE.md). Đặc tả: [S1](../development/S1/MASTER_SPECIFICATION.md). Kiểm thử: [Testing](../development/TESTING.md).

Godot, các review R1/R5/R6 và launcher cũ không còn là đường vận hành S1. Dữ liệu GIS và asset đã có vẫn được bảo toàn.
