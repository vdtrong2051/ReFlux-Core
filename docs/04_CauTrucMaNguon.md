# Cấu trúc mã nguồn
| Vị trí | Trách nhiệm |
|---|---|
| `core/simulation/` | Kernel, event bus, chủ sở hữu phiên và pipeline quan sát |
| `core/traffic/` | Mạng SUMO, scenario, adapter và trạng thái native |
| `core/perception/` | Cảm biến, quan sát, trạm gác và hợp nhất mẫu |
| `core/infrastructure/` | Catalog, trạng thái thiết bị |
| `core/graphs/`, `core/clusters/` | Đồ thị và cụm điều phối |
| `core/authority/`, `core/safety/` | Kiểm tra quyền, lease, readback và fallback |
| `adapters/websocket/` | REST và WebSocket local |
| `adapters/mqtt/` | Interface xuất quan sát; chưa có broker |
| `apps/` | Hai frontend, các backend hỗ trợ và module tương thích còn cần |
| `maps/` | Thuật toán bản đồ ứng viên cho B, không điều khiển SUMO |
| `scenarios/`, `config/` | Dữ liệu phiên và manifest |
| `scripts/s1/` | Công cụ chạy, kiểm thử và kiểm tra môi trường |
| `tests/` | Kiểm thử theo chức năng |

Không dùng tên phiên làm tên chức năng mới. Các helper còn được import để chạy regression hoặc kiểm chứng dữ liệu giữ lại đến khi có phương án thay thế; không có thư mục archive tài liệu.

`maps/canonical/` định nghĩa dữ liệu nguồn canonical, chuẩn hóa và kiểm kê migration; độc lập runtime. `config/maps/canonical_*` chứa cấu hình vùng, override và schema version 1.

`maps/native_compiler/` chuyển dữ liệu canonical đã nghiệm thu sang mạng SUMO qua bộ nhập OSM và Plain XML; kiểm tra topology, quyền phương tiện, kết nối, smoke và export native geometry. Không sửa kernel hoặc R2.
