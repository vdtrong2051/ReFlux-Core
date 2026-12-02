# 02. Kiến trúc hệ thống

## Phân tách hai ứng dụng

```mermaid
flowchart LR
  U[Người vận hành] --> C[Command Center React]
  C --> B[FastAPI và SQLite]
  B -->|Lệnh TCP cục bộ| G[Gateway và bộ kiểm tra an toàn]
  G --> R[Python owner runtime]
  R -->|TraCI| S[SUMO]
  S --> R
  R -->|Render snapshot| D[Godot]
  R -->|Observer v1 chỉ đọc| B
  M[Canonical Map] --> R
  M --> B
```

| Thành phần | Quyền sở hữu |
|---|---|
| SUMO | Vị trí, vận tốc, làn và trạng thái tín hiệu thực trong mô phỏng |
| Python Simulator | Clock, Run ID, TraCI, thực thi lệnh và interlock |
| Godot | Camera, dựng hình và nội suy; không viết trạng thái giao thông |
| Command Center | Ý định, Registry, lịch sử lệnh và audit trong SQLite |
| Shared contracts | Chuẩn bất biến có phiên bản; không phải database chung |

Command Center không import trực tiếp runtime Simulator hoặc truy cập TraCI. Hai kênh truyền độc lập: Observer WebSocket một chiều và Command TCP có ACK/kết quả. Endpoint chỉ bind loopback. Một owner duy nhất điều khiển SUMO; UI không được trở thành owner thứ hai.

## Dữ liệu không gian

Canonical Map lấy hình học và topology từ SUMO net.xml. Kết nối làn được xác định từ dữ liệu mạng, không suy ra từ hai đường cắt nhau trên hình chiếu. Tọa độ SUMO (x,y,z) chuyển sang Godot (x-origin_x,z-origin_z,-(y-origin_y)); chiều cao theo mét. Map revision/hash và geometry hash được dùng để kiểm tra nhận dạng phiên. Tài liệu kỹ thuật gốc: [architecture baseline](../architecture/GD0_C_ARCHITECTURE.md), [data ownership](../architecture/DATA_OWNERSHIP.md).

## Phân cấp điều hành

IOC đặt ràng buộc; Edge Station nhận vùng; Command UAV nhận ủy quyền; Signal/Guide/Scout UAV và hạ tầng mặt đất có capability theo vai trò. UAV hiện là thực thể logic. Policy snapshot được chủ vận hành duyệt trước khi bật điều khiển; không tự cấp quyền qua kênh lệnh. Xem [cơ chế](04_CO_CHE_HOAT_DONG.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
