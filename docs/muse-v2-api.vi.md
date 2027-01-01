# MuseRouter V2 cho ứng dụng bên ngoài

Đích là **MuseRouter**, không cần MuseStudio, cookie Muse hay quyền truy cập vào máy chủ. [Đặc tả OpenAPI cho khách](muse-v2-openapi.json) sinh từ Router; khi quản trị viên mở tài liệu, bản đang phục vụ có `/docs` và `/openapi.json`. Tái xuất bản tệp từ mã nguồn bằng `.venv/Scripts/python.exe scripts/export_muse_v2_openapi.py`. [Bộ mẫu độc lập](../examples/muse-v2/) không import Router hoặc Studio.

Các tính năng dưới đây là hợp đồng của bản mã nguồn, không xác nhận rằng kênh Muse web hay bản Router đang cài đã hỗ trợ. Chỉ phân phối khi xác minh **đúng tổ hợp**; không tự hạ V2 về V1.

## Kết nối

- Mặc định tại máy cài Router: `http://127.0.0.1:18610/v1`. Máy khác dùng URL HTTPS do quản trị cung cấp, có thể có tiền tố như `https://router.example.invalid/gateway/v1`.
- Gửi `Authorization: Bearer <ROUTER_API_KEY>` trong header. Chỉ dùng key khách hàng; không để key trong URL, frontend, báo cáo hoặc collection đã chia sẻ. Với web, backend giữ key và kiểm tra người dùng, phân quyền/quota trước khi gọi Router. Mẫu [browser-backend.mjs](../examples/muse-v2/browser-backend.mjs) chỉ chạy loopback, có GET model và preflight, không có route tạo hoặc proxy tùy ý.
- Không gửi khóa Router đến host tệp và không theo redirect khi gọi API có xác thực. Với V2, tự ghép đường tải từ Base URL đã cấu hình + `/jobs/{id}/result` thay vì dùng URL tùy ý trong phản hồi. Các đường dưới đây có `/v1` ở đầu; khi Base URL đã có `/v1` chỉ thêm phần sau nó.

| HTTP | Tác dụng |
|---|---|
| GET `/v1/models` | Model, khả năng chung, trần kỹ thuật. Không quyết định một tổ hợp cụ thể. |
| GET `/v1/availability?kind=chat\|image\|video` | Sức khỏe pool theo loại; không phải xác minh V2. |
| POST `/v1/media/preflight` | Đối chiếu chính xác, không tạo job, không yêu cầu `Idempotency-Key`. |
| POST `/v1/files`, GET/DELETE `/v1/files/{id}` | Upload, đọc metadata, xóa tham chiếu của cùng key. |
| POST `/v1/images/generations`, POST `/v1/images/edits` | Tạo ảnh JSON; chỉnh/phối ảnh multipart. |
| POST `/v1/videos` | Tạo hoặc nối video JSON. |
| GET `/v1/images/generations/{id}`, GET `/v1/videos/{id}` | Tình trạng job ảnh/video. |
| GET `/v1/images/generations/by-key/current`, GET `/v1/videos/by-key/current` | Tra bằng `Idempotency-Key` và key API gốc; không tạo lại. |
| GET `/v1/jobs/{id}/result` | Tải đầu ra V2 với key API gốc, từng byte có biên nhận. |

## Tương thích và giới hạn

| Model | Hợp đồng |
|---|---|
| `muse-chat` | Luồng chat và alias hiện có không đổi. |
| `muse-image`, `muse-video` | Hành vi/alias cũ; ảnh tối đa bốn tham chiếu; video giữ trường ảnh đầu và hợp đồng thời lượng cũ. |
| `muse-image-2.0` | Ảnh mặc định một đầu ra, chỉ tham chiếu ảnh; chưa mở nền trong suốt. `async:true` để nhận mã job ngay. |
| `muse-video-2.0` | Chỉ định số giây nguyên 4–30 qua prompt hoặc API; nếu không chỉ định, để Muse chọn; 1:1, 9:16, 16:9, 3:4, 4:3, 21:9 là tỷ lệ trong hợp đồng. Chỉ những tổ hợp đã xác minh mới chạy thật. |

Route chat/image và cấu trúc lỗi quen thuộc `error.{message,type,code}` là phần tương thích OpenAI; video, preflight, job ảnh bất đồng bộ, files theo phạm vi key, bảo toàn model và receipt là mở rộng Router. Không cam kết tương thích toàn bộ OpenAI SDK. Chuyển từ bản cũ: giữ model cũ mặc định, thêm chế độ V2 có kiểm tra preflight và journal, đổi tải V2 sang route có xác thực; không di chuyển dữ liệu hay mở quyền cho ảnh/video cũ.

- Dùng `reference_images`, `reference_videos`, `reference_audios`, `previous_video`. Mỗi tệp có `{file_id, name, role, order}` **hoặc** `{source, name, role, order}`, không trộn hai khóa trong một mục. Thứ tự toàn cục từ 0, có `order` ở tất cả hoặc không tệp nào. Thứ tự mặc định ảnh → video → audio → clip trước. `first_frame` phải đứng đầu; trường cũ `image`/`input_reference` của video đặt trước và không tham gia dãy người dùng nhập. `previous_video` chiếm một vị trí trong nhóm video.
- Vai trò ảnh: `reference`, `character`, `wardrobe`, `environment`, `prop`, `style`; với video thêm ảnh `first_frame`/`last_frame`. Vai trò clip: `reference`, `motion`, `performance`, `style`, và `previous_video` ở trường riêng. Vai trò âm thanh: `reference`, `voice`, `dialogue`, `music`, `sfx`. Các vai trò mô tả ràng buộc nội bộ và ý định, không bảo đảm Muse có điều khiển riêng cho từng vai trò.
- Nhãn gợi được bằng `@Tên` là định danh tối đa 64 ký tự, bắt đầu bằng chữ hoặc gạch dưới rồi chữ/số/gạch dưới/gạch ngang; không trùng sau NFC và so sánh không phân biệt hoa thường. `@Tên` thiếu tệp bị từ chối. Router xác thực liên kết prompt–tệp, không cam kết cú pháp là lệnh gốc của Muse.
- Trần theo kiểu: 10 ảnh, 5 video, 5 audio, **không mặc định cộng thành 20**. Mock tối đa 10 tổng. PNG/JPEG/WebP tĩnh tối đa 20 MiB; MP4/MOV/WebM tối đa 50 MiB; WAV/MP3/M4A/WebM audio/Ogg tối đa 20 MiB. Tổng đã giải mã 100 MiB; JSON tối đa 140 MiB. Một tệp âm thanh/video tối đa 60 giây và mỗi nhóm tối đa 120 giây. Kênh thực có thể nhỏ hơn. Router xác thực bytes, MIME thực, kích thước, giải mã/codec và thời lượng.
- Âm thanh đây là **tham chiếu**. Không mặc định ghép nguyên lời thoại, nhạc/SFX hoặc tạo khẩu hình đúng. Ghép nguyên tệp là hậu kỳ riêng. Không báo đếm tín dụng nếu dịch vụ không cung cấp.

## Thời lượng video từ prompt

Tạo video V2 chỉ cần hai trường. Để lấy kết quả kiểm tra trước, gửi **cùng JSON** đến `POST /v1/media/preflight`, không tạo job. Chỉ gửi tới `POST /v1/videos` với khóa chống trùng sau khi tổ hợp đã xác minh và được duyệt chi phí.

~~~json
{
  "model": "muse-video-2.0",
  "prompt": "Tạo video dài 30 giây, một cô gái giới thiệu sản phẩm."
}
~~~

| Cách yêu cầu | `requested_duration` | `duration_source` |
|---|---:|---|
| `Tạo video dài 30 giây`, `Tạo video 15s` hoặc `Create a 20-second video`, không dùng trường số | 30, 15 hoặc 20 | `prompt` |
| Không nêu số giây toàn video trong prompt, gửi `duration:15` hoặc `seconds:15` | 15 | `api` |
| Prompt chỉ định 20 giây, trường API cũng là 20 | 20 | `both` |
| Không nêu tổng thời lượng, bỏ cả hai trường | `null` | `auto` |

Router không sửa prompt gốc, không tự chèn 5/10 giây trong luồng V2 và không lấy độ dài audio, đoạn/cảnh riêng, FPS hay tỉ lệ làm tổng thời lượng. Ví dụ “Video 30 giây, 5s đầu cận mặt” vẫn yêu cầu 30 giây; “3 cảnh mỗi cảnh 5s, dùng audio 10s, 30 fps, 9:16” không yêu cầu tổng thời lượng. Với `auto`, yêu cầu giữ `null` và mẫu đo của tệp mới là thời lượng thực. Nếu kênh chưa xác minh chế độ tự chọn, không áp tùy chọn sẵn có ở kênh đó để thay cho Auto.

Khi hai nguồn mâu thuẫn, prompt nêu nhiều lựa chọn cho toàn video hoặc số giây không phải số nguyên từ 4 đến 30, Router trả **422** trước khi gửi (xem bảng lỗi). Không tự bỏ trường để vượt lỗi. Hành vi cũ của `muse-video` không đổi. Phía client tích hợp cũ vẫn có thể truyền `duration` hoặc `seconds` khi khớp prompt.

`POST /v1/media/preflight` trả `duration` (tên cũ) và `requested_duration` (cùng giá trị, có thể `null`), cùng `duration_source`. Lưu cách Router hiểu cùng khóa gốc; không tự diễn giải lại sau khi mất phản hồi. Tác vụ video V2 có `requested_duration`, `duration_source`, `actual_duration` (chưa đo là `null`). `result.duration` là số thực đo cũ, đồng thời có `result.actual_duration`, `result.requested_duration` và `result.duration_source`.

## Nguồn tệp và preflight

1. Ưu tiên `POST /files` dạng multipart, `kind=image|video|audio` và đúng một trường `file`. Lưu `id, sha256, kind, mime, size, width, height, duration, audio, expires_at`. Tệp được giữ **24 giờ**, tối đa 32 tệp/256 MiB theo key, 256 tệp/2 GiB toàn kho. Tối đa hai upload đang xử lý, thân multipart 51 MiB. GET trả metadata, không trả byte; key khác, tệp hết hạn hoặc không tồn tại cùng báo 404. Xóa chỉ bỏ nguồn dùng lại; job đã nhận có ảnh chụp đầu vào riêng.
2. JSON còn nhận URL HTTPS và data URL. Không nhận đường dẫn tệp máy chủ. Preflight không tải URL mạng hoặc suy ra MIME từ đuôi. URL từ xa hoặc `describe_only:true` với data URL chưa kiểm tra có `state:unknown`/`reference_metadata_unverified`; dùng upload hoặc inline thực để xác minh byte. Không thay đổi DNS, cookie hay phiên để tìm đường bypass.
3. Gửi cùng nội dung tạo tới `POST /media/preflight`. Phản hồi có `available`, `state`, `verification`, `reason`, `warnings`, `checked_at`, `limits`, `references`, và có thể có `retry_after_seconds`/`evidence_checked_at`. Các trần không phải giấy phép. Chỉ tạo thật nếu `available:true` và `verification:verified`. `mock` chỉ chạy máy thử được chủ động chọn.
4. Ảnh chỉnh multipart gửi ảnh cục bộ qua `image` hoặc `image[]`, `prompt`, `model`, và tùy chọn `async=true`. Thứ tự phần multipart là thứ tự tham chiếu; các trường lặp `name`/`role` khớp từng tệp hoặc bỏ hẳn trường đó. Để tái sử dụng tệp đã upload, dùng JSON tạo ảnh với prompt chỉnh sửa và `file_id`. Để preflight cho multipart ảnh, gửi các byte/vai trò tương ứng trong JSON preflight.

## Tạo, đối soát, tải

- Trước POST V2 lưu lại mã thao tác duy nhất, endpoint/model và liên kết với key API gốc. `Idempotency-Key` bắt buộc, 1–200 ký tự ASCII in được, không có khoảng trắng. Cùng khách, khóa và nội dung là cùng job; nội dung khác cùng khóa nhận 409. Một key API mới không mở được job của key cũ.
- Khi mất phản hồi, dùng **GET by-key/current** với khóa gốc, sau đó GET theo mã job. Không biến 404, lỗi mạng, chưa biết trạng thái, task chờ đối soát hay lịch sử bị dọn thành cớ gửi lại. V2 giữ dấu khóa cũ để chặn tái gửi khi lịch sử đã dọn; thời gian giữ bản ghi đầy đủ phụ thuộc chính sách Router. Bảo toàn thư mục dữ liệu khi nâng cấp hoặc khôi phục; khôi phục dữ liệu thiếu không chứng minh Muse chưa nhận. Không tự cấp UUID mới.
- Đọc `status` (`queued`, `running`, `succeeded`, `failed`, `cancelled`), `acceptance`, `retryable`, `poll_after_seconds`, và các trường bằng chứng. Nếu job hiện `execution.state:paused_unknown`, ngừng tạo thêm và tra lại sau. Không dùng tiến độ để suy số credit. Kiểm tra `requested_model`, `actual_model`, `verification`, rồi so số lượng/thứ tự/vai trò/SHA của `reference_receipts` với tệp thực tế.
- Chỉ nhận đầu ra đạt. Video được giải mã/đo. Với số giây yêu cầu cụ thể, lệch quá **0,25 giây** là lỗi, không tự sinh lại. Với Auto, chỉ báo thời lượng đo thực, không so với 10 giây hoặc bất kỳ số mặc định nào. Đọc MIME/dung lượng/SHA từ `output_check`, tải `GET /jobs/{id}/result` với key gốc, so `X-Muse-SHA256` và `Content-Length` với receipt, và băm trực tiếp byte đã tải. `X-Muse-Artifact-State: verified` nghĩa là tệp đã qua kiểm tra kỹ thuật, không biến một job `mock` thành kết quả Muse thật.
- Đầu ra mặc định giữ 14 ngày, có `output_check.expires_at` khi bật hạn; quá hạn hoặc sai key không có tệp. Không dùng route công khai `/v1/media` cho đầu ra V2 mới. Link cũ trước nâng cấp không tự thu hồi. `?original=true` chỉ để tải bản bị loại, dưới dạng attachment `application/octet-stream` với `retained_original`; không chấp nhận là đầu ra đạt.
- Đừng trông vào một số đồng thời cố định: mỗi tài khoản, từng loại job, tab và tài nguyên có cấu hình/bằng chứng riêng. Giãn lần hỏi theo chỉ dẫn của Router; gặp `Retry-After` ưu tiên mốc đó. Điều này không cấp quyền tự phát POST mới.

## Lỗi máy đọc được (nhóm thường gặp)

| HTTP hoặc trạng thái | Mã/lý do | Xử lý phía client |
|---|---|---|
| 400/422 | `invalid_request`, `invalid_reference`, `invalid_reference_name`, `reference_limit`, `duplicate_reference`, `duplicate_reference_name`, `unknown_reference_name` | Sửa khai báo, đuôi/byte hoặc vai trò; chưa coi là tác vụ hoàn thành. |
| 422 thời lượng | `duration_conflict`, `duration_ambiguous`, `duration_out_of_range` | Đọc lỗi, chọn một tổng thời lượng nguyên 4–30 giây. Để dùng Auto, bỏ cả hai trường và xóa phần chỉ định tổng thời lượng khỏi prompt. Việc bị từ chối trước khi gửi không tạo job. |
| 401/403 | `invalid_api_key`, `license_required` | Kiểm tra key/quyền Router, không đăng nhập hộ vào Muse. |
| 404 | `file_not_found`, `result_not_found`, `not_found` | Kiểm tra key gốc, mã, thời hạn; không suy ra chưa gửi với by-key. |
| 409 | `idempotency_conflict`, `idempotency_retired`, `result_not_ready` | Giữ khóa; xem đối soát/hạn; không tự tạo mới. |
| 413/415 | `media_body_too_large` hoặc dữ liệu không được hỗ trợ | Giảm dung lượng, kiểm tra định dạng với preflight. |
| 429 | `upstream_quota_exhausted`, `file_storage_limit` | Giãn nhịp hoặc đợi hạn mức. Đang tạo mà mất trạng thái thì tra lại. |
| 503 / preflight chưa sẵn sàng | `queue_full`, `account_unavailable`, `media_model_unverified`, `media_combination_unsupported`, `media_pool_unavailable`; lý do preflight `model_unverified`, `combination_unsupported`, `reference_metadata_unverified` | Phân biệt chưa kiểm tra tệp, tổ hợp, phiên và dịch vụ; xem `reason`/`error.category`. |
| Tác vụ lỗi/chờ | `upstream_auth_failed`, `media_submission_unknown`, `interrupted` | Phiên Muse lỗi khác 401 của key khách; giữ journal và đối soát trước. |
| Tác vụ lỗi đầu ra | `output_duration_mismatch`, `output_model_mismatch`, `output_invalid`, `reference_receipt_mismatch` | Không nhận đầu ra, không tự yêu cầu tạo lại. |

### Muse từ chối hoặc báo lỗi: nên báo gì cho khách

Khi tác vụ `failed`, đọc `error.code`. `error.muse_message` (tối đa 300 ký tự, một dòng, chỉ có khi Muse đã trả lời) là nguyên văn lời Muse; nên hiện kèm để khách biết lý do thật. `error.providerCode` là mã chi tiết, ví dụ `weekly_limit`. Các trường này cũng có ở `GET /v1/videos/{id}` và `GET /v1/images/generations/{id}` của model cũ.

| `error.code` | Nghĩa | Nên hiện cho khách |
|---|---|---|
| `upstream_quota_exhausted` | Tài khoản Muse hết hạn mức. Router đã thử tài khoản khác nếu còn. | "Hệ thống tạm hết lượt tạo, vui lòng thử lại sau." Không phải lỗi của khách. |
| `upstream_overloaded` | Muse đang quá tải. Tài khoản vẫn dùng được. | "Muse đang quá tải, vui lòng thử lại sau ít phút." |
| `content_refused` | Muse từ chối nội dung. | "Nội dung không được chấp nhận, hãy sửa mô tả hoặc ảnh." Gửi lại y nguyên sẽ lại bị từ chối. |
| `missing_reference` | Yêu cầu cần ảnh mẫu nhưng không gửi kèm ảnh nào. | "Hãy đính kèm ảnh tham chiếu." |
| `video_not_generated`, `image_not_generated` | Muse báo tạo thất bại, hoặc không đọc được ảnh đã gửi kèm. | "Tạo không thành công" kèm `muse_message`. |
| `video_outcome_unknown`, `media_submission_unknown` | Chưa rõ Muse đã tạo hay chưa. | "Đang kiểm tra kết quả." **Không tự gửi lại**, tránh tạo trùng và mất phí hai lần. |

`error.acceptance` là `not_created` khi lời Muse cho biết chắc chắn chưa tạo gì; chỉ khi đó mới nên cho khách bấm tạo lại.

## Chạy bộ mẫu

Trong thư mục chứa bộ mẫu:

```powershell
$env:MUSE_ROUTER_BASE_URL='http://127.0.0.1:18610/v1'
# Nạp MUSE_ROUTER_API_KEY từ kho bí mật vào môi trường riêng của tiến trình.
python client.py
node client.mjs
./curl-client.ps1
python client.py --preflight payloads/image.json
node client.mjs --preflight payloads/prompt-duration-video.json
node client.mjs --preflight payloads/auto-duration-video.json
```

Các lệnh trên không tạo job. Sau khi được duyệt chi phí và preflight đạt, chọn **một** phía dưới, không chạy cả hai cho cùng một việc. Giữ journal riêng cho mỗi thao tác.

```powershell
python client.py --submit payloads/image.json --journal lamp.json
python client.py --resume --journal lamp.json --out lamp.png
# Hoặc, một thao tác video khác đã được duyệt:
node client.mjs --submit payloads/prompt-duration-video.json --journal motion.json
node client.mjs --resume --journal motion.json --out motion.mp4
```

Các mẫu video `prompt-duration-video.json` và `auto-duration-video.json` không có trường thời lượng, còn `image-to-video.json` minh họa trường cũ. Dùng Router mới cho prompt/Auto. Python/Node chỉ dùng Router cũ cho video nếu trường số được preflight xác nhận, không tự điền 10. Các mẫu Python/Node tạo ở chế độ JSON bất đồng bộ, cờ `--allow-mock` dành máy thử; `--out` sẽ chỉ tạo tệp mới khi SHA-256 và dung lượng đúng. Không xóa hoặc dùng đè journal chưa xác nhận. Lệnh cURL minh họa cùng cơ chế với `-Preflight`, `-Upload -Kind`, `-Submit`, `-EditImage -EditPrompt`, `-Resume`; cURL này trả metadata, dùng Python/Node giữ journal của chính client hoặc tải thủ công cùng key và so băm bằng `Get-FileHash -Algorithm SHA256`. `-Upload` chỉ lưu tệp; `-EditImage` gửi lệnh tạo sau preflight. Import Postman, dùng biến key **chỉ lưu cục bộ**, tắt theo redirect, không chạy cả collection; mặc định không gọi các mục CREATE. Khi đã lưu `operation_key`, từng mục CREATE còn yêu cầu `confirm_create=YES` và tự trả về `NO` sau khi nộp.

Kiểm thử `.venv/Scripts/python.exe tests/muse_v2_clients_integration.py`: Python và Node chạy độc lập từ thư mục sạch, qua URL loopback có tiền tố và MockDriver. Mỗi thao tác thử: GET mặc định, preflight không tạo, một POST được nhận rồi cắt phản hồi, tạo lần nữa bị chặn bởi journal, tiến trình mới phục hồi bằng GET, từ chối byte sai SHA và tải đúng tệp. Các ca video gồm thời lượng từ prompt (4 giây), Auto (yêu cầu null, tệp giả lập 7 giây) và trường API 4 giây được phục hồi bằng journal kiểu cũ. Xung đột không gửi POST tạo. Python xuất JSON tương thích với stdout Windows dùng bảng mã cũ; khi giải mã JSON, cảnh báo tiếng Việt vẫn nguyên vẹn. **Một POST tạo mỗi thao tác mô phỏng, không có lượt Muse thật**, không chứng minh web V2, giá hoặc vận hành trên URL triển khai.
