# Bản đồ và giao thông
M01 Ngã ba Huế; M02 Hòa Xuân; M03 Sông Hàn; M04 Túy Loan. R2 là mạng nền bảo toàn từ GD1; M04 không có TLS native trong mạng hiện tại. Các map chưa đạt nghiệm thu hình học 3D mới.

Demand profile có `probe`, `pilot`, `low`, `normal`, `peak`, `saturated`; sự kiện đóng gói `c2-<case>-<arm>` với case urban/construction/diff/flood/highway/demo và arm b0/event, đúng map tương ứng. Các profile đóng gói ràng buộc seed 101 và hash. `demo` trên M01 bắt đầu 3 s, kết thúc 10 s; engine sự kiện xác minh thay đổi và khôi phục native.

S1-B: nguồn OSM/GIS/địa hình và hiệu chỉnh → biểu diễn chuẩn → SUMO plain XML → netconvert → mạng native cuối → hình học Cesium và vị trí xe. Hai tiêu chí bắt buộc: đúng hình học mô hình và SUMO vận hành được. Không yêu cầu chính xác đến milimét ngoài đời; không dùng R6 để ép xe lên mesh lệch.

### Nền canonical (B1)
Dùng toàn bộ way ứng viên giao ROI, giữ nguyên node và restriction; bbox hợp nhất vùng cấu hình với boundary R2. Hướng, layer, quyền theo tag và provenance; chưa sinh connector hay native lane giả. EPSG:4326, CRS mô hình EPSG:32649; offset native xác định ở B2. Mạng R2 giữ nguyên. B2 kiểm tra compiler, route, ramp và nút nhiều tầng; B3 sinh mesh từ mạng native.

### Compiler native (B2)
M01 dùng revision canonical đã pin. Giữ đường ứng viên có chức năng; phân giải node khác tầng theo source incidence và ghi ledger. Cao độ tương đối mô hình, không phải khảo sát. Native import diễn giải lane tags và restriction, xuất Plain XML và compile lại, so sánh movement theo vClass. Dynamic/conditional, kích thước xe và relation phức tạp chưa xác minh đầy đủ phải có danh mục; B3 chỉ dùng lane/junction/connector native. Không dùng kết quả B2 thay R2 runtime trước gate tích hợp.

### Hình học đô thị native (B3)
Lane/connector native là chuẩn XYZ. Mặt đường dùng strip và bevel giới hạn, junction polygon bổ trợ. Cầu và hầm dùng kết cấu mô hình; DEM được thích ứng với cao độ native, không đổi SUMO. Nhà theo footprint nguồn, collision review được ghi lại. Cesium đọc tile ECEF-relative và replay FCD thực từ probe B2; không mở TraCI session mới. B4 tích hợp session/catalog/demand và route guard.\n
### Geometry recovery
Ưu tiên lane thường, connector và phần polygon junction chưa được phủ; loại vùng chồng cùng cao độ, không hợp nhất tầng khác. Rail chỉ đặt ở mép lộ. Footprint giao đường ít được cắt theo mô hình và ghi ledger; giao lớn giữ review. Không thay đổi tọa độ native.
