# Kiểm thử và nghiệm thu
A1 local 18/18, A2 local 32/32 (đã commit). A3 có gate local và remote CI riêng. `scripts/s1/verify_regression.py` chạy bộ 265 kiểm thử nền và bộ bổ sung; `scripts/s1/verify_foundation.py` chạy native bốn R2, sự kiện ngắn và tùy chọn fixture authority/live-headless; `scripts/s1/verify_launcher.py` kiểm tra server thật và hai client. `scripts/s1/check_data.py` kiểm tra hash.

Không cần benchmark 1000 xe ở mỗi phiên. Các bài kiểm tra hành vi native phải chạy SUMO, không dùng số liệu giả. Báo cáo `Evidence/S1/A3/LATEST.json` là kết quả trên máy thực thi; `PASS` local không đồng nghĩa CI từ xa thành công. CI chạy theo bốn workflow chức năng. G0 chỉ đóng khi gate local và workflow đúng commit đều thành công. Thí nghiệm dài, paired seeds và đánh giá hiệu quả thuộc F.
