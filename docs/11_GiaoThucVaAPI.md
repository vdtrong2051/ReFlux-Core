# Giao thức và API
API local mặc định `http://127.0.0.1:8767`; header `X-Reflux-Token` bắt buộc cho thao tác phiên. Urban admin nhận truth, Command Center observer nhận observation. WebSocket `/ws/session`: thông điệp đầu `{"token":"..."}`, nhận snapshot đầy đủ, không ghi lệnh qua socket.

| Phương thức | Đường dẫn | Ý nghĩa |
|---|---|---|
| GET | `/health` | Trạng thái server |
| GET | `/api/v1/session` | Snapshot theo quyền |
| POST | `/api/v1/session/start` | Khởi tạo run |
| POST | `/api/v1/session/pause`, `/resume`, `/step`, `/reset`, `/stop` (cùng prefix session) | Lifecycle admin |
| GET | `/api/v1/observation/{kind}?offset=0&limit=100` | stations, devices, traffic, relations, clusters, boundaries, adjacency |
| POST | `/api/v1/command` | Command V1 |
| POST | `/api/v1/approval` | Phê duyệt IOC |
| POST | `/api/v1/heartbeat` | Heartbeat admin |
| POST | `/api/v1/shutdown` | Dừng server local qua admin |

Schema chính xác nằm trong `shared/contracts/`. Ví dụ lệnh PROBE dùng command ID mới, target simulator, payload rỗng, thời gian phát Unix ms, TTL tối đa 10000 ms và identity từ snapshot hiện tại. MQTT mới là interface xuất dữ liệu quan sát, không bắt buộc broker.
