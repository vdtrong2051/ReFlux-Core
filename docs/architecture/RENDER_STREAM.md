> Historical GD0/GD1 contract. Retained for regression and provenance, not an active Godot installation instruction. See [current architecture](SYSTEM_ARCHITECTURE.md).

# C3-C1 render stream and asset integration
- Local read-only WebSocket, one viewer in acceptance harness; SUMO runtime owner remains C3-A. Full frames, one-slot mailbox; gaps allowed and measurable, no backlog. Not GD0-D control protocol.
- Map ID/revision/hash and geometry hash bind frames to same C3-B mesh. Clock integer ms; run/tick identity. Front bumper and model centre both transmitted in Godot metric axes. Centre approximation uses planar heading, not exact pitch/curvature; later grade fixture must validate placement.
- Sedan 3.1 exact B07 GLB and texture imported; runtime dimensions normalized to 1.8 x 1.5 x vehicle length metres, front assumed -Z until operator confirms. No claim that SUMO vehicle dynamics match asset.
- Initial visual pipeline instances packed scenes per vehicle only for 16-car smoke test. MultiMesh, interpolation, chunking, 200/500/1000 benchmark next checkpoint.
- Production files are self-contained after asset hydration and Git commit. No access to reference root required to run viewer. No third-party source code copied.
