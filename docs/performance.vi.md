# Hiệu suất MuseRouter

Cài phụ thuộc bằng `python -m pip install -e .` trong môi trường ảo rồi khởi động lại MuseRouter. Bản đóng gói cần có psutil. Vào **Dashboard → Hiệu suất**. Cài đặt được lưu ở `data/resources.json` và có hiệu lực khi lưu. Nếu đã đặt thời gian đóng tab qua biến môi trường, giá trị này được dùng đến khi lưu cấu hình trên dashboard.

| Chế độ | Số tác vụ tối đa | Ngưỡng nhàn rỗi của tab |
|---|---:|---:|
| Siêu tiết kiệm | 1 | 15 giây |
| Tiết kiệm | 2 | 30 giây |
| Cân bằng | 4 | 60 giây |
| Hiệu suất cao | 8 | 180 giây |
| Tùy chỉnh | 1–32 | 0–3600 giây |

Mặc định tự động chọn một trong bốn mức đầu dựa trên tổng RAM. Ngưỡng lần lượt là 4,5 GiB, 8,5 GiB và 16,5 GiB. Tab nhàn rỗi được kiểm tra định kỳ. Giá trị 0 tắt việc đóng tab theo thời gian.

## Khi gửi nhiều yêu cầu

Chat, ảnh và video dùng chung hàng đợi theo thứ tự đến trong từng tiến trình. Tối đa 128 lượt chờ. Khi đầy, yêu cầu đồng bộ có thể nhận HTTP 503 và tác vụ nền có thể kết thúc với mã `queue_full`. Việc nạp ảnh tham chiếu diễn ra trước hàng đợi nên các tệp lớn vẫn có thể tốn RAM.

- RAM hệ thống từ 75% hoặc CPU từ 90% làm giảm một nửa số lượt chạy đồng thời, tối thiểu một lượt.
- RAM từ 85% hoặc đạt ngưỡng RAM đã đặt cho tiến trình và các tiến trình con sẽ tạm ngừng cấp lượt mới. Ngưỡng 0 tắt giới hạn riêng của ứng dụng. Đây là giới hạn mềm. Khi không có việc đang chạy, một yêu cầu đã đợi ít nhất 30 giây có thể bắt đầu để tránh kẹt hàng đợi.
- Giảm giới hạn không hủy việc đang chạy. Số liệu được lưu đệm tối đa 2 giây. Tổng RSS của tiến trình con có thể tính lặp bộ nhớ dùng chung.

## Thử lại và lịch sử

Gửi cùng header `Idempotency-Key` cho các lần thử lại của **cùng một lần tạo** video hoặc ảnh bất đồng bộ. Dùng khóa mới cho yêu cầu mới. Khóa được phân biệt theo khách hàng và loại tác vụ. Khi bản ghi còn trong lịch sử, dùng lại khóa trả về tác vụ cũ kể cả khi nội dung thay đổi hoặc lần trước thất bại.

Lần đầu khởi động, MuseRouter nhập lịch sử từ `data/tasks.json` vào `data/tasks.db`. JSON cũ vẫn còn trên đĩa và không cập nhật theo lịch sử mới. SQLite giữ 500 tác vụ đã kết thúc và các việc đang hoạt động. Khi khởi động lại, tác vụ gián đoạn được đánh dấu `interrupted`. Kiểm tra kết quả trước khi gửi lại để tránh phát sinh lượt tạo ngoài ý muốn.

Nút dọn dẹp áp dụng thời hạn lưu media hiện có, mặc định 14 ngày. Đặt thời hạn 0 để vô hiệu hóa. Tệp hết hạn bị xóa và các liên kết cũ có thể ngừng hoạt động.

## Đo thử ngoại tuyến

Từ thư mục gốc đã cài dự án, chạy `python -m scripts.benchmark_resources`. Chương trình gửi 50 yêu cầu video qua MockDriver với thư mục tạm, đo thời gian và lấy mẫu số tác vụ, RAM tiến trình, CPU toàn máy. Kết quả phụ thuộc tải máy và không thể dùng để suy ra thời gian tạo video thật.
