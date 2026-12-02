# 01. Tổng quan ReFlux

ReFlux — Hạ tầng giao thông co giãn theo nhu cầu — nghiên cứu cách tách năng lực điều hành khỏi vị trí cố định của hạ tầng. Thay vì chỉ tối ưu chu kỳ đèn tại từng nút, hệ thống hướng đến huy động lại năng lực quan sát, chỉ dẫn và điều tiết theo vùng khi xuất hiện thi công, sự kiện, ngập hoặc ùn tắc.

## Ba nguyên tắc

- **Software-defined:** chính sách và lệnh có cấu trúc, tách ý định điều hành khỏi thiết bị thực thi.
- **Elastic:** mô hình tác nhân, vùng phục vụ và quyền ủy nhiệm làm nền cho tái phân bổ nguồn lực. Phân cụm động và điều động UAV chưa được triển khai.
- **Resilient:** giới hạn quyền, lease có hạn, kiểm tra trạng thái thực và phục hồi cấu hình khi mất liên lạc.

## Sản phẩm hiện có

S1 gồm hai ứng dụng độc lập: Urban Simulator mô phỏng giao thông bằng SUMO và dựng cảnh 3D bằng Godot; Command Center quan sát và gửi yêu cầu điều hành qua giao thức cục bộ. Cả hai có thể chạy riêng hoặc cùng nhau. Người vận hành chọn tác nhân logic và mục tiêu, không điều khiển thiết bị ngoài đời.

![Urban Simulator — bản đồ synthetic](../assets/screenshots/urban-simulator.png)

![Command Center — workspace và kết quả sau phiên](../assets/screenshots/command-center.png)

## Ranh giới nghiên cứu

Nền tảng hiện tại đã nghiệm thu giao tiếp, điều khiển SUMO, phân quyền, phục hồi và hiệu năng mô phỏng. Không đồng nghĩa đã giải quyết ùn tắc thật. S1 hoàn chỉnh còn cần bản đồ thực, nhu cầu giao thông có nguồn, thuật toán tối ưu, kịch bản nghiệp vụ và mô hình UAV. S2 là thiết bị vật lý, với yêu cầu an toàn và pháp lý riêng. Lợi ích WEFE (năng lượng, khả năng thích ứng và môi trường) là mục tiêu nghiên cứu cần định lượng bằng đối chứng, không phải hiệu quả đã chứng minh.

Đọc tiếp [Kiến trúc](02_KIEN_TRUC_HE_THONG.md) và [Lộ trình](11_LO_TRINH_PHAT_TRIEN.md).

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
