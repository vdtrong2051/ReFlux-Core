# 10. Kiểm thử và hiệu năng

## Kết quả đã nghiệm thu đến D3

Máy Windows nghiệm thu nền tảng: CPU AMD Ryzen AI 7 350, RAM khoảng 28 GB, GPU Radeon 860M; phiên bản B09. Số liệu không phải benchmark trên mọi máy hay hành lang thực.

| Nghiệm thu | Kết quả |
|---|---|
| C6 | 1.000 xe, 18.000 ticks, 30 phút synthetic mở rộng; 0% snapshot drop |
| D1 | 20/20 PROBE thực tế, P95 ACK 29 ms, quyết định 47 ms |
| D2 | 14/14 live gates; P95 ACK 22 ms, quyết định 35 ms |
| D3 | 452/452 kiểm thử tích lũy, 6 thao tác UI đúng kỳ vọng |
| D3 tải | 1.000 xe, 600 ticks, nhận/vẽ 600/600 |
| Godot / browser FPS trung vị | 68,58 / 59,88 |
| Godot / browser P95 frame | 34,88 / 17,00 ms |
| P95 receipt / canvas draw | 50,15 / 57,34 ms |
| P95 SUMO step | 69,95 ms |

Nguồn: Evidence Windows được đối chiếu SHA-256 và CI của C6/D1/D2/D3; xem [provenance](../development/GD0/GD0-E/ACCEPTED_PROVENANCE.json). D3 có hai browser log khác hash nội bộ sau export, archive checksum hợp lệ; nguyên nhân chưa xác nhận, không dùng hai log đó làm bằng chứng độc lập. Ảnh trong tài liệu là ảnh đã thu từ D3, không phải mockup. Các phép đo là trên fixture synthetic; không suy ra năng lực xử lý lưu lượng thực Đà Nẵng.

## Nghiệm thu E

E tái kiểm tra regression, tài liệu và audit, chạy lại bài tích hợp UI 600 ticks đã có, và chạy 180 giây headless trên C6 fixture với Gateway, SUMO và journal thực. Không lặp soak 30 phút. Kết quả E được ghi ngoài repo trong Evidence ứng với exact source tree; không tuyên bố PASS trước khi có báo cáo và CI. Headless không đo FPS hay chứng minh memory stability 30 phút khi điều hành.

Ngưỡng giữ nguyên: FPS ≥30, P95 frame ≤50 ms, receipt/draw ≤250 ms, step ≤100 ms, drop ≤5%, ACK ≤250 ms, quyết định ≤500 ms, không trùng lệnh/vi phạm quyền, shutdown sạch. Kiểm tra dài hạn C6 được kế thừa có giới hạn phạm vi.

[← Mục lục tài liệu](README.md) · [Trang dự án](../../README.md)
