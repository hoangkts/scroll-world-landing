#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scroll-World Studio — end-to-end smoke test (Agent A6, SPEC §11).

Spawns server.py on a free port, then drives the whole pipeline over HTTP:

  create project → setup (3 scenes, defaults) → probe (fake Flow clip from the
  server-generated probe PNG: ffmpeg -loop 1 -t 2 + slight zoompan) → upload →
  confirm → advance → stills (3 PIL-generated 1920×1080 PNGs) → approve ×3 →
  advance → dives (2s clips built FROM THE REAL CANVASES, loop 1 + zoompan;
  psnrStart > 25 asserted for the static case) → approve → advance →
  connectors (clips from frames/<from>_last.png) → upload/approve → advance →
  build → poll buildlog → assert the assembled site.

v1.1 (SPEC §13): a SECOND project then runs with mobile:true (2 scenes) —
portrait synthetic clips (1080×1920) built from the REAL portrait canvases and
m_* handoff frames, canvas_m dimension + composite assertions, -m.mp4 encodes
decoding at width 720, stillMobile/clipMobile/connectorsMobile wired into the
site config (the one conn_m is skipped → connectorsMobile null slot), and the
negative check that the desktop-only project's index.html has none of those
keys.

Exit 0 with a PASS summary, 1 with FAIL. Target runtime: well under 3 minutes.

Python 3.9, stdlib only — plus PIL for the synthetic stills (SPEC §11 says
"PIL-generated"; Pillow is guaranteed on the target machine, import guarded).

Usage: python3 scripts/e2e.py [--keep]   (--keep: keep the test workspace)
"""

import argparse
import json
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "server.py"
PROJECT_NAME = "E2E Smoke Test"
PROJECT_SLUG = "e2e-smoke-test"   # slugify(PROJECT_NAME) — recreated each run
MOBILE_PROJECT_NAME = "E2E Mobile Test"          # SPEC §13 second project
MOBILE_PROJECT_SLUG = "e2e-mobile-test"
DEADLINE_S = 180                  # SPEC §11: must finish < 3 min

try:
    from PIL import Image, ImageDraw
    HAVE_PILLOW = True
except Exception:
    Image = None
    ImageDraw = None
    HAVE_PILLOW = False

PASSES = []
FAILURES = []


def ok(label):
    PASSES.append(label)
    print("  ✔ %s" % label)


def fail(label):
    FAILURES.append(label)
    print("  ✘ %s" % label)


def check(cond, label):
    if cond:
        ok(label)
    else:
        fail(label)
    return bool(cond)


class E2EFatal(Exception):
    """Abort the run — later steps cannot possibly work."""


def require(cond, label):
    if not check(cond, label):
        raise E2EFatal(label)


# ---------------------------------------------------------------------------
# HTTP helpers (stdlib urllib)
# ---------------------------------------------------------------------------

class Api(object):
    def __init__(self, port):
        self.base = "http://127.0.0.1:%d" % port

    def _do(self, method, path, data=None, headers=None):
        req = urllib.request.Request(self.base + path, data=data, method=method)
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    def get_json(self, path):
        status, body = self._do("GET", path)
        return status, self._parse(body)

    def post_json(self, path, obj=None):
        data = json.dumps(obj or {}).encode("utf-8")
        status, body = self._do(
            "POST", path, data=data,
            headers={"Content-Type": "application/json"})
        return status, self._parse(body)

    def upload(self, slug, job_id, file_path):
        data = Path(file_path).read_bytes()
        status, body = self._do(
            "POST", "/api/projects/%s/upload/%s" % (slug, job_id), data=data,
            headers={"Content-Type": "application/octet-stream",
                     "X-Filename": Path(file_path).name})
        return status, self._parse(body)

    def get_raw(self, path):
        return self._do("GET", path)

    @staticmethod
    def _parse(body):
        try:
            return json.loads(body.decode("utf-8"))
        except Exception:
            return {"_raw": body[:200].decode("utf-8", errors="replace")}


# ---------------------------------------------------------------------------
# Synthetic asset generators
# ---------------------------------------------------------------------------

def run(args, timeout=120):
    return subprocess.run(args, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def make_still(path, base_rgb, label_shapes):
    """Distinct 1920×1080 PIL still per scene (SPEC §11: PIL-generated)."""
    img = Image.new("RGB", (1920, 1080), base_rgb)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 780, 1920, 1080],
                fill=tuple(max(0, c - 40) for c in base_rgb))
    for i, shape_rgb in enumerate(label_shapes):
        x = 260 + i * 420
        d.rectangle([x, 420, x + 300, 780], fill=shape_rgb)
        d.polygon([(x, 420), (x + 70, 350), (x + 370, 350), (x + 300, 420)],
                  fill=tuple(min(255, c + 35) for c in shape_rgb))
    d.ellipse([1600, 90, 1800, 290],
              fill=tuple(min(255, c + 60) for c in base_rgb))
    img.save(str(path), "PNG")


def make_clip(src_png, out_mp4, seconds=2.0, static=False, size=(1920, 1080)):
    """Fake "Flow clip": -loop 1 over the real source frame; frame 0 stays
    identical to the source so PSNR-vs-source is meaningful (SPEC §11).
    size: output frame size — (1080, 1920) for the portrait chain (SPEC §13)."""
    args = ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-loop", "1", "-framerate", "25", "-i", str(src_png)]
    if not static:
        # Slight zoompan: zoom starts at exactly 1.0 on frame 0.
        args += ["-vf",
                 "zoompan=z='1+0.0008*on':x='iw/2-(iw/zoom/2)'"
                 ":y='ih/2-(ih/zoom/2)':d=1:s=%dx%d:fps=25" % size]
    args += ["-t", "%g" % seconds, "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "18", "-pix_fmt", "yuv420p", str(out_mp4)]
    proc = run(args)
    if proc.returncode != 0 or not Path(out_mp4).exists():
        raise E2EFatal("ffmpeg clip synth failed: %s"
                       % proc.stderr.decode("utf-8", "replace")[-300:])


def ffprobe_decodes(path):
    proc = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=codec_name,width,height",
                "-of", "json", str(path)])
    if proc.returncode != 0:
        return False
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
        return bool(data.get("streams"))
    except Exception:
        return False


def ffprobe_dims(path):
    """(width, height) of stream 0, or None — for the -m.mp4 width-720 check."""
    proc = run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height", "-of", "json", str(path)])
    if proc.returncode != 0:
        return None
    try:
        stream = json.loads(proc.stdout.decode("utf-8", "replace"))["streams"][0]
        return int(stream["width"]), int(stream["height"])
    except Exception:
        return None


def parse_site_config(html_text):
    """Extract + parse the JSON object passed to mountScrollWorld — lets the
    test assert on real structure (connectorsMobile null slots) instead of
    substring matching."""
    marker = "mountScrollWorld(document.getElementById('world'), "
    i = html_text.find(marker)
    if i < 0:
        return None
    try:
        cfg, _end = json.JSONDecoder().raw_decode(html_text[i + len(marker):])
        return cfg
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# The scripted pipeline
# ---------------------------------------------------------------------------

SCENES = [
    {"id": "farm", "label": "Đồi chè",
     "subjectPrompt": "a hillside tea farm with pickers among terraced rows",
     "focalPoint": "the drying racks",
     "eyebrow": "Từ lá đến ngụm cuối", "title": "Bắt đầu từ những ngọn đồi.",
     "body": "Một câu mộc mạc.", "tags": ["Single-origin"], "accent": "#8FB98A"},
    {"id": "kitchen", "label": "Bếp trân châu",
     "subjectPrompt": "a cozy pearl kitchen with copper pots of simmering tapioca",
     "focalPoint": "the bubbling pot of pearls",
     "eyebrow": "Nấu mỗi sáng", "title": "Trân châu nhà làm.",
     "body": "Một câu mộc mạc.", "tags": ["Mỗi 4 giờ"], "accent": "#C8A27A"},
    {"id": "bar", "label": "Quầy pha chế",
     "subjectPrompt": "a bright bubble tea bar with a giant finished cup",
     "focalPoint": "the finished cup of bubble tea",
     "eyebrow": "Và tất cả rót vào", "title": "Một ly hoàn hảo.",
     "body": "Một câu mộc mạc.", "tags": [], "accent": "#9B7EBD"},
]

STILL_COLORS = [
    ((143, 185, 138), [(107, 142, 35), (85, 107, 47), (154, 205, 50)]),
    ((200, 162, 122), [(139, 90, 43), (160, 82, 45), (210, 180, 140)]),
    ((155, 126, 189), [(102, 51, 153), (147, 112, 219), (75, 0, 130)]),
]

CONFIG = {
    "subject": "a bubble tea brand, from leaf to last sip",
    "brandName": "Pearl & Co.",
    "tone": "cozy premium",
    "palette": [
        {"name": "taro", "hex": "#9B7EBD"},
        {"name": "matcha", "hex": "#8FB98A"},
        {"name": "milk tea", "hex": "#C8A27A"},
        {"name": "cream", "hex": "#F2E6D8"},
    ],
    "bgHex": "#F5EDE0",
    "accentHex": "#9B7EBD",
    "styleKey": "clay",
    "ctaPrimary": {"label": "Đặt ngay", "href": "#"},
    "ctaSecondary": {"label": "Tìm hiểu thêm", "href": "#"},
}

# SPEC §13 E2E: 2 scenes is enough for the mobile project.
MOBILE_SCENES = SCENES[:2]


def wait_health(api, proc, timeout=20):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise E2EFatal("server.py exited early (code %s)" % proc.returncode)
        try:
            status, data = api.get_json("/api/health")
            if status == 200 and data.get("ok"):
                return data
        except Exception:
            pass
        time.sleep(0.3)
    raise E2EFatal("server did not answer /api/health within %ds" % timeout)


def run_pipeline(api, tmp, pdir):
    # -- health & templates -------------------------------------------------
    status, health = api.get_json("/api/health")
    require(status == 200 and health.get("ok"), "GET /api/health ok")
    require(health.get("ffmpeg") is True, "health: ffmpeg detected")
    require(health.get("pillow") is True, "health: Pillow detected")

    status, templates = api.get_json("/api/templates")
    require(status == 200 and "styles" in templates and "flowSteps" in templates,
            "GET /api/templates has styles + flowSteps")

    # -- create + setup -----------------------------------------------------
    status, manifest = api.post_json("/api/projects", {"name": PROJECT_NAME})
    require(status == 200 and manifest.get("slug") == PROJECT_SLUG,
            "POST /api/projects → slug '%s'" % PROJECT_SLUG)

    status, manifest = api.post_json(
        "/api/projects/%s/setup" % PROJECT_SLUG,
        {"config": CONFIG, "scenes": SCENES})
    require(status == 200 and manifest.get("phase") == "probe",
            "POST setup → phase 'probe'")
    probe_job = [j for j in manifest["jobs"] if j["id"] == "probe"]
    require(len(probe_job) == 1 and probe_job[0]["tool"] == "flow",
            "setup created the probe job (tool=flow)")
    probe_png = pdir / "probe" / "probe.png"
    require(probe_png.is_file(), "probe/probe.png generated (Pillow)")
    check(manifest["config"].get("stylePreamble") and
          "[PALETTE]" not in manifest["config"]["stylePreamble"],
          "stylePreamble resolved (palette slots filled)")

    # -- probe round --------------------------------------------------------
    probe_clip = tmp / "probe_clip.mp4"
    make_clip(probe_png, probe_clip, seconds=2.0)   # loop 1 + slight zoompan
    status, resp = api.upload(PROJECT_SLUG, "probe", probe_clip)
    job = (resp or {}).get("job") or {}
    require(status == 200 and job.get("status") == "uploaded",
            "probe clip uploaded → status 'uploaded'")
    psnr = (job.get("checks") or {}).get("psnrStart")
    check(psnr is not None and psnr > 25,
          "probe PSNR(frame0, probe.png) > 25 (got %s)" % psnr)

    status, manifest = api.post_json(
        "/api/projects/%s/probe/confirm" % PROJECT_SLUG,
        {"watermarkClear": True, "frameLock": True})
    require(status == 200 and manifest.get("probe", {}).get("status") == "passed",
            "probe confirm → status 'passed'")

    status, manifest = api.post_json("/api/projects/%s/advance" % PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "stills",
            "advance probe → phase 'stills'")
    still_jobs = [j for j in manifest["jobs"] if j["kind"] == "still"]
    require(len(still_jobs) == 3, "3 still jobs created (tool=gemini)")

    # -- stills round -------------------------------------------------------
    for scene, (base, shapes) in zip(SCENES, STILL_COLORS):
        still_png = tmp / ("still_%s.png" % scene["id"])
        make_still(still_png, base, shapes)
        job_id = "still_%s" % scene["id"]
        status, resp = api.upload(PROJECT_SLUG, job_id, still_png)
        job = (resp or {}).get("job") or {}
        require(status == 200 and job.get("status") == "uploaded",
                "still '%s' uploaded" % scene["id"])
        checks = job.get("checks") or {}
        check(checks.get("width") == 1920 and checks.get("height") == 1080,
              "still '%s' checks record original 1920×1080" % scene["id"])
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (PROJECT_SLUG, job_id))
        require(status == 200 and resp.get("job", {}).get("status") == "approved",
                "still '%s' approved" % scene["id"])
        require((pdir / "canvas" / ("canvas_%s.png" % scene["id"])).is_file(),
                "canvas_%s.png normalized" % scene["id"])

    status, manifest = api.post_json("/api/projects/%s/advance" % PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "dives",
            "advance stills → phase 'dives'")
    dive_jobs = [j for j in manifest["jobs"] if j["kind"] == "dive"]
    require(len(dive_jobs) == 3, "3 dive jobs created (tool=flow)")

    # -- dives round: clips built from the REAL canvases --------------------
    for idx, scene in enumerate(SCENES):
        canvas = pdir / "canvas" / ("canvas_%s.png" % scene["id"])
        clip = tmp / ("dive_%s.mp4" % scene["id"])
        static = (idx == 0)   # one fully static clip → strict PSNR assertion
        make_clip(canvas, clip, seconds=2.0, static=static)
        job_id = "dive_%s" % scene["id"]
        status, resp = api.upload(PROJECT_SLUG, job_id, clip)
        job = (resp or {}).get("job") or {}
        require(status == 200 and job.get("status") == "uploaded",
                "dive '%s' uploaded" % scene["id"])
        checks = job.get("checks") or {}
        check(checks.get("width") == 1920 and checks.get("height") == 1080,
              "dive '%s' probed as 1920×1080" % scene["id"])
        psnr = checks.get("psnrStart")
        if static:
            require(psnr is not None and psnr > 25,
                    "dive '%s' (static) psnrStart > 25 (got %s)"
                    % (scene["id"], psnr))
        else:
            check(psnr is not None,
                  "dive '%s' psnrStart computed (got %s)" % (scene["id"], psnr))
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (PROJECT_SLUG, job_id))
        require(status == 200, "dive '%s' approved" % scene["id"])

    status, manifest = api.post_json("/api/projects/%s/advance" % PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "connectors",
            "advance dives → phase 'connectors'")
    for scene in SCENES:
        require((pdir / "frames" / ("%s_last.png" % scene["id"])).is_file() and
                (pdir / "frames" / ("%s_first.png" % scene["id"])).is_file(),
                "handoff frames extracted for '%s'" % scene["id"])
    conn_jobs = [j for j in manifest["jobs"] if j["kind"] == "conn"]
    require(len(conn_jobs) == 2, "2 connector jobs created (N−1)")

    # -- connectors round: clips from frames/<from>_last.png ----------------
    for job in conn_jobs:
        src = pdir / "frames" / ("%s_last.png" % job["from"])
        clip = tmp / ("conn_%s_%s.mp4" % (job["from"], job["to"]))
        make_clip(src, clip, seconds=2.0)
        status, resp = api.upload(PROJECT_SLUG, job["id"], clip)
        up = (resp or {}).get("job") or {}
        require(status == 200 and up.get("status") == "uploaded",
                "connector '%s' uploaded" % job["id"])
        checks = up.get("checks") or {}
        check(checks.get("psnrStart") is not None,
              "connector '%s' psnrStart computed" % job["id"])
        check(checks.get("psnrEnd") is not None,
              "connector '%s' psnrEnd computed" % job["id"])
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (PROJECT_SLUG, job["id"]))
        require(status == 200, "connector '%s' approved" % job["id"])

    status, manifest = api.post_json("/api/projects/%s/advance" % PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "build",
            "advance connectors → phase 'build'")

    # -- build --------------------------------------------------------------
    status, resp = api.post_json("/api/projects/%s/build" % PROJECT_SLUG)
    require(status == 200 and resp.get("started") is True,
            "POST build → {started: true}")
    t0 = time.time()
    log = {}
    while time.time() - t0 < 150:
        status, log = api.get_json("/api/projects/%s/buildlog" % PROJECT_SLUG)
        if status == 200 and log.get("done"):
            break
        time.sleep(1.0)
    require(log.get("done") is True, "buildlog reports done")
    joined = "\n".join(log.get("lines") or [])
    require("LỖI" not in joined, "buildlog has no build errors")
    require(log.get("phase") == "done", "phase is 'done' after build")

    # -- assembled site -----------------------------------------------------
    site = pdir / "site"
    index = site / "index.html"
    require(index.is_file(), "site/index.html exists")
    html_text = index.read_text(encoding="utf-8")
    require("mountScrollWorld" in html_text, "index.html calls mountScrollWorld")
    check("cuộn để bay vào" in html_text, "index.html carries the scroll hint")

    engine_src = (ROOT / "engine" / "scrub-engine.js").read_bytes()
    site_engine = site / "scrub-engine.js"
    require(site_engine.is_file(), "site/scrub-engine.js copied")
    check(site_engine.read_bytes() == engine_src,
          "scrub-engine.js copied byte-identical")

    vids = sorted((site / "assets" / "vid").glob("*.mp4"))
    require(len(vids) == 5, "5 encoded mp4s (3 dives + 2 connectors), got %d"
            % len(vids))
    for vid in vids:
        require(ffprobe_decodes(vid), "ffprobe decodes %s" % vid.name)
    for scene in SCENES:
        poster = [p for p in (site / "assets").glob(scene["id"] + ".*")
                  if p.suffix in (".webp", ".png")]
        require(len(poster) >= 1, "poster for '%s' exists" % scene["id"])
        # index.html must reference the poster that actually exists
        require(("assets/%s" % poster[0].name) in html_text,
                "index.html references assets/%s" % poster[0].name)
    for scene in SCENES:
        require(("assets/vid/%s.mp4" % scene["id"]) in html_text,
                "index.html references vid/%s.mp4" % scene["id"])
    for i in range(len(SCENES) - 1):
        require(("assets/vid/conn%d.mp4" % (i + 1)) in html_text,
                "index.html references vid/conn%d.mp4" % (i + 1))

    # site served over HTTP too
    status, body = api.get_raw("/site/%s/" % PROJECT_SLUG)
    require(status == 200 and b"mountScrollWorld" in body,
            "GET /site/<slug>/ serves the assembled page")

    # SPEC §13 negative check: mobile OFF ⇒ index.html carries NONE of the
    # mobile keys (v1 output byte-compatible).
    for key in ("stillMobile", "clipMobile", "connectorsMobile"):
        check(key not in html_text,
              "mobile-off index.html has no '%s'" % key)


def run_mobile_pipeline(api, tmp, pdir):
    """SPEC §13 E2E: second project with mobile:true (2 scenes)."""
    print("-- mobile project (SPEC §13) --")

    status, templates = api.get_json("/api/templates")
    require(status == 200, "GET /api/templates (mobile run)")
    clause = templates.get("portraitClause") or ""

    # -- create + setup with mobile:true ------------------------------------
    status, manifest = api.post_json("/api/projects",
                                     {"name": MOBILE_PROJECT_NAME})
    require(status == 200 and manifest.get("slug") == MOBILE_PROJECT_SLUG,
            "POST /api/projects → slug '%s'" % MOBILE_PROJECT_SLUG)

    cfg = dict(CONFIG)
    cfg["mobile"] = True
    status, manifest = api.post_json(
        "/api/projects/%s/setup" % MOBILE_PROJECT_SLUG,
        {"config": cfg, "scenes": MOBILE_SCENES})
    require(status == 200 and manifest.get("phase") == "probe",
            "mobile setup → phase 'probe'")
    require(manifest.get("config", {}).get("mobile") is True,
            "config.mobile persisted as true")

    # -- probe (same drill as desktop) --------------------------------------
    probe_png = pdir / "probe" / "probe.png"
    require(probe_png.is_file(), "mobile probe/probe.png generated")
    probe_clip = tmp / "m_probe_clip.mp4"
    make_clip(probe_png, probe_clip, seconds=2.0)
    status, resp = api.upload(MOBILE_PROJECT_SLUG, "probe", probe_clip)
    require(status == 200 and (resp.get("job") or {}).get("status") == "uploaded",
            "mobile probe clip uploaded")
    status, manifest = api.post_json(
        "/api/projects/%s/probe/confirm" % MOBILE_PROJECT_SLUG,
        {"watermarkClear": True, "frameLock": True})
    require(status == 200 and manifest.get("probe", {}).get("status") == "passed",
            "mobile probe confirmed")
    status, manifest = api.post_json("/api/projects/%s/advance" % MOBILE_PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "stills",
            "mobile advance probe → 'stills'")

    # -- stills ×2 -----------------------------------------------------------
    for scene, (base, shapes) in zip(MOBILE_SCENES, STILL_COLORS):
        still_png = tmp / ("m_still_%s.png" % scene["id"])
        make_still(still_png, base, shapes)
        job_id = "still_%s" % scene["id"]
        status, resp = api.upload(MOBILE_PROJECT_SLUG, job_id, still_png)
        require(status == 200 and (resp.get("job") or {}).get("status") == "uploaded",
                "mobile still '%s' uploaded" % scene["id"])
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (MOBILE_PROJECT_SLUG, job_id))
        require(status == 200, "mobile still '%s' approved" % scene["id"])

    status, manifest = api.post_json("/api/projects/%s/advance" % MOBILE_PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "dives",
            "mobile advance stills → 'dives'")

    # -- portrait canvases: dimensions + composite (SPEC §13) ----------------
    for scene in MOBILE_SCENES:
        canvas_m = pdir / "canvas" / ("canvas_m_%s.png" % scene["id"])
        require(canvas_m.is_file(), "canvas_m_%s.png built" % scene["id"])
        img = Image.open(str(canvas_m))
        img.load()
        img = img.convert("RGB")
        require(img.size == (1080, 1920),
                "canvas_m_%s.png is 1080×1920" % scene["id"])
        bg = img.getpixel((4, 4))   # pure background (94% composite leaves margins)
        row_y = img.size[1] // 2    # center row crosses the composited landscape
        differs = any(
            sum(abs(c - b) for c, b in zip(img.getpixel((x, row_y)), bg)) > 30
            for x in range(40, 1080 - 40, 40))
        check(differs, "canvas_m_%s composite: center row differs from bg"
              % scene["id"])

    # -- dive jobs: both variants, portrait clause + portrait inputs ---------
    dive_jobs = [j for j in manifest["jobs"] if j["kind"] == "dive"]
    require(len(dive_jobs) == 4, "4 dive jobs (2 desktop + 2 mobile), got %d"
            % len(dive_jobs))
    check(all(j.get("variant") == "desktop" for j in dive_jobs
              if not j["id"].startswith("dive_m_")),
          "desktop dive jobs carry variant 'desktop'")
    for scene in MOBILE_SCENES:
        job_m = next((j for j in dive_jobs
                      if j["id"] == "dive_m_%s" % scene["id"]), None)
        require(job_m is not None and job_m.get("variant") == "mobile",
                "dive_m_%s exists with variant 'mobile'" % scene["id"])
        check(job_m["inputs"].get("start") == "canvas/canvas_m_%s.png" % scene["id"],
              "dive_m_%s starts from the portrait canvas" % scene["id"])
        check(bool(clause) and job_m["prompt"].startswith(clause),
              "dive_m_%s prompt starts with portraitClause" % scene["id"])

    # -- dives round: desktop first, then the advance gate, then mobile ------
    for scene in MOBILE_SCENES:
        canvas = pdir / "canvas" / ("canvas_%s.png" % scene["id"])
        clip = tmp / ("m_dive_%s.mp4" % scene["id"])
        make_clip(canvas, clip, seconds=2.0)
        job_id = "dive_%s" % scene["id"]
        status, resp = api.upload(MOBILE_PROJECT_SLUG, job_id, clip)
        require(status == 200 and (resp.get("job") or {}).get("status") == "uploaded",
                "mobile-project desktop dive '%s' uploaded" % scene["id"])
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (MOBILE_PROJECT_SLUG, job_id))
        require(status == 200, "mobile-project desktop dive '%s' approved" % scene["id"])

    # Gate (SPEC §13): desktop approved but mobile still waiting → advance 400.
    status, resp = api.post_json("/api/projects/%s/advance" % MOBILE_PROJECT_SLUG)
    check(status == 400, "advance blocked while mobile dives pending (got %d)" % status)

    for idx, scene in enumerate(MOBILE_SCENES):
        canvas_m = pdir / "canvas" / ("canvas_m_%s.png" % scene["id"])
        clip = tmp / ("m_dive_m_%s.mp4" % scene["id"])
        static = (idx == 0)   # strict portrait-PSNR assertion on the static one
        make_clip(canvas_m, clip, seconds=2.0, static=static, size=(1080, 1920))
        job_id = "dive_m_%s" % scene["id"]
        status, resp = api.upload(MOBILE_PROJECT_SLUG, job_id, clip)
        job = (resp or {}).get("job") or {}
        require(status == 200 and job.get("status") == "uploaded",
                "mobile dive '%s' uploaded" % scene["id"])
        checks = job.get("checks") or {}
        check(checks.get("width") == 1080 and checks.get("height") == 1920,
              "mobile dive '%s' probed as 1080×1920" % scene["id"])
        psnr = checks.get("psnrStart")
        if static:
            require(psnr is not None and psnr > 25,
                    "mobile dive '%s' (static) psnrStart vs portrait canvas > 25 (got %s)"
                    % (scene["id"], psnr))
        else:
            check(psnr is not None,
                  "mobile dive '%s' psnrStart computed (got %s)" % (scene["id"], psnr))
        status, resp = api.post_json(
            "/api/projects/%s/jobs/%s/approve" % (MOBILE_PROJECT_SLUG, job_id))
        require(status == 200, "mobile dive '%s' approved" % scene["id"])

    status, manifest = api.post_json("/api/projects/%s/advance" % MOBILE_PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "connectors",
            "mobile advance dives → 'connectors'")

    # -- m_* handoff frames from the APPROVED mobile dives -------------------
    for scene in MOBILE_SCENES:
        require((pdir / "frames" / ("m_%s_last.png" % scene["id"])).is_file() and
                (pdir / "frames" / ("m_%s_first.png" % scene["id"])).is_file(),
                "portrait handoff frames extracted for '%s'" % scene["id"])

    conn_jobs = [j for j in manifest["jobs"] if j["kind"] == "conn"]
    require(len(conn_jobs) == 2, "2 connector jobs (1 desktop + 1 mobile), got %d"
            % len(conn_jobs))
    conn_id = "conn_%s_%s" % (MOBILE_SCENES[0]["id"], MOBILE_SCENES[1]["id"])
    conn_m_id = "conn_m_%s_%s" % (MOBILE_SCENES[0]["id"], MOBILE_SCENES[1]["id"])
    job_cm = next((j for j in conn_jobs if j["id"] == conn_m_id), None)
    require(job_cm is not None and job_cm.get("variant") == "mobile",
            "%s exists with variant 'mobile'" % conn_m_id)
    check(job_cm["inputs"].get("start") == "frames/m_%s_last.png" % MOBILE_SCENES[0]["id"]
          and job_cm["inputs"].get("end") == "frames/m_%s_first.png" % MOBILE_SCENES[1]["id"],
          "%s inputs are the m_* handoff frames" % conn_m_id)

    # Desktop connector: upload + approve.
    src = pdir / "frames" / ("%s_last.png" % MOBILE_SCENES[0]["id"])
    clip = tmp / ("m_%s.mp4" % conn_id)
    make_clip(src, clip, seconds=2.0)
    status, resp = api.upload(MOBILE_PROJECT_SLUG, conn_id, clip)
    require(status == 200 and (resp.get("job") or {}).get("status") == "uploaded",
            "mobile-project desktop connector uploaded")
    status, resp = api.post_json(
        "/api/projects/%s/jobs/%s/approve" % (MOBILE_PROJECT_SLUG, conn_id))
    require(status == 200, "mobile-project desktop connector approved")

    # Mobile connector: upload (checks run vs the m_* frames), then SKIP it —
    # SPEC §13: skipped conn_m ships as a null slot in connectorsMobile.
    src_m = pdir / "frames" / ("m_%s_last.png" % MOBILE_SCENES[0]["id"])
    clip_m = tmp / ("m_%s.mp4" % conn_m_id)
    make_clip(src_m, clip_m, seconds=2.0, size=(1080, 1920))
    status, resp = api.upload(MOBILE_PROJECT_SLUG, conn_m_id, clip_m)
    job = (resp or {}).get("job") or {}
    require(status == 200 and job.get("status") == "uploaded",
            "mobile connector uploaded")
    checks = job.get("checks") or {}
    check(checks.get("width") == 1080 and checks.get("height") == 1920,
          "mobile connector probed as 1080×1920")
    check(checks.get("psnrStart") is not None,
          "mobile connector psnrStart vs m_*_last computed")
    check(checks.get("psnrEnd") is not None,
          "mobile connector psnrEnd vs m_*_first computed")
    status, resp = api.post_json(
        "/api/projects/%s/jobs/%s/skip" % (MOBILE_PROJECT_SLUG, conn_m_id))
    require(status == 200 and (resp.get("job") or {}).get("status") == "skipped",
            "mobile connector skipped → status 'skipped'")

    status, manifest = api.post_json("/api/projects/%s/advance" % MOBILE_PROJECT_SLUG)
    require(status == 200 and manifest.get("phase") == "build",
            "mobile advance connectors → 'build' (approved + skipped)")

    # -- build ---------------------------------------------------------------
    status, resp = api.post_json("/api/projects/%s/build" % MOBILE_PROJECT_SLUG)
    require(status == 200 and resp.get("started") is True,
            "mobile POST build → {started: true}")
    t0 = time.time()
    log = {}
    while time.time() - t0 < 150:
        status, log = api.get_json("/api/projects/%s/buildlog" % MOBILE_PROJECT_SLUG)
        if status == 200 and log.get("done"):
            break
        time.sleep(1.0)
    require(log.get("done") is True, "mobile buildlog reports done")
    require("LỖI" not in "\n".join(log.get("lines") or []),
            "mobile buildlog has no build errors")
    require(log.get("phase") == "done", "mobile phase is 'done' after build")

    # -- assembled site: §13 wiring ------------------------------------------
    site = pdir / "site"
    index = site / "index.html"
    require(index.is_file(), "mobile site/index.html exists")
    html_text = index.read_text(encoding="utf-8")
    site_cfg = parse_site_config(html_text)
    require(site_cfg is not None, "mobile index.html site config parses as JSON")

    sections = site_cfg.get("sections") or []
    require(len(sections) == len(MOBILE_SCENES), "mobile site has %d sections"
            % len(MOBILE_SCENES))
    for scene, section in zip(MOBILE_SCENES, sections):
        check(section.get("clipMobile") == "assets/vid/%s-m.mp4" % scene["id"],
              "section '%s' wires clipMobile" % scene["id"])
        still_m = section.get("stillMobile") or ""
        ok_still = still_m in ("assets/%s-m.webp" % scene["id"],
                               "assets/%s-m.png" % scene["id"])
        check(ok_still and (site / still_m).is_file(),
              "section '%s' wires stillMobile and the poster exists" % scene["id"])
    check(site_cfg.get("connectorsMobile") == [None],
          "connectorsMobile is [null] (skipped conn_m)")
    check(site_cfg.get("connectors") == ["assets/vid/conn1.mp4"],
          "desktop connectors list intact alongside mobile")

    # -- encoded outputs: -m.mp4 twins decode at width 720 -------------------
    vid_dir = site / "assets" / "vid"
    vids = sorted(p.name for p in vid_dir.glob("*.mp4"))
    expected = sorted(["%s.mp4" % s["id"] for s in MOBILE_SCENES] +
                      ["%s-m.mp4" % s["id"] for s in MOBILE_SCENES] +
                      ["conn1.mp4"])
    require(vids == expected,
            "encoded mp4 set is %s" % ", ".join(expected))
    check(not (vid_dir / "conn1-m.mp4").exists(),
          "skipped conn_m produced no conn1-m.mp4")
    for scene in MOBILE_SCENES:
        m_vid = vid_dir / ("%s-m.mp4" % scene["id"])
        dims = ffprobe_dims(m_vid)
        require(dims is not None and dims[0] == 720,
                "%s decodes at width 720 (got %s)" % (m_vid.name, dims))


def main():
    parser = argparse.ArgumentParser(description="Scroll-World Studio e2e smoke test")
    parser.add_argument("--keep", action="store_true",
                        help="keep the e2e project workspace after a PASS")
    args = parser.parse_args()

    print("Scroll-World Studio — e2e smoke test (SPEC §11)")
    started = time.time()

    if not HAVE_PILLOW:
        print("FATAL: Pillow is required to synthesize test stills")
        return 1
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        print("FATAL: ffmpeg/ffprobe not on PATH")
        return 1
    if not SERVER.is_file():
        print("FATAL: server.py not found at %s" % SERVER)
        return 1

    # Fresh workspaces: recreate the fixed test slugs.
    pdir = ROOT / "projects" / PROJECT_SLUG
    mdir = ROOT / "projects" / MOBILE_PROJECT_SLUG
    for d in (pdir, mdir):
        if d.exists():
            shutil.rmtree(str(d))
    tmp = ROOT / "projects" / ("_e2e_tmp_" + str(int(time.time())))
    tmp.mkdir(parents=True, exist_ok=True)

    # Free port, then spawn the server (list args — never shell=True).
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()

    server_log = open(str(tmp / "server.log"), "wb")
    proc = subprocess.Popen(
        [sys.executable, str(SERVER), "--port", str(port)],
        cwd=str(ROOT), stdout=server_log, stderr=subprocess.STDOUT)

    api = Api(port)
    exit_code = 1
    try:
        wait_health(api, proc, timeout=20)
        run_pipeline(api, tmp, pdir)
        run_mobile_pipeline(api, tmp, mdir)   # SPEC §13 second project
        exit_code = 0 if not FAILURES else 1
    except E2EFatal as exc:
        print("  FATAL: %s" % exc)
        exit_code = 1
    except Exception as exc:
        print("  UNEXPECTED: %r" % exc)
        exit_code = 1
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        server_log.close()

    elapsed = time.time() - started
    print("-" * 60)
    print("checks passed: %d, failed: %d, elapsed: %.1fs"
          % (len(PASSES), len(FAILURES), elapsed))
    if FAILURES:
        print("failed checks:")
        for f in FAILURES:
            print("  - %s" % f)
    if elapsed >= DEADLINE_S:
        print("FAIL (took %.0fs ≥ %ds budget)" % (elapsed, DEADLINE_S))
        exit_code = 1
    if exit_code == 0:
        print("PASS")
        if not args.keep:
            shutil.rmtree(str(pdir), ignore_errors=True)
            shutil.rmtree(str(mdir), ignore_errors=True)
        shutil.rmtree(str(tmp), ignore_errors=True)
    else:
        print("FAIL")
        print("workspaces kept for debugging: %s | %s" % (pdir, mdir))
        print("synthetic assets + server log:  %s" % tmp)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
