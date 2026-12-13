# Kiến trúc hệ thống
Một phiên có một chủ sở hữu SUMO, một luồng thực thi các thao tác native. Hai ứng dụng kết nối cùng API local; không khởi tạo engine riêng. Trạng thái giao thông thật của mô phỏng chỉ xuất cho Urban Simulator và nghiên cứu. Command Center nhận bản chiếu quan sát, không nhận danh sách xe thật.

```mermaid
flowchart TD
 SUMO[SUMO native] --> K[Kernel]
 K --> US[Urban Simulator]
 K --> S[Cảm biến ảo]
 S --> ST[Trạm gác]
 ST --> G[GT / GI / R]
 G --> C[Cụm điều phối]
 C --> CC[Command Center]
 CC --> A[Gateway và quyền hạn]
 A --> K
 A --> J[Nhật ký SQLite]
```

Phân cấp đích IOC–Command UAV–Station–Field vẫn là yêu cầu sản phẩm. A3 vận hành station và graph ở mức mô hình; Command UAV và mission chưa được thực thi. Không có broker bắt buộc. Mạng SUMO quyết định topology và tọa độ xe; không dùng mesh để tự đặt lại vị trí xe.
