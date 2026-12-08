> **Tài liệu lịch sử GD0/GD1.** Không dùng hướng dẫn Godot hoặc CLI cũ trên nhánh gd2/rebuild. Xem [README hiện hành](../../README.md).

# 03. Công nghệ và lý do lựa chọn

| Thành phần | Công nghệ / phiên bản khóa B09 | Vai trò |
|---|---|---|
| Runtime | Python 3.12.10 | Owner SUMO, gateway, API, tooling |
| Mô phỏng | Eclipse SUMO 1.28.0 | Microscopic traffic, mạng làn, tín hiệu |
| Kết nối engine | TraCI từ SUMO_HOME/tools | Đọc/truyền lệnh qua một owner |
| 3D | Godot 4.7.2 | Mesh, MultiMesh, LOD, camera |
| Backend | FastAPI, SQLite | API, registry, nhật ký và đồng bộ |
| Frontend | React, TypeScript, Vite, Canvas | Bản đồ 2D và workspace điều hành |
| Toolchain | Node 24.18.0, npm 11.16.0 | Build và test frontend |
| Quy trình | Git, GitHub Actions, PowerShell | Versioning, CI, nghiệm thu Windows |

SUMO được chọn để không tự viết lại mô hình car-following và tín hiệu. Godot dựng hình độc lập với bước mô phỏng 100 ms. Canvas không yêu cầu dựng DOM cho mỗi xe; SQLite đủ cho trạng thái điều hành cục bộ. Chưa dùng Redis, PostgreSQL hoặc cụm microservice vì chưa có nhu cầu đo được. Không tự nâng cấp dependency: xem [lock inventory](../../locks/gd0-b/CHECKSUMS.json), [Python lock](../../locks/gd0-b/requirements.lock.txt), [Node lock](../../locks/gd0-b/package-lock.json) và [stack lock](../../locks/gd0-b/tech_stack_lock.json).

Mọi quyết định thay đổi phiên bản phải được đo lại khả năng tương thích, kiểm thử regression và cập nhật lock có chủ đích. Các phiên bản trên là baseline của dự án, không phải khuyến nghị phiên bản mới nhất trên Internet.

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
