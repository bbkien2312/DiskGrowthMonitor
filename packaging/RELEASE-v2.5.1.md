# Disk Growth Monitor 2.5.1 — Parquet + DuckDB

- Thêm **Tăng** (xanh nước biển) và **Giảm** (đỏ) ở cả Chi tiết và cây thư mục. Chênh lệch ròng vẫn giữ nguyên: tăng 12 GB, giảm 10 GB thì tổng +2 GB.
- Tách chênh lệch từng file trước khi tổng hợp toàn nhánh, không cộng chồng folder. Đối chiếu **Tăng − Giảm = Mới − Cũ** bằng byte gốc khi đủ số đo.
- Bấm tiêu đề để sắp xếp toàn bộ phạm vi trước khi tải từng trang. Cây sắp xếp các thư mục cùng cấp và giữ các nhánh đang mở. CLI `compare`/`tree` hỗ trợ `--sort increase` và `--sort decrease`.
- Thiếu số đo hiện `?`, mốc ban đầu hiện `—`. Mốc cũ có tổng thư mục không được chi tiết file giải thích đầy đủ hiện `≈` cùng phần chưa phân bổ, không tự gán phần thiếu thành tăng/giảm. Các mục này được xếp cuối khi sắp xếp Tăng/Giảm.
- Giữ thêm Tăng/Giảm trong báo cáo JSON mới. Không đổi định dạng snapshot, không tự sửa lịch sử hoặc quét lại ổ. Tóm tắt cũ chưa có chỉ số mới cần bấm So sánh khi vẫn còn hai mốc đầy đủ.

Các số này là biến động đường dẫn ghi nhận giữa hai snapshot, không phải lượng ghi/xóa vật lý trong khoảng thời gian đó hoặc Windows đã dùng. Đổi tên, hardlink và khác phạm vi quét vẫn cần đọc tooltip/đối soát.

Chính sách lưu 5 mốc / 30 ngày / ngày biến động >10 GB từ 2.5.0 được giữ nguyên và chỉ thu gọn khi người dùng bật. Tải `installer.exe`, đối chiếu `SHA256SUMS.txt`, đóng tác vụ rồi cập nhật vào đúng thư mục cài hiện tại để giữ lịch sử. Bộ cài và GUI yêu cầu UAC; không tự quét hoặc dọn dữ liệu cá nhân trong khi cài.
