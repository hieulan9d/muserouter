# Xác minh Muse V2 trên kênh web

## Mức xác nhận hiện tại

- Router có luồng kiểm tra định kỳ không gửi lệnh: mở ngữ cảnh Chromium
  riêng theo tài khoản và đọc các dấu hiệu đã lọc. Quản trị viên xem kết quả
  đã có ở Dashboard hoặc `GET /admin/accounts`; khách chỉ thấy trạng thái
  tổng hợp. Có ô nhập hoặc nhìn thấy một tùy chọn không có nghĩa là V2 tạo được.
- Trạng thái thấy model trên UI, chỉ thấy Auto, tạm lỗi, không hỗ trợ và đã
  xác minh được tách biệt. Trần dữ liệu của Router không phải hạn mức web.
  Không mở V2 qua trình duyệt bằng nhãn model, số giây hay bằng chứng Mock.
- Chưa có adapter Muse V2 thật đã được kiểm tra. Chưa quan sát màn hình đăng
  nhập bằng phương thức được hỗ trợ trong đợt này; không đổi cách truy cập
  để vượt chặn an toàn. Không dùng cookie xuất tay, sửa phiên đăng nhập,
  chuyển sang nhà cung cấp khác, gửi prompt kiểm tra hoặc tạo media.

## Chuẩn bị thử có ngân sách

Luồng quản trị nội bộ trong `drivers/browser/verification.py` chưa mở HTTP
hay CLI. Để nối vào một giao diện quản trị, cần adapter đã thẩm định và đăng
ký trong mã nguồn. Adapter phải xác định model khác Auto, thời lượng/tỷ lệ,
điều khiển tệp theo đúng thứ tự, mã xác nhận từng tệp, mã tác vụ, chủ thể
phiên và mã kết quả; phải phân biệt thay đổi giao diện và mất kết nối. Một
ảnh chụp đã ẩn dữ liệu riêng hỗ trợ khảo sát, nhưng không cung cấp biên nhận.

1. Lập đề xuất không gửi, cho **một tài khoản và một tổ hợp**, gồm model,
   thời lượng, tỷ lệ, loại/thứ tự/vai trò và SHA-256 của tệp thử. Chỉ dùng
   tài nguyên có quyền sử dụng. Chốt trước chi phí nếu biết. Đề xuất hết hạn
   sau 5 phút; chỉ khởi động kiểm tra với `MUSE2API_WARM_THREADS=0`.
2. Chỉ sau quyết định riêng của chủ dự án, dùng vé một lần, tối đa một job,
   không tự thử lại. Vé không tái dùng sau lỗi, mất phản hồi hay khởi động
   lại. Không thêm cờ bỏ qua xác minh vào API khách. Tác vụ sử dụng chính
   hàng đợi và lịch sử Router, không đổi tài khoản khi đang thử.
3. Trước gửi, kiểm tra lại phiên/đường kết nối, chủ thể và phiên bản UI.
   Đợi từng biên nhận đúng loại, thứ tự, vai trò và byte rồi lưu dấu vết
   trước lần gửi duy nhất. Nếu mất phản hồi, giữ tác vụ gốc. Không suy
   diễn “chưa tạo” từ việc thiếu kết quả.
4. Chỉ cấp khả năng khi có mã tác vụ/kết quả khớp, tệp thật giải mã đúng
   model/tỷ lệ/thời lượng và các biên nhận đã kiểm tra. Đầu ra lưu riêng,
   không đi qua đường tải ẩn danh cũ. Mỗi thử nghiệm chỉ chứng minh đúng
   bộ tệp đã thử (theo SHA-256) và tổ hợp của tài khoản đó; không giả định
   mọi tệp nhỏ hơn, codec khác hoặc vai trò khác đều dùng được.
5. Probe mới phải xác nhận cùng chủ thể, phiên và phiên bản điều khiển
   trước khi Router phân phối. Bằng chứng hết hạn, đổi phiên/đường kết nối,
   thay đổi UI hay khởi động lại không còn mở quyền. Các lần xem lại không
   sinh thêm video/ảnh; nếu phải thử lại thì cần phép thử được duyệt mới.

Kiểm thử ngoại tuyến: `.venv/Scripts/python.exe -m pytest tests/test_media_verification.py tests/test_browser_media_v2.py -q`.
Fixture dùng biên nhận giả, ảnh PNG tổng hợp, cửa sổ mô phỏng và lịch sử
tách biệt. Không xác nhận hỗ trợ model, hạn mức thật, giá, số lượt hay khả
năng đối soát một mã tác vụ trên Muse thật.
