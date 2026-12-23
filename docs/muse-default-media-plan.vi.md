# Tệp tham chiếu trên Muse mặc định

1. Dùng muse-image và muse-video trong Test API. Giữ hợp đồng riêng cho khách yêu cầu chính xác model 2.0, không tự đổi model cho tác vụ cũ.
2. Chia sẻ bộ đọc tệp, kiểm tra nội dung, thứ tự, quyền file_id và giới hạn. Cho phép tối đa 10 ảnh cho ảnh hoặc video, thêm 5 video và 5 audio cho video. Đây là trần của Router. Từng phiên Muse có thể nhận ít hơn.
3. Dùng luồng chat hiện có. Chờ bằng chứng tệp hiển thị, dừng trước khi gửi nếu thiếu hoặc lỗi. Không tự gửi lại sau khi gọi gửi. Giữ đường một ảnh khung đầu và thời lượng theo prompt.
4. Cập nhật Dashboard, mẫu API, kiểm tra trước và tài liệu công khai. Phân biệt khả năng gửi qua chat với xác minh phiên bản model.
5. Kiểm thử tệp hỗn hợp, quá giới hạn, tải thiếu, mất kết nối và hồi quy model cũ. Thử trên phiên thật theo hạn mức được duyệt. Kiểm tra hàng đợi trước khi nạp lại. Chỉ báo kết quả đã có bằng chứng.

## Kết quả kiểm thử ngày 17/12/2026

- Dashboard và API công khai dùng muse-video, muse-image. API vẫn giữ hai tên -2.0 có yêu cầu xác minh riêng. Dùng reference_images cho tối đa 10 ảnh. Trường image cũ cho phép 1 khung đầu video hoặc tối đa 4 ảnh khi tạo ảnh.
- Kiểm thử thật trên một phiên bằng muse-video, thời lượng theo prompt. Đã thấy đủ 20 nút gỡ tệp trên giao diện Muse và kiểm tra lại ngay khi gửi. Đối chiếu đúng 20/20 mã SHA-256 và thứ tự đầu vào của Router, gồm 10 PNG bảng màu, 5 MP4 mẫu chuyển động, 5 WAV âm đơn. Một lần gửi. Thời gian 269 giây.
- Tệp trả về khớp mã băm đã lưu. FFprobe đo H.264 720 × 1280 và AAC, mỗi luồng 30,000 giây. Sáu khung hình lấy mẫu thể hiện mèo cam trên bãi biển lúc hoàng hôn.
- Kiểm thử ảnh 10 tệp qua Router mô phỏng. Chưa tạo ảnh có phí. Chưa xác minh model nội bộ của Muse hoặc mức độ sử dụng từng tệp, tái tạo giọng, nhạc hay danh tính. Không suy rộng từ một phiên sang mọi tài khoản.
