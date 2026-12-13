# Công nghệ
Python 3.12, SUMO 1.28.0 và TraCI đi cùng bộ cài SUMO; FastAPI, Uvicorn và WebSocket phục vụ API local. React, TypeScript và Vite cho frontend; Cesium là nền hiển thị bản đồ mục tiêu, chưa phải cảnh đô thị hoàn chỉnh tại A3. SQLite lưu lệnh. Git và GitHub Actions quản lý phiên bản, kiểm thử.

Phiên bản thư viện Python khóa trong `locks/s1/requirements.lock.txt`; hai package frontend dùng lock riêng. Ruff nằm trong lock công cụ phát triển. Không cài thêm Docker, Godot, Kafka, Redis hoặc môi trường Python thứ hai cho S1-A. Dữ liệu nặng và output đặt ngoài Git. Hạ tầng vật lý và MQTT broker thuộc phạm vi mở rộng.
