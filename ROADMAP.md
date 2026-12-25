# ROADMAP — Scroll-World Studio

Mục tiêu: ứng dụng local "human-in-the-loop" — hệ thống sinh phiếu việc (prompt +
frame), người dùng tạo asset thủ công bằng Gemini/Flow (gói Google AI Ultra), upload
lại, hệ thống kiểm tra – trích frame – encode – lắp trang scroll-world hoàn chỉnh.

Đặc tả kỹ thuật bắt buộc: [docs/SPEC.md](docs/SPEC.md). Quy ước làm việc: [AGENTS.md](AGENTS.md).

## Phân công agent

| Giai đoạn | Agent | Nhiệm vụ | Sản phẩm | Trạng thái |
|---|---|---|---|---|
| P0 — Nền móng | **Kiến trúc sư** (main agent) | Nghiên cứu scroll-world + Google Ultra, chốt kiến trúc, viết SPEC/ROADMAP/AGENTS, vendor engine MIT | `docs/SPEC.md`, `ROADMAP.md`, `AGENTS.md`, `engine/` | ✅ Xong |
| P1 — Backend | **A1 Backend** | `server.py` theo SPEC §2–§7, §9 (stdlib, phase machine, upload, ffmpeg, build) | `server.py` | ✅ Xong |
| P1 — Frontend | **A2 Frontend** | UI tiếng Việt theo SPEC §10 (wizard, job cards, QA so sánh, build screen) | `web/` | ✅ Xong |
| P1 — Prompts | **A3 Prompts** | Chuyển template từ skill gốc sang JSON cho flow thủ công 16:9 (SPEC §8) | `studio/templates.json` | ✅ Xong |
| P1 — Docs | **A4 Docs** | README + kiến trúc + hướng dẫn sử dụng từng bước với Flow/Gemini | `README.md`, `docs/ARCHITECTURE.md`, `docs/USER-GUIDE.md` | ✅ Xong |
| P1 — Skill | **A5 Skill** | SKILL.md để Claude Code điều phối được toàn bộ flow (mức 0: outbox/inbox không cần UI, hoặc lái Studio qua API) | `skills/flow-studio/SKILL.md` | ✅ Xong |
| P2 — Tích hợp | **A6 Integrator** | Chạy thật, viết + chạy `scripts/e2e.py` (SPEC §11), sửa đến khi PASS | `scripts/e2e.py`, các bản vá | ✅ Xong |
| P3 — Kiểm định | **A7 Reviewer** | Đọc với con mắt người mới theo README, soát bug/logic/UX, KHÔNG sửa — chỉ báo cáo | Danh sách defect | ✅ Xong |
| P3 — Sửa lỗi | **A8 Fixer** | Sửa các defect đã xác nhận, chạy lại e2e | Bản vá + e2e PASS | ✅ Xong |
| P4 — Bàn giao | **Kiến trúc sư** | Tổng hợp, hướng dẫn chạy, cập nhật roadmap | Báo cáo cuối | ✅ Xong |
| P5 — v1.1 Mobile | **B1 Backend / B2 Frontend / B3 Templates & Docs / B4 Integrator** | Chuỗi mobile 9:16 native theo SPEC §13: job biến thể dọc (`dive_m_*`/`conn_m_*`), canvas dọc, `portraitClause`, encode `-m.mp4`, `clipMobile`/`stillMobile`/`connectorsMobile`, e2e mobile | `server.py`, `web/`, `studio/templates.json`, docs + skill, `scripts/e2e.py` | ✅ Xong |

## Backlog

- **v1.2** — Kiến trúc A (one continuous forward take) cho art photoreal.
- **v1.3** — Knockout nền (dùng `engine/knockout.py`) cho hiệu ứng đảo nổi.
- **v2** — Backend Gemini API (Veo 3.1 + Nano Banana Pro) tự động hoàn toàn,
  tận dụng $40–100/tháng Cloud credits kèm gói Ultra; giữ nguyên phase machine,
  chỉ thay "phiếu việc thủ công" bằng gọi API.

## Điều kiện tiên quyết phía người dùng (trước khi dùng thật)

1. Gói Google AI Ultra còn credits Flow (chain 6 cảnh ≈ 1.100 credits ở tier Quality;
   bật bản mobile 9:16 thì số lượt tạo video ~gấp đôi — 6 cảnh ≈ 28 lượt tạo sinh).
2. **Chạy bước Probe trong app** (bắt buộc): tạo 1 clip Frames-to-Video thử để xác
   nhận (a) không có watermark hiển thị trên tài khoản của bạn — lưu ý người dùng
   tại Việt Nam có thể bị đóng watermark bắt buộc theo chính sách Flow, và
   (b) frame đầu khóa đúng ảnh đưa vào. Probe fail → cân nhắc đường Gemini API (v2).
