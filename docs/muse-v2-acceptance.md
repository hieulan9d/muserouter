# Báo cáo triển khai ngoại tuyến Muse Image 2 / Muse Video 2

Mục đích: nâng cấp MuseRouter trước, sau đó MuseStudio. Giữ các model cũ, không coi kết quả chạy giả lập là chứng cứ dùng được trên Muse web.

## Đợt API cho ứng dụng ngoài · 17/12/2026, UTC+07

Thực hiện theo `DOT-Muse-V2-API-Plan.md`. Trước khi sửa, sao lưu riêng 118 tệp mã/tài liệu đang thay đổi, cùng danh sách `git status` và SHA-256. Không đưa `.env`, dữ liệu project, tài khoản, hoặc bản build cũ vào bộ mẫu. Mốc ban đầu chạy lại: 632 pytest, 41 Studio server, 249 Workbench, hai bộ Dashboard và cả hai kiểm tra kiểu đều đạt. HEAD đầu kỳ `5c08af0`.

| Hạng mục | Mã và thử ngoại tuyến | Muse thật / bản đang chạy |
| --- | --- | --- |
| API khách | [Hướng dẫn API](muse-v2-api.vi.md), [OpenAPI sinh từ Router](muse-v2-openapi.json), thư mục `examples/muse-v2/`. Chỉ cần Base URL có `/v1` và API key khách. Preflight không tạo job hoặc tải URL từ xa; URL chưa đọc trả chưa xác minh thay vì hứa chạy. Dùng `file_id` để kiểm tra nội dung thực trước. | Chưa đưa các route mới lên địa chỉ triển khai. |
| Tệp và tải kết quả | Tệp tải lên gắn key, tự hết hạn sau 24 giờ, giới hạn dung lượng; job đã nhận dùng bản chụp input riêng. Kết quả V2 mới dùng endpoint có xác thực và SHA-256; hai key độc lập không đọc được tệp hoặc job của nhau, kể cả qua URL công khai cũ. File lỗi chỉ tải nguyên bản khi người gọi yêu cầu và có đúng key. | Các liên kết lịch sử vốn đã công khai không bị thu hồi; không sửa dữ liệu cũ. |
| Đối soát phần mềm ngoài | Hai client độc lập Python/Node chạy từ thư mục sạch trên Router mock tại `/demo/v1`. Sau khi server nhận POST nhưng phản hồi bị ngắt, client khởi động lại, đối soát bằng key gốc, từ chối bytes sai SHA và tải bản đúng. Chỉ 1 POST tạo mô phỏng mỗi client. | Chưa chạy qua Router thật trên máy khác. |
| Xác minh khả năng Muse | Luồng cấp bằng chứng đầu tiên tách khỏi API khách: đúng phiên, đúng tổ hợp, một quyền thử dùng một lần, giữ trạng thái chưa rõ nếu mất phản hồi. Fixture kiểm tra ảnh/video mock không được cấp quyền chạy thật. Chưa có bộ nối Muse web đã xác minh để bật V2. | Bản Router đang chạy vẫn 0.6.3; `/healthz` và `/readyz` trả khỏe nhưng không xác minh model hoặc biên nhận V2. Không đọc cookie, không dùng phiên hiện tại để gửi lệnh. |
| Studio/V52 | Dùng preflight, `file_id`, biên nhận và tải V2 cùng hợp đồng. V52 chỉ lấy mẫu giọng/diễn xuất đã chọn rõ cho cảnh và đúng nhân vật. Nối tiếp yêu cầu clip V2 đã duyệt từ lượt trước trong cùng dự án, đúng hash và bằng chứng Gate 2. Storyboard vẫn là mặc định; không bỏ Gate 1/2. | Chưa thử tổ hợp V52 trên Muse thật, chưa chạy Auto 100%; chưa tự nối clip vừa tạo trong cùng lượt, chưa xác nhận khẩu hình hoặc hồ sơ chia sẻ giữa dự án. |

Đo cục bộ ba lượt theo cùng ảnh JPEG tổng hợp 199.005 byte, mỗi lượt 12 job mock: body gửi từ 3.186.156 byte khi đính inline xuống 201.526 byte khi tải một lần và dùng lại ID (giảm khoảng 93,7%; có tính multipart upload). Trung vị của các giá trị trung vị job từng lượt: 9,57 ms bản cũ inline, 9,03 ms bản mới inline, 10,38 ms bản mới dùng ID. RSS lấy mẫu khoảng 72–73 MiB; đường upload thêm một POST và không chứng minh nhanh hơn trên mạng thật. Mỗi lượt có 0 tab, 0 lệnh Muse thật; không kết luận về chi phí hay tốc độ provider. Script: `scripts/benchmark_v2_file_reuse.py`.

Khi công bố Base URL HTTPS, cấp **key khách riêng**, giữ key ở backend của frontend web, không công bố `/admin` hoặc Dashboard qua cùng tuyến khách. Dùng đường dẫn mà client đã cấu hình, kể cả tiền tố proxy, và chỉ gửi Bearer về đúng Router. Đối soát bằng Idempotency-Key gốc trước mọi lần gửi lại. Phiên bản API này chưa hỗ trợ webhook; polling và `Retry-After` là đường hiện tại.

Kiểm chứng QC bổ sung: sao chép đúng 18 JPEG và biên nhận của *Chiếc áo cuối mùa* vào vùng thử riêng; cả 18 SHA-256 đều khớp và bản gốc không đổi. Chạy `requestQcReport` Gate 1 với chính sách sáu khóa bắt buộc trên từng nhóm 6 cảnh. Báo cáo mẫu tự ghi PASS nhưng thiếu `checks` bị từ chối cả trước và sau đúng một lần yêu cầu sửa; báo cáo mẫu đủ sáu khóa được đọc đúng và giữ FAIL tại cảnh mục tiêu. Không tìm thấy phản hồi QC gốc để tái phát nguyên văn. Đây là phép thử xử lý schema trên ảnh/biên nhận thật và báo cáo dựng, không chấm lại ảnh bằng Muse, không phát sinh POST tạo ảnh/video và không đụng S04/S05.

Xác minh web vẫn chưa nghiệm thu: [ghi chú quy trình quản trị](muse-v2-web-verification.vi.md). Quy trình một lần hiện chỉ có trong mã, không có đường HTTP/CLI cho khách tự bật; danh sách bộ nối cho Muse web thật còn trống. Cần quan sát hợp lệ giao diện và biên nhận thật, rồi duyệt riêng trần tối đa 2 ảnh + 3 video 10/20/30 giây, tính cả lần thử lại. Đợt này 0 lệnh thật, chi phí tạo mới 0. Giữ nguyên dữ liệu và bản chạy đang dùng; không cài, không đổi tài khoản, không commit/push.

- Bản thử tách biệt: `scripts/stage_muse_router_candidate.py` chép riêng mã Router, ghi manifest SHA-256 và thử MockDriver từ chính bản chép, không mở cổng thật. `scripts/build_muse_studio_candidate.ps1` tạo CLI/UI riêng và mở lại canvas thử sau khi khởi động lại bản thử. Bundle Studio đang dùng có SHA-256 không đổi (`cc29787aaf9670b989f5f237d8dbe2bb4b4d02e3d77032ad64a0f8e509387367`). Cả 118 đường dẫn nguồn trong bản sao mốc đầu còn tồn tại; không reset/clean hoặc đưa thay đổi vào index.
- Bộ khách di động `MuseRouter-V2-client-kit-r2.zip`: 13 tệp văn bản/JSON, SHA-256 `5d611c9f06794ca231d05e948a0e4529e0d6d574a9773b037e4d3f1f19215c66`. R2 sửa xuất JSON Python khi stdout dùng bảng mã Windows cũ; kiểm thử cố ý đặt CP1252 và khẳng định giải mã lại vẫn có cảnh báo tiếng Việt. Không khác hợp đồng API hay cần thay đổi Router đang chạy. Tạo lại bằng `scripts/build_muse_v2_client_kit.py`.
- Thử nghiệm đa tiến trình Windows dùng lại cùng SQLite cục bộ: cùng key và nội dung trả cùng job, thay nội dung trả 409, process chết hoặc mất đáp ứng giữ ở trạng thái chưa rõ. Chạy 18 ca lặp đạt, có cả lúc ba bộ thử chạy song song. Để tránh phép thử mô phỏng bị máy đang bận gây tạm dừng, chỉ cố định phép đo tài nguyên trong fixture; scheduler, lock, SQLite và các kiểm thử chính sách tài nguyên vẫn chạy. Không áp dụng thay đổi đó vào bản chạy.

### Kết quả cuối và lần nạp Router theo yêu cầu

- Bộ `scripts/test_muse_v2_offline.ps1` cuối qua toàn bộ: **664 pytest, 47 Studio server, 249 Workbench**, cả hai kiểm tra kiểu, hai bộ Dashboard, OpenAPI khớp mã, `git diff --check`, Python/Node độc lập và cURL đọc/preflight đạt. Hai client lấy đúng tệp sau khi bị cắt phản hồi, mỗi ca đúng một POST mô phỏng; bản Python R2 đạt với stdout CP1252. Bản Studio chỉ build thử, không ghi đè bundle đang cài.
- Sau yêu cầu nạp web, kiểm tra Router và Studio không có lượt đang chạy/chờ, không có Chrome đang đăng nhập Muse; watchdog và Chromium thuộc đúng Router. Tạo bản quay lui khớp byte Dashboard và đầy đủ hợp đồng OpenAPI với bản đang chạy trước đó, sao lưu nhất quán sổ tác vụ SQLite, giữ cấu hình/cổng và không sửa Cloudflare Tunnel.
- **Đã nạp MuseRouter mới vào origin cổng 18610**, xác nhận `/healthz`, `/readyz`, `/v1/models`, Dashboard, `/v1/media/preflight`, `/v1/files` và route tải kết quả riêng đã xuất hiện. Preflight kiểm tra tại chỗ trả `unknown / model_unverified`, không tạo job; V2 thật còn tắt. Watchdog đã hoạt động lại, bundle MuseStudio không đổi, 2 tác vụ giữ chờ có SHA trước/sau giống nhau, tài khoản giữ nguyên trong phép kiểm tra. HEAD vẫn `5c08af0`, index trống, chưa push.
- Địa chỉ HTTPS qua Cloudflare trả **HTTP 403 từ máy kiểm tra, cả trước và sau khi nạp**. Chưa xác nhận khách ngoài truy cập được; không thay thiết lập bảo mật của đường web. Việc nạp origin không đồng nghĩa xác minh V2 web, biên nhận thật hay Auto 100%. Không có lệnh tạo ảnh/video Muse thật phát sinh trong lần nạp.

### Điều kiện chuyển sang chỉ dùng V2

Lần kiểm tra chỉ đọc sau khi chủ dự án thử model cũ: 15/15 phiên có trạng thái `eligible`, nhưng cả 15 đều có `untested` cho Image 2 và Video 2; danh mục API trả `available: false` cho cả hai model. Không tạo job thử và không tắt model cũ ở trạng thái này, vì chưa có đường thay thế hoạt động. Ảnh giao diện tạo trên **Muse.ai** (không phải Dashboard Router) giúp đối chiếu tên model/tùy chọn/đính tệp; bằng chứng từ một lượt thử thật đã duyệt vẫn cần thiết sau khi nối được luồng. Trước khi tắt model cũ, web ngoài phải chốt được yêu cầu V2 rồi tải đúng kết quả qua Base URL và key khách; không đổi model ngầm. [Tài liệu tích hợp ngoài](muse-v2-api.vi.md) và bộ client R2 tiếp tục dùng cho các bước thử này.

## Phân biệt hai kênh

| Chức năng | Meta Model API (tài liệu) | Muse web qua Router (chứng cứ hiện có) |
| --- | --- | --- |
| Muse Image 2 | Tạo/chỉnh/phối, tối đa 10 ảnh tham chiếu | Chưa xác minh trên phiên web; không tự mở hạn mức 10 |
| Muse Video 2 | 4–30 giây nguyên, mặc định 10; 720p; 6 tỷ lệ | Thông báo Meta xác nhận tính năng video đến 30 giây nói chung; chưa xác minh nút chọn model, tỷ lệ và thời lượng theo tài khoản Router |
| Tham chiếu video | Tối đa 20 ảnh, 5 video và 5 audio theo từng loại; có `previous_video` | Các trần riêng của web và tổ hợp hỗn hợp chưa xác minh; không lấy trần API làm trần web |
| Tiếp nối và hậu kỳ | API có đầu vào cho nối/chỉnh clip và âm thanh tham chiếu | Không đồng nhất đối chiếu giọng/khẩu hình với trộn nguyên tệp âm thanh bằng FFmpeg |

Nguồn: [Muse Image 2](https://dev.meta.ai/docs/muse-image), [Muse Video 2](https://dev.meta.ai/docs/muse-video), [thông báo về Muse web](https://about.fb.com/news/2026/12/introducing-muse-image-2-muse-video-2-new-ai-features/). Không có cấu hình chuyển sang Meta Model API hay dịch vụ sinh media khác trong lần đối chiếu này.

## Mốc trước khi thay đổi (17/12/2026)

- Nhánh `codex/muse-studio-video-qc`, HEAD `5c08af0`. Ghi nhận 8 tệp có thay đổi từ trước; bản sao cục bộ tạo trước khi chỉnh. Giữ nguyên thư mục backup và dữ liệu dự án.
- Router: 477 bài pytest đạt, 1 bỏ qua do thiếu OpenSSL; Dashboard đạt. Studio: server và Workbench TypeScript kiểm tra thành công; các ca tập trung server 25/25. Bộ Workbench có một fixture SDK cũ dùng sai manifest/thư mục đầu ra; sửa fixture mô phỏng, chạy lại 246/246, không sửa hành vi SDK.
- Chưa xác nhận phiên Muse, chưa gửi job tạo media, chưa có MP4 V2 và chưa nạp bản mới. Không để việc kiểm tra ngắt phiên đăng nhập lại của chủ dự án.

## Đối chiếu Chiếc áo cuối mùa

- Ảnh tổng hợp 18 cảnh cho thấy đường chỉ tối ở tập 1 S05 khó nhận ra, khay đổi bên ở tập 2 và cửa phụ xuất hiện ở tập 3 S06. Đây là các mốc để đối chiếu khi chấm lại, không phải ảnh đã sửa.
- Tệp thử ghép ba clip có hình chuyển động và AAC mono, dài khoảng 18,04 giây, 720×1280. Ba clip là tập 1 S01, tập 2 S05 và tập 3 S02, không bao phủ ba lỗi ảnh nêu trên. Kiểm tra kỹ thuật đọc và giải mã được toàn bộ tệp; điều này không xác nhận phát âm, đúng giọng hay đồng bộ khẩu hình.
- Giữ dữ liệu dự án gốc và S04/S05 cũ nguyên trạng. Không dùng ba clip thử để kết luận Auto đã chạy xuyên suốt bất kỳ tập nào.

## Cách kiểm thử cục bộ

Từ thư mục gốc, chạy `./scripts/test_muse_v2_offline.ps1` trên PowerShell với môi trường Python và pnpm đã có. Script dùng kiểm thử trong repo, không khởi động lại Router/Studio. Mọi lần thử web được ghi riêng, theo tài khoản, chứng cứ, giờ kiểm tra và chính sách hạn mức. Không đưa prompt riêng, mã phiên, URL ký hoặc nội dung base64 vào báo cáo.

Sau khi các ca kiểm thử đạt, `./scripts/build_muse_studio_candidate.ps1` build UI và CLI vào thư mục riêng trong `node_modules/.cache`, kiểm tra CLI khởi tạo và in mã băm. Không ghi đè `apps/cli/dist`, không nạp hoặc khởi động lại Studio.

Đo hàng đợi ngoại tuyến: ba lượt ghép cặp, mỗi lượt 50 job video mô phỏng legacy cùng chế độ Eco và cùng máy. Trung vị trước/sau là 2,70/2,73 giây; đỉnh RAM theo các mẫu là 68,0–68,4/69,5–70,0 MB; tối đa 2 job đang chạy ở cả hai bản. Mẫu CPU dao động mạnh (20,0–54,7%/27,8–53,0%), không đủ để kết luận về CPU hoặc chi phí. Kiểm thử không mở tab Muse, không tạo video thật và không đo hiệu năng V2 web.

Đọc bốn JPEG tổng hợp giống nhau (2,79 MB sau giải mã, 12 lần đo sau khởi động nóng cho mỗi tiến trình): trung vị từng tiến trình từ 10,12–11,59 ms ở đường cũ lên 50,11–54,28 ms với V2 có giải mã đầy đủ và SHA-256. Đỉnh RSS 42,2–42,5 MiB so với 43,7–44,2 MiB. Đây là phần đọc dữ liệu cục bộ, không tính mạng hay thời gian sinh ảnh.

## Điều kiện trước khi thử thật

1. Hoàn tất đăng nhập. Đọc đúng phiên cần kiểm tra: xác nhận model hiển thị, tùy chọn thời lượng/tỷ lệ và các điều khiển tệp; ghi rõ nếu chỉ thấy Auto. Không gửi prompt hoặc tạo media để đo sức khỏe.
2. Nếu web và Router cùng chứng minh hỗ trợ, xin duyệt đợt tối đa 2 ảnh và 3 video (10/20/30 giây), tính cả lần làm lại. Giá/credit của kênh web chưa xác định. Không thay bằng dịch vụ tính phí khác. Nếu kết quả chưa rõ đã gửi hay chưa, đối soát job cũ, không bắn lại.
3. Chỉ nạp sau khi kiểm tra phiên đăng nhập, tác vụ trực tiếp và hàng chờ cả hai ứng dụng. Sao lưu bản chạy, kiểm tra sức khỏe sau khi nạp, và giữ phương án quay lại đúng bản chạy cũ. Dùng `MUSE2API_WARM_THREADS=0` cho lần khởi động chỉ kiểm tra sức khỏe để cấu hình cũ không tạo lượt nhắn làm nóng. Không dùng một lần kiểm thử tổng hợp để tuyên bố đã đạt Auto 100%.

## Phần triển khai Router đã chạy ngoại tuyến

- Hợp đồng/model và sức khỏe: `src/muse2api/api/`, `core/models.py`, `accounts/`. Chỉ combo đã xác minh cho chính tài khoản được chọn mới có thể chạy. Thấy nhãn, chỉ thấy Auto, tạm lỗi và đã xác minh là các mức khác nhau. Không có cầu nối sản xuất được bật sẵn cho tài khoản web V2.
- Đầu vào/đầu ra: `core/media.py`, `core/media_refs.py`, `services/media_output.py`. Kiểm tra nội dung thực, loại, độ dài, kích thước, trật tự, vai trò và SHA-256; giữ bản gốc khi tệp trả về không đạt. Trần kỹ thuật Router: 20 MiB/ảnh PNG, JPEG, WebP tĩnh; 50 MiB/video MP4, MOV, WebM; 20 MiB/audio WAV, MP3, M4A, WebM audio hoặc Ogg; 100 MiB tổng đã giải mã và 140 MiB cho toàn thân yêu cầu. Tổ hợp web có thể thấp hơn hoặc không dùng được. Để tương thích trình nhúng, ai có đường dẫn kết quả đều có thể tải; không chia sẻ đường dẫn này ra ngoài.
- Tác vụ/đối soát: `services/tasks.py`, `services/gateway.py`, `drivers/browser/media_v2.py`. Lệnh V2 có khóa chống trùng theo thông tin xác thực, lưu dấu vết trước gửi, không tự chạy lại sau mất phản hồi. Hai tiến trình thử song song dùng cùng kho tác vụ chỉ tạo một lệnh. Đối soát chỉ chấp nhận đúng mã, phạm vi tài khoản, tệp và biên nhận.
- Dashboard: `src/muse2api/web/dashboard.html`. Fixture trình duyệt dùng Dashboard thật nối Router mô phỏng: yêu cầu video 30 giây với ba loại tệp, nhận tệp có audio và đủ 3 biên nhận; giả lập mất phản hồi và đọc lại mà chỉ có một POST. Không phải kết quả Muse web thật.

## Phần triển khai MuseStudio và V52

- Tạo trực tiếp: `studio/infinite_canvas/packages/{model-runtime,shared,server,workbench}/`. Tùy chọn V2 chỉ mở với bằng chứng Router xác minh; xem trước tệp, chọn vai trò, kiểm tra số lượng và thứ tự. Studio kiểm tra biên nhận, thời lượng, tỷ lệ, MIME và SHA-256 của chính byte tải về. Khi chưa rõ kết quả, giữ yêu cầu gốc và cho đối soát chỉ đọc thay vì đưa ảnh vào luồng tạo lại. Một ca loopback qua worker thật: mất phản hồi POST, khởi động lại, chặn lệnh giống hệt và từ chối file sai SHA; cuối cùng lấy lại đúng file với 1 POST, 3 GET đối soát và 2 lần tải.
- V52: `packages/server/src/server/swarm-*.ts` và `studio/swarm_templates/nam-drama-muse-v52/02_Cong_Cu_Va_Scripts/`. Khóa model trong lượt, kiểm thử các khoảng ưu tiên 4–10, 8–15 và 15–30 giây, không lấy đó làm năng lực tài khoản. Kiểm tra brief, mã cảnh, tổng thời lượng, tính liên tục của đạo cụ và biên nhận JPEG. Snapshot cũ được giữ nguyên; không đổi model giữa lượt.
- Gate 1 yêu cầu đủ sáu kiểm tra và chứng cứ cho từng cảnh, sửa hoặc chấm lại báo cáo giới hạn nếu lỗi cấu trúc; không tự thêm PASS hoặc tạo lại ảnh vì JSON sai. Gate 2 tách lỗi kỹ thuật khỏi nội dung, tăng mẫu theo thời lượng và mốc hành động, không hạ cổng duyệt. Fixture FFmpeg 30 giây kiểm tra đủ 900 khung và các mốc lấy mẫu đã định.
- Hậu kỳ: UI Trung tâm sản xuất lưu hồ sơ WAV thoại/nhạc/SFX, giọng mẫu WAV và video diễn xuất MP4 theo dự án. Hỗ trợ ghép âm thanh cục bộ, lưu SHA và giữ clip gốc, nghe/xem trước và tắt CTA. Fixture FFmpeg tạo MP4 chuyển động 7,3 giây với âm thanh từ nguồn WAV, giảm nhạc khi có thoại và giữ nguyên clip gốc. Đây là fixture hậu kỳ, không phải tập Auto; giọng mẫu và video diễn xuất hiện chỉ lưu cục bộ, chưa truyền tới Muse và chưa chứng minh khẩu hình. Với video diễn xuất nhập thư viện, bước lưu chỉ kiểm tra header; không có kết luận về mọi codec, chất lượng hoặc độ phù hợp với model.
- V52 chưa chuyển clip trước, giọng mẫu hoặc video diễn xuất lên Muse; chưa tự lập lịch nhiều tập theo hồ sơ hay thay stem ngay trong lượt đã đóng băng. Phần tạo trực tiếp có khai báo vai trò riêng nhưng không tự lấy hồ sơ Swarm hoặc tự gán track vào timeline. Xem thêm [ghi chú V52](muse-v2-v52.vi.md) và [Dashboard](muse-v2-dashboard.vi.md).

## Nguồn đang chạy và giới hạn nghiệm thu

- Router đang phục vụ vẫn là bản cũ `0.6.3`; Dashboard đang phục vụ chưa có phần V2. Bản Studio đang cài không bị ghi đè. Các lần khởi động thử chỉ dùng cổng loopback và thư mục dữ liệu thử tách biệt.
- Sau khi chủ dự án xác nhận đăng nhập xong, đã thử đọc cửa sổ Muse nhưng công cụ Windows chưa hỗ trợ kiểm tra an toàn URL của trình duyệt đó và dừng trước khi quan sát được giao diện. Bảng năng lực web vẫn chưa xác minh; ảnh chụp đã che thông tin cá nhân có thể làm bằng chứng giao diện, không thay cho biên nhận tạo thật.
- Chưa thử chức năng V2, mẫu giọng, chuyển động hay đồng bộ khẩu hình trên Muse thật; chưa có tập Auto hoặc MP4 do Muse V2 tạo trong đợt này. Số lệnh tạo thật mới: 0; không dùng credit cho kiểm thử ngoại tuyến. Chưa nạp bản mới, không khởi động lại dịch vụ thật, không commit hoặc push Git.

## Mốc kiểm thử tích hợp ngày 17/12/2026

`scripts/test_muse_v2_offline.ps1` chạy thành công: 632 pytest, không bỏ qua bài nào, hai bộ Dashboard đạt. Chạy lại Studio sau bản sửa cuối: 41 ca server và 249 ca Workbench đạt (không bỏ qua); cả hai kiểm tra kiểu TypeScript đạt. `git diff --check` đạt. Dùng bản OpenSSL có sẵn theo Git for Windows cho fixture chứng chỉ, không cài vào máy.

Đã build Studio tách riêng và chạy thử đường vào CLI, `/health`, trang Swarm và lưu/mở lại canvas thử sau khi khởi động lại bản thử. Không dùng thư mục dự án đang chạy. Đối chiếu tám tệp có chỉnh sửa trước đó với bản sao: giữ nguyên các sửa đổi hoặc mở rộng luồng giữ phiên/nhắc đăng nhập tương đương; không reset, không xóa thư mục dự phòng, HEAD vẫn `5c08af0`.

Bản build cuối: `studio/infinite_canvas/apps/cli/node_modules/.cache/dot-muse-studio-e86677e8bc704d0eb0b8ac8194551624/dist/`. SHA-256 của `index.js`: `7b23e7258a0741316ef4f1f117c3acc2944c50a35ed4bd17355248101cf35e67`; của `ui/index.html`: `d9cafa47cf2e77ec810efe826318925115254302901d3c7f71c36cfa1b864172`. Đây là thư mục build thử, không phải vị trí cài đặt. Không phát hành package. Khi chuẩn bị nạp, kiểm tra lại thời điểm rảnh, sao lưu bản đang chạy và trạng thái hàng đợi; nếu có lỗi nạp, quay về bản đã sao lưu thay vì sửa trực tiếp dữ liệu tác vụ.

## Mẫu hợp đồng Router V2

Mẫu dưới đây dùng để đối chiếu cấu trúc. Chỉ gửi khi tổ hợp đã được xác minh và đã duyệt hạn mức. Header `Idempotency-Key` bắt buộc cho V2: 1–200 ký tự ASCII in được, không có khoảng trắng. Dùng mã riêng cho từng thao tác và giữ nguyên mã đó khi đối soát, không đổi mã để thử lại một kết quả chưa rõ. Mã cũ đã thu dọn hoặc dùng lại với nội dung khác báo 409.

```http
POST /v1/videos
Authorization: Bearer <ROUTER_API_KEY>
Idempotency-Key: <UNIQUE_JOB_ID>
Content-Type: application/json

{
  "model": "muse-video-2.0",
  "prompt": "Cảnh thử tổng hợp, một chiếc đèn phản chiếu trên mặt kính",
  "duration": 20,
  "aspect_ratio": "16:9",
  "reference_images": []
}
```

Đọc bằng `GET /v1/videos/{id}`; nếu mất phản hồi POST, đối soát bằng `GET /v1/videos/by-key/current` với đúng key và thông tin xác thực ban đầu. Ảnh dùng `POST /v1/images/generations` hoặc `POST /v1/images/edits`; ảnh tạo dạng job được đọc qua `/v1/images/generations/{id}` và `/v1/images/generations/by-key/current`. `reference_images`, `reference_videos`, `reference_audios` và `previous_video` chỉ được dùng với model V2 tương ứng. Tệp có thể dùng đối tượng `{source, role, name, order}`; `order` có mặt ở tất cả hoặc không tệp nào. Chức năng và giới hạn thực tế của một tổ hợp được quyết định theo tài khoản, không cộng cơ học các giới hạn riêng.

Mặc định xếp ảnh → video → audio → `previous_video`; `first_frame` phải là mục đầu. Trường khung đầu tương thích `image`/`input_reference` được đặt trước và không tính trong dãy `order` người gọi nhập. Ảnh V2 hiện hỗ trợ `n=1`, chưa mở `background: transparent`. Ảnh chỉnh multipart giữ đúng thứ tự các trường `image`, `image[]` hoặc `reference_images[]`; gửi `role`/`name` cho tất cả tệp hoặc bỏ hẳn từng trường. Video thực đo lệch quá 0,25 giây sẽ không được công nhận; `output_check.artifact_id` giúp xác định bản giữ lại trong tác vụ. `verification: mock` là kết quả mô phỏng, không dùng để mở V2 web.
