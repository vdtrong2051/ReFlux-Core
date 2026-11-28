# Software boundaries

| Thành phần | Simulator | Command Center |
|---|---|---|
| Traffic world, device state, clock | authoritative | observe |
| Scenario events, signal interlock | execute & validate | request / monitor |
| Command policy, IOC, authority | enforce safety & local acceptance | decide / audit |
| Map topology, coordinates | publish immutable/versioned map | view / analyze |
| Link loss | fixed-time safe fallback | mark stale/disconnected |
| UI | 3D renderer | operational dashboard |

Cả hai không đọc trực tiếp database của nhau. GD0: một đèn mô phỏng, GD1: B0 + 4 nút dev và showcase tùy gate. Chưa điều phối UAV thật, chưa kết luận hiệu quả kinh tế hay WEFE.
