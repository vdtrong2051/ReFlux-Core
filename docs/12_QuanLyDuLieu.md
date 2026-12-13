# Quản lý dữ liệu
Workspace chỉ chứa mã, lock, dữ liệu nền nhỏ và manifest. `_setup_ReFlux/Data` lưu nguồn, compiled, runtime và manifest bổ sung; Cache dùng chung; Evidence lưu kết quả test, không commit zip lớn hoặc token. `config/provenance/data_manifest.json` là danh mục 188 file nền A1 với SHA-256, giữ nguyên byte. `scripts/s1/check_data.py` xác minh các file đó. Không sửa LICENSE hoặc manifest trong package R2 vì chúng tham gia hash.

PBF/GIS/terrain thô chưa phục hồi; B1 chọn nguồn và snapshot, một bản trên mỗi revision, ghi thời gian, nguồn, giấy phép, hash và dữ liệu hiệu chỉnh. Asset có SOURCES/License riêng. Xem `THIRD_PARTY.md`. Không coi tài liệu pháp lý hoặc nguồn dữ liệu là tài liệu vận hành cũ để xóa.
