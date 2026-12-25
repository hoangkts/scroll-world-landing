# SPEC — Scroll-World Studio (v1)

> **This file is the coordination contract.** Every implementing agent codes against
> exactly what is written here. If something is ambiguous, pick the simplest reading
> and note it in code comments — do NOT invent new endpoints, fields, or phases.

## 1. What the product is

A **local, human-in-the-loop asset pipeline** for building scroll-world landing pages
(the scroll-scrubbed "fly through the world" page from github.com/oso95/scroll-world,
MIT — engine vendored in `engine/`).

The user has a **Google AI Ultra subscription** (web-only: Gemini app + Flow). There is
no API/CLI on that plan, so the machine does everything EXCEPT the generation click:

- The Studio generates **job cards**: exact prompt text + prepared input frames.
- The user copies each prompt into **Gemini (Nano Banana Pro)** for stills or
  **Flow → "Frames to Video" (Veo 3.1)** for clips, downloads the result, and
  drags it back into the Studio.
- The Studio validates uploads (ffprobe/PSNR), extracts handoff frames with ffmpeg,
  unlocks the next round, encodes, and assembles the final static site.

**v1 scope**: desktop chain only (16:9), architecture B (dive + connector). No mobile
9:16 chain, no architecture A. Single machine, no auth, localhost only.

## 2. Runtime & constraints

- **Backend**: single file `server.py`, Python 3.9 stdlib ONLY (http.server,
  json, subprocess, pathlib, shutil, threading). Pillow 11 IS available and MAY be
  used (import guarded — degrade gracefully with a clear error if missing).
  No pip installs. Runs with `python3 server.py [--port 8765]`.
  **Python 3.9 syntax** — no `match`, no `X | Y` type unions.
- **Frontend**: `web/index.html` + `web/app.js` + `web/style.css`. Vanilla JS, zero
  dependencies, no build step. UI language: **Vietnamese** (keep model-facing prompt
  text in English). Dark, calm, modern studio look; system font stack is fine.
- **External binaries**: `ffmpeg`, `ffprobe` (verified present, v8.1). Shell out via
  `subprocess.run` with list args (never shell=True). If missing, API returns
  `{"error": "ffmpeg not found"}` and the UI shows it.
- **No cwebp** on this machine — make posters with ffmpeg's libwebp
  (`ffmpeg -i in.png -c:v libwebp -quality 84 out.webp`; verify the exact quality
  flag against `ffmpeg -h encoder=libwebp` during integration; PNG fallback allowed
  if webp encode fails).

## 3. Repository layout

```
scroll-world-studio/
├── server.py               # backend (Agent A1)
├── studio/templates.json   # prompt templates (Agent A3)
├── web/                    # frontend (Agent A2): index.html, app.js, style.css
├── engine/                 # vendored from scroll-world (DO NOT EDIT)
│   ├── scrub-engine.js
│   ├── index-template.html
│   ├── knockout.py
│   └── LICENSE-scroll-world.txt
├── scripts/e2e.py          # end-to-end smoke test (Agent A6)
├── docs/                   # SPEC.md (this), ARCHITECTURE.md, USER-GUIDE.md
├── skills/flow-studio/SKILL.md
├── AGENTS.md, ROADMAP.md, README.md
└── projects/<slug>/        # runtime workspaces (gitignored)
```

### Project workspace layout (`projects/<slug>/`)

```
project.json            # the manifest — single source of truth
uploads/                # raw user uploads, as received:  <jobId>.<ext>
canvas/                 # normalized 1920x1080 start canvases: canvas_<sceneId>.png
frames/                 # extracted handoff frames: <sceneId>_last.png, <sceneId>_first.png
probe/                  # probe test image + uploaded probe clip + extracted frame
site/                   # assembled output (index.html, scrub-engine.js, assets/)
```

## 4. The manifest — `project.json`

```jsonc
{
  "slug": "tra-sua-nha-lam",          // [a-z0-9-], derived from name
  "name": "Trà sữa nhà làm",
  "createdAt": "2026-07-31T12:00:00Z", // ISO, server clock
  "phase": "setup",                    // setup | probe | stills | dives | connectors | build | done
  "config": {
    "subject": "a bubble tea brand, from leaf to last sip",
    "brandName": "Pearl & Co.",
    "tone": "cozy premium",
    "palette": [ {"name":"taro","hex":"#9B7EBD"}, ... ],   // 4–6 entries
    "bgHex": "#F5EDE0",               // scene background; becomes --sw-bg
    "accentHex": "#9B7EBD",           // default accent
    "styleKey": "clay",               // key into templates.json styles
    "stylePreamble": "...",           // resolved preamble text (palette slots filled)
    "ctaPrimary":   {"label":"Đặt ngay","href":"#"},
    "ctaSecondary": {"label":"Tìm hiểu thêm","href":"#"}
  },
  "scenes": [                          // 3–8, ordered; last = hero/finale
    { "id":"farm", "label":"The Farms",
      "subjectPrompt":"a hillside tea farm with pickers among terraced rows",
      "camera":"dive",                  // "dive" (default: roof opens) | "diveOpen"
                                        // (low flight — scenes with no building);
                                        // selects the dive prompt template (§8)
      "focalPoint":"the drying racks",
      "eyebrow":"From leaf to last sip", "title":"It starts in the hills.",
      "body":"One plain sentence.", "tags":["Single-origin"], "accent":"#8FB98A" }
  ],
  "probe": { "status":"pending",       // pending | uploaded | passed | failed
             "psnr": null, "watermarkClear": null },   // watermarkClear: user checkbox
  "jobs": [ /* see §5 */ ]
}
```

Persistence: read/modify/write the whole JSON under a `threading.Lock`. Atomic write
(write `.tmp`, `os.replace`).

## 5. Jobs & the phase machine

Job object:

```jsonc
{ "id":"still_farm",                  // {kind}_{sceneId} or conn_{i}_{j} / probe
  "kind":"still" | "dive" | "conn" | "probe",
  "sceneId":"farm",                   // conn: "farm→kitchen", ids in "from"/"to"
  "from":"farm", "to":"kitchen",      // conn only
  "prompt":"...",                     // full text the user copies
  "inputs": {                         // downloadable files for the card, workspace-relative
    "start": "canvas/canvas_farm.png",     // dive: canvas; conn: frames/<from>_last.png
    "end":   "frames/kitchen_first.png" }, // conn only
  "tool": "gemini" | "flow",          // which Google surface the card instructs
  "status":"waiting" | "uploaded" | "approved" | "rejected"
          | "skipped",                  // skipped: conn only — permanently waived
                                        // via the skip endpoint (§6); ships as a
                                        // null connector in the built site (§7)
  "attempt":1,                        // ++ on reject
  "upload":"uploads/still_farm.png",  // set when uploaded
  "checks": { "width":1920, "height":1080, "duration":8.0,
              "psnrStart": 31.2, "psnrEnd": 27.5,       // null where n/a
              "warnings":["..."] },
  "note":""                           // user's tweak note on reject, appended to prompt
}
```

**Phase machine** (server-driven; `advance` only succeeds when every job of the
current phase is `approved`):

1. `setup` → user submits config + scenes → server resolves stylePreamble, creates
   the **probe** job → phase `probe`.
2. `probe` → card shows: a server-generated 1920×1080 test PNG (`probe/probe.png`,
   drawn with Pillow: flat bg + a few colored isometric-ish blocks; deterministic)
   + a short Frames-to-Video test prompt. User uploads the resulting clip; server
   extracts frame 0, computes PSNR vs probe.png, stores it. UI asks the user to
   confirm two checkboxes: "video KHÔNG có watermark chìm góc phải" and "frame đầu
   khớp ảnh gốc". Both checked → `probe.status="passed"` → server creates all
   **still** jobs → phase `stills`. (A "Bỏ qua probe" button exists but shows a
   strong warning; skipping sets status "passed" with watermarkClear=null.)
3. `stills` → one job per scene (`tool:"gemini"`). Upload = image (png/jpg/webp).
   On upload the server normalizes: Pillow open → RGB → **cover-crop to 16:9 →
   resize 1920×1080** → save `canvas/canvas_<sceneId>.png`. checks.width/height =
   ORIGINAL upload dims; warn if original < 1280 wide or aspect off by > 15%.
   User approves each card visually (cohesion is a human call). All approved →
   server creates **dive** jobs → phase `dives`.
4. `dives` → one job per scene (`tool:"flow"`, inputs.start = the canvas). Upload =
   mp4/webm/mov. Checks: ffprobe stream 0 → width/height (warn if not 16:9 ±2%),
   duration (warn if < 4s), then extract frame 0 → PSNR vs canvas → `psnrStart`
   (warn if < 27, text: "frame đầu lệch ảnh gốc — kiểm tra bằng mắt"). PSNR never
   blocks — approve/reject is the user's call, UI shows side-by-side. All approved →
   server extracts per scene: last frame (`-sseof -0.25`) → `frames/<id>_last.png`,
   first frame → `frames/<id>_first.png`, creates **conn** jobs (N−1) → `connectors`.
5. `connectors` → job `conn_<from>_<to>` (`tool:"flow"`, inputs.start =
   `<from>_last.png`, inputs.end = `<to>_first.png`). Checks: as dives, plus
   `psnrEnd` = PSNR(clip last frame, `<to>_first.png`) (warn < 22 — end drift is
   expected & covered by crossfade). A connector that Flow permanently refuses
   (content filter) or that never comes out right may be **skipped** (§6 skip
   endpoint; UI button with a confirm dialog): status→`skipped`, the site still
   builds and that connector ships as `null` (§7). Uploading a new file to a
   skipped card revives it (status→`uploaded`). Every conn `approved` **or
   `skipped`** → phase `build`.
6. `build` → user clicks "Build site". Server, in a background thread with progress
   in the manifest (`buildLog`: array of strings the UI polls):
   - encode every approved dive/conn:
     `ffmpeg -y -i upload -an -vf "unsharp=5:5:0.8:5:5:0.0" -c:v libx264 -preset slow
      -crf 20 -pix_fmt yuv420p -g 8 -keyint_min 8 -sc_threshold 0 -movflags +faststart
      site/assets/vid/<sceneId|connN>.mp4`
   - posters: canvas → webp (or png fallback) → `site/assets/<sceneId>.webp`
   - copy `engine/scrub-engine.js` → `site/`
   - generate `site/index.html` from the engine template shape (§7)
   → phase `done`. UI shows preview link `/site/<slug>/index.html` + the output path.

**Reject** (any phase): status→`waiting`, attempt++, optional `note` from the user is
appended to the prompt as `Adjustment: <note>`. Uploaded file kept as
`uploads/<jobId>_r<attempt>.<ext>` history (previous upload not deleted).

## 6. HTTP API (all JSON unless noted; errors: non-200 + `{"error": "..."}`)

```
GET  /api/health              → {ok, ffmpeg: bool, pillow: bool, version}
GET  /api/templates           → contents of studio/templates.json (UI reads flowSteps/styles)
GET  /api/projects            → [{slug, name, phase, createdAt}]
POST /api/projects            → body {name} → creates slug'd workspace, returns manifest
GET  /api/projects/<slug>     → full manifest
POST /api/projects/<slug>/setup    → body {config, scenes} → validates, builds probe job,
                                     phase→probe, returns manifest
POST /api/projects/<slug>/upload/<jobId>
     Raw binary body. Headers: X-Filename (used only for its extension; the web
     client sends encodeURIComponent(file.name) — fetch header values must be
     ByteString/Latin-1, and Vietnamese filenames would otherwise throw).
     → runs checks for that job kind, status→uploaded, returns {job}
POST /api/projects/<slug>/jobs/<jobId>/approve  → {job}
POST /api/projects/<slug>/jobs/<jobId>/reject   → body {note?} → {job}
POST /api/projects/<slug>/jobs/<jobId>/skip     → {job}
     conn jobs only, phase connectors only: status→"skipped" (permanently
     waived connector → null in the built site, §7). Upload revives the job.
     Mobile chain on (§13): skipping a DESKTOP conn also sets its mobile twin
     (conn_m_*) to "skipped" unless that twin is already approved.
POST /api/projects/<slug>/probe/confirm → body {watermarkClear: bool, frameLock: bool}
     Both true → probe.status="passed". Body {skip:true} → status="passed",
     watermarkClear=null (the UI warns loudly first). `advance` from phase probe
     requires probe.status=="passed".
POST /api/projects/<slug>/advance  → runs the phase transition (§5), returns manifest
POST /api/projects/<slug>/build    → kicks the build thread, returns {started:true}
GET  /api/projects/<slug>/buildlog → {phase, lines:[...], done: bool}
GET  /files/<slug>/<path>     → serves workspace files (uploads, canvas, frames, probe)
GET  /site/<slug>/<path>      → serves the assembled site (default index.html)
GET  /<anything else>         → static from web/ (default index.html)
```

Security: path-traversal-safe (resolve + verify prefix). Bind 127.0.0.1.

## 7. Assembled `site/index.html`

Follow `engine/index-template.html` structurally: inline theme CSS with
`--sw-bg: config.bgHex`, `--sw-accent: config.accentHex`; `<div id="world">`;
`<script src="scrub-engine.js">`; `mountScrollWorld` config:

- `brand: {name: config.brandName, href:'#top'}`, `hint:'cuộn để bay vào'`
- `diveScroll: 1.3, connScroll: 0.9`
- `sections[i]`: `{id, label, still:'assets/<id>.webp', clip:'assets/vid/<id>.mp4',
  accent, eyebrow, title, body, tags}`; LAST section also gets
  `cta:{primary: config.ctaPrimary, secondary: config.ctaSecondary}`
- `connectors`: in scene order; a connector the user never approved (or
  explicitly skipped, §5.5) → `null` (engine crossfades directly — legal per
  engine docs).
- `<title>` = `{brandName} — {name}`; `lang="vi"`.

## 8. Prompt templates — `studio/templates.json`

Adapted from the scroll-world skill's `prompts.md` for the **Flow/Gemini manual
workflow** (16:9, no CLI flags). Shape (exact keys — server fills `[SLOTS]` by simple
`str.replace`):

```jsonc
{
  "styles": {
    "clay":       {"label":"Clay diorama (mặc định)", "preamble":"Isometric low-poly 3D diorama ... [BG_HEX] ... [PALETTE] ..."},
    "papercraft": {"label":"Papercraft", "preamble":"..."},
    "toy":        {"label":"Glossy toy", "preamble":"..."},
    "claymation": {"label":"Claymation", "preamble":"..."},
    "neon":       {"label":"Neon night", "preamble":"..."}
  },
  "still":  "[PREAMBLE]\nSubject: [SUBJECT_PROMPT].\nWide 16:9 landscape, high resolution, centered composition, no text, no logos.",
  "dive":   "Single continuous cinematic camera move, no cuts. Begin high and far, looking down at the whole [SUBJECT_PROMPT] from outside like a tiny model. The camera slowly glides forward and descends toward [FOCAL_POINT], as if flying inside. As the camera pushes in, the roof and upper structure gently lift and open away to reveal the warm interior. [STYLE_TAIL]. Smooth, graceful, slow motion, subtle parallax. No text, no captions.",
  "diveOpen": "... variant for scenes with no building (replace roof clause with low flight);
                used when scene.camera == "diveOpen" (§4) — else "dive" ...",
  "conn":   "Single continuous cinematic camera move, no cuts. The camera smoothly pulls up and back out of [FROM_SUBJECT], rising into the sky, then glides forward across the connected miniature world and arrives above [TO_SUBJECT], beginning to descend toward it. One connected miniature world, seamless flowing aerial transition. [STYLE_TAIL]. Smooth graceful slow motion. No text, no captions.",
  "connFinale": "... hero-product variant ...",
  "probe":  "The camera slowly glides forward over the miniature scene, gentle parallax, smooth slow motion, no cuts. No text.",
  "flowSteps": {   // Vietnamese how-to strings the UI shows on each card type
    "gemini": ["Mở Gemini → chọn tạo ảnh (Nano Banana Pro)...", "..."],
    "flow":   ["Mở labs.google/flow → New project → Frames to Video...",
               "Tải ảnh frame đầu (và frame cuối nếu có) đính kèm ở thẻ này",
               "Dán prompt, chọn 16:9, tạo — nên đặt chất lượng 1080p", "..."]
  }
}
```

`STYLE_TAIL` = a shortened form of the preamble (style + palette, no island/bg
sentences) — store per style as `styles.<key>.tail`.

## 9. QA math

PSNR via ffmpeg:
`ffmpeg -i A.png -i B.png -filter_complex "[0][1]scale2ref[a][b];[a][b]psnr" -f null -`
→ parse `average:([0-9.]+|inf)` from stderr. `inf` → 99.0.
Frame extraction: first `-ss 0 -frames:v 1 -q:v 2`; last `-sseof -0.25 -frames:v 1`
(fallback: if that yields nothing, retry `-sseof -0.5`).

## 10. UI requirements (per phase)

- **Header**: project name, phase stepper (Thiết lập → Probe → Ảnh cảnh → Clip dive →
  Clip nối → Build), health badges (ffmpeg/Pillow).
- **Setup wizard**: form for config (+ palette rows add/remove, color inputs) and a
  scene table (add/remove/reorder; fields per §4). Sensible boba-brand defaults
  pre-filled so the user can demo instantly.
- **Job card**: card number + Vietnamese title (e.g. "Cảnh 2 — Pearl kitchen"),
  the tool badge (Gemini / Flow), collapsible how-to steps (`flowSteps`), prompt in a
  monospace box with **"Copy prompt"** button, download buttons for `inputs.*`
  ("Tải frame đầu", "Tải frame cuối"), a drag-drop + click upload zone, and after
  upload: the checks table (kích thước, thời lượng, PSNR + warnings) and preview
  (image, or `<video controls>`), side-by-side compare (canvas vs frame-0) where
  applicable, then **Duyệt** / **Tạo lại** (reject asks for an optional note).
  Connector cards additionally get **"Bỏ qua clip nối này"** (confirm dialog →
  skip endpoint §6; the card shows the skipped state and how to revive it).
- **Phase footer**: "X/N đã duyệt" + **"Tiếp tục →"** button (calls advance; disabled
  until complete, with a hint listing pending cards).
- **Build screen**: big build button, live log (poll buildlog 1s), then success panel:
  preview iframe/link + đường dẫn thư mục `site/`.
- Empty states and errors in plain Vietnamese. No page reloads needed; `app.js` polls
  `GET /api/projects/<slug>` every 2s while a card is awaiting server checks.

## 11. E2E smoke test — `scripts/e2e.py`

Stdlib only. Spawns `server.py` on a free port, then via HTTP: create project →
setup (3 scenes, defaults) → probe: generate a fake "Flow clip" from the probe PNG
with ffmpeg (`-loop 1 -t 2` + slight zoompan) → upload → confirm → advance → stills:
upload 3 PIL-generated 1920×1080 PNGs → approve ×3 → advance → dives: for each scene
make a 2s ffmpeg clip **starting from its canvas** (loop 1 + zoompan) → upload,
assert `psnrStart > 25` for at least the static case, approve → advance → connectors:
clips from `<from>_last.png` → upload/approve → advance → build → poll buildlog until
done → assert `site/index.html` exists, contains `mountScrollWorld`, every
`assets/vid/*.mp4` exists and ffprobe-decodes, poster files exist. Exit 0/1 with a
readable PASS/FAIL summary. Must finish < 3 min.

## 12. Non-goals (v1)

Mobile 9:16 chain (→ §13, v1.1), architecture A, knockout/floating scenes, multi-user,
deploy hosting, Gemini API automation (that's the separate API-backend path), editing
scene copy after setup (allowed via re-running setup before probe only).

## 13. v1.1 — Native 9:16 mobile chain (opt-in)

Method faithful to the original skill (pipeline.md §6b): a **parallel portrait chain
rendered natively**, frame-locked against its OWN 9:16 renders — never the landscape
frames, never a crop.

### Config & jobs

- `config.mobile: bool` (default `false`). Wizard checkbox: "Bản mobile 9:16 — dựng
  chuỗi dọc riêng cho điện thoại (~2× số lượt tạo video)". Off → v1 behavior exactly.
- When on, phases `dives` and `connectors` contain BOTH variants:
  - `dive_m_<sceneId>` — kind `dive`, `variant:"mobile"`, inputs.start =
    `canvas/canvas_m_<sceneId>.png`; prompt = `[PORTRAIT_CLAUSE] + dive prompt`
    (templates.json key `portraitClause`, prepended verbatim).
  - `conn_m_<from>_<to>` — kind `conn`, `variant:"mobile"`, inputs from
    `frames/m_<from>_last.png` / `frames/m_<to>_first.png` (extracted from the
    APPROVED mobile dives, same ffmpeg recipe §9).
  - Desktop jobs get `variant:"desktop"` (absent field = desktop, back-compat).
- **Portrait start canvases** (built at the stills→dives transition, alongside the
  landscape ones): 1080×1920 PNG; background = the average of the four 8×8 corner
  patches of the landscape canvas (falls back to `config.bgHex` on any error); the
  landscape canvas composited centered horizontally at **94% width** (1015 px wide,
  height scaled proportionally) with its visual center at **45% of canvas height**.
- Checks for mobile videos: aspect warn if not 9:16 ±2%; `psnrStart` vs the portrait
  canvas; conn_m `psnrEnd` vs `m_<to>_first.png`. Same advisory thresholds (§5).
- Mobile conn jobs are skippable like desktop conns; UI warns that phones will fall
  back to the LANDSCAPE connector at that seam (engine behavior) — worse than a
  desktop skip.
- Inverse direction: the engine only creates a conn segment when the DESKTOP slot
  is truthy (`scrub-engine.js`), so a mobile connector behind a skipped desktop
  conn can never play on any device. Therefore skipping a DESKTOP conn also
  auto-skips its not-yet-approved mobile twin (no wasted Flow generation; the
  desktop skip modal warns first). An already-approved twin keeps its status
  (non-destructive — it plays again if the desktop conn is revived and approved)
  but is NOT encoded and ships as a `null` `connectorsMobile` slot while the
  desktop slot is null; the build log states why.
- Advance out of `dives`/`connectors` requires desktop AND mobile jobs
  approved (conns: approved or skipped).

### Build additions (mobile on)

- Mobile encodes (`-m.mp4`, §6b settings): dives → `site/assets/vid/<sceneId>-m.mp4`,
  conns → `site/assets/vid/conn<N>-m.mp4`, via
  `ffmpeg -y -i upload -an -vf "scale=720:-2,unsharp=5:5:0.8:5:5:0.0" -c:v libx264
   -preset slow -crf 23 -pix_fmt yuv420p -g 4 -keyint_min 4 -sc_threshold 0
   -movflags +faststart out`
- `stillMobile` posters: frame 0 of each APPROVED mobile dive (not the canvas) →
  webp → `site/assets/<sceneId>-m.webp`.
- Site config wiring: `sections[i].clipMobile` + `sections[i].stillMobile`;
  `connectorsMobile` array (skipped/never-approved → `null` slot; also `null`
  whenever `connectors[i]` is `null` — see the inverse-skip rule above). Mobile
  off → none of these keys appear (v1 output byte-compatible).

### E2E

`scripts/e2e.py` runs a SECOND project with `mobile:true` (2 scenes is enough):
portrait synthetic clips (1080×1920) from the real portrait canvases/frames, asserts
canvas_m dimensions + composite (center row of the canvas differs from bg), `-m.mp4`
outputs decode at 720 width, `stillMobile`/`clipMobile`/`connectorsMobile` present in
index.html, and that a mobile-off project's index.html contains none of them.
