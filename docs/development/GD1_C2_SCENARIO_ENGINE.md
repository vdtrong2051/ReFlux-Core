# GD1 C2 — Scheduled native events and paired experiments

## Contract

C2 extends C1 on immutable B4 R2 packages. It does not modify canonical geometry, source permissions, B0 reference demand, or command authority. C2 plans bind network, manifest and restriction bytes and route hashes. Each pair has the same scheduled vehicle ID, class, departure, origin and destination; the event arm may have a preplanned legal detour. The baseline is no-event with the same offered demand, not an adaptive-policy efficacy comparison. Future ReFlux-vs-B0 evaluations must hold the incident itself constant.

| Case | Map | Native effect | Scope |
|---|---|---|---|
| urban | M01 | Speed caps on two directions of Điện Biên Phủ | Synthetic capacity loss, not a signal outage |
| construction | M02 | Close modeled classes on one Hòa Xuân lane, speed restriction on opposite direction | Twelve planned same-OD detours |
| diff | M03 | Close modeled classes on selected bridge lanes in both directions | Twenty-four planned same-OD detours; not actual DIFF legal schedule |
| flood | M03 | Speed cap on a source-named Bạch Đằng/Trần Hưng Đạo approach | Synthetic traffic impairment; no hydraulic simulation |
| highway | M04 | Downstream speed cap after 9.49 km source-backed approach | Synthetic 2,400 scheduled vehicles; not field count |
| demo | M01 | Short speed-cap event, then restore | Native simultaneous UI acceptance only |

The scheduler is simulation-clock based: WAITING, DRAINING, ACTIVE, RESTORED. Closures wait for an empty target lane and no approaching/preclosure pending vehicle on a fully closed edge. Mutation readback is mandatory; rollback/restoration must match original native permissions and speed. Failure stops the owner instead of silently continuing. Planned detours are not adaptive rerouting. The single interval per scenario may contain multiple lane actions; concurrent overlapping independent events and signal-phase disruptions are not part of this candidate. No physical authority is enabled.

## Run

Choose a C2 case and B0 or event arm in Urban Simulator's existing scenario list. Command Center observes the same map/run/tick; active targets are marked and are cleared on restoration or a new run. Both applications keep the C1 ownership and observer architecture. No extra native libraries.

Headless repeatable experiment (run from the repository with the existing B09 runtime Python, external new output directory):

```text
python scripts/verify_gd1c2.py --stage pair --case highway --output E:/1_BigProject/_setup_ReFlux/c2-highway-experiment
```

The kit runs the five research pairs in accelerated headless SUMO, samples at 5 s while retaining 0.1 s physics, validates native readback and exports C1 trip/summary/emission KPIs, per-time queue CSV, event audit and paired comparison. Replay regenerates the experiment from the fixed route/seed; it is not recorded frame playback. The short live demo pauses at native ACTIVE and RESTORED for synchronized screenshots.

## Queue and recovery

M04 does not count the capped bottleneck itself. It estimates longest lane-connected downstream queue extent on the actual north approach using native queue output, only joining adjacent connected lanes when the downstream queue reaches within 20 m of that lane's entrance. It does not sum parallel lanes. This is a native queue proxy, not a proof of a contiguous physical queue from field observation. Standard and experimental slow-queue lengths are reported separately. `MEASURED_4KM` requires a standard queue proxy >= 4000 m during ACTIVE; otherwise `NOT_REACHED_IN_SYNTHETIC_RUN`. Congestion teleport is disabled for **both M04 arms**, intentionally different from the C1 default, so queues are not dissipated by teleport. Default collision and insertion safeguards are unchanged. Uninserted and unfinished trips remain explicit. Recovery is the first of three post-restoration 5s samples whose queue metric returns within +20 m of the matched no-event arm, after a measurable excess during ACTIVE. Otherwise the result is censored or no excess observed; it does not mean all vehicles finished.

## Performance

Native TLS program/phase/state subscriptions replace per-controller getter round trips, with exact native fallback on missing rows. FrameEncoder exposes a dict path while retaining the original JSON API, avoiding an encode/decode round trip in WorkspaceController. The old owner pacing fix remains. The 1000-car diagnostic repeats the same M01 C1 stress profile for 100 native ticks, validates sampled TLS states via independent native getters, and reports P95 and timing flags. It is not a sustained live benchmark. The 4 km outcome and 100 ms timing target are research/performance flags independent of functional lifecycle PASS; do not claim they were reached unless measured.

## Deferred

Field calibration, adaptive route/incident control policies, signal outage/phase manipulation, arbitrary overlapping schedules, hydraulic modeling, and full-load D1/D2 visual performance. C2 is a simulation-only scheduled-event implementation. D1/D2 improve presentation; later adaptive control requires matched same-incident comparisons and approved simulation-only authority.
