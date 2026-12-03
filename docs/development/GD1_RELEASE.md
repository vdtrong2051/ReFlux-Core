# GD1 — Hồ sơ phát hành và tổng kết

## Baseline

D2 merged PR #23; `gd1/integration` tại `2d3b1cc70576714afe3a9f94731cb5183db22f29`; CI D2 18/18 SUCCESS tại thời điểm kiểm tra. E là release engineering, không sửa SUMO adapter, Observer, GIS hay GC. Manifest khóa nội dung runtime của baseline và ghi provenance Evidence B1–D2; không tự chứng nhận nghiệm thu E. Kết quả E thực tế phải lấy từ Evidence `GD1E_Release_PRECOMMIT_PASS_*.zip` sau native gate, CI và merge do chủ dự án thực hiện.

## Kết quả GD1 đã xác nhận trước E

| Checkpoint | Kết quả |
|---|---|
| A | Research & execution baseline |
| B1–B4 | Bốn mạng R2 đã xây dựng, hiệu chỉnh kết nối/hiển thị và nghiệm thu |
| C1 | Demand LOW/NORMAL/PEAK/SATURATED tổng hợp, B0 cố định; stress profile là tải kỹ thuật |
| C2 | Năm cặp đối chứng B0/Event và sự kiện có readback/restore; không có tối ưu tự động |
| D1 | GIS địa lý, cảnh quan, terrain mesh ràng buộc đường; Terrain3D chỉ compatibility probe |
| D1-R2 | Quản lý GC và lịch sử giới hạn; native 1.000 xe step P95 74,76 ms |
| D2 | Cartography Canvas2D, dashboard, 1.000 xe; native step P95 74,03 ms, RTF 0,9896 |

D2: Godot median FPS ~39,98, browser rAF 59,88, CC draw latency P95 cao nhất 62,88 ms, RAM hệ thống cao nhất tại điểm đo 19,14 GiB, static/dynamic interaction P95 15,20/2,50 ms. Browser rAF không phải GPU throughput, Canvas timing là JS submission. Đây là số liệu của D2, không gắn nhãn E.

## C2 — Nghiên cứu

Đối chứng matched demand/seed; xem dữ liệu năm cặp trong `apps/command-center/frontend/src/d2_experiments.ts`. M04: 2.400 xe được lập lịch mỗi arm trong 3.600 s, B0 đến đích 1.109, Event đến đích 463, chưa hoàn thành lần lượt 1.291 và 1.937; queue metric hành lang khác chiều dài hàng xe trên một làn. Đây là mô phỏng có giả định, không phải khảo sát thực địa và không chứng minh hiệu quả một thuật toán điều hành thích ứng.

## Release gate E

- Đúng baseline, inventory và dependency lock; build frontend và test không thay đổi lock.
- Bốn map NORMAL chạy Godot+CC; identity, GIS, state, FPS, latency và shutdown.
- Lifecycle native controller, Supervisor demo sandbox, restart/close/reopen CC, port conflict, GC release, kiểm tra dữ liệu stale; sandbox recovery và real-map stress là các phép thử khác nhau.
- 500/2.000 xe headless native, 2.000 là diagnostic; 1.000 xe 180 giây tổng thời lượng đo ba góc nhìn, cùng hai ứng dụng; P95 <=100 ms, RTF >=0,95, Godot/browser >=30 FPS, latency P95 <=250 ms, RAM <=22 GiB; không thay đổi ngưỡng D2.
- C2 live regression; đúng candidate và manifest; không tự commit/merge/tag.

## Giới hạn đã biết

Prototype S1, chưa điều khiển giao thông thực tế, chưa xác thực mật độ/lưu lượng bằng dữ liệu hiện trường, chưa có đội UAV vật lý, tối ưu thích ứng và điều phối UAV chưa hoàn thành. Độ cao công trình chủ yếu ước lượng; geometry GIS giản lược; Terrain3D probe không đồng nghĩa dùng production. Số liệu nghiên cứu không được coi như dự báo chính xác về thành phố. Kiểm tra 180 giây và lifecycle không chứng minh độ bền hàng giờ; RAM hệ thống không phải riêng memory leak của process. Toolchain Windows được pin; chưa chứng nhận trên tất cả máy. Không có bộ EXE standalone. `demo` mặc định sandbox. Nghiên cứu 2.000 xe không là SLA. Không tự thay đổi điều khoản giấy phép. 

Khi E PASS, đưa candidate lên PR tới gd1/integration, kiểm tra CI, merge, rồi mới thực hiện PR cuối vào main và tạo mốc GD1/tag theo quyết định chủ dự án.
