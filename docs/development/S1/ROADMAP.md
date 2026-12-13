# ReFlux S1 implementation roadmap
Reference: RF-S1-SPEC-001 v1.0. Proposed baseline, not proof of release.

| Phase | Sessions | Output |
|---|---|---|
| A | A1 repository + recovery; A2 kernel/contracts; A3 integration/regression | G0 foundation |
| B | B1 canonical input; B2 compiler/M01; B3 native-derived scene; B4 M02; B5 four-map QA | Shared native geometry |
| C | C1 traffic/baselines; C2 optimizer; C3 executor; C4 ground loop | G1 after M02 + M01 challenge |
| D | D1 UAV engine; D2 station/fleet; D3 command and roles; D4 handover/faults | G2 full logic + four-map smoke |
| E | E1 Urban Simulator; E2 Command Center; E3 CSGT/studio; E4 scenarios; E5 replay/demo | G3 product |
| F | F1 research runner; F2 formal experiments; F3 release | G4 S1.0 |

After A2, work on controllers, UAVs and UI can use fixtures without waiting for all four maps. No R6 runtime snapping. Native SUMO network after compile is authoritative for lane/junction geometry and vehicle pose. S1 is software; hardware S2/S3 separate. See Master Specification for requirements and acceptance.
