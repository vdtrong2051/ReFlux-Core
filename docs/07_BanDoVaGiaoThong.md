# Bản đồ và giao thông
M01 Ngã ba Huế; M02 Hòa Xuân; M03 Sông Hàn; M04 Túy Loan. R2 là mạng nền bảo toàn từ GD1; M04 không có TLS native trong mạng hiện tại. Các map chưa đạt nghiệm thu hình học 3D mới.

Demand profile có `probe`, `pilot`, `low`, `normal`, `peak`, `saturated`; sự kiện đóng gói `c2-<case>-<arm>` với case urban/construction/diff/flood/highway/demo và arm b0/event, đúng map tương ứng. Các profile đóng gói ràng buộc seed 101 và hash. `demo` trên M01 bắt đầu 3 s, kết thúc 10 s; engine sự kiện xác minh thay đổi và khôi phục native.

S1-B: nguồn OSM/GIS/địa hình và hiệu chỉnh → biểu diễn chuẩn → SUMO plain XML → netconvert → mạng native cuối → hình học Cesium và vị trí xe. Hai tiêu chí bắt buộc: đúng hình học mô hình và SUMO vận hành được. Không yêu cầu chính xác đến milimét ngoài đời; không dùng R6 để ép xe lên mesh lệch.
