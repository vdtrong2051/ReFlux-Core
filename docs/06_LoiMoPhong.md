# Lõi mô phỏng
`Kernel` điều phối lifecycle, event bus, quyền và journal; `IntegratedKernel` bổ sung pipeline theo từng run. `SessionService` tuần tự hóa yêu cầu trên một luồng chủ sở hữu. `SimulationRuntime` đóng engine khi lỗi; `SumoAdapter` khởi tạo tiến trình native và lấy trạng thái qua TraCI.

READY → RUNNING → PAUSED → RUNNING hoặc STOPPED. Step khi PAUSED thực thi một tick rồi trở lại PAUSED. Reset đóng run cũ và sinh run ID mới. `simulation_ms = tick * step_ms`; R2 dùng 100 ms/tick. Session ID ổn định trong vòng đời server, run ID thay đổi khi reset. Mỗi run ràng buộc map hash, geometry hash, network hash và seed.

Live và headless dùng chung lõi. Pipeline A3 lấy mẫu theo tick và giữ cache projection; không tự tạo chuyển động. Nếu lỗi pipeline, đóng run thay vì xuất dữ liệu giả. Chi phí xử lý đồng bộ cần đo và tối ưu khi tăng tải ở các phiên sau.
