# Đồ thị và cụm điều phối
GT là đồ thị giao thông (khác thuật ngữ ground truth); GI là đồ thị hạ tầng; R là quan hệ thiết bị–đoạn làn. `GraphTopology` dùng topology native và projection của trạm, không suy diễn kết nối từ giao cắt tọa độ. `ClusterTopology` phân cụm theo kết nối, dùng endpoint boundary giữa các cụm.

`BoundaryExchange` kiểm tra sender, receiver, boundary ID, tick, run ID và lane ownership. Có hai thông điệp endpoint cho mỗi biên có hướng; lưu lượng chuyển động qua biên chưa đo được phải null. Tổng độ phủ khả dụng theo cụm phải bằng graph. Mẫu STALE/UNKNOWN không biến thành zero. Graph và cluster chỉ nhận dữ liệu quan sát, không có quyền điều khiển. Max-pressure và quyết định phối hợp thuộc C.
