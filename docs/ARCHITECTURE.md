# ARCHITECTURE — Scroll-World Studio (v1)

Tài liệu kỹ thuật cô đọng. Hợp đồng chi tiết (schema, API, tên field) nằm ở
[SPEC.md](SPEC.md) — file này giải thích **vì sao** thiết kế như vậy.

## 1. Sơ đồ thành phần

```
┌──────────────────────┐        HTTP JSON + file (127.0.0.1:8765)
│  Browser UI          │◀───────────────────────────────────────────┐
│  web/index.html      │   GET /api/projects/<slug> (poll 2s)       │
│  app.js, style.css   │   POST setup/upload/approve/reject/        │
│  (vanilla JS, không  │        advance/build                       │
│   build step)        │   GET /files/... /site/...                 │
└──────────────────────┘                                            ▼
                                                     ┌──────────────────────────┐
        con người ⇅ (copy prompt / kéo file)         │  server.py               │
┌──────────────────────┐                             │  Python 3.9 stdlib       │
│  Gemini (ảnh) /      │                             │  http.server, 1 file     │
│  Flow Veo 3.1 (video)│                             │                          │
│  — web only, không   │                             │  subprocess (list args): │
│    API trên gói Ultra│                             │   ffmpeg / ffprobe       │
└──────────────────────┘                             │  Pillow: probe.png,      │
                                                     │   chuẩn hóa stills       │
                                                     └────────────┬─────────────┘
                                                                  ▼
                                             projects/<slug>/   (workspace mỗi dự án)
                                             ├── project.json   ← manifest, nguồn sự thật
                                             ├── uploads/ canvas/ frames/ probe/
                                             └── site/          ← output tĩnh tự chứa
```

Không database, không session, không auth — server bind 127.0.0.1, mọi path phục vụ
qua HTTP đều được resolve và kiểm tra prefix chống path-traversal.

## 2. Manifest là nguồn sự thật duy nhất

Toàn bộ trạng thái một dự án nằm trong **một file `project.json`**: config, danh sách
cảnh, danh sách job (prompt, trạng thái, kết quả checks, số lần thử, ghi chú reject),
trạng thái probe, phase hiện tại, buildLog. Hệ quả thiết kế:

- **Server stateless giữa các request**: mỗi thao tác = đọc manifest → biến đổi → ghi
  lại, dưới một `threading.Lock`, ghi atomic (`.tmp` rồi `os.replace`). Tắt server
  giữa chừng không mất gì; mở lại là tiếp tục đúng chỗ cũ.
- **UI stateless**: `app.js` chỉ render từ `GET /api/projects/<slug>` (poll 2 giây khi
  có thẻ đang chờ kiểm tra). Không cần đồng bộ trạng thái hai chiều.
- **Debug bằng mắt thường**: mở `project.json` là thấy toàn bộ pipeline; sửa tay được
  khi cần cứu hộ.

## 3. Phase machine

Phase chỉ tiến qua `POST .../advance`, và advance chỉ thành công khi **mọi job của
phase hiện tại đã `approved`** (riêng probe: `probe.status == "passed"`). Mỗi bước
chuyển do server tính:

| Chuyển | Điều kiện | Server tính gì khi chuyển |
|---|---|---|
| `setup` → `probe` | config + scenes hợp lệ | Resolve `stylePreamble` (điền palette vào preamble của style), tạo job `probe`; Pillow vẽ `probe/probe.png` 1920×1080 deterministic (nền phẳng + vài khối màu) |
| `probe` → `stills` | probe `passed` (2 checkbox xác nhận, hoặc skip có cảnh báo) | Tạo N job `still_<sceneId>` (`tool:"gemini"`), prompt = template `still` đã điền slot |
| `stills` → `dives` | N/N still approved | Tạo N job `dive_<sceneId>` (`tool:"flow"`, `inputs.start` = canvas). (Canvas đã được tạo ngay lúc upload: Pillow → RGB → cover-crop 16:9 → resize 1920×1080) |
| `dives` → `connectors` | N/N dive approved | **Trích frame handoff** từ từng clip dive đã duyệt: frame cuối (`-sseof -0.25`, fallback `-0.5`) → `frames/<id>_last.png`, frame đầu → `frames/<id>_first.png`; tạo N−1 job `conn_<from>_<to>` với `inputs.start = <from>_last.png`, `inputs.end = <to>_first.png` |
| `connectors` → `build` | N−1/N−1 conn approved | (chỉ đổi phase; build là hành động riêng) |
| `build` → `done` | `POST .../build` chạy xong thread nền | Encode mọi clip đã duyệt, xuất poster webp, copy `engine/scrub-engine.js`, sinh `site/index.html` với config `mountScrollWorld`; tiến độ ghi vào `buildLog` cho UI poll |

**Reject** ở mọi phase: job về `waiting`, `attempt++`, ghi chú của người dùng nối vào
prompt dạng `Adjustment: <note>`; upload cũ giữ lại làm lịch sử
(`uploads/<jobId>_r<attempt>.<ext>`).

**Chuỗi mobile 9:16 (v1.1, opt-in).** Khi `config.mobile: true`, hai phase
`dives`/`connectors` chứa CẢ hai biến thể: cạnh mỗi job desktop (`variant:"desktop"`;
field vắng mặt = desktop, tương thích ngược) là một job dọc song song
`dive_m_<sceneId>` / `conn_m_<from>_<to>` (`variant:"mobile"`). Advance chỉ thành công
khi cả desktop LẪN mobile đã `approved` (conn: approved hoặc skipped). Chi tiết:

- **Canvas dọc** dựng ở bước chuyển `stills → dives`, cạnh các canvas ngang:
  PNG 1080×1920 (`canvas/canvas_m_<sceneId>.png`); màu nền = trung bình của bốn mảng
  góc 8×8 của canvas ngang (lỗi bất kỳ → rơi về `config.bgHex`); canvas ngang được
  composite căn giữa theo chiều ngang ở **94% bề rộng** (1015 px, cao theo tỷ lệ),
  tâm nhìn đặt tại **45% chiều cao** canvas. Kết quả: diorama nằm hơi cao giữa nền
  phẳng, đủ khoảng thở trên/dưới cho khung dọc.
- **Prompt dive dọc** = `portraitClause` (templates.json) nối trước nguyên văn prompt
  dive. Checks: cảnh báo tỷ lệ nếu không phải 9:16 ±2%; `psnrStart` so với canvas dọc;
  `conn_m` có `psnrEnd` so với `frames/m_<to>_first.png`. Ngưỡng cảnh báo y hệt §5.
- **Frame handoff mobile** trích từ chính các clip dive DỌC đã duyệt (cùng công thức
  ffmpeg §5) → `frames/m_<id>_last.png` / `frames/m_<id>_first.png`.
- Skip một `conn_m`: hợp lệ như conn desktop, nhưng điện thoại sẽ rơi về connector
  NGANG tại mối đó (hành vi engine) — UI cảnh báo vì tệ hơn skip desktop.

## 4. Luật mối nối (seam law)

> Endpoint của clip nối **luôn là frame đã render thật**, trích bằng ffmpeg từ clip
> dive đã duyệt — **không bao giờ** dùng ảnh tĩnh gốc.

Veo diễn giải lại ảnh đầu vào: frame cuối thực tế của một clip dive khác với canvas
ban đầu (ánh sáng, chi tiết, vị trí camera). Nếu lấy ảnh tĩnh làm điểm đầu clip nối,
mối nối sẽ "nhảy" thấy rõ khi cuộn. Chuỗi liền mạch chỉ tồn tại khi *frame cuối clip k
≡ frame đầu clip k+1* theo đúng pixel nguồn — đây là lý do tồn tại của thứ tự 3 vòng
stills → dives → connectors, và của bước trích frame trong chuyển phase
`dives → connectors`. Frame đầu Veo khóa chặt (ngưỡng cảnh báo 27 dB); frame cuối chỉ
"gần đúng" (ngưỡng 22 dB) — phần lệch còn lại do crossfade của engine che.

**Luật khóa frame theo TỪNG chuỗi (v1.1).** Chuỗi dọc tuân đúng luật trên nhưng với
frame của CHÍNH nó: endpoint của clip nối dọc luôn là `frames/m_<from>_last.png` /
`frames/m_<to>_first.png` — trích từ các clip dive DỌC đã duyệt, không bao giờ là
frame ngang, càng không phải ảnh crop từ bản ngang. Hai chuỗi ngang/dọc là hai thế
giới render độc lập (Veo diễn giải mỗi khung hình khác nhau); trộn frame giữa hai
chuỗi sẽ phá mối nối y như dùng ảnh tĩnh gốc.

## 5. QA math

PSNR tính bằng chính ffmpeg (không cần numpy):

```
ffmpeg -i A.png -i B.png -filter_complex "[0][1]scale2ref[a][b];[a][b]psnr" -f null -
```

parse `average:([0-9.]+|inf)` từ stderr; `inf` → 99.0. `scale2ref` đưa hai ảnh về cùng
kích thước trước khi so. Áp dụng: probe (frame 0 vs probe.png), dive (`psnrStart`:
frame 0 vs canvas, cảnh báo < 27), connector (thêm `psnrEnd`: frame cuối vs
`<to>_first.png`, cảnh báo < 22). **PSNR chỉ cảnh báo, không bao giờ chặn duyệt** —
nó nhạy với nhiễu và dịch màu, trong khi tiêu chí thật là bố cục; con người quyết định
bằng mắt qua khung so sánh side-by-side trên UI.

Trích frame: đầu `-ss 0 -frames:v 1 -q:v 2`; cuối `-sseof -0.25 -frames:v 1`
(rỗng thì thử lại `-sseof -0.5`).

## 6. Encode — thông số và lý do

```
ffmpeg -y -i upload -an -vf "unsharp=5:5:0.8:5:5:0.0" -c:v libx264 -preset slow \
  -crf 20 -pix_fmt yuv420p -g 8 -keyint_min 8 -sc_threshold 0 \
  -movflags +faststart site/assets/vid/<id>.mp4
```

| Cờ | Lý do |
|---|---|
| `-an` | Bỏ audio — engine tua video theo scroll, không bao giờ phát tiếng; nhẹ file |
| `unsharp=5:5:0.8` | Làm nét nhẹ, bù độ mềm cố hữu của video tạo sinh |
| `-crf 20 -preset slow` | Chất lượng cao ổn định theo nội dung, kích thước hợp lý cho web |
| `-pix_fmt yuv420p` | Decode được trên mọi trình duyệt/thiết bị |
| `-g 8 -keyint_min 8 -sc_threshold 0` | **Cốt lõi của scrub**: keyframe đều đặn mỗi 8 frame, tắt keyframe tự phát theo scene-cut → GOP ngắn và đồng đều → `currentTime` seek gần như tức thời và chính xác khi người dùng cuộn qua lại từng frame |
| `-movflags +faststart` | Đưa moov atom lên đầu file — metadata sẵn sàng ngay khi có bytes đầu tiên |
| **Blob-seek** (phía engine) | `scrub-engine.js` fetch trọn từng mp4 thành blob URL rồi mới gắn vào `<video>` → mọi thao tác seek chạy trên dữ liệu local, không phụ thuộc mạng; host tĩnh **không cần hỗ trợ HTTP Range**. Kết hợp GOP-8 cho random access mượt |

Poster: canvas → webp bằng libwebp của ffmpeg (fallback PNG nếu encode fail) →
`site/assets/<sceneId>.webp` — hiển thị tức thời trong lúc blob video đang tải.

### Encode mobile (v1.1, chỉ khi `config.mobile: true`)

```
ffmpeg -y -i upload -an -vf "scale=720:-2,unsharp=5:5:0.8:5:5:0.0" -c:v libx264 -preset slow \
  -crf 23 -pix_fmt yuv420p -g 4 -keyint_min 4 -sc_threshold 0 \
  -movflags +faststart site/assets/vid/<sceneId|connN>-m.mp4
```

| Khác desktop | Lý do |
|---|---|
| `scale=720:-2` | Khung dọc 720×1280 — đủ nét cho màn hình điện thoại, file nhỏ hơn hẳn; `-2` giữ chiều cao chẵn cho yuv420p |
| `-crf 23` | Nén mạnh hơn desktop (crf 20) — chấp nhận được ở kích thước hiển thị nhỏ, bù cho chi phí keyframe dày bên dưới |
| `-g 4 -keyint_min 4` | GOP dày gấp đôi desktop: **decoder phần cứng trên điện thoại seek chậm hơn desktop**, GOP 4 frame giữ `currentTime` seek gần tức thời khi scrub trên máy yếu; bitrate của keyframe dày được khung 720 nhỏ bù lại |

Poster mobile (`stillMobile`): **frame 0 của chính clip dive dọc ĐÃ DUYỆT** (không
phải canvas dọc) → webp → `site/assets/<sceneId>-m.webp` — canvas dọc là ảnh ghép
tổng hợp, chỉ frame 0 thật của clip mới khớp pixel với điểm video bắt đầu, nên cú
hoán poster→video của engine không "nhảy". Wiring vào site: `sections[i].clipMobile`
+ `sections[i].stillMobile`, mảng `connectorsMobile` (skip/chưa duyệt → `null` —
điện thoại rơi về connector ngang tại mối đó). Mobile tắt → các key này hoàn toàn
vắng mặt, output v1 giữ nguyên từng byte.

## 7. Đường tiến hóa v2

Toàn bộ giá trị của kiến trúc này nằm ở chỗ **phase machine không biết asset đến từ
đâu**. v1: job card thủ công — trạng thái `waiting` nghĩa là "chờ con người dán prompt
vào Flow và upload lại". v2: thay đúng một lớp đó bằng **gọi Gemini API** — Nano Banana
Pro cho stills, **Veo 3.1 với tham số `image` + `lastFrame`** cho dive/connector
(khớp 1:1 với `inputs.start`/`inputs.end` hiện có) — job tự chuyển
`waiting → uploaded` khi API trả file về. Manifest, checks PSNR, bước duyệt của con
người, trích frame handoff và build **giữ nguyên không đổi**; chỉ "ai bấm nút tạo"
là thay đổi. Đây cũng là lối thoát cho tài khoản bị Flow áp watermark hiển thị
(người dùng tại Việt Nam): đường API không gặp giới hạn đó.
