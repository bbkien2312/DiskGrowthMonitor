# Disk Growth Monitor 2.5.0 — Parquet + DuckDB

- Chính sách lưu có duyệt: 5 mốc gần nhất trong 30 ngày, giữ thêm các mốc tiêu biểu của ngày biến động vượt 10 GB. Tính cả đỉnh/đáy và tăng + giảm có bằng chứng; không cộng trùng hardlink hoặc đổi tên khi có identity phù hợp.
- Báo cáo JSON nén độc lập giữ thông tin hai mốc, số đo, trạng thái và top thư mục. Kiểm chứng báo cáo trước khi thu gọn Parquet. Báo cáo vẫn mở được khi không còn snapshot; không thể tải thêm mọi file từ báo cáo tóm tắt.
- Chính sách tự thu gọn mặc định chưa bật trên bản nâng cấp. Vào **Lịch sử → Chính sách lưu / JSON**, xem trước rồi bật khi đồng ý. Không xóa lịch sử chỉ vì mở app.
- Kiểm tra hạn mức trước khi gọi công cụ, ngân sách tạm dựa thêm vào dữ liệu các lượt trước. Hạn mức Parquet mặc định 2 GB, độc lập với dự phòng ổ đĩa và RAM.
- Sửa lịch chạy coi mọi lỗi lưu trữ là đang bận rồi lặp mỗi 5 phút. Chỉ lượt thực sự đang chạy mới được hoãn thử lại; lỗi khác được báo và chuyển sang lịch kế tiếp.
- Gộp nhật ký tác vụ cũ không có checkpoint, giới hạn log mới, bảo vệ nguồn tiếp tục và các phiên còn hoạt động.

Tải `installer.exe` cho Windows x64 hoặc cập nhật trong app; đối chiếu `SHA256SUMS.txt`. Đóng tác vụ trước khi nâng cấp. Bộ cài và GUI yêu cầu quyền UAC; không tự quét hay dọn dữ liệu cá nhân trong quá trình cài.
