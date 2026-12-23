# Vận hành Chợ Skill Muse Studio

## Chính sách áp dụng

- Studio và Nam Drama V52 đi kèm miễn phí. Không cần đăng nhập để dùng Skill miễn phí.
- MuseRouter giữ cơ chế bản quyền riêng. Giá chưa chốt. Tài khoản email hiện quản lý Skill, chưa liên kết tài khoản Router.
- Giá 0 đồng là miễn phí. Mọi Skill đã mua có quyền vĩnh viễn cho một máy, cập nhật miễn phí khi giữ cùng ID. Gỡ máy để đổi máy. Thu hồi sẽ vô hiệu hóa quyền.
- Khách đăng nhập bằng mã email. Máy đã kích hoạt vẫn giữ quyền khi đăng xuất. Kiểm tra trực tuyến khi tải, tạo dự án, chạy hoặc chạy lại. Thu hồi không dừng tác vụ đang chạy.

## Đăng sản phẩm

Kho huusei1234-droid/kho-skill-video giữ công khai trên nhánh main. Mỗi thư mục mới dùng tên chữ thường không dấu, số, dấu gạch ngang hoặc gạch dưới, tối đa 64 ký tự. Tên thư mục phải trùng id. Bộ Nam Drama cũ trên GitHub chưa có manifest, Studio đã có V52 tích hợp.

1. Với gói miễn phí, đặt workflow.json, các agent và tài nguyên tại thư mục gốc của gói. Đặt pricing.type là free.
2. Với gói trả phí, chỉ đưa thông tin giới thiệu vào GitHub. Ví dụ nội dung drama-pro/listing.json

   ```json
   {"id":"drama-pro","name":"Drama Pro","version":"1.0.0","description":"Dựng phim ngắn"}
   ```

3. Lưu ZIP thật trong thư mục riêng trên máy chủ tại packs/drama-pro/1.0.0.zip. Gốc ZIP cần workflow.json đúng id, version và đủ tài nguyên. ZIP nằm ngoài thư mục web công khai. Tăng version cho mỗi lần cập nhật.
4. Vào /admin/skills, bấm Đồng bộ GitHub hoặc đợi 5 phút. Sản phẩm mới chỉ là bản nháp. Nếu không có manifest, thêm sản phẩm thủ công. Điền giá, kiểm tra nguồn cài, bật công khai và lưu. Để trống liên kết mua ngoài để dùng QR. Đồng bộ không ghi đè giá hoặc phiên bản đã lưu, nên sửa phiên bản trên web khi phát hành cập nhật. Dữ liệu chợ trong Studio được lưu đệm 60 giây.
5. Nếu chuyển gói trả phí sang miễn phí, cần cung cấp thư mục GitHub chứa workflow miễn phí. Đổi giá không thể thu hồi nội dung đã công khai hoặc đã tải về. Quy trình độc quyền nên chạy trên máy chủ.

## Thiết lập bản phát triển

Mã máy chủ chỉ dùng trong D:\htmedia-key-dev. Dùng các module skill_market_api.py, skill_market_admin.py, skill_accounts.py, skill_checkout.py, skill_catalog.py tại đó. Không phát hành mã Gateway cùng Studio. Không cần cấp quyền đọc GitHub Private. HTMedia Manager tiếp tục quản lý tiến trình và Tunnel như cũ.

- Cấu hình MUSE_SKILL_PRIVATE_DIR là đường dẫn tuyệt đối ngoài thư mục public. Để trống thì Gateway không bật các route Skill. Sao lưu skill-market.sqlite3, skill-catalog.sqlite3 và thư mục packs. Không dùng chung license.db.
- Cấu hình MUSE_SKILL_OTP_SECRET riêng từ 32 ký tự ngẫu nhiên trở lên, MUSE_SMTP_HOST, MUSE_SMTP_PORT (587 STARTTLS hoặc 465 TLS), MUSE_SMTP_USER, MUSE_SMTP_PASSWORD và tùy chọn MUSE_SMTP_FROM trên máy chủ. Không lưu giá trị vào Git hay chia sẻ trong chat.
- Dùng lại cấu hình SePay và ngân hàng của Gateway. Đơn có mã MSK và 14 ký tự hệ 16. Sau xác thực webhook, hệ thống kiểm tra tiền vào, đúng tài khoản, mã đơn và số tiền. Đối soát các giao dịch bất thường thủ công. Màn hình quản trị hiển thị tối đa 200 đơn gần nhất và tổng thu.
- Cài phụ thuộc theo requirements.txt trên môi trường dev. Nếu dùng EXE cần build lại. Studio cần build từ studio/infinite_canvas với pnpm build:cli. Nguồn mặc định https://htmediakey.click/api/skills/catalog. MUSE_SKILL_STORE_ENABLED=0 tắt kích hoạt trực tuyến trong Studio.
- Trước khi phát hành, thử tài khoản kiểm thử trên dev, gửi email thật, thử thanh toán có kiểm soát và đối soát hoàn tất. Không ghi nội dung OTP, key, thông tin phiên hoặc vé tải vào log. Không đóng gói licenses.json, .skill-receipts.json hoặc dữ liệu khách.

## Khách mua hàng

Đăng nhập qua mã email, tạo QR và thanh toán đúng nội dung. Khi xác nhận tiền, quyền được cấp vào thư viện. Khách chọn kích hoạt trên máy rồi cài. Đơn tự động không gửi thêm mã key dạng văn bản. Nếu bán thủ công, quản trị viên nhập email khách và mã Skill, cấp key sau khi xác nhận tiền, gửi riêng mã chỉ hiển thị một lần. Khi chuyển máy, quản trị viên gỡ liên kết trước khi khách kích hoạt lại.

Nhận diện máy hiện dựa vào tên máy, hệ điều hành và kiến trúc. Đây là giới hạn của bản dev vì hai máy có thể trùng thông tin. Đăng nhập lại sau khi khởi động lại Studio.
