> **Tài liệu lịch sử GD0/GD1.** Không dùng hướng dẫn Godot hoặc CLI cũ trên nhánh gd2/rebuild. Xem [README hiện hành](../../README.md).

# 05. Hướng dẫn cài đặt trên Windows

## Điều kiện

Cài Git, Python 3.12.10 (có Python Launcher `py`), Node 24.18.0 kèm npm 11.16.0, SUMO 1.28.0 đầy đủ tools, Godot 4.7.2 console và Chromium/Edge tương thích. Dùng phiên bản khóa ở [Công nghệ](03_CONG_NGHE.md); không tự thay dependency. Cần quyền đọc repository và dung lượng đủ cho venv, node_modules, Godot imports ngoài repo.

```powershell
 git clone https://github.com/vdtrong2051/ReFlux-Core.git ReFlux
 cd ReFlux
 git fetch origin --prune
 git switch main
```

Nhánh `main` chứa bản nền tảng phát hành sau GĐ0; nhánh `GD0` lưu mốc lịch sử. Nếu repository không công khai, dùng quyền truy cập được cấp.

Thiết lập đường dẫn thực tế của máy, ví dụ (thay theo nơi cài):

```powershell
$env:SUMO_HOME = 'E:\Tool\SUMO'
$env:REFLUX_GODOT_CONSOLE = 'E:\Tool\Godot\Godot_v4.7.2-stable_win64_console.exe'
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\reflux.ps1 setup
.\reflux.ps1 doctor
.\reflux.ps1 demo
```

Các đường dẫn ví dụ không phải đường dẫn mặc định. Nếu muốn cố định cấu hình, đặt `REFLUX_HOME` ở ngoài repository trước khi setup. `config.json` tại runtime home hỗ trợ `godot`, `sumo_home`, `browser`, `observer_port`, `center_port`, `simulator_size`, `browser_size`. Mặc định observer 8766, center 8767. Không dùng config mẫu engine như cấu hình supervisor. Setup tạo môi trường Python ngoài repo, cài dependency khóa, build frontend. Doctor kiểm tra phiên bản, lock, frontend build và trình duyệt. Khi doctor FAIL, sửa điều kiện cụ thể thay vì bỏ qua kiểm tra.

```powershell
.\reflux.ps1 status
.\reflux.ps1 stop
```

Runtime home mặc định nằm dưới `%LOCALAPPDATA%\ReFlux\<hash đường dẫn repo>`. Xem đường dẫn chính xác bằng `py -3.12 -c "import sys;sys.path.insert(0,'scripts');import reflux;print(reflux.home_path())"`. Không đưa DB, token, runtime log hoặc cache vào Git. Xem [sử dụng](06_HUONG_DAN_SU_DUNG.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
