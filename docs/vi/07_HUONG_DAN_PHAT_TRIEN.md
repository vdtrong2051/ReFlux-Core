> **Tài liệu lịch sử GD0/GD1.** Không dùng hướng dẫn Godot hoặc CLI cũ trên nhánh gd2/rebuild. Xem [README hiện hành](../../README.md).

# 07. Hướng dẫn phát triển

## Cấu trúc source

| Đường dẫn | Trách nhiệm |
|---|---|
| `apps/urban-simulator/backend/` | traffic_engine, geometry_pipeline, simulator_ui, urban_world, render_stream |
| `apps/urban-simulator/godot/` | Cảnh 3D, renderer, workspace |
| `apps/command-center/backend/` | cc_backend, FastAPI, SQLite, dispatcher |
| `apps/command-center/frontend/` | React, TypeScript, Canvas |
| `shared/` | Contract, schema và geospatial |
| `scripts/` | CLI, nghiệm thu, tạo fixture |
| `tests/unit/` | Test có thể tái lập |
| `locks/gd0-b/` | Khóa phiên bản |
| `docs/development/` | Hồ sơ nội bộ, ADR/quality gate liên quan |

## Quy trình

Đọc [kiến trúc](02_KIEN_TRUC_HE_THONG.md) và [workflow nội bộ](../development/WORKFLOW.md). Bắt đầu nhánh feature từ integration đã duyệt, giữ working tree sạch trước apply. Không commit DB, token, venv, node_modules, `.godot`, evidence zip. Thay đổi contract phải có version/compatibility test. Không gọi TraCI từ Command Center hoặc thêm owner cho SUMO. Thay đổi safety cần test âm tính và readback, không chỉ HTTP 200.

```powershell
.\reflux.ps1 doctor
.\reflux.ps1 test
npm run --prefix apps/command-center/frontend typecheck
npm run --prefix apps/command-center/frontend build
```

`reflux.ps1 test` chạy bộ C1–C5 và frontend build; các nhóm C6/D1/D2/D3 có script hoặc unittest discovery riêng trong `tests/unit`. Chạy nhóm bị ảnh hưởng và CI, không tuyên bố toàn hệ thống PASS từ một test đơn lẻ. Test live dùng runtime home bên ngoài repository. Review source diff, exact tree, evidence và CI trước merge. Main cần quyết định riêng của chủ dự án.

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
