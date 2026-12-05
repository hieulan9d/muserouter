# Kế hoạch: kho proxy, gắn theo từng tài khoản

Trạng thái: **đã triển khai** (bước 0–5 xong; bước 6 còn chạy thật với proxy và tài khoản thật). Cờ WebRTC có tác dụng là `--webrtc-ip-handling-policy`.

## 1. Mục tiêu

Có một **kho proxy**: thêm, sửa, test, xóa proxy (HTTP, HTTPS, SOCKS5, có hoặc không có
user/mật khẩu). Mỗi tài khoản gắn tối đa một proxy trong kho; một proxy dùng được cho
nhiều tài khoản. Mọi lưu lượng muse.ai của tài khoản đó, gồm trình duyệt và gia hạn
session, đi cùng một đường.

Ngoài phạm vi: tự xoay proxy, mã hóa dữ liệu lưu trên đĩa, giả lập dấu vân tay trình
duyệt, đăng nhập muse.ai qua proxy (tài khoản vẫn được nhập bằng cookie).

## 2. Nguyên tắc bắt buộc

1. Proxy lỗi thì báo lỗi. Không bao giờ chuyển sang đi trực tiếp.
2. Tài khoản chỉ hết proxy khi người dùng chủ động gỡ trên chính tài khoản đó. Không
   xóa được proxy đang có tài khoản gắn (kể cả tài khoản đang tắt).
3. Tài khoản trỏ tới proxy không tìm thấy (file kho mất hoặc hỏng) thì bị chặn và báo
   lỗi, không đi trực tiếp.
4. Mật khẩu proxy không xuất hiện trong API, dashboard, log, thông báo lỗi.
5. Tài khoản không gắn proxy giữ nguyên hành vi hiện tại (`browser_proxy` cho trình
   duyệt, `http_proxy`/`https_proxy` cho gia hạn).
6. Viết mã mới, không chép từ phần mềm khác. Không thêm thư viện mới.

## 3. Thiết kế

**Lưu trữ.**

- File mới `data/proxies.json`, module `accounts/proxy_store.py`. Mỗi mục: `id`, `name`,
  `url`, `created_at`, `last_test`. Ghi file kiểu nguyên tử như `accounts.json`. File
  hỏng thì báo lỗi rõ, không coi là kho rỗng và không ghi đè.
- Thêm trường `Account.proxy_id: str = ""`. `accounts.json` cũ vẫn đọc được.
- Một hàm duy nhất `resolve(account)` trả URL proxy, trả rỗng khi `proxy_id` rỗng, và
  ném lỗi khi `proxy_id` không có trong kho. Mọi nơi cần proxy đều gọi hàm này.
- API luôn trả `scheme://user:***@host:port`.

**Trình duyệt.** Giữ một tiến trình Chromium. Mỗi tài khoản đã có một browser context
riêng, nên truyền `proxyServer` vào `Target.createBrowserContext`.

**Relay nội bộ.** Chrome không nhận user/mật khẩu trong địa chỉ proxy. Module mới
`net/proxy.py` gồm:

- `parse_proxy(raw)`: nhận `scheme://user:pass@host:port` và `host:port:user:pass`
  (mặc định HTTP). Từ chối scheme lạ, cổng sai, ký tự điều khiển.
- `ProxyRelay`: server asyncio nghe `127.0.0.1`, cổng ngẫu nhiên, chỉ nhận `CONNECT`,
  yêu cầu khác trả lỗi.
  - HTTP: `CONNECT` kèm `Proxy-Authorization`.
  - HTTPS: như trên nhưng **bọc TLS tới proxy, có kiểm tra chứng chỉ**.
  - SOCKS5: gửi tên miền để proxy tự phân giải DNS.

Relay luôn được dùng cho proxy theo tài khoản, để chỉ có một đường mã.

**Đổi proxy khi đang chạy.** `_contexts` hiện tra theo `account.id`, và context chỉ bị
hủy khi tab cuối đóng. Vì vậy phải:

- nhớ proxy đã dùng khi tạo context;
- khi tài khoản được gắn proxy khác, hoặc proxy đang gắn được sửa địa chỉ: tách context cũ ngay, đánh dấu các tab của nó là `stale`, hủy tác
  vụ làm ấm; lượt sau tạo context mới;
- sửa `_dispose_tab` để hủy đúng context của tab, không đụng context mới;
- đóng relay khi không còn context nào dùng.

**Gia hạn session.** `upstream/muse.py:renew_session` nhận thêm `proxy`. Khi có proxy:
`httpx.AsyncClient(proxy=..., trust_env=False)`. Driver `browser` và `http` truyền
URL từ `resolve(account)`. Kiểm tra phiên bản `httpx` tối thiểu hỗ trợ các scheme đã chọn, nâng
trong `pyproject.toml` nếu cần.

**Phân loại lỗi.**

| Tình huống | Xử lý |
|---|---|
| Không nối được proxy, sai mật khẩu proxy | `UpstreamError` (thử lại được): tài khoản nghỉ tạm, không đánh `invalid` |
| 401 từ muse.ai | Như hiện tại: `invalid` |
| 403 từ muse.ai **qua proxy** | `UpstreamError`, ghi rõ "kiểm tra IP/vùng của proxy", không đánh `invalid` |

`renew_account` và vòng keep-alive phải bắt các lỗi này, không để thành lỗi 500.

**Chống lộ IP.** Thêm cờ Chromium hạn chế WebRTC đi UDP ngoài proxy. Phải đo ở bước 0,
vì chế độ headless có thể bỏ qua cờ.

**API quản trị.**

| Lệnh | Việc |
|---|---|
| `GET /admin/proxies` | Danh sách đã che mật khẩu, kèm số tài khoản đang gắn và kết quả test gần nhất |
| `POST /admin/proxies` | Thêm một proxy, hoặc nhiều dòng `tên \| proxy`; dòng lỗi báo riêng |
| `PATCH /admin/proxies/{id}` | Đổi tên hoặc địa chỉ; không gửi `url` là giữ nguyên |
| `DELETE /admin/proxies/{id}` | Trả 409 kèm danh sách tài khoản nếu còn đang dùng |
| `POST /admin/proxies/{id}/test` | `{ok, exit_ip, latency_ms, error}`; chỉ gọi `https://api.ipify.org` khi người dùng bấm |
| `PATCH /admin/accounts/{id}` | `proxy_id` vắng mặt là giữ nguyên, `""` là gỡ, id lạ trả 400 |
| `POST /admin/accounts`, `/accounts/import` | Nhận thêm `proxy_id` để tài khoản mới đi đúng proxy ngay từ đầu |

Gắn proxy và xóa proxy chạy cùng một khóa, để không xóa được proxy đúng lúc đang gắn.

**Dashboard.** Trang mới "Proxy": bảng proxy, form thêm/sửa, ô dán nhiều dòng, nút Test
từng cái và tất cả, nút Xóa (khóa lại khi proxy đang được dùng). Trên thẻ tài khoản: ô
chọn proxy. Chọn "Đi trực tiếp" phải có hộp xác nhận. Form nhập tài khoản mới cũng có ô
chọn proxy.

## 4. Các bước

| Bước | Việc | File | Đạt khi |
|---|---|---|---|
| 0 | Thử nghiệm: hai context, hai proxy giả trên máy, Chromium headless thật; đo WebRTC | script tạm, không commit | Mỗi context đi đúng proxy của nó; có kết luận về WebRTC |
| 1 | Parser và relay | `net/__init__.py`, `net/proxy.py`, `tests/test_proxy.py` | Test với proxy giả HTTP, HTTPS, SOCKS5: đúng, sai mật khẩu, proxy tắt (không có kết nối trực tiếp tới đích) |
| 2 | Kho, model, schema, API | `accounts/proxy_store.py`, `accounts/model.py`, `config.py`, `services/container.py`, `api/schemas.py`, `api/routes/admin.py`, `tests/test_proxy_api.py` | Không phản hồi nào chứa mật khẩu; xóa proxy đang dùng trả 409; `proxy_id` mồ côi bị chặn; `accounts.json` cũ nạp được |
| 3 | Gia hạn session và phân loại lỗi | `upstream/muse.py`, `drivers/http/driver.py`, `drivers/browser/driver.py`, `accounts/keepalive.py` | Test đủ ba dòng trong bảng lỗi |
| 4 | Context, relay, đổi proxy | `drivers/browser/driver.py`, `drivers/browser/chromium.py` | Đổi proxy khi tab đang bận: lượt cũ chạy xong, lượt mới đi proxy mới |
| 5 | Dashboard và tài liệu | `web/dashboard.html`, `README.md`, `.env.example` | Thêm, test, gắn, gỡ, xóa chạy được trong trình duyệt |
| 6 | Kiểm tra cuối | | `pytest` toàn bộ đạt; chạy thật một tài khoản qua một proxy thật |

Bước 0 là cổng chặn: nếu `proxyServer` theo context không hoạt động thì dừng, đổi sang
phương án mỗi proxy một tiến trình Chromium và duyệt lại kế hoạch.

Bước 6 cần bạn cung cấp proxy thật và tự nhập vào dashboard. Không gửi mật khẩu qua chat.

## 5. Rủi ro còn lại

- Relay nội bộ không yêu cầu xác thực: chương trình khác trên cùng máy dò ra cổng thì
  dùng ké được proxy.
- Mật khẩu proxy nằm dạng rõ trong `proxies.json`, như cookie trong `accounts.json`. Trên Windows,
  `chmod 600` không bảo vệ được gì.
- Proxy HTTP và SOCKS5 không mã hóa mật khẩu trên đường tới proxy.
- Ảnh tham chiếu tải từ URL do người dùng API đưa vào vẫn đi mạng trực tiếp, vì không
  thuộc tài khoản nào.
- Lúc đăng nhập để lấy cookie, trình duyệt của bạn đi mạng riêng của nó, nên IP có thể
  khác IP của proxy gắn trong gateway.
- Dùng nhiều tài khoản qua nhiều IP có thể trái điều khoản của muse.ai và dẫn tới khóa
  tài khoản.

## 6. Đã quyết và còn mở

- Đã quyết: dùng kho proxy.
- Còn mở: ai thực hiện. Mặc định Claude làm hết; muốn giao Gemini thì nói "giao cho Gemini".
