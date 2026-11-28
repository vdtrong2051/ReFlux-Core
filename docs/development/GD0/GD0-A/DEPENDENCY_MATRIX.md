# Dependency matrix
Nguồn: `GD0A_source_evidence_20261128T062610Z.zip` (summary.json, files.tsv, symbols.tsv, manifests.json). Trạng thái tính đến 28/11/2026. Đây là static inventory/thiết kế, không phải kết quả build hoặc runtime.

| Repo | Dependency / rủi ro |
|---|---|
| godot-demo-projects | Master theo engine phát triển; chọn demo websocket nhỏ, không nhập cả bộ. |
| full-stack-fastapi-template | Python >=3.14,<4.0; PostgreSQL, SQLModel, React/Vite; không dùng backend nguyên bản. |
| godot-road-generator | Godot features 4.4; addon 0.9.5; GUT là test addon riêng. |
| traffic-sim | Godot 4.7 Compatibility; SCons 4.9.1, godot-cpp gitlink, C++ GDExtension. |
| godot-osm-city | README yêu cầu Godot 4.4+ (phát triển 4.7), Forward+; thiếu data game và collision/traffic. |
| opencity | Godot 4.7 Forward+; test camera/props độc lập. |
| UrbanFlow-AI | Python >=3.11; FastAPI >=0.115, Pydantic >=2.8, pandas >=3.0.3, matplotlib >=3.11; web React/Three.js. |
| traffic-viz | Python >=3.10; FastAPI 0.123.9, Shapely 2.1.2, pygeoops 0.6.0; React/Three.js; replay. |
| sumo-web3d | CI Python 3.6.3 / Node 8; React 15, TS 2.5, webpack 1; không cài. |
| Traffic-Light-System | FastAPI 0.110.1, Starlette 0.37.2, Pydantic 2.13.4; danh sách freeze có zipp== thiếu version; CRA React Scripts 5, Tailwind 3; không cài nguyên. |
| FlowSyncAI | Python >=3.11; numpy, optional SUMO/TraCI, FastAPI, PostgreSQL; React 18 Vite 6. |
| smart-traffic-light-system | Python >=3.11; torch==2.5.1+cu121, torchvision CUDA, TensorRT, Redis, YOLO, OpenCV; không dùng nguyên stack. |

Không chạy pip install -r hoặc npm install từ repo tham chiếu. Tạo manifest tối thiểu riêng; pin phiên bản sau GD0-B, kiểm tra pip check và npm lockfile. Python 3.12.10 giữ nguyên; không nâng theo template. SUMO 1.28.0 và TraCI/sumolib cùng phiên bản hoặc tools đi kèm; xác minh import path. Không trộn renderer và engine giao thông. Không dùng Redis/PostgreSQL/CUDA/ROS/MQTT ở GD0.
