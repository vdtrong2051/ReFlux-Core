# 08. Giao thức và API

## Observer v1

Kênh read-only tại `ws://127.0.0.1:8766/observe/v1` theo cấu hình mặc định. Observer phát map và snapshot/heartbeat; người nhận kiểm tra session, map revision/hash, geometry hash, Run ID và tick. Không gửi lệnh vào socket quan sát. SUMO chạy bước 100 ms; renderer nội suy độc lập.

## Command v1

Mỗi command có `schema_version`, `command_id`, `issuer_id`, `target_id`, `command_type`, `issued_ms`, `ttl_ms`, `payload`, `session_id`, `map_id`, `map_revision`, `map_hash`, `geometry_hash`, `run_id`. TTL tối đa 10 giây, message 8 KiB, queue 8, ledger 1024 lệnh/phiên. Dispatcher lưu journal và retry giới hạn. TCP loopback dùng credential cục bộ; không đưa credential TCP ra trình duyệt. ACK RECEIVED và result APPLIED/REJECTED khác nhau. UNKNOWN không phải thất bại chắc chắn.

| API cục bộ | Mục đích |
|---|---|
| `GET /api/v1/status` | Trạng thái quan sát |
| `GET /api/v1/map` | Bản đồ canonical |
| `GET /api/v1/snapshot` | Snapshot hiện tại |
| `GET /api/v1/registry` | Danh mục cấu hình |
| `GET /api/v1/d1/context` | Context command và trạng thái control |
| `POST /api/v1/d1/commands` | Gửi lệnh theo contract, có kiểm soát truy cập |
| `GET /api/v1/d1/commands/{id}` | Đọc journal |

Workspace D3 là adapter browser cùng origin; không gọi TCP từ frontend. Chi tiết route và validation xem [command service](../../apps/command-center/backend/cc_backend/command_service.py), [workspace API](../../apps/command-center/backend/cc_backend/operator_workspace.py), [contract](../../shared/contracts/command_v1.py), [control contract](../../shared/contracts/control_v1.py). API cục bộ không phải public SaaS API.

## Lệnh điều hành

`PROBE`, `INSPECT_TARGET`, `SET_SPEED_LIMIT`, `RESTRICT_LANE`, `CLOSE_LANE`, `REOPEN_LANE`, `REQUEST_SIGNAL_PHASE`, `SET_SIGNAL_TIMING`, `ACTIVATE_FALLBACK`, `RESTORE_DEFAULT`. Chỉ lệnh được cấp capability, đúng context/vùng và qua safety mới thực thi. `SET_ROUTE_ADVISORY` chưa hỗ trợ. Tham khảo [an toàn](09_AN_TOAN_VA_PHUC_HOI.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
