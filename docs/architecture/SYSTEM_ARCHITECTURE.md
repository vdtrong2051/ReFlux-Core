# S1 architecture — A2 candidate

- `core/simulation/`: kernel, lifecycle, serialized owner service and bounded run-scoped events.
- `core/traffic/`: relocated, characterized GD0 runtime, traffic model, scenario and SUMO adapter. No second SUMO implementation.
- `core/authority/gateway.py`, `core/safety/executor.py`: existing guarded owner-loop ledger and control executor. `Kernel.command` binds the authenticated actor, run identity, approval digest, TTL, and durable journal before mutation. Readback comes from native SUMO. R2's legacy read-only guard is retained; native write tests use the local synthetic fixture. Broader R2 actuation is S1-C.
- `core/{infrastructure,perception,graphs,clusters}/`: relocated prior functional logic and tests. Wiring the live sensor worker to the kernel and full station/graph projections belongs to A3; until then observation status is UNAVAILABLE, not a synthetic success.
- `adapters/websocket/api.py`: authenticated local REST and WebSocket; two distinct audience tokens; only admin can control lifecycle. `SessionService` uses a dedicated owner thread. Clients receive bounded full snapshots and can reconnect without taking ownership.
- `adapters/mqtt/transport.py`: injected MQTT publish interface for observation only; broker/device operation not in A2.
- `shared/contracts/session_v1.{py,ts}`: versioned session, identity and projection. Legacy command/control/observer contracts retained; validated mission/UAV/station/experiment records are placeholders for D/F, not simulated missions.
- Both frontend default entries are A2 session panels. The old CC workspace components and the Cesium viewer are reusable candidates. Final UI, 3D map, and product integration remain future work.
- No changes to protected scenario, catalog, GIS or asset data. `maps/` legacy compiler remains an offline candidate; no runtime dependency on R6 reconciliation. The A2 migration manifest lists retained compatibility obligations explicitly.

## Data and ownership

Native SUMO snapshot → immutable truth → simulator/research audience. Virtual sensors → validated observation → station/graph/cluster → future optimization. Session events contain identity and status/command outcomes, not raw vehicle truth. All owner calls execute on the single serialized thread. Reset creates a new run and clears the event buffer and approval cache; terminal journal results are historical, never re-executed.

## Known scope

A2 removes old Godot scene/runtime files and disables standalone legacy launcher entry points. Compatibility helper definitions remain for behavior tests and A3 porting; no duplicate S1 owner is activated. A2_RESTRUCTURE.json records the retained paths and why they are kept. S1-B owns canonical map rebuild. No real infrastructure command is emitted.
