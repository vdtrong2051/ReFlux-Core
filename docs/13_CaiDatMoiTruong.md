# Cài đặt môi trường
Windows: workspace `E:\1_BigProject\ReFlux`, setup `E:\1_BigProject\_setup_ReFlux`. Dùng Python 3.12 đã cài và SUMO 1.28.0; Node/npm dùng bản hiện hữu. Môi trường duy nhất `Environment/python`; config `Environment/config/reflux.local.json` do A1 tạo. Không tạo venv theo kit.

```powershell
Set-Location E:\1_BigProject\ReFlux
.\reflux.ps1 doctor
```

Nếu thiếu môi trường, phục hồi từ A1 và lock S1, không tạo môi trường song song. Cài frontend bằng `npm ci` tại package tương ứng khi thiếu node_modules, dùng cache chung, sau đó `npm run build`. SUMO_HOME phải chỉ đến bộ cài có bin/sumo và tools/traci. Doctor kiểm tra đường dẫn, lock và phiên bản.
