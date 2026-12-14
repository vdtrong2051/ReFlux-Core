# Quản lý dữ liệu
Workspace chỉ chứa mã, lock, dữ liệu nền nhỏ và manifest. `_setup_ReFlux/Data` lưu nguồn, compiled, runtime và manifest bổ sung; Cache dùng chung; Evidence lưu kết quả test, không commit zip lớn hoặc token. `config/provenance/data_manifest.json` là danh mục 188 file nền A1 với SHA-256, giữ nguyên byte. `scripts/s1/check_data.py` xác minh các file đó. Không sửa LICENSE hoặc manifest trong package R2 vì chúng tham gia hash.

PBF/GIS/terrain thô chưa phục hồi; B1 chọn nguồn và snapshot, một bản trên mỗi revision, ghi thời gian, nguồn, giấy phép, hash và dữ liệu hiệu chỉnh. Asset có SOURCES/License riêng. Xem `THIRD_PARTY.md`. Không coi tài liệu pháp lý hoặc nguồn dữ liệu là tài liệu vận hành cũ để xóa.

### Nguồn canonical (B1)
`Data/Sources/OSM/<sha256>/` chứa PBF và receipt; `Data/Sources/Terrain/Copernicus-GLO30/` lưu DSM tile và metadata. `Data/Compiled/canonical-<id>/` lưu raw/canonical/migration/manifest; `Data/Manifests/` lưu bản chỉ mục. `locks/s1/maps.requirements.txt` là pin dependency bổ sung dùng chung môi trường, không đổi lock G0. Kết quả nguồn thực tế và gate xem Evidence/S1/B1; không coi catalog mô hình là khảo sát.

### Native map package (B2)
`Data/Compiled/native-m01-<id>/` chứa source, compile, smoke, geometry theo stage receipt; `Data/Manifests/` chỉ mục checksum. B1 manifest và 13 artifact giữ bất biến. Không lưu PBF, native XML lớn hoặc evidence vào Git. Verify kiểm tra hash và native QA, không chạy lại netconvert nếu stage còn hợp lệ.

### Scene package (B3)
`Data/Compiled/scene-m01-<id>/` lưu road, terrain, environment, replay theo receipt; `scene.json` và `manifest.json` pin B2 network/geometry hash. Tile nhị phân ECEF-relative có SHA-256. Browser QA và screenshot nằm Evidence, không commit artifact lớn. Asset provenance giữ nguồn ODbL, Copernicus và CC0. Hình học/DEM là mô hình, không phải khảo sát.\n
B3-R tạo scene revision mới, giữ scene bị từ chối và FCD gốc bất biến; revalidate pose với bề mặt mới. Evidence chứa ảnh trước/sau, SVG đối chiếu và ledger. Technical PASS không phải visual acceptance.

### B4-1: registry migration
All 188 protected G0 files retain their original path and SHA-256. New demand,
event and preset catalogs reference 174 protected scenario artifacts by path and
hash; no duplicate payload or destructive migration. M01 native/scene baseline
pins remain in the map catalog. A new reconstruction candidate is published only
by verified manifest and recorded in local B4-1 evidence, not auto-promoted.
### B4-2
Protected demand and event paths are relocated with unchanged bytes, verified against the original B3 Git manifest. Compiled map revisions and previous evidence remain outside Git. Do not edit accepted manifests in place.
