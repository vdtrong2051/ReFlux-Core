# C5 acceptance matrix

| Gate | Evidence |
|---|---|
| T01–T02 B09/invalid environment | raw lock verification, doctor, setup, invalid configuration test |
| T03–T05 independent/combined | actual Windows managed CLI launches |
| T06–T07 port conflict/duplicate | occupied listener refusal, identical owned root PIDs |
| T08–T10 backend restart/reconnect/reopen | same run ID and advancing tick, fresh combined startup |
| T11–T12 abnormal process containment | forced shutdown unit case + unrelated sentinel preserved; Windows Job count |
| T13 backup/restore | actual isolated registry row and restored copy, integrity and FK checks |
| T14 diagnostic bundle | CRC, SHA-256, private file exclusion |
| T15 configuration | invalid ports, dimensions, keys, external path tests |
| T16 regression | 264 existing Python + 14 frontend; C5 unit additions; frontend lock/typecheck/build and asset checks |
| T17 integrated benchmark | unchanged C4-B 200/500/1000 actual SUMO+Godot+Chromium, 600 ticks each, all original gates |
| T18 clean shutdown | Cooperative stop-request while idle and real SUMO active; zero Job processes, no forced closure, closed TraCI adapters, available ports |

C4 automatic functional suite also reruns startup/stale recovery, pause/resume/reset, layout, registry, reconnect. Prior visual acceptance retained per user; no user UI interaction. Windows acceptance must pass before commit, not inferred from this plan. Forced Job cleanup is a failure; no retry of technical FAIL. C4 visibility guard may retry only verified INVALID attempts. C5 does not close real-corridor, licensing, editor-only or arbitrary-world issues without corresponding evidence. C6 remains the clean-clone and final integration review.
