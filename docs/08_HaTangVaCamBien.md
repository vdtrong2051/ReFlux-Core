# Hạ tầng và cảm biến
Catalog nền có 816 thực thể mô hình hóa, không phải số thiết bị đã khảo sát: M01 313, M02 244, M03 236, M04 23. Camera có trường nhìn, tầm quan sát và chu kỳ lấy mẫu. `SensorEngine` chỉ đo đoạn làn nằm trong vùng phủ; tốc độ, lượng xe nhìn thấy, occupancy và hàng chờ cục bộ không đại diện toàn mạng.

`PerceptionReadModel` xác thực identity, sequence, tick và mẫu từng camera, tổng hợp qua `EdgeStationAgent`, loại bỏ chồng lấn theo các khoảng đo. Dữ liệu chưa biết là null/UNKNOWN, không phải 0. Lỗi LINK_OFFLINE/HARDWARE_FAULT loại bỏ mẫu, RECOVERING cần mẫu mới sau cutoff. TLS đọc native; VMS là trạng thái mô hình hóa, không có phần cứng. UAV registry không đồng nghĩa đội bay đang hoạt động.

Pipeline A3 xử lý native frame theo tick, gửi snapshot quan sát cho mô hình trạm, giới hạn cache. Xem API phân trang để đọc station và thiết bị.
