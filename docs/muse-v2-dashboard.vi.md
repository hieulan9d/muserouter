# MuseRouter · Dashboard và Test API V2

Phạm vi: giao diện cục bộ tại `/dashboard#accounts` và `/dashboard#chat`.
Đây là hướng dẫn thao tác và kiểm thử ngoại tuyến. Không phải xác nhận rằng
một gói Muse cụ thể đã mở Image 2 hoặc Video 2.

## Nhận biết khả năng

- Thẻ **Account Pool** tách tình trạng đăng nhập khỏi năng lực V2. “Cần hoàn
  tất hồ sơ Muse” khác “Cần đăng nhập lại”, kể cả khi tài khoản từng lỗi 401.
  Không đổi cookie để xử lý một bước hồ sơ.
- Ảnh V2 và Video V2 có nguồn bằng chứng và thời gian kiểm tra riêng.
  “Chưa thử”, “Chỉ thấy Auto”, “Đã thấy trên giao diện”, “Không hỗ trợ” và
  “Tạm lỗi” không cấp quyền tạo. Thấy ô nhập, nút đính kèm, lựa chọn 30 giây
  hoặc model trong danh mục không phải bằng chứng tác vụ đã chạy.
- Chỉ cho gửi thật khi danh mục `GET /v1/models` có đúng một model đã xác
  minh và một tài khoản đang hoạt động trong `GET /admin/accounts` có
  `readiness.media_capabilities[model]` xác nhận **cùng một tổ hợp**.
  So khớp thời lượng, tỉ lệ, số tệp, thứ tự, loại, vai trò, MIME, giới hạn
  byte và thời lượng từng tệp. Ở chế độ Theo prompt, trình duyệt chỉ kiểm tra
  hình dạng tệp trước; Router kiểm tra đúng thời lượng hiểu từ prompt hoặc
  auto với cùng một tài khoản ở preflight và khi phân phối. Không ghép khả
  năng của hai tài khoản. Nếu bản chạy chưa có bộ kết nối Muse web V2, phiên
  cũ sẵn sàng không làm V2 mở. Dashboard không tạo hoặc tự cấp bằng chứng.
- **Kiểm tra khả năng** kiểm tra đúng tổ hợp V2 trên Router, gồm byte MIME/SHA khi có tệp, không tạo tác vụ hay yêu cầu tạo nội dung. Với model cũ, nút chỉ đọc trạng thái.
  Việc bấm nút thử tạo video 3 giây riêng ở thẻ tài khoản là tác vụ có thể
  tốn hạn mức, không dùng nó để kiểm tra sức khỏe phiên.

## Soạn mẫu và gửi

1. Ở **Test API**, chọn **Tạo Ảnh** hoặc **Tạo Video**. Bản cũ vẫn dùng
   `muse-image` (tối đa bốn ảnh) hoặc `muse-video` (một ảnh đầu khung).
   Chọn rõ `muse-image-2.0` hoặc `muse-video-2.0` để dùng V2.
2. Có thể soạn dự thảo V2 khi chưa có tài khoản đủ điều kiện. Lúc đó nút gửi
   bị khóa và có lý do. **Theo prompt** là mặc định: JSON không có
   `duration` hay `seconds`. Gõ “Tạo video dài 30 giây, quay cận một chiếc đèn”;
   Router hiển thị “Đã nhận 30 giây từ prompt”. Nếu không nêu, kết quả kiểm tra
   là “Muse tự chọn thời lượng”; Router không chèn số giây. **Nâng cao · chọn
   số giây** cho phép gửi giá trị trực tiếp. V2 chỉ nhận số giây nguyên 4–30;
   thời lượng prompt và giá trị chọn phải khớp. Bản cũ vẫn giữ hành vi Router
   cũ, không phân tích prompt theo quy tắc V2. Sáu tỉ lệ dự thảo của V2:
   9:16, 16:9, 1:1, 4:3, 3:4, 21:9. Đây là giới hạn hợp đồng Router;
   không phải cam kết của web, tài khoản hay API Meta.
3. Kéo thả, chọn tệp hoặc dán ảnh. Xem trước, gán nhãn (không nhập đường
   dẫn), chọn vai trò, dùng ↑/↓ để sắp thứ tự, **Gỡ** để loại tệp. Khi chuyển
   chế độ, tệp không phù hợp vẫn hiện và chặn gửi, không tự bỏ hay thay thế.
   Chọn lại model khôi phục tỉ lệ/thời lượng đang soạn cho model đó trong tab;
   tệp và prompt không bị xóa nếu kiểm tra thất bại.
   Mỗi đợt thêm tệp được nhận toàn bộ hoặc từ chối toàn bộ khi vượt trần.
4. Trần V2: 10 ảnh, 5 clip và 5 âm thanh, **không mặc định nhận đồng thời
   20 tệp**. Khung đầu phải đứng đầu. Khung đầu, khung cuối và clip trước
   mỗi vai trò chỉ được dùng một lần. Clip trước tính vào số video.
   Âm thanh chỉ là tham chiếu, không cam kết giữ nguyên bản gốc hoặc đồng bộ
   khẩu hình. Chỉ dùng giọng được phép. Ảnh V2 không nhận clip/âm thanh.
   Trần dung lượng: ảnh 20 MiB, video 50 MiB, âm thanh 20 MiB, tổng 100 MiB;
   tối đa 60 giây mỗi tệp âm thanh/video, 120 giây mỗi loại. Router kiểm tra
   nội dung thật, định dạng, thời lượng và mã băm trùng trước khi gửi.
5. **Mẫu API** hiển thị cấu trúc với ô thay thế, không chép khóa, prompt,
   nhãn hay tệp thật. Có thể sao chép cURL hoặc xem OpenAPI. Dashboard gọi preflight chính xác trước khi hiển thị xác nhận V2, rồi mới nộp lệnh nếu người dùng đồng ý.
   Driver mô phỏng có nhãn riêng và trần 10 tệp tổng; không dùng kết quả
   mô phỏng làm bằng chứng cho tài khoản thật.

Ví dụ cấu trúc yêu cầu dưới đây, không phải lệnh đã chạy. Thay phần trong
`<…>` bằng giá trị riêng; giữ nguyên mã tác vụ khi đối soát.

```http
POST /v1/videos
Authorization: Bearer <API_KEY>
Idempotency-Key: <UNIQUE_JOB_ID>
Content-Type: application/json

{
  "model": "muse-video-2.0",
  "prompt": "Tạo video dài 30 giây, giữ nguyên trang phục và bối cảnh",
  "size": "16:9",
  "reference_images": [{"source": "<IMAGE_DATA_URL>", "role": "first_frame", "order": 0}],
  "previous_video": {"source": "<VIDEO_DATA_URL>", "role": "previous_video", "order": 1},
  "reference_audios": [{"source": "<AUDIO_DATA_URL>", "role": "voice", "order": 2}]
}
```

## Khi mất phản hồi

Dashboard ghi một mã lệnh ngẫu nhiên vào `sessionStorage` **trước** khi POST.
Mỗi tab giữ được một lệnh tạo media chưa rõ kết quả, không lưu tệp, prompt,
tên hoặc khóa xác thực trong bản ghi này. Với video V2 giữ thời lượng Router
đã hiểu và nguồn của nó để so biên nhận; auto giữ `duration: null`.
Mất phản hồi thì tra
`GET /v1/videos/by-key/current` hoặc `GET /v1/images/generations/by-key/current`
với mã gốc và đúng quyền truy cập, không tự POST lần nữa. Tác vụ đã có ID được
theo dõi bằng GET. Không tìm thấy không có nghĩa là Muse chưa nhận lệnh.

Trong tab đó, tải lại trang rồi chọn **Đối soát lại** nếu cần. **Dừng theo dõi**
chỉ bỏ dấu theo dõi cục bộ sau khi xác nhận, không hủy tác vụ, không chứng minh
an toàn để tạo lại. Đóng hẳn tab có thể làm mất mã cục bộ; kiểm tra **Lịch sử
Task** trước mọi quyết định. Lịch sử và đối soát phía Router riêng biệt với
bản ghi của tab. Kết quả sai thời lượng hoặc thiếu xác nhận không được tự tạo lại. V2 mới tải qua `GET /v1/jobs/{id}/result` dùng key đã tạo, so dung lượng và SHA-256 trước khi xem. Nếu dùng HTTP không phải localhost, mở Dashboard qua HTTPS để trình duyệt cho xác minh SHA-256. Các job của khách khác phải tải bằng key của khách đó; xem [hợp đồng API](muse-v2-api.vi.md).

## Kiểm thử không dùng tài khoản

Chạy từ thư mục gốc:

```powershell
node tests/test_dashboard_health.cjs
node tests/test_dashboard_v2.cjs
.venv/Scripts/python.exe tests/dashboard_v2_browser.py
```

Bài thứ ba là kiểm thử tích hợp tùy chọn, cần Playwright, Chromium, FFmpeg và
ffprobe đã cài. Dùng tiến trình trình duyệt tạm, không kết nối mạng, chặn mọi
yêu cầu và chuyển nội bộ đến FastAPI TestClient + MockDriver; không đọc thư
mục tài khoản thật. Bao gồm 375/768/1280 px, bằng chứng phiên mô phỏng, 401,
ảnh/video cũ, ảnh V2, video tổng hợp 30 giây lấy số từ prompt kèm ba tệp,
mode auto và từ chối số giây xung đột, mất phản hồi POST, đối soát GET không
gửi trùng. Không chứng minh chất lượng tạo sinh, hạn mức hoặc giá Muse.
