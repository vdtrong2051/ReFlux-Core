# ReFlux S1 — System architecture (GD2-E1 active baseline)
## Monorepo, hai ứng dụng độc lập
Urban Simulator = CesiumJS + React/TypeScript/Vite + Python runtime + SUMO subprocess/TraCI. Command Center = React/TS/Vite + FastAPI + SQLite. Cả hai khởi động riêng; command có thể hiển thị disconnected, simulator tiếp tục fixed-time khi mất kết nối. S2 không thuộc GD0–GD1.
```mermaid
flowchart LR
  G[CesiumJS renderer] <-->|local HTTP / WebSocket| U[Simulator backend]
  U <-->|TraCI| S[SUMO]
  U <-->|Versioned telemetry / command / ACK| C[Command backend]
  C <-->|REST / WebSocket| R[React UI]
  C --> D[SQLite command log]
```
## Ownership
- SUMO sở hữu xe, lane, TLS state, simulation step. Simulator backend là owner duy nhất của kết nối TraCI; queue command vào boundary của step. CesiumJS chỉ render/interpolate, không điều khiển xe. Simulator backend sở hữu map version, event injection, safety interlock.
- Command Center sở hữu ý định điều khiển, logs, trạng thái quan sát và policy. Không tự giả lập giao thông khi mất kết nối. IOC/trạm/Command UAV/member là role nghiệp vụ tương lai, không phải 4 service bắt buộc ở GD0.
- SUMO owns traffic topology and movement. R1–R5 derive physical map geometry independently from R0 candidate GIS sources and reference evidence; preserve explicit mapping to the traffic network. The old lane-derived mesh remains a baseline only, not road-boundary ground truth.
## Clock & protocol
- simulation time dạng integer milliseconds, tick + run_id, wall UTC riêng; pause/reset/speed thuộc simulator. Reset tạo run_id mới. Không dựa wall clock để tiến simulation. Schema version + message_id + seq + sender + target + run_id. Snapshot khi reconnect; delta optional sau đo tải; bỏ stale run/seq, gap buộc resync.
- Command request có command_id, target, expected revision (nếu cần), expiry simulation ticks và deadline wall-clock khi cần; validate schema/target/run/expiry/authority; ACK accepted/rejected; result applied/failed; không đồng nhất ACK với applied. Retry dùng cùng command_id; duplicate không thực thi lại, replay kết quả. Lệnh cũ không replay qua reset. Queue command bounded, full trả reject; telemetry có thể coalesce/drop; ACK/result có đường ưu tiên và nhật ký. Khi reconnect đối chiếu kết quả; không claim exactly-once qua crash trước khi có persistent recovery.
- Traffic signal request chỉ cho phase hợp lệ qua interlock, vàng/all-red và conflict matrix trong Simulator, không chuyển trực tiếp raw red/green. Tạm dùng loopback mặc định; LAN chỉ PoC có allowlist/token và không điều khiển hạ tầng thật.
## Folder target
```
apps/urban-simulator/{frontend,backend}
maps/compiler/
apps/command-center/{frontend,backend}
shared/{contracts,schemas,fixtures}
scenarios/  experiments/  tests/  scripts/  docs/  third_party/
```
Shared là schema/contracts và fixtures, không shared mutable DB hoặc import runtime giữa 2 app. Reference folders nằm ngoài Git. Mọi asset/code được chọn phải đóng gói hoặc có acquisition script có pin và license.
