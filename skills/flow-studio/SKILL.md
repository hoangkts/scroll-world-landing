---
name: flow-studio
description: Orchestrate Scroll-World Studio — the human-in-the-loop pipeline that turns Gemini (Nano Banana Pro) stills and Flow (Veo 3.1) clips into a scroll-scrubbed landing page. Use when the user wants to build a scroll-world site, run the Studio, or process Flow/Gemini downloads through the probe → stills → dives → connectors → build phases.
allowed-tools: Bash, Read, Write, Edit, AskUserQuestion
---

# Flow Studio — orchestration skill

You are the producer. The user is the only one who can click "generate" (Google AI
Ultra is web-only: Gemini app + Flow, no API). You prepare exact prompts + input
frames, the user generates and downloads, you validate, extract handoff frames,
advance phases, and assemble the site.

ROOT = the repo directory containing `server.py` (this skill lives at
`ROOT/skills/flow-studio/`). All conversation with the user is in **Vietnamese**.
All prompt text handed to Gemini/Flow stays in **English**. Never edit `ROOT/engine/*`.

## Iron laws (both modes)

1. **Seam law (MUST).** A connector's endpoints are ALWAYS real rendered frames of
   the neighboring dives — `frames/<from>_last.png` and `frames/<to>_first.png`,
   extracted with ffmpeg from the *approved* dive clips. Never use the original
   canvas/still as a connector endpoint. A connector generated before both its
   neighbor dives are approved is invalid — regenerate it.
2. **Probe first.** No real generation before the probe clip passes. Accounts in
   Vietnam may get a **forced visible watermark** (bottom-right) on Flow output —
   the probe exists to catch this before credits are burned. If the probe shows a
   watermark: stop, tell the user, recommend the Gemini API path (ROADMAP v2).
3. **8s reality.** Flow "Frames to Video" (Veo 3.1) produces ~8s clips. The first
   frame locks tightly to the input image; the last frame is only approximate.
   Don't promise other durations; the engine's crossfade covers small end drift.
4. **PSNR is advisory, composition is the human call.** psnrStart < 27 or
   psnrEnd < 22 is a warning to relay ("frame đầu lệch ảnh gốc — kiểm tra bằng
   mắt"), never a block. Only the user's eye approves or rejects.
5. **Re-roll etiquette.** When a result looks off, reject WITH a short note of the
   fix (it is appended to the prompt as `Adjustment: <note>`). Expect ~15–20% of
   clips to need a re-roll — tell the user to budget Flow credits for it.

## The interview (before setup, both modes)

- **Subject: OPEN question.** Ask in Vietnamese, free-form — e.g. "Bạn muốn dựng
  thế giới cuộn cho thương hiệu/chủ đề gì? Kể mình nghe một chút." NEVER present
  invented multiple-choice subjects.
- **Style & camera: AskUserQuestion.** Read `ROOT/studio/templates.json` and offer
  the real style keys (clay / papercraft / toy / claymation / neon) with their
  Vietnamese labels; per scene, the camera variant (`dive` = mái nhà mở ra, vs
  `diveOpen` = bay thấp qua cảnh trống, for scenes with no building); and scene
  count (3–8, last scene = hero/finale).
- **Mobile 9:16: AskUserQuestion — always ask, never silently generate both.**
  Two options, with the cost stated in the option text:
  (a) "Chỉ bản desktop 16:9" (mặc định) — v1 behavior exactly;
  (b) "Thêm bản mobile 9:16 — chuỗi dọc render riêng, ~2× số lượt tạo video".
  The answer sets `config.mobile` (bool, default false). Doubling the user's Flow
  spend is never your call to make on their behalf.
- From the subject, DRAFT the rest and confirm: brandName, tone, palette (4–6
  `{name,hex}`), bgHex, accentHex, ctaPrimary/ctaSecondary (Vietnamese labels),
  and per scene: `id` ([a-z0-9-]), `label`, `subjectPrompt` (English),
  `camera` (`"dive"` default | `"diveOpen"` — the answer from the camera
  question above; goes into the setup body and selects the dive prompt
  template), `focalPoint` (English), `eyebrow`/`title`/`body`/`tags`
  (Vietnamese copy), `accent` hex. Schema: SPEC §4.

---

## MODE 1 — Drive the Studio UI (preferred)

Use when the Studio app is available. The user uploads and approves in the
browser; you drive setup, phase advances, and interpretation via the API.

1. **Health check / start.**
   `curl -s http://127.0.0.1:8765/api/health`
   If it fails, start the server in the background: `python3 ROOT/server.py`
   then re-check health. Confirm `ffmpeg: true` (and `pillow: true`) before
   proceeding; tell the user to open http://127.0.0.1:8765.
2. **Create project + setup.** After the interview:
   ```
   curl -s -X POST http://127.0.0.1:8765/api/projects \
     -H 'Content-Type: application/json' -d '{"name":"<tên dự án>"}'
   ```
   Take `slug` from the response, write the `{config, scenes}` body to a temp
   file, then:
   ```
   curl -s -X POST http://127.0.0.1:8765/api/projects/<slug>/setup \
     -H 'Content-Type: application/json' --data-binary @setup.json
   ```
   (Send `styleKey`; the server resolves `stylePreamble`.) Phase → `probe`.
3. **Probe round.** Tell the user: mở thẻ Probe, tải `probe/probe.png`, chạy
   Frames-to-Video trên Flow với prompt trên thẻ, upload clip lại vào Studio.
   Explain the two checkboxes (không watermark chìm góc phải / frame đầu khớp).
   When the user confirms both by eye you may call:
   ```
   curl -s -X POST http://127.0.0.1:8765/api/projects/<slug>/probe/confirm \
     -H 'Content-Type: application/json' -d '{"watermarkClear":true,"frameLock":true}'
   ```
   Then `POST .../advance`. Discourage `{"skip":true}` — only with an explicit,
   warned user decision.
4. **Each round (stills → dives → connectors).** Poll the manifest:
   `curl -s http://127.0.0.1:8765/api/projects/<slug>` and tell the user, in
   Vietnamese, exactly which job cards are waiting (id, tool badge Gemini/Flow,
   which input frames to download from the card). Then wait for the user to say
   the round is uploaded/approved. On each upload, read `jobs[].checks.warnings`
   and interpret them per Iron Law 4 — relay, don't block. The user clicks
   Duyệt/Tạo lại in the UI (never call `approve` for a visual the user has not
   confirmed by eye; `reject` takes `{"note":"..."}`). A connector that Flow
   permanently refuses (content filter) or that never comes out right can be
   waived — ONLY after the user explicitly gives up on it:
   `curl -s -X POST .../jobs/<jobId>/skip` (conn jobs only; the built page
   crossfades across the null slot — SPEC §7; uploading a new file revives it).
   **Mobile on (`config.mobile`)**: the `dives`/`connectors` phases hold DOUBLE
   the cards — each landscape card has a "Bản dọc" twin (`dive_m_<sceneId>`,
   `conn_m_<from>_<to>`, `variant:"mobile"`) with its OWN portrait inputs
   (`canvas_m_*`, `frames/m_*`). Tell the user: for those cards pick **9:16** in
   Flow and use the portrait frames downloaded from that exact card — never the
   landscape files. `advance` needs BOTH sets approved. Skipping a `conn_m_*` has
   a worse caveat than a desktop skip: phones fall back to the LANDSCAPE
   connector at that seam (engine behavior) — warn the user before they waive it.
   When every job of the phase is `approved` (connectors: `approved` or
   `skipped`):
   ```
   curl -s -X POST http://127.0.0.1:8765/api/projects/<slug>/advance
   ```
   If the user prefers handing you file paths instead of dragging into the UI:
   `curl -s -X POST .../upload/<jobId> -H 'X-Filename: clip.mp4' --data-binary @/path/clip.mp4`
5. **Build.** `curl -s -X POST http://127.0.0.1:8765/api/projects/<slug>/build`
   then poll `GET .../buildlog` (1–2s) until `done:true`, relaying lines. Hand
   over: preview http://127.0.0.1:8765/site/<slug>/index.html and folder
   `ROOT/projects/<slug>/site/` (deployable as-is, static).

---

## MODE 2 — outbox/inbox, no UI

Same phase machine, plain folders. You run every check yourself. Work dir:
`work/` with `outbox/`, `inbox/`, `canvas/`, `frames/`, `site/`.

1. **Job cards = files.** For each job write into `outbox/round-N-<phase>/`:
   `<jobId>.prompt.txt` (English prompt, built from `ROOT/studio/templates.json`
   by replacing `[PREAMBLE]`, `[SUBJECT_PROMPT]`, `[FOCAL_POINT]`, `[STYLE_TAIL]`,
   `[FROM_SUBJECT]`, `[TO_SUBJECT]`, `[BG_HEX]`, `[PALETTE]`) plus copies of the
   input frame(s) for that job. Tell the user (Vietnamese): generate on
   Gemini/Flow, download, drop into `inbox/` keeping the jobId in the filename.
2. **Probe.** Generate a deterministic 1920×1080 test PNG with Pillow (flat
   bgHex + a few colored blocks) → `outbox/round-1-probe/probe.png`, with the
   probe prompt from templates.json. On return: extract frame 0, PSNR vs
   probe.png, and ask the user the two eye-checks (watermark góc phải? frame đầu
   khớp?). Pass → continue; watermark → Iron Law 2.
3. **Stills.** One Gemini job per scene. On each returned image, normalize with
   Pillow: RGB → cover-crop to 16:9 → resize 1920×1080 →
   `canvas/canvas_<sceneId>.png`. Warn if original < 1280 wide or aspect off
   > 15%. User eyeballs cohesion; re-roll per Iron Law 5.
4. **Dives.** One Flow job per scene, input = its canvas; prompt from the
   `dive` template — or `diveOpen` for scenes whose `camera` is `diveOpen`
   (no building to open). On each returned clip:
   - ffprobe: width/height (warn if not 16:9 ±2%), duration (warn < 4s).
   - Frame 0: `ffmpeg -y -ss 0 -i clip.mp4 -frames:v 1 -q:v 2 f0.png`
   - PSNR (SPEC §9):
     ```
     ffmpeg -i f0.png -i canvas/canvas_<id>.png \
       -filter_complex "[0][1]scale2ref[a][b];[a][b]psnr" -f null -
     ```
     parse `average:([0-9.]+|inf)` from stderr; `inf` → 99.0. Warn < 27, never block.
   After ALL dives approved, extract handoff frames per scene:
   ```
   ffmpeg -y -sseof -0.25 -i clip.mp4 -frames:v 1 -q:v 2 frames/<id>_last.png
   ffmpeg -y -ss 0 -i clip.mp4 -frames:v 1 -q:v 2 frames/<id>_first.png
   ```
   (`-sseof` goes BEFORE `-i`; empty output → retry with `-sseof -0.5`.)
   **Mobile on**: before issuing the mobile dive jobs, build a portrait canvas
   per scene with Pillow → `canvas/canvas_m_<sceneId>.png`: 1080×1920 PNG;
   background = the average colour of the four 8×8 corner patches of the
   landscape canvas (fall back to `bgHex` on any error); paste the landscape
   canvas resized to **94% width** (1015 px, height proportional), centered
   horizontally, its visual center at **45% of the canvas height**. Mobile dive
   job (`dive_m_<sceneId>`): prompt = the `portraitClause` string from
   templates.json prepended verbatim to the dive prompt; user picks 9:16 in
   Flow; checks: aspect warn if not 9:16 ±2%, psnrStart vs the PORTRAIT canvas.
   After all mobile dives are approved, extract their handoff frames the same
   way → `frames/m_<id>_last.png` / `frames/m_<id>_first.png`.
5. **Connectors.** N−1 Flow jobs: start = `frames/<from>_last.png`, end =
   `frames/<to>_first.png` (Iron Law 1 — these exact files, nothing else). Checks
   as dives, plus psnrEnd = PSNR(clip last frame, `<to>_first.png`), warn < 22 —
   end drift is expected and covered by the crossfade.
   **Mobile on**: N−1 additional jobs `conn_m_<from>_<to>` with start =
   `frames/m_<from>_last.png`, end = `frames/m_<to>_first.png` (the portrait
   chain is frame-locked against its OWN renders — never the landscape frames,
   never a crop); psnrEnd vs `m_<to>_first.png`. Skippable like desktop conns,
   but warn first: phones fall back to the LANDSCAPE connector at that seam.
6. **Build.** For every approved dive/conn clip (exact SPEC §5 line):
   ```
   ffmpeg -y -i upload.mp4 -an -vf "unsharp=5:5:0.8:5:5:0.0" -c:v libx264 -preset slow \
     -crf 20 -pix_fmt yuv420p -g 8 -keyint_min 8 -sc_threshold 0 -movflags +faststart \
     site/assets/vid/<sceneId|connN>.mp4
   ```
   Posters: `ffmpeg -y -i canvas/canvas_<id>.png -c:v libwebp -quality 84 site/assets/<id>.webp`
   (check the flag via `ffmpeg -h encoder=libwebp`; PNG fallback if webp fails).
   Copy `ROOT/engine/scrub-engine.js` → `site/`. Write `site/index.html` by
   instantiating the shape of `ROOT/engine/index-template.html`: `lang="vi"`,
   `<title>{brandName} — {name}</title>`, `--sw-bg`/`--sw-accent` from config,
   `mountScrollWorld` with `brand`, `hint:'cuộn để bay vào'`, `diveScroll:1.3`,
   `connScroll:0.9`, `sections[]` in order (`still:'assets/<id>.webp'`,
   `clip:'assets/vid/<id>.mp4'`, accent/eyebrow/title/body/tags; LAST section
   gets `cta:{primary,secondary}` from config), `connectors[]` in scene order
   with `null` for any connector the user never approved (engine crossfades —
   legal). **Mobile on**: encode every approved mobile clip with the mobile line
   (720-wide, denser GOP for phone decoders):
   ```
   ffmpeg -y -i upload.mp4 -an -vf "scale=720:-2,unsharp=5:5:0.8:5:5:0.0" -c:v libx264 -preset slow \
     -crf 23 -pix_fmt yuv420p -g 4 -keyint_min 4 -sc_threshold 0 -movflags +faststart \
     site/assets/vid/<sceneId|connN>-m.mp4
   ```
   `stillMobile` posters come from **frame 0 of each APPROVED mobile dive** (NOT
   the portrait canvas — only the real first frame matches the video's start
   pixel-for-pixel) → webp → `site/assets/<sceneId>-m.webp`. Wire into the
   config: `sections[i].clipMobile` + `sections[i].stillMobile` and a
   `connectorsMobile[]` array (skipped/never-approved → `null`). Mobile off →
   NONE of these keys may appear (v1 output byte-compatible). Hand over the
   `site/` path.

## Gotchas

- `-sseof` is an input option — it must precede `-i`. No frame out → `-sseof -0.5`.
- PSNR prints to **stderr**; `inf` means identical → treat as 99.0.
- Flow may hand back 720p — tell the user to pick 1080p / 16:9 in Flow; warn but
  don't block on resolution.
- JSON `curl` posts need `-H 'Content-Type: application/json'`; uploads are raw
  binary with `X-Filename` (only its extension matters).
- `advance` fails while any job of the phase isn't `approved` (connectors:
  `approved` or `skipped`) — list the pending card ids to the user instead of
  retrying blindly.
- Backend rules if you script: Python 3.9 syntax only, stdlib + Pillow,
  `subprocess.run` with list args (never `shell=True`).
- A rejected upload is kept as history (`uploads/<jobId>_r<attempt>.<ext>`); the
  note travels into the next prompt — write notes in English for the model.
- ~1.100 Flow credits for a 6-scene chain at Quality tier — mention before
  starting. Mobile 9:16 on roughly doubles the video generations (6 scenes ≈ 28
  generations total).
