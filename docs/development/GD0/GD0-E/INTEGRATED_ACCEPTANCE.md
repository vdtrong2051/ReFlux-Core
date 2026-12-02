# Nghiệm thu tích hợp E

Baseline D3 đã PASS và merge. Không thay đổi app runtime. Cổng E: tài liệu và 9 test validator, 452 regression (305 C1–C5, 34 C6, 29 D1, 55 D2, 19 D3, 10 frontend D3), audit AST, native D3 UI preflight và 600 ticks/1000 xe, headless 1800 ticks/1000 xe. E headless sử dụng fixture C6 4×, các tuyến dài giữ nguyên nhưng chỉ chạy 180 giây. Thử tốc độ trên làn ngoài vòng tải, không suy ra hiệu quả điều tiết dòng xe. Kịch bản kiểm tra lệnh, xung đột, vượt quyền, lease expiry, manual fallback, mất heartbeat (không giết backend), journal reconciliation, điều hành định kỳ, reset, SQLite và shutdown. D2 đã kiểm tra backend restart thật, tín hiệu/làn; C5/C6 đã kiểm tra standalone. Không lặp 200/500 hoặc soak 30 phút. Không gộp FPS headless với FPS UI; không kết luận độ ổn định bộ nhớ điều hành 30 phút. Số liệu đã được trích từ Evidence E, gắn với tree `34d89729324627f7f58ba93fac35d05c1dccab0e`.

Windows PASS: 12/12 stage, 461/461 tests, 106/106 checksum PASS ZIP và 105/105 PRECOMMIT ZIP. PR #14 đã merge. CI release và PR main là cổng cuối để đóng GĐ0. Phạm vi không có điều khiển thiết bị thực hay bản đồ thực.

Xem [kết quả hiệu năng](PERFORMANCE_BASELINE.json) và [nguồn Evidence](ACCEPTED_PROVENANCE.json).
