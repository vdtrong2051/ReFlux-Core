# ReFlux — Hạ tầng giao thông co giãn theo nhu cầu

**Software-defined · Elastic · Resilient**

Nền tảng nghiên cứu và trình diễn điều hành giao thông. GD1 xây dựng S1 gồm hai ứng dụng độc lập: Urban Simulator (SUMO/Python/Godot) và Command Center (FastAPI/React/SQLite). Không dùng prototype để điều khiển giao thông thực địa.

## Năng lực GD1

- Bốn khu vực tại Đà Nẵng, canonical SUMO R2, GIS 2.5D/3D và bản đồ điều hành 2D.
- Demand C1 tổng hợp; C2 kịch bản sự cố và kết quả đối chứng B0/Event; không phải lưu lượng hiệu chỉnh thực địa.
- Observer thời gian thực, registry, phân vùng và điều hành có kiểm soát policy/safety; không kích hoạt policy thực địa.
- D2 đã đạt native stress 1.000 xe cùng hai ứng dụng: step P95 74,03 ms, RTF 0,9896 (Evidence D2). Xem [hồ sơ phát hành](docs/development/GD1_RELEASE.md) để phân biệt kết quả lịch sử và nghiệm thu E.

## Khởi động trên Windows

B09: Python 3.12.10, SUMO 1.28.0, Godot 4.7.2 (console đúng build), Node 24.18.0, npm 11.16.0. Cấu hình theo [cài đặt](docs/vi/05_HUONG_DAN_CAI_DAT.md). Nếu đã setup đúng môi trường thì không cần cài lại.

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\reflux.ps1 doctor
.\reflux.ps1 demo
.\reflux.ps1 status
.\reflux.ps1 stop
```

`demo` mặc định khởi động sandbox; dừng phiên trước khi chọn map thực M01–M04 trong Urban Simulator. `start` mở hai ứng dụng không tự bắt đầu mô phỏng. `restart-center` khởi động lại backend Command Center, không chủ ý reset SUMO. Xem [vận hành GD1](docs/vi/GD1_VAN_HANH.md).

Xác minh inventory phát hành (không thay thế doctor):

```powershell
py -3.12 scripts/verify_gd1_release.py
```

## Tài liệu

- [Bộ tài liệu tiếng Việt](docs/vi/README.md) — các tài liệu GD0 cũ có giá trị lịch sử.
- [Vận hành, trình diễn và khắc phục lỗi GD1](docs/vi/GD1_VAN_HANH.md).
- [Hồ sơ release, nghiên cứu và giới hạn](docs/development/GD1_RELEASE.md).
- [Bàn giao GD1 → GD2](docs/development/GD1_TO_GD2_HANDOFF.md).
- [Manifest](docs/development/GD1_RELEASE_MANIFEST.json).

## Đội ngũ và giấy phép

Trường Đại học Bách khoa, Đại học Đà Nẵng; nhóm nghiên cứu sinh viên và GVHD TS. Nguyễn Lê Hòa. Dữ liệu OSM/Geofabrik theo ODbL 1.0; DSM Copernicus khi có; các asset và dependency theo giấy phép tương ứng. Xem [reference manifest](third_party/REFERENCE_MANIFEST.json) và [license inventory](docs/development/GD0/GD0-C/C6/LICENSE_INVENTORY.md). Chưa tuyên bố giấy phép phát hành riêng của ReFlux khi chủ dự án chưa phê duyệt.
