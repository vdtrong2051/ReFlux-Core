# Hướng dẫn phát triển
Git branch `s1/restructure` dùng cho S1-A; không merge main khi chưa đóng G0. Một Apply Kit mỗi phiên, giải nén và chạy ngoài Git, dùng config môi trường chung. Không commit PBF, cache, node_modules, .venv, SQLite runtime, token. Sau Verify PASS dùng Checkpoint rồi xem staged diff, commit và push; kiểm tra CI.

Python snake_case, class PascalCase, type hint cho interface công khai, UTF-8, LF đối với mã mới. TypeScript camelCase, React PascalCase. Ưu tiên hàm ngắn, dependency có chủ sở hữu rõ, không để UI tạo SUMO connection. Test tên theo chức năng, không mang tên phiên. Không xóa bài test chỉ vì fail; đổi test khi tính năng đã bị thay thế, có kiểm chứng hành vi mới. Tài liệu cập nhật ngay khi thay đổi API hoặc module.
