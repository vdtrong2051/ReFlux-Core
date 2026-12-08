# Urban Simulator backend — GD2-E1

- `web_simulator/`: FastAPI HTTP/WebSocket adapter, `Owner` live and `ReviewOwner` static review. No SUMO or perception worker in static review.
- `traffic_engine/`: SUMO/TraCI ownership, scenario runtime and vehicle state.
- `geometry_pipeline/`: retained native-package adapters and coordinate/network contracts.
- `render_stream/`: retained frame encoding; legacy axis names remain for compatibility.
- `simulator_ui/`: observer, command gateway, controller and control engine.
- `urban_world/`: live world and signal placement integration.

`maps/compiler/` owns offline map compilation; the frontend owns rendering. R1–R5 replace physical geometry through a separate source-backed pipeline; do not delete the old adapters before R6 validates traffic integration.
