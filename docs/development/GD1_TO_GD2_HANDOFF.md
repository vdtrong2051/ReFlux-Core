# Bàn giao GD1 → GD2

## Đầu vào bắt buộc

Baseline D2 đã merge `2d3b1cc70576714afe3a9f94731cb5183db22f29`; baseline GD1 cuối chỉ xác nhận sau khi E PASS và merge main. Đọc [release manifest](GD1_RELEASE_MANIFEST.json), [hồ sơ](GD1_RELEASE.md), [vận hành](../vi/GD1_VAN_HANH.md), Evidence E và GitHub CI. Không lấy commit D2 làm commit E.

## Kiến trúc bảo toàn

SUMO là nguồn sự thật cho tick 100 ms, chỉ có một owner. R2 immutable; GIS 3D và 2D tách lớp hình ảnh khỏi topology. Observer map/run/tick/hash chặt chẽ, giới hạn 8 MiB; command policy opt-in và safety interlock/fallback. D1-R2 freeze GC tại vòng đời owner, vẫn thu gom object động, unfreeze khi kết thúc; lịch sử bounded. D2 Canvas2D có spatial index, cache và layer, dashboard C2 phân biệt live/archived. Không phá vỡ contract để thêm tính năng.

## Định hướng GD2 (chưa thực thi)

Xác định bài toán điều hành thích ứng, mục tiêu và constraint dựa trên hồ sơ dự án. Tách decision engine khỏi actuation; matched B0/event/control, fallback, safety, replay và evidence. Khảo sát mission/state machine UAV theo S1 trước khi chọn giải pháp vật lý S2. Không coi UAV registry hiện hữu là fleet đã triển khai. Chốt kế hoạch GD2 riêng trước khi viết code.

## Kỷ luật thực thi

D1: tránh compile lại GIS, tránh sửa theo phỏng đoán, kiểm tra GC precondition/postcondition thực tế, không tạo false FAIL. D2: audit → module test → staged build → apply → native acceptance thành công lần đầu. Giữ timeout, heartbeat, cache có checksum, chỉ thu hồi tiến trình sở hữu; không reset/clean/force-push hay xóa branch tự động. Ưu tiên bài test ngắn có mục tiêu, không lặp lại toàn bộ GD0. Khi đổi contract phải có bằng chứng và regression. Ghi rõ kết quả đo, phạm vi và giới hạn.
