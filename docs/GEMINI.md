# Gemini web

Chat, tạo ảnh và tạo video qua gemini.google.com bằng profile Brave đã đăng nhập, chạy cạnh driver chính của muse2api.

## Bật và thêm tài khoản

1. Đặt `MUSE2API_GEMINI_ENABLED=true` rồi khởi động lại muse2api.
2. Trang quản trị → Account Pool → **+ Đăng nhập Gemini**, đăng nhập Google trong cửa sổ Brave vừa mở, rồi bấm
   **Kiểm tra**. Tài khoản mới chỉ được dùng sau khi kiểm tra thành công. Hoặc qua API: `POST /admin/gemini/accounts` với `{"label": "Gemini 1"}`. Một cửa sổ Brave mở ra; tự đăng nhập Google
   trong đó, rồi gọi `POST /admin/gemini/accounts/{id}/check`. Để dùng profile có sẵn trong `data/gemini-profiles/<tên>`
   (hoặc thư mục `MUSE2API_GEMINI_PROFILES_DIR`), gửi `{"profile": "<tên>"}`.
3. Trang **API Keys**: cấp key mới hoặc bấm **Edit** rồi chọn **Cho phép dùng Gemini** (mặc định tắt; key chưa bật nhận lỗi 403).
   Key quản trị luôn dùng được, `MUSE2API_API_KEY` thì không. Dùng key đó gọi `/v1/chat/completions` hoặc `/v1/responses` với một trong các model:

| Model | Chế độ trên trang |
|---|---|
| `gemini-web` | Tự động |
| `gemini-web-fast` | Trợ giúp hằng ngày |
| `gemini-web-thinking` | Phân tích sâu hơn |

Có thể thu nhỏ cửa sổ Brave. Mất đăng nhập: `POST /admin/gemini/accounts/{id}/open`, đăng nhập lại, rồi
`POST /admin/gemini/accounts/{id}/check` (hai nút tương ứng trên thẻ tài khoản). Xoá tài khoản sẽ đóng cửa sổ nhưng không xoá thư mục profile (vẫn còn phiên đăng nhập).

## Tạo video

`POST /v1/videos` với model `gemini-video`, rồi hỏi `GET /v1/videos/{id}` tới khi `succeeded` (thường khoảng một phút).
Trên trang quản trị: Test API → Tạo Video → model **Gemini Video**.

- `size`: `16:9` (mặc định) hoặc `9:16`.
- `duration` (hoặc `seconds`): 1 đến 10. Gemini luôn tạo 10 giây; số nhỏ hơn thì prompt được thêm một câu dồn hành động
  vào những giây đầu, rồi server cắt đúng số giây đó (cần ffmpeg). Hạn mức vẫn tính như video 10 giây.
  Không gửi thì lấy theo prompt ("video dài 5 giây"), không có nữa thì để nguyên 10 giây.
- Ảnh tham chiếu: `image` hoặc `reference_images`, tối đa 10. Không nhận video và âm thanh tham chiếu.
- Video dùng nhiều hạn mức hơn chat và giữ tài khoản tới khi xong; yêu cầu khác của tài khoản đó xếp hàng.
- Đã gửi rồi thì không tự tạo lại. Lỗi sau khi gửi có kèm địa chỉ cuộc trò chuyện (khi biết) để xem kết quả.

## Tạo ảnh

`POST /v1/images/generations` với model `gemini-image` và `"async": true`, rồi hỏi `GET /v1/images/generations/{id}`.
Định dạng trả về và `Idempotency-Key` giống `muse-image`; mỗi ảnh có thêm `width`, `height`.

- `prompt`: bắt buộc. `n`: chỉ nhận 1.
- `aspect_ratio` (hoặc `size`): `9:16`, `16:9`, `1:1`, `4:3`, `3:4`, `21:9`. Driver chọn trong menu tỷ lệ nếu trang có menu đó,
  và luôn ghi tỷ lệ vào prompt. Gemini vẫn có thể trả tỷ lệ khác, nên xem `width`/`height`. Không gửi thì Gemini tự chọn.
- Ảnh tham chiếu: `image` (một hoặc một mảng) hoặc `reference_images`, tối đa 2. `POST /v1/images/edits` cũng dùng được.
- Ảnh tải ở cỡ gốc nếu được, nếu không thì lấy bản đang hiện trên trang. Dấu Gemini trên ảnh, nếu có, được giữ nguyên.
- Lỗi có `acceptance: "not_created"` là chắc chắn chưa có ảnh nào được tạo, gửi lại được. Gồm: bị từ chối ngay khi gọi, hỏng trước khi
  bấm gửi, hoặc hết hạn mức. Gửi lại sau khi tác vụ đã `failed` phải dùng `Idempotency-Key` mới; key cũ luôn trả lại tác vụ cũ.
- `media_submission_unknown`, `media_download_failed`: prompt đã gửi, có thể ảnh đã được tạo. Xem lịch sử Gemini trước khi tạo lại.
- `image_not_generated`: Gemini trả lời bằng chữ, thường là từ chối nội dung.
- Hết lượt tạo ảnh: tài khoản được ẩn khỏi việc tạo ảnh một giờ rồi thử lại, vẫn chat và tạo video. Mọi tài khoản đều hết
  thì trả 429 `upstream_quota_exhausted`.

Thử với tài khoản thật (tốn một lượt tạo ảnh), chạy trong PowerShell trên máy router. Đặt key có quyền Gemini vào
`$env:MUSEROUTER_API_KEY` và địa chỉ router vào `$env:MUSEROUTER_BASE_URL` (có `/v1`) trước:

```powershell
$h = @{ Authorization = "Bearer $env:MUSEROUTER_API_KEY"; "Idempotency-Key" = [guid]::NewGuid().ToString() }
$body = @{ model = "gemini-image"; prompt = "Một chú mèo cam ngồi trên ghế sofa, ảnh chụp"; aspect_ratio = "9:16"; async = $true } | ConvertTo-Json
$job = Invoke-RestMethod "$env:MUSEROUTER_BASE_URL/images/generations" -Method Post -Headers $h -ContentType "application/json; charset=utf-8" -Body ([Text.Encoding]::UTF8.GetBytes($body))
while ($job.status -in "queued", "running") { Start-Sleep 5; $job = Invoke-RestMethod "$env:MUSEROUTER_BASE_URL/images/generations/$($job.id)" -Headers $h }
$job | ConvertTo-Json -Depth 6
```

## Gọi từ app khác

Hướng dẫn và mã mẫu nằm ở phần **09 Gemini** của trang `/api-docs`: cách điền vào app tương thích OpenAI, mẫu Python cho chat
và tạo video, bảng tham số, mã lỗi. Cấp cho mỗi app một key riêng có
quyền Gemini để thu hồi được từng app. Các key dùng chung hạn mức tài khoản Gemini.

## Hết hạn mức và báo cáo lỗi

- Khi Gemini khóa công cụ video, tài khoản được **ẩn khỏi việc tạo video** nhưng vẫn chat. Khi dùng hết 100% thì ẩn cả chat.
- Giờ mở lại đọc từ `gemini.google.com/usage`. Tới giờ, server mở trang kiểm tra (không gửi tin nhắn) rồi mới dùng lại;
  còn khóa thì ẩn tiếp. Ngoài ra kiểm tra ít nhất 6 giờ một lần.
- Tài khoản đang dùng được đọc lại hạn mức tối đa 10 phút một lần, lúc rảnh.
- Mọi tài khoản đều hết lượt video: `POST /v1/videos` trả lỗi 429 `upstream_quota_exhausted` kèm giờ mở lại.
- Trang quản trị → **Báo cáo lỗi**: lỗi của từng tài khoản Gemini và Muse, việc nên làm, lúc ẩn và lúc mở lại.
  API: `GET /admin/errors?days=7`. Lưu 1000 dòng gần nhất trong `data/error-report.json`.

## Mức ưu tiên

Mỗi tài khoản có mức 1 (dùng trước) đến 5 (dự phòng), mặc định 3; chọn trên thẻ tài khoản ở Account Pool. Áp dụng cho chat,
ảnh và video. Mức thấp hơn chỉ được dùng khi mọi tài khoản mức cao hơn đang bận, hết hạn mức hoặc không dùng được; các tài khoản
cùng mức thay phiên nhau. API: `PATCH /admin/gemini/accounts/{id}` với `{"priority": 1}`.

## Thử một tài khoản

Trên thẻ tài khoản ở Account Pool: **Test chat** gửi một tin nhắn ngắn, **Test video 3s** tạo một video thật (tốn hạn mức
như video 10 giây). Cả hai chạy đúng tài khoản đó, không chuyển sang tài khoản khác. API:
`POST /admin/gemini/accounts/{id}/test-chat` và `/test-video`.

## Cách hoạt động

- Mỗi yêu cầu mở một tab và một cuộc trò chuyện mới; lịch sử nằm trong prompt. Các cuộc trò chuyện này
  hiện trong lịch sử Gemini của tài khoản.
- Mỗi tài khoản chạy một yêu cầu một lúc (`MUSE2API_GEMINI_MAX_TABS`), các yêu cầu khác xếp hàng.
- Trước khi gửi, driver đọc lại ô nhập và so với prompt. Đã gửi rồi thì không tự gửi lại.
- CAPTCHA hoặc mất đăng nhập: dừng và báo lỗi, người dùng tự xử lý.

## Giới hạn

- Tài khoản Gemini nằm riêng trong `data/gemini-accounts.json`, không vào nhóm tài khoản Muse, không dùng proxy.
- Bản cập nhật OTA có thể ghi đè các file đã nối Gemini; sau khi cập nhật cần kiểm tra lại.
- Selector nằm trong `drivers/gemini/page.py`, khảo sát ngày 2026-12-23 (phần ảnh: 2026-12-24, trên trang chưa đăng nhập). Google đổi giao diện thì sửa ở đó.
- Cổng DevTools chỉ nghe trên máy này nhưng không có mật khẩu: chương trình khác trên máy có thể
  điều khiển phiên đã đăng nhập khi cửa sổ đang mở.
- Tự động hoá trang web có thể vi phạm điều khoản của Google; nên dùng tài khoản phụ.
