# Runbook Vận Hành Render & Checker (`clean-webhook-checker`)

> Tài liệu này giúp chủ hệ thống và bất kỳ người vận hành nào duy trì toàn bộ pool Render Checker **chạy liên tục 1 năm không phụ thuộc AI**.

---

## 1. Danh sách toàn bộ Node (10 Render + 1 HF đã tắt)

Tất cả **10/10 node Render** cùng nối `autoDeploy: yes` vào repo GitHub `https://github.com/usercuong77/clean-webhook-checker` (nhánh **`main`**).

| Nhóm / Tên Service | URL công khai | Service ID | Workspace (`tea-*`) | `REQUIRE_API_KEY` | Token trong `render_api_tokens.txt` | Trạng thái / Ghi chú |
|---|---|---|---|---|---|---|
| `clean-webhook-checker-auto-34bd3414` | `https://clean-webhook-checker-auto-34bd3414.onrender.com` | `srv-d8t2gfm7r5hc73eekb3g` | `tea-d8t280e7r5hc73eealt0` | **Bật (`1`)** | Có (dòng 1) | Active; self-register D1; có thể bật `WATCHDOG_ENABLED=1` |
| `clean-webhook-checker-auto-0f2034b4` | `https://clean-webhook-checker-auto-0f2034b4.onrender.com` | `srv-d8t2h437uimc73dbnh7g` | `tea-d8t291u8bjmc73e77tgg` | **Bật (`1`)** | Có (dòng 2) | Active; self-register D1; node watchdog dự phòng thứ 2 |
| `clean-webhook-checker-auto-d6c11502` | `https://clean-webhook-checker-auto-d6c11502.onrender.com` | `srv-d8t2hrb7uimc73dbo7cg` | `tea-d8t2a31o3t8c73d8eek0` | **Bật (`1`)** | Có (dòng 3) | Active; self-register D1 |
| `clean-webhook-checker-auto-29c953c4` | `https://clean-webhook-checker-auto-29c953c4.onrender.com` | `srv-d8t2ifj6sc1c73e2qrrg` | `tea-d8t2adreo5us73d8k8b0` | **Bật (`1`)** | Có (dòng 4) | Active; self-register D1 |
| `clean-webhook-checker-a6` | `https://clean-webhook-checker-a6.onrender.com` | `srv-d87jqb9s16ns73a8oqc0` | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; có self-register D1 |
| `clean-webhook-checker` (primary) | `https://clean-webhook-checker.onrender.com` | *(chưa rõ)* | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; thiếu env self-register |
| `clean-webhook-checker-a2` | `https://clean-webhook-checker-a2.onrender.com` | *(chưa rõ)* | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; thiếu env self-register |
| `clean-webhook-checker-a3` | `https://clean-webhook-checker-a3.onrender.com` | *(chưa rõ)* | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; thiếu env self-register |
| `clean-webhook-checker-a4` | `https://clean-webhook-checker-a4.onrender.com` | *(chưa rõ)* | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; thiếu env self-register |
| `clean-webhook-checker-a5` | `https://clean-webhook-checker-a5.onrender.com` | *(chưa rõ)* | *(tài khoản cũ)* | **Tắt (`nokey=200`)** | **Chưa có** | Active; thiếu env self-register |
| `clean-hf-checker-a1` (HuggingFace) | `https://cuong777-clean-hf-checker-a1.hf.space` | `hf-a1` | N/A | N/A | N/A | **Đã tắt (`enabled=0` trong D1)**, trả `503`. **KHÔNG xóa dòng D1** nếu env `RENDER_CHECKER_URLS`/`RENDER_POOL_URLS` của Worker vẫn còn URL HF (vì Worker dùng danh sách `render_services` để chặn env fallback). |

> **Cảnh báo nguồn code:** Chỉ nhánh `main` của `Bot Workspace/07-ai-rebuild-clean/03-deploy/render/clean-webhook-checker` là code production thật. Thư mục `02-render-service/` chỉ là bản tham khảo cũ, **không** copy đè sang `clean-webhook-checker/`.

---

## 2. Biến môi trường quan trọng & Giá trị chuẩn

| Biến env | Giá trị khuyến nghị | Ý nghĩa |
|---|---|---|
| `REQUIRE_API_KEY` | `"1"` *(trên node đã có key)* | Bắt buộc kiểm tra `x-api-key` với mọi API checker (`/health`, `/webhook/*` vẫn public) |
| `UID_CHECKER_API_KEY` | *(trùng `RENDER_API_KEY` của CF Worker)* | Không in giá trị secret ra log/git |
| `REALTIME_BULK_UID_MAX_WORKERS` | `"6"` *(vùng an toàn `4–8`)* | Số thread đồng thời trong `/realtime/check-bulk` trên 1 node |
| `REALTIME_HTTP_POOL` | `"1"` *(tắt bằng `"0"`)* | Bật pool `httpx` HTTP/1.1 keep-alive; đặt `"0"` để rollback về `requests.get` tức thì |
| `REALTIME_429_BACKOFF` | `"1"` | Giảm tốc nhẹ khi gặp HTTP 429 / Graph rate-limit, luôn trả `UNKNOWN` |
| `REALTIME_BULK_UID_CACHE_TTL_SEC` | `"20"` | Cache ngắn hạn (giây) chỉ cho `LIVE`/`DIE` trong `/realtime/check-bulk` (`0` = tắt) |
| `MODE1_HTTP_POOL_MAX_AGE_SEC` | `"1800"` | Tự làm mới kết nối `httpx` sau 30 phút (hoặc `MODE1_HTTP_POOL_MAX_USES=10000`) |
| `PROFILE_NAME_LOOKUP_ENABLED` | `"0"` | Tắt probe lấy tên khi `/check` để tiết kiệm request FB |
| `CLOUDFLARE_RENDER_REGISTER_URL` | `.../admin/render/register` | URL Worker để node tự đăng ký vào D1 khi khởi động (retry 5s/15s/45s) |
| `RENDER_REGISTRATION_SECRET` | *(bí mật chung Worker)* | Xác thực tự đăng ký + cookie pool + watchdog Worker |
| `WATCHDOG_ENABLED` | `"0"` *(chỉ `"1"` trên tối đa 2 node)* | Bật luồng giám sát CF cron (`>10p` im hoặc thiếu `lastRun` >=3 lần) & cookie FB (`live<=1`) |
| `LEAD_TELEGRAM_BOT_TOKEN` / `LEAD_TELEGRAM_CHAT_ID` | *(tùy chọn dự phòng trên Render)* | Nếu có, watchdog gửi Telegram trực tiếp; **mặc định không cần**, watchdog relay an toàn qua Worker `POST /internal/watchdog-alert` bằng `RENDER_REGISTRATION_SECRET` |

---

## 3. Quy trình thêm Node mới (mục tiêu mở rộng 10 -> 100 Node Free)

1. **Giới hạn sống còn của Render Free:** Mỗi tài khoản/workspace chỉ có **750 giờ miễn phí/tháng** (`1` tháng 31 ngày = `744 giờ` -> chỉ dư `6 giờ`).
   - **BẮT BUỘC:** **1 tài khoản Render Free = tối đa 1 Web Service chạy 24/7**. Tuyệt đối không tạo node test hoặc preview service trong cùng workspace production (sẽ gây `render_free_hours_suspended`).
2. **Tạo hàng loạt bằng script chuẩn (`Render Auto-Provision`):**
   - Dùng `.\provision_from_token_file.ps1` (mỗi dòng 1 Render API token trong `render_api_tokens.txt`, tự lọc trùng workspace theo `ownerId`) hoặc `.\provision_render_pool.ps1` (`render_accounts.local.json`).
   - **Kiểm tra cấu hình trước khi `-Apply`:**
     - Sửa `REALTIME_BULK_UID_MAX_WORKERS` từ `"10"` về **`"6"`** trong `render_service.local.json` / `render_service.example.json` (tránh nghẽn CPU 0.15 vCPU trên node mới).
     - `render_env_export.local.txt` (25 biến) hiện **chưa gồm** `UID_CHECKER_API_KEY`, `REQUIRE_API_KEY`, `WATCHDOG_ENABLED`: phải bổ sung `REQUIRE_API_KEY="1"`, `UID_CHECKER_API_KEY` (khớp Worker `RENDER_API_KEY`) và `WATCHDOG_ENABLED="0"` vào `envOverrides` hoặc file env trước khi chạy `-Apply`.
   - Chạy kiểm tra token & kế hoạch dry-run trước: `.\provision_from_token_file.ps1 -ValidateOnly`, rồi `.\provision_from_token_file.ps1` (mặc định DRY-RUN, có ghi báo cáo JSON vào `reports/`), chỉ khi đúng mới thêm `-Apply`.
3. **Tự đăng ký D1 & Keep-alive 100 Node trên Cloudflare Worker:**
   - **Tự đăng ký (`POST /admin/render/register`):** Worker chấp nhận mọi node có `RENDER_REGISTRATION_SECRET`, upsert `render_services` (`enabled=1`), bỏ qua ghi D1 trùng lặp trong `CLOUDFLARE_RENDER_REGISTRY_HEARTBEAT_SEC = 900s` (15 phút), cache pool `30s` trong bộ nhớ Worker. Node khởi động lại retry `5s / 15s / 45s` (`render_registration.py`). Lưu ý: mỗi lần `git push main`, cả `N` node sẽ auto-deploy gần như đồng thời (`~100` D1 write — an toàn trong hạn mức 100k writes/ngày miễn phí).
   - **Tính toán Keep-alive 100 Node (`render_keepalive.ts` + `wrangler.toml`):** Công thức `perRun = min(pool.length, cap, ceil(pool.length / cycle))` với `INTERVAL_MIN = "10"`, `MAX_PER_RUN = "12"` (`cap` tối đa cho phép trong code: `15`, `cycle` tối đa `14`).
     - Ở **100 node**: `perRun = min(100, 12, ceil(100/10)) = 10` ping `/health` mỗi phút -> phủ đủ `100` node mỗi **10 phút** (an toàn dưới ngưỡng ngủ 15 phút của Render Free), tốn **10/50** subrequest mỗi lần cron chạy.
     - Trần thiết kế mặc định: `12 * 10 = 120` node (trần cứng code `15 * 14 = 210` node).
     - **Ngân sách subrequest Free (50 fetch/invocation):** `runScheduled()` chạy chung `handleRenderKeepAlive` (10 fetch) với UID cron, Tick, Post, Viplike, Broadcast. Giữ `CLOUDFLARE_UID_CRON_GROUP_COUNT = "6"` (giới hạn 6 kết nối đồng thời của Worker Free) để dù pool 100 node vẫn chia lượt quay vòng mà không vượt trần kết nối/subrequest.

---

## 4. Quy trình Rollback khẩn cấp

1. **Tắt nhanh pool `httpx` KHÔNG cần deploy lại code (~5 giây):**
   - Dùng Render Dashboard hoặc API **cập nhật 1 biến duy nhất** `REALTIME_HTTP_POOL` = `"0"` rồi nhấn **Manual Deploy** / `POST /v1/services/{id}/deploys`.
2. **Rollback cả phiên bản code:**
   - Trên Render Dashboard -> mục **Events / Deploys** -> bấm **Rollback to this deploy** tại commit ổn định trước đó (`be7533102943` hoặc `pre-claude-20261207`), **HOẶC** dùng `git revert` trên nhánh `main` repo `usercuong77/clean-webhook-checker`.
3. **CẤM dùng `PUT /services/{id}/env-vars` ghi đè cả mảng** (kể cả `sync_render_env.ps1` không đủ env) — chỉ cập nhật từng biến bằng `PUT /v1/services/{id}/env-vars/{envVarKey}` để không làm mất 26 env sẵn có.

---

## 5. Cách đổi Cookie Facebook (khi báo `cookie_low` hoặc `live=0`)

1. **Kiểm tra:** Gửi `/cookies` trên bot Telegram (hoặc gọi `GET /cookies/status` kèm header `x-api-key`) để xem `live/total`. Lưu ý: `/check` và `/realtime/check-bulk` (`LIVE`/`DIE`) **không dùng cookie**; chỉ `/checktick` (hồ sơ khóa) và `/checkpost` cần cookie sống.
2. **Nạp cookie mới:** Lấy 2–5 cookie Facebook tài khoản phụ đang đăng nhập bình thường (chứa tối thiểu `c_user` và `xs`), gửi vào chat admin bot Telegram bằng lệnh `/addcookie` (Worker lưu vào D1 cookie pool).
3. **Làm mới cache tức thì (nếu cần):** Nếu pool vừa cập nhật trong D1 mà node chưa hết TTL `UID_CHECKER_REMOTE_COOKIE_TTL_SEC`, gọi `POST /cookies/reload` (kèm `x-api-key`) hoặc đợi tự hết TTL. Sau đó chạy `/cookies` xác nhận `live > 0`.

---

## 6. Bảng lỗi thường gặp -> Cách xử lý

| Dấu hiệu / Lỗi | Nguyên nhân hay gặp | Cách xử lý chuẩn |
|---|---|---|
| `[WATCHDOG] Cookie Facebook sap het/da chet: live=0/5` | Cookie FB hết hạn / checkpoint | Làm theo Mục 5 (`/addcookie` -> `/cookies`), tối đa 1 cảnh báo/24h |
| `[WATCHDOG] Cloudflare UID cron im lang ...` hoặc `missing_lastrun` | Worker cron bị tắt, nghẽn khóa D1, hoặc Worker mất kết nối | Kiểm tra `GET /internal/watchdog-status` và log Cloudflare Worker (`wrangler tail`); kiểm tra bảng D1 `uid_realtime_cron_lock` |
| `HTTP 429` hoặc `UNKNOWN > 5%` khi check UID hàng loạt | Facebook giới hạn tần suất tạm thời hoặc `MAX_WORKERS` quá cao | Giảm `REALTIME_BULK_UID_MAX_WORKERS` (`6` -> `4`); giữ `REALTIME_429_BACKOFF=1`; kiểm tra `MAX_PER_GROUP` Worker (`<= 250`) |
| `502 / 503` hoặc timeout trên 1 node Render | Node vừa cold-start hoặc pool `httpx` gặp sự cố | Đợi `10–30s` cho keepalive/boot xong; nếu kéo dài, đặt `REALTIME_HTTP_POOL="0"` trên node đó rồi redeploy |
| Node báo `render_free_hours_suspended` | Tạo nhầm từ 2 service trở lên trong 1 tài khoản Free (`750h/tháng`) | Xóa ngay service phụ/test; chỉ giữ **đúng 1** Web Service trên mỗi workspace |
| `/checktick` trả `profileState=AUTH_WALL` / `verificationKnown=false` | Hồ sơ khóa công khai và cookie đang `dead` (`0/5`) | Nạp cookie sống qua `/addcookie`; nếu profile công khai vẫn không có badge, thử nút **Check kỹ** |
| Watchdog không báo khi Cloudflare sập hoàn toàn | Relay qua `/internal/watchdog-alert` phụ thuộc chính Worker Cloudflare | Tạo 1 bot cảnh báo phụ qua BotFather và nạp `LEAD_TELEGRAM_BOT_TOKEN` + `LEAD_TELEGRAM_CHAT_ID` lên 2 node watchdog |

---

## 7. Lệnh Smoke Check 10 Node (`health` + `version`, không in secret)

Chạy trực tiếp trên PowerShell (Windows):

```powershell
@("https://clean-webhook-checker-auto-34bd3414.onrender.com","https://clean-webhook-checker-auto-0f2034b4.onrender.com","https://clean-webhook-checker-auto-d6c11502.onrender.com","https://clean-webhook-checker-auto-29c953c4.onrender.com","https://clean-webhook-checker-a6.onrender.com","https://clean-webhook-checker.onrender.com","https://clean-webhook-checker-a2.onrender.com","https://clean-webhook-checker-a3.onrender.com","https://clean-webhook-checker-a4.onrender.com","https://clean-webhook-checker-a5.onrender.com") | ForEach-Object { try { $r = Invoke-RestMethod "$_/health" -TimeoutSec 10; "{0,-56} ok={1} ver={2} code={3}" -f $_,$r.ok,$r.version,$r.codeVersion } catch { "{0,-56} ERR={1}" -f $_,$_.Exception.Message } }
```

*(Ghi chú: `/health` công khai nên không cần API key; với 4 node `auto-*`, kiểm tra commit deploy chính xác bằng Render API `/v1/services/{id}/deploys?limit=1` sử dụng token trong `render_api_tokens.txt`, không in token ra màn hình).*

---

## 8. Việc chủ hệ thống cần làm (khi rảnh)

1. **Nạp lại Cookie Facebook (hiện `5/5` đã chết):** theo hướng dẫn tại **Mục 5**.
2. **Cung cấp Render API token (hoặc bật tay trên Dashboard) cho 6 node cũ (`primary`, `a2..a6`):**
   - Vào từng tài khoản Render của 6 node này -> *Account Settings -> API Keys* -> tạo token và thêm vào `render_api_tokens.txt` (hoặc vào thẳng tab *Environment* của từng service trên Dashboard):
     - Thêm `UID_CHECKER_API_KEY` = *(trùng key của `auto-*` / `RENDER_API_KEY` Worker)*.
     - Thêm `REQUIRE_API_KEY` = `"1"`.
     - *(Nên thêm trên `primary`, `a2..a5`):* `CLOUDFLARE_RENDER_REGISTER_URL` & `RENDER_REGISTRATION_SECRET` để tự đăng ký lại D1 khi restart.
     - Sau khi lưu env, nhớ bấm **Manual Deploy -> Deploy latest commit** để service nạp env mới.
3. **(Tùy chọn miễn phí) Cắm UptimeRobot / Cron-job.org cho 2 node Watchdog & bot cảnh báo dự phòng:**
   - Khi đã bật `WATCHDOG_ENABLED="1"` trên `auto-34bd3414` và `auto-0f2034b4`, tạo 1 monitor HTTP miễn phí (chu kỳ 5 phút) gọi `GET https://clean-webhook-checker-auto-34bd3414.onrender.com/health` để giữ node watchdog thức 24/7 ngay cả nếu Cloudflare cron ngưng quá 15 phút.
   - **Giới hạn đã biết của relay Worker:** Mặc định watchdog gửi cảnh báo qua `POST /internal/watchdog-alert` của Cloudflare Worker (không giữ token Telegram trên Render). Nếu **chính Cloudflare Worker hoặc mạng Cloudflare chết hoàn toàn**, relay sẽ không gửi được Telegram — muốn phòng nốt ca này, chủ hệ thống tạo thêm 1 bot cảnh báo phụ qua BotFather và nạp `LEAD_TELEGRAM_BOT_TOKEN` + `LEAD_TELEGRAM_CHAT_ID` lên 2 node watchdog.
