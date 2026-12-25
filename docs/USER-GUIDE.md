# Hướng dẫn sử dụng — một dự án hoàn chỉnh từ A đến Z

Tài liệu này dắt bạn đi qua **một dự án thật**, từng phase một, đúng theo thứ tự trên
thanh phase của app: **Thiết lập → Probe → Ảnh cảnh → Clip dive → Clip nối → Build**.

> Các bước thao tác trên Gemini/Flow dưới đây trùng với phần hướng dẫn gập/mở
> ("các bước thực hiện") in trên từng thẻ việc trong app.

## Chuẩn bị

1. Mở Terminal tại thư mục dự án, chạy:
   ```bash
   python3 server.py
   ```
2. Mở trình duyệt vào `http://127.0.0.1:8765`. Nhìn góc header: hai huy hiệu
   **ffmpeg** và **Pillow** phải xanh. Nếu báo "ffmpeg not found" — cài ffmpeg
   (ví dụ `brew install ffmpeg`) rồi khởi động lại server.
3. Đăng nhập sẵn hai tab trình duyệt: **gemini.google.com** (tạo ảnh) và
   **labs.google/flow** (tạo video). Kiểm tra số credits Flow còn lại — chuỗi
   6 cảnh tốn khoảng 1.100 credits ở tier Quality.

## Phase 1 — Thiết lập

1. Bấm tạo dự án mới, đặt tên (ví dụ "Trà sữa nhà làm"). App tự sinh slug.
2. Điền wizard (đã có sẵn dữ liệu mẫu thương hiệu trà sữa — có thể bấm chạy thử ngay):
   - **Chủ đề (subject)**, **tên thương hiệu**, **tông giọng (tone)**.
   - **Bảng màu**: 4–6 màu có tên; **màu nền cảnh (bgHex)** và **màu nhấn (accentHex)**.
     Bảng màu này được nhúng thẳng vào prompt để mọi cảnh cùng một hệ màu.
   - **Phong cách**: chọn 1 trong 5 — Clay diorama (mặc định), Papercraft, Glossy toy,
     Claymation, Neon night.
   - **CTA**: nút chính/phụ (nhãn + link) hiện ở cảnh cuối của trang.
   - **Bản mobile 9:16** (tùy chọn, mặc định tắt): dựng thêm chuỗi dọc riêng cho điện
     thoại — số lượt tạo video tăng khoảng gấp đôi. Xem mục "Bản mobile 9:16" bên dưới.
   - **Bảng cảnh**: 3–8 cảnh, mỗi cảnh gồm id, nhãn, mô tả chủ thể (subjectPrompt —
     tiếng Anh, vì prompt gửi cho model là tiếng Anh), điểm nhấn camera (focalPoint),
     **kiểu camera clip dive** (mặc định "mở mái nhà" cho cảnh có công trình; chọn
     "bay thấp" cho cảnh trống không có nhà — đồi chè, cánh đồng…),
     eyebrow/tiêu đề/mô tả/tags hiển thị trên trang, và màu nhấn riêng.
     **Cảnh cuối cùng là cảnh hero/finale** (sản phẩm chủ lực) — sắp thứ tự theo
     mạch kể chuyện.
3. Gửi form. Server dựng prompt phong cách hoàn chỉnh và tạo thẻ **Probe** → sang
   phase Probe. Lưu ý: sau khi đã qua Probe thì không sửa nội dung cảnh được nữa
   (muốn sửa phải làm lại Thiết lập trước khi Probe).

## Phase 2 — Probe (bắt buộc, đừng bỏ qua)

Mục đích: tốn ~1 lượt tạo để biết chắc tài khoản Flow của bạn dùng được, **trước khi**
đốt cả nghìn credits.

1. Thẻ Probe có: một ảnh test 1920×1080 do Studio tự vẽ (bấm **"Tải frame đầu"** để
   tải về) và một prompt test ngắn (bấm **"Copy prompt"**).
2. Trên Flow:
   - Mở **labs.google/flow** → **New project** → chọn chế độ **Frames to Video**.
   - Tải lên ảnh test vừa tải về làm **frame đầu**.
   - Dán prompt, chọn khung hình **16:9**, nên đặt chất lượng **1080p**, bấm tạo.
   - Tải video kết quả về máy.
3. Kéo file video vào vùng upload của thẻ. Server trích frame 0 và tính PSNR so với
   ảnh test (chỉ để tham khảo).
4. Xem video kết quả và tích hai ô xác nhận:
   - **"video KHÔNG có watermark chìm góc phải"**
   - **"frame đầu khớp ảnh gốc"**
5. Cả hai ô được tích → probe đạt → bấm **"Tiếp tục →"**. Server tạo toàn bộ thẻ
   ảnh cảnh → phase Ảnh cảnh.

**Nếu video có watermark hiển thị** (người dùng tại Việt Nam có thể bị đóng watermark
bắt buộc theo chính sách Flow): probe fail — **app không dùng được trên tài khoản này
cho trang thương mại**. Phương án thay thế là đường **Gemini API** (v2 trong
ROADMAP.md): trả phí API, không watermark hiển thị, cùng quy trình.

Nút **"Bỏ qua probe"** tồn tại cho trường hợp bạn đã probe thủ công trước đó, nhưng
app sẽ cảnh báo mạnh — tự chịu rủi ro.

## Phase 3 — Ảnh cảnh (stills, làm bằng Gemini)

Mỗi cảnh một thẻ, huy hiệu công cụ **Gemini**.

1. Bấm **"Copy prompt"** trên thẻ.
2. Trên Gemini: mở **gemini.google.com** → chọn chế độ **tạo ảnh (Nano Banana Pro)**
   → dán prompt → tạo. Prompt đã ghi rõ "Wide 16:9 landscape" — nếu ảnh ra vuông,
   yêu cầu lại khung ngang 16:9. Tải ảnh về ở độ phân giải cao nhất có thể.
3. Kéo ảnh (png/jpg/webp) vào thẻ. Server tự chuẩn hóa: cắt phủ (cover-crop) về 16:9
   rồi resize 1920×1080 thành "canvas" của cảnh — canvas này sẽ là frame đầu của clip
   dive sau này.
4. Đọc bảng kiểm tra trên thẻ:
   - **Kích thước**: là kích thước ảnh GỐC bạn upload. Cảnh báo nếu bề ngang < 1280
     (ảnh sẽ mềm khi phóng to) hoặc tỉ lệ lệch 16:9 quá 15% (cắt phủ sẽ mất nhiều
     mép ảnh).
   - Cảnh báo chỉ là gợi ý — **duyệt hay không là quyết định bằng mắt của bạn**.
5. Điều cần soi bằng mắt trước khi **Duyệt**: các cảnh có *cùng một chất liệu* không —
   cùng phong cách, cùng hệ màu, cùng hướng sáng, cùng cảm giác "mô hình thu nhỏ"?
   Sự đồng bộ giữa các cảnh quan trọng hơn độ đẹp của từng ảnh riêng lẻ.
6. Chưa ưng → bấm **"Tạo lại"** và ghi chú ngắn điều muốn chỉnh (ví dụ: "bớt chi tiết
   nền, chủ thể to hơn"). Ghi chú được nối vào cuối prompt dạng `Adjustment: <ghi chú>`
   — copy prompt mới và tạo lại. File cũ vẫn được giữ trong lịch sử.
7. Đủ "N/N đã duyệt" → **"Tiếp tục →"** → server tạo các thẻ Clip dive.

## Phase 4 — Clip dive (làm bằng Flow)

Mỗi cảnh một thẻ, huy hiệu **Flow**. Clip dive = camera từ trên cao bay sà vào trong
cảnh (Veo 3.1 ra clip 8 giây).

1. Trên thẻ: bấm **"Tải frame đầu"** (chính là canvas 1920×1080 của cảnh) và
   **"Copy prompt"**.
2. Trên Flow:
   - **labs.google/flow** → **New project** → **Frames to Video**.
   - Tải ảnh frame đầu đính kèm ở thẻ này lên làm frame đầu.
   - Dán prompt, chọn **16:9**, chất lượng **1080p**, tier Quality, bấm tạo.
   - Tải video (mp4/webm/mov) về.
3. Kéo video vào thẻ. Server kiểm tra và hiện:
   - **Kích thước**: cảnh báo nếu không phải 16:9 (±2%).
   - **Thời lượng**: cảnh báo nếu < 4 giây (quá ngắn để cuộn mượt).
   - **PSNR frame đầu (psnrStart)**: so frame 0 của clip với canvas. Cảnh báo nếu
     < 27 dB kèm dòng "frame đầu lệch ảnh gốc — kiểm tra bằng mắt".
4. **PSNR chỉ mang tính tham khảo, không bao giờ chặn duyệt.** Hãy nhìn khung so sánh
   cạnh nhau (canvas vs frame 0) trên thẻ: bố cục có trùng không, chủ thể có đúng vị
   trí không? PSNR thấp mà bố cục khớp → cứ duyệt. PSNR cao mà chuyển động xấu, camera
   cắt cảnh, biến dạng chủ thể → **"Tạo lại"** kèm ghi chú.
5. Tất cả đã duyệt → **"Tiếp tục →"**. Đây là bước then chốt: server dùng ffmpeg trích
   **frame cuối** và **frame đầu THẬT** của từng clip dive đã duyệt, rồi tạo các thẻ
   Clip nối (N−1 thẻ). Đó là lý do không thể làm clip nối trước.

## Phase 5 — Clip nối (connectors, làm bằng Flow)

Mỗi cặp cảnh liền kề một thẻ (cảnh 1→2, 2→3, …). Clip nối = camera rút lên khỏi cảnh
trước, lướt ngang thế giới thu nhỏ, hạ xuống cảnh sau.

1. Trên thẻ: bấm **"Tải frame đầu"** (= frame cuối *thật* của clip dive cảnh trước) và
   **"Tải frame cuối"** (= frame đầu *thật* của clip dive cảnh sau), rồi **"Copy prompt"**.
2. Trên Flow: **Frames to Video** như trước, nhưng lần này tải lên **cả hai** ảnh —
   frame đầu và frame cuối. Dán prompt, 16:9, 1080p, tạo, tải về.
3. Kéo video vào thẻ. Kiểm tra như clip dive, thêm:
   - **PSNR frame cuối (psnrEnd)**: so frame cuối clip với ảnh đích. Cảnh báo nếu
     < 22 dB — ngưỡng này thấp hơn vì Veo chỉ khóa "gần đúng" frame cuối; **độ lệch
     nhỏ ở cuối clip là bình thường** và đã được hiệu ứng crossfade của engine che đi.
4. Duyệt bằng mắt: mối nối vào (đầu clip) phải khớp chặt; mối nối ra (cuối clip) chỉ
   cần "gần giống" về bố cục/màu. Một clip nối tệ có thể bị từ chối vĩnh viễn: bấm
   **"Bỏ qua clip nối này"** trên thẻ (app hỏi xác nhận) — trang vẫn build được,
   engine sẽ crossfade thẳng giữa hai cảnh (chấp nhận được, kém mượt hơn). Đổi ý thì
   kéo file mới vào thẻ, phiếu sẽ hoạt động lại.
5. Tất cả đã duyệt → **"Tiếp tục →"** → phase Build.

## Phase 6 — Build

1. Bấm nút **Build site**. Server chạy nền: encode toàn bộ clip đã duyệt (làm nét nhẹ,
   H.264 crf 20, keyframe dày để tua mượt), xuất poster webp cho từng cảnh, copy engine,
   sinh `index.html`. Log chạy hiện trực tiếp trên màn hình.
2. Xong → app hiện link xem thử `/site/<slug>/index.html` và đường dẫn thư mục kết quả.
3. Mở link, cuộn thử từ đầu đến cuối ("cuộn để bay vào"): các mối nối có mượt không,
   chữ có đúng không, CTA cuối trang có hoạt động không.

## Bản mobile 9:16 (tùy chọn v1.1)

Bật ô **"Bản mobile 9:16"** trong wizard Thiết lập nếu muốn trang phục vụ điện thoại
bằng một **chuỗi video dọc render native** — đây KHÔNG phải bản crop của video ngang:
toàn bộ chuỗi dọc được tạo lại từ đầu ở khung 9:16 và khóa frame theo chính các frame
dọc đã render của nó. Chi phí: **số lượt tạo video tăng khoảng gấp đôi** (mỗi cảnh
thêm 1 clip dive dọc, mỗi mối nối thêm 1 clip nối dọc) — cân nhắc trước khi bật.

Khác biệt trong quy trình khi bật:

- **Phase Clip dive và Clip nối có gấp đôi số thẻ**: bên cạnh mỗi thẻ ngang là một
  thẻ **"Bản dọc"** tương ứng. Phải duyệt đủ CẢ hai bản mới bấm được **"Tiếp tục →"**.
- **Mỗi thẻ dọc đính canvas/frame dọc riêng**: canvas dọc 1080×1920 do Studio tự dựng
  từ canvas ngang khi chuyển sang phase Clip dive, còn frame handoff dọc được trích từ
  chính các clip dive dọc đã duyệt. Luôn tải frame từ đúng thẻ đang làm — **không
  dùng lại file ngang** của thẻ desktop.
- **Trên Flow chọn tỷ lệ 9:16** cho các thẻ "Bản dọc" (thẻ ngang vẫn 16:9 như cũ).
  Prompt của thẻ dọc đã được thêm sẵn câu bố cục dọc — cứ copy nguyên văn.
- Phase Ảnh cảnh giữ nguyên (chỉ cần ảnh ngang — canvas dọc dựng tự động từ đó).

Lưu ý khi **bỏ qua một clip nối dọc**: khác với skip bản desktop (engine chỉ
crossfade thẳng), skip một clip nối dọc khiến điện thoại **rơi về clip nối NGANG tại
mối đó** (hành vi của engine) — trông tệ hơn hẳn trên màn hình dọc. Chỉ skip khi Flow
từ chối vĩnh viễn và bạn đã thử tạo lại nhiều lần.

Trang thành phẩm vẫn là MỘT trang duy nhất: **engine tự phát hiện điện thoại và phục
vụ bản dọc** (video `-m.mp4` + poster dọc) — không phải build hai trang, không cần
cấu hình gì thêm khi deploy. Tắt tùy chọn này thì app và trang output y hệt v1.

## Trang thành phẩm nằm ở đâu, đem đi đâu?

Toàn bộ trang nằm tại **`projects/<slug>/site/`** — một thư mục tĩnh tự chứa
(`index.html`, `scrub-engine.js`, `assets/`). **Copy nguyên thư mục này lên bất kỳ
static host nào** là chạy: GitHub Pages, Netlify, Cloudflare Pages, S3, nginx, hay
`python3 -m http.server`. Host **không cần hỗ trợ byte-range** vì engine tải trọn từng
video về dạng blob rồi mới tua — không dùng streaming.

## Xử lý sự cố

| Tình huống | Cách xử lý |
|---|---|
| Flow/Gemini từ chối tạo (content filter) | Bấm "Tạo lại", ghi chú để prompt bớt yếu tố nhạy cảm: bỏ tên thương hiệu thật, tên người, logo, nhãn hiệu; mô tả chủ thể chung chung hơn. Prompt gốc đã có "no text, no logos" — giữ nguyên phần đó. Riêng clip nối bị từ chối mãi: bấm "Bỏ qua clip nối này" — trang vẫn build, engine crossfade thẳng. |
| Video Flow có watermark hiển thị góc phải | Đây chính là điều Probe kiểm tra. Tài khoản bị áp watermark (thường gặp với người dùng tại Việt Nam) → app không dùng được cho trang thương mại trên tài khoản đó. Phương án v2: backend Gemini API (Veo 3.1 qua API, trả phí, không watermark hiển thị) — xem ROADMAP.md. |
| PSNR cảnh báo đỏ nhưng nhìn khớp | Duyệt bình thường. PSNR nhạy với nhiễu/màu, mắt người mới là trọng tài — tiêu chí là bố cục. |
| Frame đầu clip lệch hẳn ảnh đưa vào | Kiểm tra lại trên Flow: có đúng chế độ Frames to Video và ảnh được gắn làm frame đầu chưa; có đúng 16:9 chưa (Flow crop nếu tỉ lệ lệch). Tạo lại. |
| Ảnh Gemini ra tỉ lệ vuông | Cảnh báo "tỉ lệ lệch >15%" sẽ hiện; yêu cầu Gemini vẽ lại khung ngang 16:9 thay vì để app cắt mất mép. |
| Huy hiệu ffmpeg đỏ / lỗi "ffmpeg not found" | Cài ffmpeg và ffprobe, khởi động lại `server.py`. |
| Muốn sửa lời thoại/cảnh sau khi đã qua Probe | v1 không hỗ trợ — tạo dự án mới hoặc sửa trực tiếp `index.html` trong `site/` sau khi build (chỉ phần chữ). |
