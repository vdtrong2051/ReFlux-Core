# Tech stack — candidate, not runtime locked
| Thành phần | Baseline/choice | Gate |
|---|---|---|
| Godot Standard | 4.7.2, Compatibility first | GD0-B renderer + plugin |
| SUMO | 1.28.0 portable | GD0-B TraCI step |
| Python | 3.12.10, separate venv per backend | import/resolve |
| Backend | FastAPI, Uvicorn, Pydantic | resolve minimal versions and pin |
| Traffic Python | traci/sumolib 1.28.0 or SUMO tools | verify version/path and step |
| Frontend | Node 24.18.0, npm 11.16.0; React, TS, Vite | build + WS test; no old CRA |
| Storage | sqlite3 stdlib | local command audit |
| Testing | pytest, Vitest | repeatable tests |
| Optional | Tailwind/UI libs after scaffold; NetworkX after GD1 | defer |
No Docker, PostgreSQL, Redis, CUDA, ROS2, MQTT at GD0. Do not globally install Python dependencies. Pin versions only after resolution and tests on target Windows. Godot executable names original (console launcher needs matching executable). No need to install new engine.
