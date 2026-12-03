# GD1-C1 — Traffic demand and B0 reference

Baseline: merged B4 `7279d85623bb6ec87034a8ec877c7c74f947838d`.
All four R2 map packages remain byte-identical. Old probe scenarios remain available.

## Demand and OD

`scenarios/_c1_demand/<m01..m04>/` contains `od.json`, `b0.json`, `profiles.json` and explicit `.rou.xml` variants. A byte manifest binds the R2 network, restriction ledger, map manifest, OD inventory and route files. `scripts/gd1c1_demand.py` is the deterministic compiler and validator. The default seed is 101; use seed 102/103 for separately recorded research replicates. A map's synthetic OD zones are spatial cells of a 3x3 grid in the SUMO metric coordinate system; sampling uses up to three origins per eligible zone and class and reachable destination-zone edges on the retained major corridors. This is not a population-based OD survey, nor exhaustive all-edge reachability. The route pool contains B4 corridor paths; paired same-OD alternate-bridge witnesses are retained for C2. Native edges, lane class restrictions and conservative B4 movement policy determine route eligibility. Motorcycles may not use motorway or motorway-link routes (including the M04 identified ramps). Unmapped road names are not invented.

### Synthetic traffic assumptions (not field measurements)

| Map | Reference offered rate veh/h | Car | Motorcycle | Truck | Bus |
|---|---:|---:|---:|---:|---:|
| M01 | 3600 | 30% | 62% | 6% | 2% |
| M02 | 3000 | 33% | 50% | 15% | 2% |
| M03 | 3000 | 32% | 63% | 3% | 2% |
| M04 | 2400 | 49% | 13% | 35% | 3% |

LOW/NORMAL/PEAK/SATURATED = 0.5/0.8/1.0/1.2 × assumed offered rate, 900 s departure window. These names do not assert the network has actually reached saturation. Counts are scheduled trips, not vehicles concurrently present. Vehicle dimensions/gap/acceleration reuse GD0 catalogue conventions; speed caps and car-following tau are explicit assumptions. Bus demand represents eligible vehicle-class trips, not published bus schedules. Default SUMO lane-based model and emissions models; no field-calibrated lateral/motorcycle behavior. No sublane performance/accuracy claim.

## B0_FIXED_REFERENCE

Native static signal programs and offsets remain untouched. Every program is persisted in `b0.json` and verified against TraCI. M04 has no controlled TLS. Unsignalized priority stays native. Fixed explicit routes, fixed seed, no event, no adaptive actuation. The existing real-map read-only gateway guard remains unchanged. Do not call this B0_FIELD_CALIBRATED or observed-current. No observed count/time-series was supplied; RF-008 remains open.

The managed/manual simulator catalog adds four profile variants per real map. The same map/geometry identity is used for all variants. Only the local SUMO owner's validated route-file argument changes. No arbitrary route path from UI, no changes to Observer v1 or Command Center control authority. The CC continues to observe the same run; dedicated profile/KPI presentation is D2. `probe`, `pilot` and M01 technical stress files are acceptance-only; they are not offered as real-traffic defaults in the product dropdown.

## Research runs

From repository root, with validated SUMO_HOME, using the B09 runtime interpreter (the kit resolves this automatically):

```
python scripts/verify_gd1c1.py --stage experiment --map m01 --profile normal --seed 101 --duration 900 --horizon 1200 --output E:/1_BigProject/_setup_ReFlux/C1-M01-101
```

Replace `--profile normal` with `--rate 2200` for CUSTOM. Output must be a new external directory. `--duration` is the scheduled departure window, `--horizon` the simulation end. Do not compare unequal horizons, map hashes, route hashes or seeds. Do not run long experiments as part of routine acceptance. The product's real-time runtime still has 100 ms ticks; headless runs advance as fast as native SUMO allows.

## Evidence and measures

- Native probes: four classes each map; extra M01 actual sharp-lane path and M04 car/truck full north corridor. Require all probes inserted/arrived, no collisions/teleport/discard. No safety suppression.
- Native pilot: four 120 s scheduled windows, 300 s horizon; repeat M01 seed 101 and compare traffic output digest excluding host step duration/XML headers. Distinguish scheduled, due, inserted, arrived, unfinished and pending. Native safety errors are failures.
- Native tripinfo/summary/queue/statistics + CSV/JSON. Arrival travel-time/wait/loss statistics are explicitly conditional on arrival. Include unfinished records and pending count; SUMO lane queue output is a distance, not halting-count × assumed vehicle length. Default emissions outputs in mg; no economic or field emissions claims. Arrival rates are counts in 30 s bins scaled to veh/h; not independent observed counts.
- Technical M01 stress: requested 200/500/1000/2000 cars, explicit legal departure lanes/positions and stopped speed, 100 ticks each. Actual insertion and occupancy measured; report insufficient load and step-budget violations explicitly. Combined step/encoding and Observer serialization are measured, not pure SUMO CPU time.
- Simultaneous Godot/CC: four NORMAL profiles and requested 1000-car M01 stress. Reuse B4 native screenshot/identity procedure; measure actual active count, Godot frame timing, CC browser draw/receipt latency, system RAM. Short samples are diagnostic; no sustained FPS or 2000-vehicle visual acceptance claim. No new Godot dependencies.
- Full source regression, product catalog/route resolver and precommit exact file hashes. Historical R1/R2 packages unchanged.

C2: event scheduling, closures, dynamic demand/rerouting and recovery, event target validation. D1: GIS visuals and Terrain3D feasibility. D2: readable cartography, KPI/profile UI and sustained two-app benchmarks. B0 field calibration and comparative sublane validation require additional evidence. A long-corridor probe is not proof of a 4 km queue.

Native output references: https://sumo.dlr.de/docs/Simulation/Output/TripInfo.html ; https://sumo.dlr.de/docs/Simulation/Output/QueueOutput.html ; https://sumo.dlr.de/docs/Simulation/Output/Summary.html ; https://sumo.dlr.de/docs/sumo.html
