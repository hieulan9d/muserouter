# MuseStudio V52: vận hành và kiểm chứng ngoại tuyến

Phạm vi: **mã nguồn**, chưa phải xác nhận Muse thật hay ký duyệt sản xuất. Không đổi dự án cũ, không tự chuyển V2 về V1. Không dùng tập mẫu làm bằng chứng Auto.

## Chọn model

- Trong dự án mới từ gói V52, chọn Auto + FFmpeg. Gán `muse-image-2.0` cho Director và/hoặc `muse-video-2.0` cho Producer. Phần chat/biên tập vẫn dùng chat. Không chọn là hệ cũ.
- Lượt mới cố định model và cấu hình video. Cần `/v1/models` có đúng ID, `available:true` và `verification:"verified"`. Không đủ chứng cứ hoặc mock: dừng trước khi tạo. Không thay model giữa lượt. Snapshot thiếu runner V2: tạo dự án V52 mới thay vì ghi đè thư mục đã đóng băng. Một số cặp mã băm bản stock cũ có đường tương thích tách trong runtime, không áp dụng bừa cho bản tùy biến.
- Cân bằng ưu tiên 8–15 giây, Tiết kiệm 15–30, Chất lượng cao 4–10. Đây là chỉ dẫn viết cảnh, không phải bộ tối ưu giá; lệnh V2 thực đi theo `dur` nguyên 4–30 giây. Phim V52 dọc 9:16; tổng kế hoạch 35–120 giây. Thời lượng dựng cuối có thể ngắn hơn do cắt/ghép. Bộ lập kế hoạch nhiều tập vẫn dùng ước lượng số cảnh cũ.
- Gate 1 duyệt keyframe, không bỏ bước. Không chọn tệp theo thứ tự thư mục. Driver V2 dùng tối đa 10 ảnh: video gồm khung đầu và tối đa 9 ảnh gốc đã khóa. Không tự bỏ tệp bắt buộc khi quá trần. Xác minh model, từng SHA-256 JPEG, vai trò/thứ tự, ID biên nhận, băm tệp trả và độ dài trả. Ảnh chuẩn tải từ Router được cấu hình theo mã tệp, không dùng URL bên ngoài từ kết quả.
- V52 tạo mới gọi `POST /v1/media/preflight` bằng chính thân yêu cầu sẽ gửi. Router phải xác minh đúng model, tỷ lệ, thời lượng và từng loại/vai trò/thứ tự/SHA. Chỉ `mock`, thiếu quyền hoặc thiếu tổ hợp thì dừng, không gửi lệnh tạo. Kết quả V2 mới tải qua `GET /v1/jobs/{id}/result` bằng đúng khóa gửi, đối chiếu băm; không theo URL tự do. Chỉ đọc link cũ nếu khớp chính xác Router và mã tệp đã lưu.
- Trạng thái không chắc chắn vẫn giữ lại để đối soát theo khóa ban đầu. Không tạo lại, không đổi tài khoản/Router chỉ vì mất phản hồi. Một lần thử kết quả V2 trực tiếp không đồng nghĩa đã chạy Auto.

## Âm thanh theo dự án

Trong **Trung tâm sản xuất → Âm thanh V52**, tải tệp có quyền sử dụng. Tối đa 32 MiB/tệp, tổng 256 MiB/hồ sơ; WAV PCM một/hai kênh 8–96 kHz, 0,05–120 giây cho phần trộn. Video mẫu MP4 mới kiểm tra tiêu đề tệp ở bước lưu, không phải chứng nhận phát được. Xem trước và gỡ liên kết khỏi hồ sơ, không xóa bản gốc. Lưu thay đổi trước khi tạo lượt mới. Các lượt đã chụp dữ liệu không đọc hồ sơ mới.

- **Kết hợp** (mặc định): thay thoại của cảnh được chỉ định; không bật song song tiếng cũ của cảnh đó. SFX riêng thay cue mặc định của cảnh. Một bản nhạc gốc được lặp xuyên cảnh, giảm âm theo bus thoại. Mức dB là mức tương đối trước chuẩn hóa.
- **Thu đủ các câu thoại**: mọi cảnh có lời đều cần một WAV, khớp chính xác mã cảnh, `speaker` và `dialogue` trong Blueprint. Đưa đúng câu/người vào brief, không mặc định mô hình đã đọc bản thu. Thời điểm tính từ đầu đoạn dựng, riêng nhạc tính từ đầu phim. Nếu thoại không vừa đoạn sẽ dừng, không cắt câu. Nếu có hook lặp, chỉ trộn ở đoạn chính.
- **Chỉ tiếng Muse**: không mix WAV cục bộ, nhạc/SFX bổ sung hay room tone; vẫn chuẩn hóa và ghép FFmpeg. Tắt “Hiện câu hỏi cuối phim” để không tạo CTA.
- Giọng mẫu/ví dụ diễn xuất mặc định là tệp cục bộ. Chỉ khi chỉ định rõ mã cảnh và cho phép gửi mới chuyển mẫu WAV/MP4 từ đúng hồ sơ, theo SHA-256 của bản đóng băng. Giọng chỉ đi với nhân vật thực sự nói, video diễn xuất chỉ đi với nhân vật trong cast của cảnh. Nhập tên hoặc ID nhận diện duy nhất; tên trùng, sai người, cảnh không có hoặc tệp mất sẽ dừng. Sửa danh sách cảnh trong hồ sơ trước khi bắt đầu lượt mới. Mẫu không đưa vào bus thoại; **chưa xác minh** đúng giọng, phát âm tiếng Việt hay đồng bộ khẩu hình.
- Hồ sơ `inputs/v52-audio.json`, bản gốc định danh bằng SHA-256. Không chấp nhận đường dẫn bên ngoài từ Blueprint. `GET /api/swarm/projects/{projectId}/v52-audio` trả `{revision,profile}`; POST gửi lại revision hiện tại. Nếu xung đột, mở lại thay vì ghi đè. Tệp đã tải mà không lưu được liên kết có thể còn ở Inputs.

## Chọn chế độ cho từng cảnh

Trong phần âm thanh V52, chọn **Chế độ video từng cảnh**. Cần dự án Auto/FFmpeg, Producer là Muse Video 2, snapshot có runner mới. Việc tham chiếu file không cấp quyền chạy Muse thật ngoài hạn mức đã duyệt.

| Chế độ | Khung đầu thật gửi | Dữ liệu bổ sung |
| --- | --- | --- |
| Storyboard (mặc định) | Có | Các ảnh đã khóa và mẫu gán cảnh nếu đã cho phép |
| Direct Video | Không | Ảnh tham chiếu đã khóa; vẫn cần ảnh Gate 1 để kiểm duyệt |
| Nối tiếp | Không | Ảnh tham chiếu và clip đã đạt Gate 2 cùng dự án |
| Hybrid (không tự bật) | Có | Storyboard + clip trước nếu khai báo và đã xác minh |

Với clip trước, nhập mã lượt và mã cảnh đã duyệt. Server xác minh Gate 2, sáu khóa, đúng clip và khung nguồn, biên nhận thực tế V2, rồi chỉ sao chép vào snapshot mới. Không nhận đường dẫn tùy ý, clip từ dự án khác hoặc clip chưa rõ kết quả. Không nối từ cảnh mới quay trong chính lượt chưa qua Gate 2. File mẫu/clip trước được tải lên `/v1/files` bằng đúng khóa công việc và gán vai trò trong preflight; ảnh dùng byte JPEG kiểm tra băm. Mẫu thoại thu sẵn/nhạc/SFX chỉ dùng hậu kỳ trừ khi người dùng chủ động chọn một tệp khác làm mẫu tham chiếu theo hồ sơ.

Những cảnh không có cấu hình mới tiếp tục như trước. Nếu không đủ tổ hợp hoặc thiếu bằng chứng, không tự bỏ mẫu hoặc quay bằng model cũ. Không sửa trực tiếp snapshot hay tự tiếp tục cảnh đang chờ clip cũ. Thư viện dùng chung giữa dự án và Gate 2 từng cảnh trong cùng lượt chưa được triển khai.

## Kiểm tra và giới hạn

- Gate 1 yêu cầu 6 khóa identity, wardrobe, placement, environment, props, action, đủ trạng thái và bằng chứng. Chỉ đổi cấu trúc khi map đầy đủ; sai định dạng chỉ sửa/chấm lại có giới hạn, không tự gán PASS. Gate 2 lấy đầu/giữa/cuối/chuyển động mạnh từng cửa sổ 10 giây và mốc `action_times_sec` nếu có. Kiểm tra `03_production/qc_inspect/QC_CLIP_FRAMES.{jpg,json}` và hai báo cáo cảnh trong `04_qc_reports`. Lỗi nhạc/dựng không phải lệnh tạo lại video.
- `03_production/audio_mix.json` ghi SHA, loại, vị trí và mức bản thu, giải mã video/âm thanh, đỉnh dBFS, điểm đen/lặng để rà soát riêng. Không ghi đường dẫn gốc hay nội dung thoại. Cờ đỉnh âm không tự kết luận méo tiếng. Không thay thế kiểm duyệt cuối. Chưa có chỉnh stem trực tiếp trong lượt cũ đã đóng băng.
- Nguồn đọc **Chiếc áo cuối mùa**: ảnh S05 tập 1 khó thấy chỉ xanh, khay tập 2 đổi bên, S06 tập 3 dư cửa. Bản ghép ba đoạn thử 18,04 giây không bao phủ mọi cảnh lỗi và thiếu chuỗi biên nhận clip để xác nhận gửi thực. Không có phản hồi QC thô đủ để khẳng định nguyên nhân từng lần thiếu checks. Không thay ảnh/phim, không chạm S04/S05 cũ.
- Kiểm thử tại gốc: `.venv/Scripts/python.exe -m pytest tests/test_v52_review_windows.py tests/test_v52_media_inputs.py tests/test_studio_scene_qc.py tests/test_studio_scene_qc_variety.py tests/test_studio_gate2_repair.py -q`. Trong `studio/infinite_canvas/packages/server`: `node --import tsx --test src/server/swarm-*.test.ts`. Mô phỏng Router, thử HTTP localhost, FFmpeg tạo clip mẫu 30 giây và dựng H.264/AAC bằng tín hiệu thử. Kế hoạch dựng cố định, bộ QC giả trả mã lỗi để kiểm tra không nuốt lỗi. Không phải tập Auto. Bản cập nhật API thêm kiểm thử ASGI: V52 upload mẫu WAV và chạy đúng preflight bằng Router mô phỏng, nhận nhãn mock và từ chối tạo (0 job). Fixture mô phỏng phần vận chuyển xác minh tiếp tục bằng khóa gốc sau mất phản hồi, 1 POST tạo, kiểm tra biên nhận 4 tệp và không tải lại mẫu khi đối soát. Kiểm thử Node chặn clip nối chưa PASS, thiếu sáu khóa hoặc sai SHA. Chưa có lượt Muse tính phí, kiểm tra khẩu hình hay nghiệm thu thực địa ở nhánh này.
