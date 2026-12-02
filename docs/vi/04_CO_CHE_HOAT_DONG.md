# 04. Cơ chế hoạt động

## Một vòng điều hành

```mermaid
sequenceDiagram
  participant O as Người vận hành
  participant C as Command Center
  participant G as Gateway
  participant S as SUMO owner
  O->>C: Chọn tác nhân, mục tiêu, yêu cầu
  C->>C: Lưu intent vào journal
  C->>G: Command envelope
  G-->>C: ACK nhận lệnh
  G->>G: Identity, TTL, policy, lease, interlock
  G->>S: Thực thi nếu hợp lệ
  S-->>G: Readback
  G-->>C: APPLIED hoặc REJECTED
  S-->>C: Observer snapshot (qua Simulator)
  C-->>O: Kết quả và trạng thái quan sát
```

ACK chỉ xác nhận tiếp nhận, không xác nhận tác động. Khi mất phản hồi, Dispatcher gửi lại cùng command ID và envelope; ledger từ chối ID xung đột và không lặp tác động trong phiên. Nếu không biết kết quả, trạng thái UNKNOWN được giữ để đối soát. Không tạo ID mới chỉ vì timeout.

## Ví dụ thao tác

Một trạm gác được phép thay đổi tốc độ của làn thuộc vùng. Người vận hành chọn làn, nhập tốc độ, lease và xác nhận. Simulator kiểm tra quyền, giới hạn gốc và freshness, thực thi rồi đọc lại. Khi lease hết hạn, cấu hình gốc được phục hồi. Nếu mất heartbeat trong lúc có lease, fallback được khóa; IOC có thể yêu cầu khôi phục sau khi kiểm tra trạng thái.

## Ý tưởng phát triển tiếp

Trong kịch bản thi công hoặc lễ hội, IOC đặt mục tiêu, trạm gác phối hợp và UAV hỗ trợ vùng thiếu quan sát/điều hành. Đó là kiến trúc mục tiêu; hiện chưa có thuật toán phân bổ tự động, chưa mô phỏng bay, chưa có VMS hoặc điều khiển UAV thật. Các cơ chế Sleep/Resume nguồn lực, phân cụm động, vùng R(t), tỷ lệ tuân thủ và độ trễ sẽ được thiết kế ở giai đoạn chức năng. Không nhầm với nút Pause/Resume mô phỏng hiện có.

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
