# ReFlux — Hạ tầng giao thông co giãn theo nhu cầu

**Software-defined · Elastic · Resilient**

ReFlux nghiên cứu nền tảng điều hành giao thông có khả năng tái cấu hình năng lực quan sát và điều tiết theo nhu cầu. Hai ứng dụng S1 độc lập kết hợp mô phỏng giao thông, giám sát thời gian thực và điều hành có kiểm soát an toàn.

![Urban Simulator — cảnh mô phỏng đã nghiệm thu](docs/assets/screenshots/urban-simulator.png)

![Command Center — kết quả điều hành sau khi kết thúc phiên](docs/assets/screenshots/command-center.png)

## Năng lực hiện tại

- Urban Simulator: SUMO/Python/Godot, bản đồ chuẩn, xe và tín hiệu 3D thời gian thực.
- Command Center: FastAPI/React/SQLite, bản đồ 2D, registry, telemetry và workspace điều hành.
- Command lifecycle có ACK, retry, idempotency, journal, quyền theo vùng, safety interlock, lease và fallback.
- Nghiệm thu synthetic GĐ0: 1.000 xe đồng thời, 600/600 ticks nhận và vẽ, 461/461 bài kiểm thử tích lũy; kiểm thử điều hành headless 1.800 ticks (180 giây). Kết quả và giới hạn xem [kiểm thử](docs/vi/10_KIEM_THU_VA_HIEU_NANG.md).

```mermaid
flowchart LR
  C[Command Center] -->|Lệnh| G[Simulator Gateway]
  G --> A[Authority và Safety]
  A --> S[SUMO owner]
  S -->|Snapshot| R[Godot]
  S -->|Observer chỉ đọc| C
```

## Bắt đầu nhanh

Windows, công cụ đúng phiên bản B09: Python 3.12.10, SUMO 1.28.0, Godot 4.7.2, Node 24.18.0 và npm 11.16.0. Cài đặt và cấu hình đường dẫn theo [hướng dẫn](docs/vi/05_HUONG_DAN_CAI_DAT.md). Sử dụng nhánh `main` cho bản nền tảng đã phát hành; nhánh `GD0` lưu mốc kết thúc GĐ0.

```powershell
.\reflux.ps1 setup
.\reflux.ps1 doctor
.\reflux.ps1 demo
.\reflux.ps1 stop
```

## Tài liệu

Đọc [bộ tài liệu tiếng Việt](docs/vi/README.md): tổng quan, kiến trúc, công nghệ, cơ chế, cài đặt, vận hành, phát triển, giao thức/API, an toàn, kiểm thử, lộ trình và thuật ngữ. Hồ sơ phát triển lịch sử: [Current State](docs/development/CURRENT_STATE.md).

## Định hướng và phạm vi

S1 là mô phỏng; bản đồ thực, tối ưu điều hành mạng, phân cụm động và mô hình UAV thuộc giai đoạn sau. S2 thiết bị vật lý chưa triển khai. Không sử dụng nền tảng hiện tại để điều khiển giao thông thực tế. [Lộ trình](docs/vi/11_LO_TRINH_PHAT_TRIEN.md).

## Đội ngũ và giấy phép

Dự án ReFlux — Trường Đại học Bách khoa, Đại học Đà Nẵng. Nhóm nghiên cứu sinh viên và GVHD TS. Nguyễn Lê Hòa. Quyền sử dụng mã/asset bên thứ ba theo giấy phép tương ứng; xem [reference manifest](third_party/REFERENCE_MANIFEST.json) và [license inventory](docs/development/GD0/GD0-C/C6/LICENSE_INVENTORY.md). Chưa tuyên bố giấy phép phát hành riêng của ReFlux khi chủ dự án chưa phê duyệt.
