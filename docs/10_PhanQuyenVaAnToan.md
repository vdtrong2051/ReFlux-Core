# Phân quyền và an toàn
Command V1 ràng buộc session, run, map, revision, hash, issuer, target, TTL và command ID. Gateway kiểm tra context, chống lặp ID; journal SQLite lưu trạng thái và kết quả. Policy giới hạn actor, vùng, capability và target; mutation cần approval của IOC và heartbeat, lease có thời hạn. Safety executor đọc lại native, khôi phục hoặc dừng khi lỗi.

Mạng R2 đại diện vẫn giới hạn mutation điều hành; sự kiện định sẵn do owner xử lý độc lập. Kiểm thử thay đổi tốc độ, lease và fallback chạy trên fixture. Token local phân tách truth admin với observer; không phải hệ thống đăng nhập đa người dùng thương mại. Không công khai token hoặc tệp active. Không có điều khiển đèn thật.
