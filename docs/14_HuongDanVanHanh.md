# Hướng dẫn vận hành
Chạy tại Git workspace bằng PowerShell. Hai frontend phải build trước.

```powershell
.\reflux.ps1 doctor
.\reflux.ps1 start -Map m02 -Profile probe
```

Lệnh start chạy foreground, giữ cửa sổ terminal. Mở hai URL in ra: `/urban/` và `/command/`, nhập token tương ứng từ terminal. Urban admin điều khiển start/pause/resume/step/reset/stop run; Command Center quan sát station/graph/cluster và kiểm tra PROBE. Không đóng terminal bằng cách cưỡng bức. Mở PowerShell thứ hai:

```powershell
.\reflux.ps1 status
.\reflux.ps1 stop
.\reflux.ps1 headless -Map m02 -Ticks 120 -Profile probe
.\reflux.ps1 test
```

Stop gửi yêu cầu shutdown xác thực, không kill tùy tiện theo PID. Nếu marker cũ còn tồn tại sau crash, kiểm tra process/port trước khi xóa marker riêng, không xóa Data. Chọn map/profile khi khởi chạy; đổi map bằng stop và start mới. Headless trả JSON và đóng SUMO. Giao diện A3 phục vụ kiểm chứng, không phải UI thương mại.
