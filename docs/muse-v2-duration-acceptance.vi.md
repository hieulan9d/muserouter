# MuseRouter: thời lượng video theo prompt

## Kết quả

- Dashboard Test API mặc định **Theo prompt**. Không gửi `duration` hay `seconds` ở chế độ này. Mục Nâng cao vẫn cho chọn số giây. Giữ nguyên prompt, nội dung tệp tham chiếu, thứ tự và vai trò. Không suy ra file audio từ lời nhắc.
- API V2 dùng cùng bộ đọc cho preflight và tạo video. Nguồn có thể là `prompt`, `api`, `both` hoặc `auto`. Auto không đặt số giây cho Muse. Không lấy độ dài âm thanh, đoạn/cảnh, tốc độ khung hình hay tỷ lệ khung hình làm tổng thời lượng. Xung đột, nhiều lựa chọn hoặc số ngoài 4–30 giây báo 422 trước khi tạo.
- Kết quả lưu thời lượng yêu cầu và thời lượng đo riêng. Nếu có yêu cầu cụ thể, chấp nhận sai số tối đa 0,25 s. Tệp sai lệch/hỏng được giữ riêng để đối soát; không lặp lệnh. Cùng khóa tác vụ gốc lấy lại biên nhận cũ, kể cả sau khởi động lại. Luồng và cách dùng API legacy được giữ.
- Driver V2 kiểm tra chế độ thời lượng và prompt trước và sau khi gắn tệp; không diễn giải chế độ Auto thành 5/10 giây. Chỉ chuyển kết quả sau khi khớp mã tác vụ, mã kết quả và phiên với biên nhận. Không có bộ nối Muse.ai V2 đã xác minh được đăng ký.
- Hướng dẫn ngoài: `docs/muse-v2-api.vi.md`, `docs/muse-v2-openapi.json`, ví dụ trong `examples/muse-v2`. Bộ R3 có 15 tệp; SHA-256 `afccff113a98d76cdf538938de923644bcdaba544ef0aecfc5e63f9072817105`.

## JSON

Yêu cầu tối thiểu cho cả preflight và video V2:

```json
{"model":"muse-video-2.0","prompt":"Tạo video dài 30 giây, một cô gái giới thiệu sản phẩm."}
```

Bản rút gọn của JSON thu từ Chromium thử nghiệm (nguồn tệp thay bằng dấu giữ chỗ; ký tự xuống dòng được biểu diễn dưới dạng JSON):

```json
{"model":"muse-video-2.0","prompt":"  Tạo video dài 30 giây, quay cận một chiếc đèn thử.\nGiữ nguyên các tệp mẫu.  ","size":"16:9","reference_images":[{"source":"<IMAGE_DATA_URL>","role":"first_frame","order":0}],"previous_video":{"source":"<VIDEO_DATA_URL>","role":"previous_video","order":1},"reference_audios":[{"source":"<AUDIO_DATA_URL>","role":"voice","order":2}]}
```

Không phát hành khóa hoặc nội dung tệp. Ứng dụng ngoài gửi API key qua Authorization và dùng Idempotency-Key riêng cho mỗi thao tác.

## Kiểm thử cục bộ

- Chạy `scripts/test_muse_v2_offline.ps1 -RouterOnly` trên bản mã cuối: **751 bài pytest đạt**, 0 lỗi/0 bỏ qua, 77,40 s cho pytest. Dashboard Health, Dashboard V2, OpenAPI khớp và `git diff --check` đều đạt.

- Chromium cô lập + Router ASGI mô phỏng: nhập prompt có 30 giây, cả preflight và POST giữ đúng prompt và 3 tệp; ffprobe đo tệp tổng hợp 30,000 s; mất phản hồi vẫn đúng 1 POST tạo và lấy lại qua khóa gốc. Có ca Auto, xung đột chọn tay 10 giây với prompt 30 giây, ảnh cũ và V2, video cũ.
- Client Python/Node/cURL chạy qua HTTP của Router cô lập. Mẫu Auto không yêu cầu số giây, tệp mô phỏng thực đo 7,000 s. Kiểm tra lỗi mất phản hồi, khởi động lại, lịch sử khóa cũ, và tải tệp có kiểm SHA-256.
- Kiểm tra với video tổng hợp: yêu cầu 30 s, thực đo 10 s bị từ chối; đúng 30 s đạt. Đúng biên 0,25 s đạt; quá biên bị từ chối. Đây là kết quả của môi trường thử, không phải sản phẩm do Muse tạo.

## Chưa xác minh / chưa triển khai

0 lệnh tạo Muse thật, không thử có phí. Ảnh chụp Muse.ai cho thấy tác vụ 30 giây hoàn thành nhưng không cho thấy model tạo thật hay biên nhận đủ để bộ nối đối soát. Chưa bật Video 2 hoặc Image 2 cho khách và chưa công bố hỗ trợ video 30 s trên web đang chạy. Giữ phiên, luồng cũ và tác vụ cũ; không khởi động lại, không deploy, không push Git. Cần bộ nối Muse web được kiểm tra có bằng chứng model và biên nhận, sau đó mới chạy thử thật trong ngân sách được duyệt.

## Tệp thay đổi trong đợt này

- Router: `src/muse2api/core/video_duration.py`; `api/schemas.py`, `api/media_v2.py`, `api/routes/{media_preflight,models,videos}.py`; `accounts/{media,pool}.py`; `drivers/{base,mock}.py`, `drivers/browser/{media_v2,verification}.py`; `services/media_output.py`; `web/dashboard.html` (các đường dẫn sau dấu chấm phẩy tương đối với `src/muse2api`).
- Kiểm thử: `dashboard_v2_browser.py`, `muse_v2_clients_integration.py`, `test_browser_media_v2.py`, `test_dashboard_v2.cjs`, `test_media_v2_contract.py`, `test_media_verification.py`, `test_v2_output_duration.py`, `test_video_duration_intent.py` trong `tests`.
- Tài liệu: `docs/muse-v2-{api.vi,dashboard.vi}.md`, `docs/muse-v2-openapi.json` và báo cáo này. Mẫu: `examples/muse-v2/{browser-backend.mjs,client.mjs,client.py,curl-client.ps1,MuseRouter-V2.postman_collection.json,payloads/{auto-duration-video,prompt-duration-video}.json}`.
