# C6 targeted architecture review (pre-acceptance)

Baseline PR #9. Direct source review: `simulator_ui/controller.py`, `observer.py`, `traffic_engine/runtime.py`, `sumo_adapter.py`, `cc_backend/api.py`, `telemetry.py`, `storage.py`, `run_command_center.py`, `reflux.py`, `reflux_process.py`, existing C4/C5 acceptance harnesses and the locked dependency/asset manifests. The review is targeted, not an exhaustive line-by-line independent certification. Full tracked inventory/AST checks run in the candidate clone.

- SUMO owns steps and traffic state. `WorkspaceController` is the local owner; observer is a separate bounded read-only WebSocket. CC reads map and immutable frames, computes metrics, owns only its own SQLite. No command actuator was added by C6.
- `ReadModel` validates map/run identity, clock, lane IDs, signal links, startup bounds and retires old runs. `TelemetryWire` caches latest immutable data. Runtime freshness gates stay 1s stale / 3s disconnected, explicit bounded startup. No C6 change.
- `Store` uses parameterized SQL, transactions and foreign keys, with schema v2 and online backup. No shared mutable DB or high-frequency traffic history persisted. C5 ownership/containment fixes retained.
- C5 two-phase explicit Job handshake and Godot cooperative stop are reused; C6 contains stage processes as well. Zero Job count and exit 0 are both mandatory.
- Existing performance benchmark is 60s only; existing route length and browser probe cap make it invalid to simply rerun that harness for 30 minutes. C6 extends legal route walks in disposable fixtures and drains bounded traces; no production modification. Longer-run traffic safety and memory behavior are unverified until actual Windows evidence.
- Current runtime is local trusted desktop, not authenticated multi-user service. Remote command authorization belongs to GD0-D/security hardening before network exposure.

Open: RF-003 historical editor resource diagnostics (measure new import logs), RF-004/008/011 real corridor and RF-010 historical visual source reconciliation, RF-005 owner licensing/provenance review. No claim that all source defects are absent or that all issues are closed. No independent Codex review in this package.
