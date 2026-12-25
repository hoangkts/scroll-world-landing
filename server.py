#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Scroll-World Studio — backend server (Agent A1).

Contract: docs/SPEC.md (§2 runtime, §4 manifest, §5 phase machine, §6 API,
§7 assembled site, §9 QA math). Python 3.9 stdlib + Pillow (guarded import).

Run:  python3 server.py [--port 8765]     → http://127.0.0.1:<port>
"""

import argparse
import html
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from socketserver import TCPServer

# Pillow is available on the target machine but the import is guarded per SPEC §2:
# degrade gracefully with a clear error where it is actually needed.
try:
    from PIL import Image, ImageDraw
    HAVE_PILLOW = True
except Exception:  # pragma: no cover - environment without Pillow
    Image = None
    ImageDraw = None
    HAVE_PILLOW = False

VERSION = "1.0.0"

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
ENGINE_DIR = ROOT / "engine"
PROJECTS_DIR = ROOT / "projects"
TEMPLATES_PATH = ROOT / "studio" / "templates.json"

CANVAS_W, CANVAS_H = 1920, 1080
TARGET_AR = 16.0 / 9.0

# v1.1 native 9:16 mobile chain (SPEC §13).
CANVAS_M_W, CANVAS_M_H = 1080, 1920
PORTRAIT_AR = 9.0 / 16.0
# Defensive fallback when studio/templates.json predates the "portraitClause"
# key (SPEC §13): the server must never crash on an older templates file.
PORTRAIT_CLAUSE_FALLBACK = (
    "Vertical portrait composition, the diorama centered with generous space "
    "above and below. "
)

IMAGE_EXTS = ("png", "jpg", "jpeg", "webp")
VIDEO_EXTS = ("mp4", "webm", "mov")

SLUG_RE = re.compile(r"^[a-z0-9-]+$")
JOB_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
PSNR_RE = re.compile(r"average:([0-9.]+|inf)")

# All manifest read-modify-write cycles happen under this lock (SPEC §4).
MANIFEST_LOCK = threading.Lock()
# Slugs with an active build thread (guard against double builds).
BUILDING = set()
BUILDING_LOCK = threading.Lock()

PHASES = ("setup", "probe", "stills", "dives", "connectors", "build", "done")
# Which job kind belongs to which phase (upload/approve/reject guards).
PHASE_KIND = {"probe": "probe", "stills": "still", "dives": "dive", "connectors": "conn"}

DEFAULT_PALETTE = [
    {"name": "taro", "hex": "#9B7EBD"},
    {"name": "matcha", "hex": "#8FB98A"},
    {"name": "milk tea", "hex": "#C8A27A"},
    {"name": "cream", "hex": "#F2E6D8"},
]


class ApiError(Exception):
    """Error carrying an HTTP status; message goes to {"error": ...}."""

    def __init__(self, status, message):
        super(ApiError, self).__init__(message)
        self.status = status
        self.message = message


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def slugify(name):
    """Lowercase ASCII slug: Vietnamese diacritics stripped via NFD (SPEC §4)."""
    s = str(name or "")
    # 'đ'/'Đ' do not decompose under NFD — map them explicitly.
    s = s.replace("đ", "d").replace("Đ", "D")
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    s = s.lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s or "du-an"


def have_ffmpeg():
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def run_cmd(args, timeout=180):
    """subprocess.run with list args only — never shell=True (SPEC §2)."""
    return subprocess.run(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout
    )


def _stderr_tail(proc, limit=400):
    try:
        text = proc.stderr.decode("utf-8", errors="replace")
    except Exception:
        text = ""
    return text.strip()[-limit:]


def load_templates():
    """Read studio/templates.json fresh at request time — the file may be
    written after the server starts (Agent A3 delivers it independently)."""
    if not TEMPLATES_PATH.exists():
        return None
    try:
        with open(str(TEMPLATES_PATH), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        raise ApiError(500, "studio/templates.json không đọc được: %s" % exc)


def require_templates():
    t = load_templates()
    if t is None:
        raise ApiError(
            500,
            "Chưa có file studio/templates.json — cần tạo file mẫu prompt trước "
            "khi dùng bước này (chỉ /api/health hoạt động không cần nó).",
        )
    return t


def project_dir(slug):
    return PROJECTS_DIR / slug


def manifest_path(slug):
    return project_dir(slug) / "project.json"


def load_manifest(slug):
    p = manifest_path(slug)
    if not p.exists():
        return None
    with open(str(p), "r", encoding="utf-8") as f:
        return json.load(f)


def require_manifest(slug):
    m = load_manifest(slug)
    if m is None:
        raise ApiError(404, "Không tìm thấy dự án '%s'" % slug)
    return m


def save_manifest(slug, manifest):
    """Atomic write: .tmp then os.replace (SPEC §4). Callers hold MANIFEST_LOCK."""
    p = manifest_path(slug)
    tmp = str(p) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(tmp, str(p))


def safe_join(base, rel):
    """Traversal-safe join: resolve and verify the result stays under base."""
    base_r = base.resolve()
    try:
        target = (base_r / rel).resolve()
    except Exception:
        return None
    try:
        target.relative_to(base_r)
    except ValueError:
        return None
    return target


def find_job(manifest, job_id):
    for job in manifest.get("jobs") or []:
        if job.get("id") == job_id:
            return job
    return None


def _hex_to_rgb(hex_str):
    h = str(hex_str or "#888888").strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return (136, 136, 136)


def _shade(rgb, factor):
    return tuple(max(0, min(255, int(round(c * factor)))) for c in rgb)


def _safe_hex(value, fallback):
    v = str(value or "").strip()
    return v if HEX_RE.match(v) else fallback


# ---------------------------------------------------------------------------
# Probe test image (SPEC §5 step 2): deterministic Pillow drawing — flat bg
# plus several flat-shaded 3D-ish blocks (front face + parallelogram top/side).
# ---------------------------------------------------------------------------

# (x, y, w, h, depth) — y is the top edge of the front face. Fixed constants:
# the drawing must be byte-for-byte reproducible for PSNR comparison.
PROBE_BLOCKS = [
    (250, 560, 250, 300, 72),
    (620, 500, 190, 360, 60),
    (900, 640, 310, 220, 84),
    (1300, 520, 210, 340, 70),
    (1610, 680, 170, 180, 52),
    (470, 750, 150, 130, 44),
    (1130, 770, 130, 140, 40),
]


def generate_probe_png(config, out_path):
    if not HAVE_PILLOW:
        raise ApiError(
            500, "Pillow chưa được cài — không tạo được ảnh probe (pip install Pillow)"
        )
    bg = _hex_to_rgb(config.get("bgHex") or "#F5EDE0")
    palette = [
        _hex_to_rgb(p.get("hex"))
        for p in (config.get("palette") or [])
        if isinstance(p, dict) and p.get("hex")
    ]
    if not palette:
        palette = [_hex_to_rgb(p["hex"]) for p in DEFAULT_PALETTE]

    img = Image.new("RGB", (CANVAS_W, CANVAS_H), bg)
    draw = ImageDraw.Draw(img)

    # Ground plate: a big flat parallelogram so the blocks sit on something.
    draw.polygon(
        [(80, 1040), (330, 470), (1840, 470), (1900, 1040)], fill=_shade(bg, 0.93)
    )
    # A flat "sun" disc for an unambiguous corner landmark.
    sun = _shade(palette[0], 1.15)
    draw.ellipse([(1620, 90), (1800, 270)], fill=sun)

    for i, (x, y, w, h, dep) in enumerate(PROBE_BLOCKS):
        color = palette[i % len(palette)]
        # Front face (mid tone).
        draw.polygon(
            [(x, y), (x + w, y), (x + w, y + h), (x, y + h)], fill=_shade(color, 0.78)
        )
        # Right side face (dark tone).
        draw.polygon(
            [(x + w, y), (x + w + dep, y - dep), (x + w + dep, y + h - dep), (x + w, y + h)],
            fill=_shade(color, 0.55),
        )
        # Top face (light tone) — parallelogram.
        draw.polygon(
            [(x, y), (x + dep, y - dep), (x + w + dep, y - dep), (x + w, y)], fill=color
        )
    img.save(str(out_path), "PNG")


# ---------------------------------------------------------------------------
# ffmpeg / ffprobe helpers (SPEC §9)
# ---------------------------------------------------------------------------

def probe_video(path):
    """Return (width, height, duration_or_None) of stream 0 via ffprobe."""
    proc = run_cmd([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,duration",
        "-show_entries", "format=duration",
        "-of", "json", str(path),
    ])
    if proc.returncode != 0:
        raise ApiError(400, "ffprobe không đọc được video: %s" % _stderr_tail(proc))
    try:
        data = json.loads(proc.stdout.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        data = {}
    streams = data.get("streams") or []
    if not streams:
        raise ApiError(400, "File tải lên không có luồng video")
    stream = streams[0]
    try:
        width = int(stream.get("width") or 0)
        height = int(stream.get("height") or 0)
    except (TypeError, ValueError):
        width, height = 0, 0
    if width <= 0 or height <= 0:
        raise ApiError(400, "Không đọc được kích thước video")
    duration = None
    for raw in (stream.get("duration"), (data.get("format") or {}).get("duration")):
        if raw in (None, "", "N/A"):
            continue
        try:
            duration = round(float(raw), 2)
            break
        except (TypeError, ValueError):
            continue
    return width, height, duration


def compute_psnr(path_a, path_b):
    """SPEC §9: scale2ref + psnr filter, parse 'average:' from stderr; inf→99.0.
    Returns None when PSNR could not be computed (caller records a warning)."""
    proc = run_cmd([
        "ffmpeg", "-hide_banner", "-i", str(path_a), "-i", str(path_b),
        "-filter_complex", "[0][1]scale2ref[a][b];[a][b]psnr",
        "-f", "null", "-",
    ])
    match = PSNR_RE.search(proc.stderr.decode("utf-8", errors="replace"))
    if not match:
        return None
    value = match.group(1)
    if value == "inf":
        return 99.0
    try:
        return round(float(value), 2)
    except ValueError:
        return None


def _frame_ok(path):
    try:
        return path.exists() and path.stat().st_size > 0
    except OSError:
        return False


def extract_first_frame(video, out_png):
    proc = run_cmd([
        "ffmpeg", "-y", "-ss", "0", "-i", str(video),
        "-frames:v", "1", "-q:v", "2", str(out_png),
    ])
    if proc.returncode != 0 or not _frame_ok(Path(str(out_png))):
        raise ApiError(400, "Không trích được frame đầu: %s" % _stderr_tail(proc))


def extract_last_frame(video, out_png):
    """SPEC §9: -sseof -0.25, fallback -0.5 when that yields nothing."""
    for offset in ("-0.25", "-0.5"):
        proc = run_cmd([
            "ffmpeg", "-y", "-sseof", offset, "-i", str(video),
            "-frames:v", "1", "-q:v", "2", str(out_png),
        ])
        if proc.returncode == 0 and _frame_ok(Path(str(out_png))):
            return
    raise ApiError(400, "Không trích được frame cuối của clip")


# ---------------------------------------------------------------------------
# Prompt building (SPEC §8): slots filled with simple str.replace.
# ---------------------------------------------------------------------------

def _palette_text(config):
    parts = []
    for p in config.get("palette") or []:
        if not isinstance(p, dict):
            continue
        name = str(p.get("name") or "").strip()
        hex_v = str(p.get("hex") or "").strip()
        item = (name + " " + hex_v).strip()
        if item:
            parts.append(item)
    return ", ".join(parts)


def _fill_slots(text, config):
    return (
        str(text or "")
        .replace("[BG_HEX]", str(config.get("bgHex") or ""))
        .replace("[ACCENT_HEX]", str(config.get("accentHex") or ""))
        .replace("[PALETTE]", _palette_text(config))
        .replace("[BRAND]", str(config.get("brandName") or ""))
        .replace("[SUBJECT]", str(config.get("subject") or ""))
    )


def resolve_style(templates, config):
    """Return (preamble, tail) for config.styleKey with palette slots filled."""
    styles = templates.get("styles") or {}
    key = config.get("styleKey") or "clay"
    style = styles.get(key)
    if not isinstance(style, dict):
        raise ApiError(400, "styleKey '%s' không có trong studio/templates.json" % key)
    preamble = _fill_slots(style.get("preamble") or "", config)
    tail = _fill_slots(style.get("tail") or "", config)
    return preamble, tail


def build_still_prompt(templates, config, scene):
    text = str(templates.get("still") or "")
    text = text.replace("[PREAMBLE]", str(config.get("stylePreamble") or ""))
    text = text.replace("[SUBJECT_PROMPT]", str(scene.get("subjectPrompt") or ""))
    return _fill_slots(text, config)


def build_dive_prompt(templates, config, scene, tail):
    # SPEC §4/§8: scene.camera == "diveOpen" selects the low-flight variant
    # (for scenes with no building); default "dive" opens the roof.
    key = "dive"
    if scene.get("camera") == "diveOpen" and templates.get("diveOpen"):
        key = "diveOpen"
    text = str(templates.get(key) or "")
    text = text.replace("[SUBJECT_PROMPT]", str(scene.get("subjectPrompt") or ""))
    text = text.replace("[FOCAL_POINT]", str(scene.get("focalPoint") or "the center of the scene"))
    text = text.replace("[STYLE_TAIL]", tail)
    return _fill_slots(text, config)


def build_conn_prompt(templates, config, scene_from, scene_to, tail, is_finale):
    key = "connFinale" if (is_finale and templates.get("connFinale")) else "conn"
    text = str(templates.get(key) or templates.get("conn") or "")
    text = text.replace("[FROM_SUBJECT]", str(scene_from.get("subjectPrompt") or ""))
    text = text.replace("[TO_SUBJECT]", str(scene_to.get("subjectPrompt") or ""))
    text = text.replace("[STYLE_TAIL]", tail)
    return _fill_slots(text, config)


def portrait_clause(templates):
    """SPEC §13: templates.json key 'portraitClause', prepended verbatim to
    mobile dive/conn prompts. Defensive: an older templates.json without the
    key must not crash the server — fall back to the literal clause."""
    clause = templates.get("portraitClause")
    if not isinstance(clause, str) or not clause:
        return PORTRAIT_CLAUSE_FALLBACK
    return clause


def new_job(job_id, kind, scene_id, prompt, inputs, tool, variant=None):
    job = {
        "id": job_id,
        "kind": kind,
        "sceneId": scene_id,
        "prompt": prompt,
        "inputs": inputs,
        "tool": tool,
        "status": "waiting",
        "attempt": 1,
        "upload": None,
        "checks": {
            "width": None, "height": None, "duration": None,
            "psnrStart": None, "psnrEnd": None, "warnings": [],
        },
        "note": "",
    }
    if variant:
        # SPEC §13: "desktop"|"mobile" on dive/conn jobs when config.mobile is
        # on; absent field = desktop (back-compat — mobile-off manifests stay
        # byte-identical to v1).
        job["variant"] = variant
    return job


# ---------------------------------------------------------------------------
# API handlers — project lifecycle (SPEC §5, §6)
# ---------------------------------------------------------------------------

def handle_list_projects():
    items = []
    if PROJECTS_DIR.exists():
        for child in sorted(PROJECTS_DIR.iterdir()):
            if not child.is_dir():
                continue
            m = load_manifest(child.name)
            if m is None:
                continue
            items.append({
                "slug": m.get("slug"), "name": m.get("name"),
                "phase": m.get("phase"), "createdAt": m.get("createdAt"),
            })
    return items


def handle_create_project(body):
    name = str(body.get("name") or "").strip()
    if not name:
        raise ApiError(400, "Thiếu tên dự án (body {\"name\": ...})")
    slug = slugify(name)
    with MANIFEST_LOCK:
        if manifest_path(slug).exists():
            raise ApiError(400, "Dự án '%s' đã tồn tại" % slug)
        pdir = project_dir(slug)
        for sub in ("uploads", "canvas", "frames", "probe", "site"):
            (pdir / sub).mkdir(parents=True, exist_ok=True)
        manifest = {
            "slug": slug,
            "name": name,
            "createdAt": now_iso(),
            "phase": "setup",
            "config": {},
            "scenes": [],
            "probe": {"status": "pending", "psnr": None, "watermarkClear": None},
            "jobs": [],
        }
        save_manifest(slug, manifest)
    return manifest


def _normalize_config(raw):
    cfg = {
        "subject": str(raw.get("subject") or "").strip(),
        "brandName": str(raw.get("brandName") or "").strip(),
        "tone": str(raw.get("tone") or "").strip(),
        "palette": [],
        "bgHex": _safe_hex(raw.get("bgHex"), "#F5EDE0"),
        "accentHex": _safe_hex(raw.get("accentHex"), "#9B7EBD"),
        "styleKey": str(raw.get("styleKey") or "clay").strip(),
        "stylePreamble": "",
        "ctaPrimary": raw.get("ctaPrimary") or {"label": "Đặt ngay", "href": "#"},
        "ctaSecondary": raw.get("ctaSecondary") or {"label": "Tìm hiểu thêm", "href": "#"},
        # SPEC §13: opt-in native 9:16 mobile chain; default false = v1 behavior.
        "mobile": bool(raw.get("mobile")),
    }
    for p in raw.get("palette") or []:
        if isinstance(p, dict) and p.get("hex"):
            cfg["palette"].append({
                "name": str(p.get("name") or "").strip(),
                "hex": _safe_hex(p.get("hex"), "#888888"),
            })
    # SPEC §4 says 4–6 palette entries; missing palette falls back to defaults
    # rather than blocking (simplest reading — the UI enforces the range).
    if not cfg["palette"]:
        cfg["palette"] = [dict(p) for p in DEFAULT_PALETTE]
    if not cfg["subject"]:
        raise ApiError(400, "Thiếu 'subject' trong config")
    if not cfg["brandName"]:
        raise ApiError(400, "Thiếu 'brandName' trong config")
    return cfg


def _normalize_scenes(raw_scenes):
    # SPEC §4 says 3–8 scenes; SPEC §13's mobile e2e runs a 2-scene project —
    # the simplest reading reconciling both is to accept 2–8.
    if not isinstance(raw_scenes, list) or not (2 <= len(raw_scenes) <= 8):
        raise ApiError(400, "Cần 2–8 cảnh (scenes)")
    scenes, seen = [], set()
    for idx, raw in enumerate(raw_scenes):
        if not isinstance(raw, dict):
            raise ApiError(400, "Cảnh thứ %d không hợp lệ" % (idx + 1))
        label = str(raw.get("label") or "").strip()
        subject = str(raw.get("subjectPrompt") or "").strip()
        if not subject:
            raise ApiError(400, "Cảnh thứ %d thiếu 'subjectPrompt'" % (idx + 1))
        scene_id = slugify(raw.get("id") or label or ("scene-%d" % (idx + 1)))
        base_id = scene_id
        n = 2
        while scene_id in seen:
            scene_id = "%s-%d" % (base_id, n)
            n += 1
        seen.add(scene_id)
        camera = str(raw.get("camera") or "dive").strip()
        if camera not in ("dive", "diveOpen"):
            camera = "dive"
        scenes.append({
            "id": scene_id,
            "label": label or scene_id,
            "subjectPrompt": subject,
            "camera": camera,
            "focalPoint": str(raw.get("focalPoint") or "").strip(),
            "eyebrow": str(raw.get("eyebrow") or ""),
            "title": str(raw.get("title") or ""),
            "body": str(raw.get("body") or ""),
            "tags": [str(t) for t in (raw.get("tags") or [])],
            "accent": _safe_hex(raw.get("accent"), "") or None,
        })
    return scenes


def handle_setup(slug, body):
    templates = require_templates()
    config = _normalize_config(body.get("config") or {})
    scenes = _normalize_scenes(body.get("scenes") or [])
    preamble, _tail = resolve_style(templates, config)
    config["stylePreamble"] = preamble
    probe_prompt = str(templates.get("probe") or "")

    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        # SPEC §12: scene copy edits only by re-running setup before the probe
        # has passed — so setup is allowed in phases 'setup' and 'probe'.
        if manifest.get("phase") not in ("setup", "probe"):
            raise ApiError(400, "Chỉ chỉnh thiết lập trước khi probe đạt (phase hiện tại: %s)"
                           % manifest.get("phase"))
        manifest["config"] = config
        manifest["scenes"] = scenes
        probe_dir = project_dir(slug) / "probe"
        probe_dir.mkdir(parents=True, exist_ok=True)
        generate_probe_png(config, probe_dir / "probe.png")
        manifest["jobs"] = [
            new_job("probe", "probe", "probe", probe_prompt,
                    {"start": "probe/probe.png"}, "flow")
        ]
        manifest["probe"] = {"status": "pending", "psnr": None, "watermarkClear": None}
        manifest["phase"] = "probe"
        save_manifest(slug, manifest)
    return manifest


# ---------------------------------------------------------------------------
# Uploads + per-kind checks (SPEC §5, §9). PSNR/duration/aspect only warn.
# ---------------------------------------------------------------------------

def normalize_still(src_path, dst_path):
    """Pillow: RGB → cover-crop 16:9 → resize 1920×1080. Returns original dims."""
    if not HAVE_PILLOW:
        raise ApiError(500, "Pillow chưa được cài — không chuẩn hoá được ảnh")
    try:
        img = Image.open(str(src_path))
        img.load()
    except Exception as exc:
        raise ApiError(400, "Không mở được file ảnh: %s" % exc)
    img = img.convert("RGB")
    ow, oh = img.size
    ar = ow / float(oh)
    if ar > TARGET_AR:  # too wide → crop left/right
        new_w = int(round(oh * TARGET_AR))
        x0 = (ow - new_w) // 2
        img = img.crop((x0, 0, x0 + new_w, oh))
    elif ar < TARGET_AR:  # too tall → crop top/bottom
        new_h = int(round(ow / TARGET_AR))
        y0 = (oh - new_h) // 2
        img = img.crop((0, y0, ow, y0 + new_h))
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
    img = img.resize((CANVAS_W, CANVAS_H), resample)
    img.save(str(dst_path), "PNG")
    return ow, oh


def _corner_avg_bg(img):
    """Average color of the four 8×8 corner patches of a canvas (SPEC §13)."""
    w, h = img.size
    totals = [0, 0, 0]
    count = 0
    for box in ((0, 0, 8, 8), (w - 8, 0, w, 8),
                (0, h - 8, 8, h), (w - 8, h - 8, w, h)):
        for px in img.crop(box).getdata():
            totals[0] += px[0]
            totals[1] += px[1]
            totals[2] += px[2]
            count += 1
    if not count:
        raise ValueError("empty corner patches")
    return tuple(int(round(t / float(count))) for t in totals)


def build_portrait_canvas(landscape_png, out_path, bg_hex):
    """SPEC §13: 1080×1920 portrait start canvas built from the landscape
    canvas — background = average of its four 8×8 corner patches (config.bgHex
    on any error); the landscape image composited centered horizontally at 94%
    width (1015 px) with its visual center at 45% of the canvas height."""
    if not HAVE_PILLOW:
        raise ApiError(500, "Pillow chưa được cài — không tạo được canvas dọc 9:16")
    try:
        src = Image.open(str(landscape_png))
        src.load()
    except Exception as exc:
        raise ApiError(400, "Không mở được canvas ngang: %s" % exc)
    src = src.convert("RGB")
    try:
        bg = _corner_avg_bg(src)
    except Exception:
        bg = _hex_to_rgb(bg_hex or "#F5EDE0")
    canvas = Image.new("RGB", (CANVAS_M_W, CANVAS_M_H), bg)
    new_w = int(round(CANVAS_M_W * 0.94))                 # 94% width → 1015 px
    new_h = max(1, int(round(src.size[1] * new_w / float(src.size[0]))))
    resample = getattr(getattr(Image, "Resampling", Image), "LANCZOS")
    scaled = src.resize((new_w, new_h), resample)
    x0 = (CANVAS_M_W - new_w) // 2
    y0 = int(round(CANVAS_M_H * 0.45 - new_h / 2.0))      # visual center at 45%
    canvas.paste(scaled, (x0, y0))
    canvas.save(str(out_path), "PNG")


def _check_still(pdir, job, upload_path, checks):
    scene_id = job["sceneId"]
    canvas_dir = pdir / "canvas"
    canvas_dir.mkdir(parents=True, exist_ok=True)
    ow, oh = normalize_still(upload_path, canvas_dir / ("canvas_%s.png" % scene_id))
    checks["width"], checks["height"] = ow, oh  # ORIGINAL upload dims (SPEC §5.3)
    if ow < 1280:
        checks["warnings"].append("Ảnh gốc hẹp hơn 1280px — chất lượng có thể kém")
    if abs(ow / float(oh) - TARGET_AR) / TARGET_AR > 0.15:
        checks["warnings"].append("Tỷ lệ khung lệch 16:9 quá 15% — ảnh sẽ bị crop nhiều")


def _video_common_checks(upload_path, checks, min_duration_warn=4.0, target_ar=TARGET_AR):
    width, height, duration = probe_video(upload_path)
    checks["width"], checks["height"], checks["duration"] = width, height, duration
    if abs(width / float(height) - target_ar) / target_ar > 0.02:
        # SPEC §13: mobile clips are checked against 9:16 with the same ±2%.
        label = "9:16" if target_ar < 1.0 else "16:9"
        checks["warnings"].append("Video không đúng %s (lệch quá 2%%)" % label)
    if duration is not None and duration < min_duration_warn:
        checks["warnings"].append("Clip ngắn hơn %gs" % min_duration_warn)


def _check_probe(pdir, job, upload_path, checks):
    _video_common_checks(upload_path, checks)
    probe_dir = pdir / "probe"
    probe_dir.mkdir(parents=True, exist_ok=True)
    # Keep a copy of the clip in probe/ (workspace layout, SPEC §3).
    shutil.copyfile(str(upload_path), str(probe_dir / ("clip" + upload_path.suffix)))
    frame0 = probe_dir / "frame0.png"
    extract_first_frame(upload_path, frame0)
    ref = probe_dir / "probe.png"
    if ref.exists():
        psnr = compute_psnr(frame0, ref)
        checks["psnrStart"] = psnr
        if psnr is None:
            checks["warnings"].append("Không tính được PSNR — kiểm tra bằng mắt")
        elif psnr < 27:
            checks["warnings"].append("frame đầu lệch ảnh gốc — kiểm tra bằng mắt")
    else:
        checks["warnings"].append("Thiếu probe/probe.png để so sánh")
    return checks.get("psnrStart")


def _check_dive(pdir, job, upload_path, checks):
    # SPEC §13: mobile dives check 9:16 and psnrStart vs the PORTRAIT canvas.
    mobile = job.get("variant") == "mobile"
    _video_common_checks(upload_path, checks,
                         target_ar=(PORTRAIT_AR if mobile else TARGET_AR))
    canvas_name = ("canvas_m_%s.png" if mobile else "canvas_%s.png") % job["sceneId"]
    canvas = pdir / "canvas" / canvas_name
    tmpdir = tempfile.mkdtemp(prefix="sw-check-")
    try:
        frame0 = Path(tmpdir) / "first.png"
        extract_first_frame(upload_path, frame0)
        if canvas.exists():
            psnr = compute_psnr(frame0, canvas)
            checks["psnrStart"] = psnr
            if psnr is None:
                checks["warnings"].append("Không tính được PSNR — kiểm tra bằng mắt")
            elif psnr < 27:
                checks["warnings"].append("frame đầu lệch ảnh gốc — kiểm tra bằng mắt")
        else:
            checks["warnings"].append("Thiếu canvas để so sánh frame đầu")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _check_conn(pdir, job, upload_path, checks):
    # SPEC §13: conn_m checks 9:16 and PSNR vs the m_* handoff frames
    # (extracted from the approved MOBILE dives — never the landscape chain).
    mobile = job.get("variant") == "mobile"
    _video_common_checks(upload_path, checks,
                         target_ar=(PORTRAIT_AR if mobile else TARGET_AR))
    prefix = "m_" if mobile else ""
    start_ref = pdir / "frames" / ("%s%s_last.png" % (prefix, job.get("from")))
    end_ref = pdir / "frames" / ("%s%s_first.png" % (prefix, job.get("to")))
    tmpdir = tempfile.mkdtemp(prefix="sw-check-")
    try:
        frame0 = Path(tmpdir) / "first.png"
        extract_first_frame(upload_path, frame0)
        if start_ref.exists():
            psnr = compute_psnr(frame0, start_ref)
            checks["psnrStart"] = psnr
            if psnr is None:
                checks["warnings"].append("Không tính được PSNR frame đầu — kiểm tra bằng mắt")
            elif psnr < 27:
                checks["warnings"].append("frame đầu lệch ảnh gốc — kiểm tra bằng mắt")
        frame_last = Path(tmpdir) / "last.png"
        extract_last_frame(upload_path, frame_last)
        if end_ref.exists():
            psnr_end = compute_psnr(frame_last, end_ref)
            checks["psnrEnd"] = psnr_end
            if psnr_end is None:
                checks["warnings"].append("Không tính được PSNR frame cuối — kiểm tra bằng mắt")
            elif psnr_end < 22:
                checks["warnings"].append(
                    "Frame cuối lệch ảnh đích — lệch nhỏ là bình thường, crossfade sẽ che")
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def handle_upload(slug, job_id, body_bytes, filename):
    if not body_bytes:
        raise ApiError(400, "Body rỗng — gửi file dạng raw binary")
    ext = os.path.splitext(str(filename or ""))[1].lower().lstrip(".")
    if not ext:
        raise ApiError(400, "Thiếu header X-Filename (cần để lấy phần mở rộng file)")

    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        job = find_job(manifest, job_id)
        if job is None:
            raise ApiError(404, "Không tìm thấy phiếu việc '%s'" % job_id)
        phase = manifest.get("phase")
        if PHASE_KIND.get(phase) != job.get("kind"):
            raise ApiError(400, "Phiếu '%s' không thuộc giai đoạn hiện tại (%s)" % (job_id, phase))
        kind = job["kind"]
        attempt = int(job.get("attempt") or 1)

    if kind == "still":
        if ext not in IMAGE_EXTS:
            raise ApiError(400, "Ảnh cảnh phải là png/jpg/webp (nhận '%s')" % ext)
    else:
        if ext not in VIDEO_EXTS:
            raise ApiError(400, "Clip phải là mp4/webm/mov (nhận '%s')" % ext)
        if not have_ffmpeg():
            raise ApiError(500, "ffmpeg not found")

    pdir = project_dir(slug)
    uploads_dir = pdir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    # Attempt 1 → <jobId>.<ext>; retries → <jobId>_r<attempt>.<ext> so the
    # previous upload is kept as history (SPEC §5 Reject).
    if attempt == 1:
        upload_name = "%s.%s" % (job_id, ext)
    else:
        upload_name = "%s_r%d.%s" % (job_id, attempt, ext)
    upload_path = uploads_dir / upload_name
    with open(str(upload_path), "wb") as f:
        f.write(body_bytes)

    checks = {"width": None, "height": None, "duration": None,
              "psnrStart": None, "psnrEnd": None, "warnings": []}
    probe_psnr = None
    # Heavy ffmpeg/Pillow work happens outside the manifest lock.
    if kind == "still":
        _check_still(pdir, dict(job), upload_path, checks)
    elif kind == "probe":
        probe_psnr = _check_probe(pdir, dict(job), upload_path, checks)
    elif kind == "dive":
        _check_dive(pdir, dict(job), upload_path, checks)
    elif kind == "conn":
        _check_conn(pdir, dict(job), upload_path, checks)

    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        job = find_job(manifest, job_id)
        if job is None:
            raise ApiError(404, "Phiếu việc '%s' biến mất trong lúc xử lý" % job_id)
        job["upload"] = "uploads/%s" % upload_name
        job["status"] = "uploaded"
        job["checks"] = checks
        if kind == "probe":
            manifest["probe"]["status"] = "uploaded"
            manifest["probe"]["psnr"] = probe_psnr
        save_manifest(slug, manifest)
        return job


def handle_approve(slug, job_id):
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        job = find_job(manifest, job_id)
        if job is None:
            raise ApiError(404, "Không tìm thấy phiếu việc '%s'" % job_id)
        if PHASE_KIND.get(manifest.get("phase")) != job.get("kind"):
            raise ApiError(400, "Phiếu '%s' không thuộc giai đoạn hiện tại" % job_id)
        if job.get("status") != "uploaded":
            raise ApiError(400, "Chưa có file tải lên để duyệt (trạng thái: %s)" % job.get("status"))
        job["status"] = "approved"
        save_manifest(slug, manifest)
        return job


def handle_reject(slug, job_id, body):
    note = str((body or {}).get("note") or "").strip()
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        job = find_job(manifest, job_id)
        if job is None:
            raise ApiError(404, "Không tìm thấy phiếu việc '%s'" % job_id)
        if PHASE_KIND.get(manifest.get("phase")) != job.get("kind"):
            raise ApiError(400, "Phiếu '%s' không thuộc giai đoạn hiện tại" % job_id)
        if job.get("status") not in ("uploaded", "approved"):
            raise ApiError(400, "Chưa có file tải lên để từ chối")
        job["status"] = "waiting"
        job["attempt"] = int(job.get("attempt") or 1) + 1
        if note:
            job["note"] = note
            job["prompt"] = "%s\nAdjustment: %s" % (job.get("prompt") or "", note)
        if job.get("kind") == "probe":
            manifest["probe"]["status"] = "pending"
            manifest["probe"]["psnr"] = None
        save_manifest(slug, manifest)
        return job


def handle_skip(slug, job_id):
    """Permanently waive a connector (SPEC §5.5/§6): status→'skipped'. The page
    still builds — the connector ships as null and the engine crossfades
    directly (SPEC §7). Uploading a new file later revives the card. Only conn
    jobs, only while the project is in phase 'connectors'. Mobile connectors
    (conn_m_*, SPEC §13) share kind 'conn' and are equally skippable — phones
    then fall back to the LANDSCAPE connector at that seam (engine behavior);
    the UI shows the stronger warning.

    Skipping a DESKTOP conn also auto-skips its not-yet-approved mobile twin
    (SPEC §13): the engine only creates a conn segment when the desktop slot
    is truthy (scrub-engine.js), so a mobile-only connector could never play
    on any device — forcing the user to resolve the twin card would just burn
    a Flow generation on a dead clip. An already-approved twin keeps its
    status (non-destructive; it plays again if the desktop conn is revived
    and approved), but builds as a null slot while the desktop slot is null."""
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        job = find_job(manifest, job_id)
        if job is None:
            raise ApiError(404, "Không tìm thấy phiếu việc '%s'" % job_id)
        if job.get("kind") != "conn":
            raise ApiError(400, "Chỉ bỏ qua được phiếu clip nối (conn)")
        if manifest.get("phase") != "connectors":
            raise ApiError(400, "Chỉ bỏ qua clip nối khi đang ở giai đoạn clip nối")
        job["status"] = "skipped"
        if job.get("variant") == "desktop":
            twin = find_job(manifest, "conn_m_%s_%s"
                            % (job.get("from"), job.get("to")))
            if twin is not None and twin.get("status") not in ("approved", "skipped"):
                twin["status"] = "skipped"
        save_manifest(slug, manifest)
        return job


def handle_probe_confirm(slug, body):
    body = body or {}
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        if manifest.get("phase") != "probe":
            raise ApiError(400, "Dự án không ở giai đoạn probe")
        probe = manifest.setdefault("probe", {})
        if body.get("skip"):
            # "Bỏ qua probe": passed with watermarkClear=null (SPEC §6) —
            # the UI shows the strong warning before calling this.
            probe["status"] = "passed"
            probe["watermarkClear"] = None
        else:
            watermark_clear = bool(body.get("watermarkClear"))
            frame_lock = bool(body.get("frameLock"))
            probe["watermarkClear"] = watermark_clear
            probe["status"] = "passed" if (watermark_clear and frame_lock) else "failed"
        if probe["status"] == "passed":
            job = find_job(manifest, "probe")
            if job is not None and job.get("status") != "approved":
                job["status"] = "approved"
        save_manifest(slug, manifest)
    return manifest


# ---------------------------------------------------------------------------
# Phase advance (SPEC §5)
# ---------------------------------------------------------------------------

def _jobs_of_kind(manifest, kind):
    return [j for j in manifest.get("jobs") or [] if j.get("kind") == kind]


def _require_all_approved(manifest, kind):
    pending = [j["id"] for j in _jobs_of_kind(manifest, kind)
               if j.get("status") != "approved"]
    if pending:
        raise ApiError(400, "Còn phiếu chưa duyệt: %s" % ", ".join(pending))


def handle_advance(slug):
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        phase = manifest.get("phase")

    if phase == "setup":
        raise ApiError(400, "Hãy gửi thiết lập (POST .../setup) trước")

    if phase == "probe":
        templates = require_templates()
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            if manifest.get("phase") != "probe":
                raise ApiError(409, "Giai đoạn đã thay đổi, tải lại dự án")
            if (manifest.get("probe") or {}).get("status") != "passed":
                raise ApiError(400, "Probe chưa đạt — xác nhận 2 ô kiểm hoặc bỏ qua có chủ đích")
            config = manifest["config"]
            for scene in manifest["scenes"]:
                prompt = build_still_prompt(templates, config, scene)
                manifest["jobs"].append(
                    new_job("still_%s" % scene["id"], "still", scene["id"],
                            prompt, {}, "gemini"))
            manifest["phase"] = "stills"
            save_manifest(slug, manifest)
        return manifest

    if phase == "stills":
        templates = require_templates()
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            if manifest.get("phase") != "stills":
                raise ApiError(409, "Giai đoạn đã thay đổi, tải lại dự án")
            _require_all_approved(manifest, "still")
            config = manifest["config"]
            _preamble, tail = resolve_style(templates, config)
            mobile = bool(config.get("mobile"))
            clause = portrait_clause(templates) if mobile else ""
            if mobile:
                # SPEC §13: portrait start canvases are built here, alongside
                # the landscape ones, from the normalized landscape canvases.
                canvas_dir = project_dir(slug) / "canvas"
                for scene in manifest["scenes"]:
                    src = canvas_dir / ("canvas_%s.png" % scene["id"])
                    if not src.exists():
                        raise ApiError(400, "Thiếu canvas cho cảnh '%s'" % scene["id"])
                    build_portrait_canvas(
                        src, canvas_dir / ("canvas_m_%s.png" % scene["id"]),
                        config.get("bgHex"))
            for scene in manifest["scenes"]:
                prompt = build_dive_prompt(templates, config, scene, tail)
                manifest["jobs"].append(
                    new_job("dive_%s" % scene["id"], "dive", scene["id"], prompt,
                            {"start": "canvas/canvas_%s.png" % scene["id"]}, "flow",
                            variant=("desktop" if mobile else None)))
                if mobile:
                    # SPEC §13: mobile twin — portrait clause prepended verbatim,
                    # start frame = the portrait canvas.
                    manifest["jobs"].append(
                        new_job("dive_m_%s" % scene["id"], "dive", scene["id"],
                                clause + prompt,
                                {"start": "canvas/canvas_m_%s.png" % scene["id"]},
                                "flow", variant="mobile"))
            manifest["phase"] = "dives"
            save_manifest(slug, manifest)
        return manifest

    if phase == "dives":
        templates = require_templates()
        if not have_ffmpeg():
            raise ApiError(500, "ffmpeg not found")
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            if manifest.get("phase") != "dives":
                raise ApiError(409, "Giai đoạn đã thay đổi, tải lại dự án")
            # Gate: kind 'dive' covers desktop AND mobile jobs (SPEC §13) —
            # both variants must be approved before leaving 'dives'.
            _require_all_approved(manifest, "dive")
            mobile = bool((manifest.get("config") or {}).get("mobile"))
            extractions = []
            for scene in manifest["scenes"]:
                job = find_job(manifest, "dive_%s" % scene["id"])
                if job is None or not job.get("upload"):
                    raise ApiError(400, "Thiếu clip dive cho cảnh '%s'" % scene["id"])
                extractions.append((scene["id"], job["upload"]))
                if mobile:
                    # SPEC §13: mobile handoff frames come from the APPROVED
                    # mobile dives' own 9:16 renders — never the landscape
                    # frames, never a crop.
                    job_m = find_job(manifest, "dive_m_%s" % scene["id"])
                    if job_m is None or not job_m.get("upload"):
                        raise ApiError(400, "Thiếu clip dive mobile cho cảnh '%s'"
                                       % scene["id"])
                    extractions.append(("m_%s" % scene["id"], job_m["upload"]))

        # ffmpeg frame extraction runs outside the lock (SPEC §5.4): the
        # handoff frames MUST come from the real rendered clips. Mobile
        # entries carry the 'm_' prefix → frames/m_<id>_last.png etc.
        pdir = project_dir(slug)
        frames_dir = pdir / "frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        for frame_id, upload_rel in extractions:
            clip = pdir / upload_rel
            if not clip.exists():
                raise ApiError(400, "Không thấy file clip '%s'" % upload_rel)
            extract_last_frame(clip, frames_dir / ("%s_last.png" % frame_id))
            extract_first_frame(clip, frames_dir / ("%s_first.png" % frame_id))

        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            if manifest.get("phase") != "dives":
                raise ApiError(409, "Giai đoạn đã thay đổi trong lúc trích frame")
            _require_all_approved(manifest, "dive")
            config = manifest["config"]
            _preamble, tail = resolve_style(templates, config)
            mobile = bool(config.get("mobile"))
            clause = portrait_clause(templates) if mobile else ""
            scenes = manifest["scenes"]
            for i in range(len(scenes) - 1):
                s_from, s_to = scenes[i], scenes[i + 1]
                is_finale = (i + 1 == len(scenes) - 1)
                prompt = build_conn_prompt(templates, config, s_from, s_to, tail, is_finale)
                job = new_job(
                    "conn_%s_%s" % (s_from["id"], s_to["id"]), "conn",
                    "%s→%s" % (s_from["id"], s_to["id"]), prompt,
                    {"start": "frames/%s_last.png" % s_from["id"],
                     "end": "frames/%s_first.png" % s_to["id"]},
                    "flow", variant=("desktop" if mobile else None))
                job["from"] = s_from["id"]
                job["to"] = s_to["id"]
                manifest["jobs"].append(job)
                if mobile:
                    # SPEC §13: mobile connector between the portrait handoff
                    # frames; portrait clause prepended like the mobile dives.
                    job_m = new_job(
                        "conn_m_%s_%s" % (s_from["id"], s_to["id"]), "conn",
                        "%s→%s" % (s_from["id"], s_to["id"]), clause + prompt,
                        {"start": "frames/m_%s_last.png" % s_from["id"],
                         "end": "frames/m_%s_first.png" % s_to["id"]},
                        "flow", variant="mobile")
                    job_m["from"] = s_from["id"]
                    job_m["to"] = s_to["id"]
                    manifest["jobs"].append(job_m)
            manifest["phase"] = "connectors"
            save_manifest(slug, manifest)
        return manifest

    if phase == "connectors":
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            if manifest.get("phase") != "connectors":
                raise ApiError(409, "Giai đoạn đã thay đổi, tải lại dự án")
            # SPEC §5.5: mỗi connector phải 'approved' HOẶC 'skipped' (bỏ qua
            # vĩnh viễn — trang vẫn build, engine crossfade qua slot null §7).
            # Kind 'conn' gồm cả conn_m_* (SPEC §13) → desktop VÀ mobile đều
            # phải xong mới rời giai đoạn này.
            pending = [j["id"] for j in _jobs_of_kind(manifest, "conn")
                       if j.get("status") not in ("approved", "skipped")]
            if pending:
                raise ApiError(400, "Còn phiếu chưa duyệt (hoặc chưa bỏ qua): %s"
                               % ", ".join(pending))
            manifest["phase"] = "build"
            save_manifest(slug, manifest)
        return manifest

    if phase == "build":
        raise ApiError(400, "Đang ở bước build — bấm 'Build site' (POST .../build)")
    raise ApiError(400, "Dự án đã hoàn tất (phase: done)")


# ---------------------------------------------------------------------------
# Build (SPEC §5 step 6, §7): runs in a daemon thread, progress in buildLog.
# ---------------------------------------------------------------------------

def _append_build_log(slug, line):
    stamp = time.strftime("%H:%M:%S")
    with MANIFEST_LOCK:
        manifest = load_manifest(slug)
        if manifest is None:
            return
        manifest.setdefault("buildLog", []).append("[%s] %s" % (stamp, line))
        save_manifest(slug, manifest)


def encode_clip(src, dst):
    """Exact encode command from SPEC §5 step 6."""
    proc = run_cmd([
        "ffmpeg", "-y", "-i", str(src), "-an",
        "-vf", "unsharp=5:5:0.8:5:5:0.0",
        "-c:v", "libx264", "-preset", "slow", "-crf", "20",
        "-pix_fmt", "yuv420p", "-g", "8", "-keyint_min", "8",
        "-sc_threshold", "0", "-movflags", "+faststart", str(dst),
    ], timeout=600)
    if proc.returncode != 0 or not _frame_ok(Path(str(dst))):
        raise RuntimeError("encode lỗi (%s): %s" % (Path(str(src)).name, _stderr_tail(proc)))


def encode_clip_mobile(src, dst):
    """Exact mobile encode command from SPEC §13 (720 wide, tighter GOP)."""
    proc = run_cmd([
        "ffmpeg", "-y", "-i", str(src), "-an",
        "-vf", "scale=720:-2,unsharp=5:5:0.8:5:5:0.0",
        "-c:v", "libx264", "-preset", "slow", "-crf", "23",
        "-pix_fmt", "yuv420p", "-g", "4", "-keyint_min", "4",
        "-sc_threshold", "0", "-movflags", "+faststart", str(dst),
    ], timeout=600)
    if proc.returncode != 0 or not _frame_ok(Path(str(dst))):
        raise RuntimeError("encode mobile lỗi (%s): %s"
                           % (Path(str(src)).name, _stderr_tail(proc)))


def make_poster(canvas_png, assets_dir, scene_id):
    """Poster per SPEC §2: try ffmpeg libwebp first ('-quality' is libwebp's
    quality AVOption). This machine's Homebrew ffmpeg 8.1 has NO libwebp
    encoder (verified via `ffmpeg -h encoder=libwebp`), so we fall back to
    Pillow's native webp save, then to a plain PNG copy (SPEC allows the PNG
    fallback; the site config references whichever extension succeeded).
    Returns 'webp' or 'png'."""
    webp_path = assets_dir / ("%s.webp" % scene_id)
    proc = run_cmd([
        "ffmpeg", "-y", "-i", str(canvas_png),
        "-c:v", "libwebp", "-quality", "84", str(webp_path),
    ])
    if proc.returncode == 0 and _frame_ok(webp_path):
        return "webp"
    if webp_path.exists():
        try:
            webp_path.unlink()
        except OSError:
            pass
    if HAVE_PILLOW:
        try:
            img = Image.open(str(canvas_png)).convert("RGB")
            img.save(str(webp_path), "WEBP", quality=84, method=4)
            if _frame_ok(webp_path):
                return "webp"
        except Exception:
            if webp_path.exists():
                try:
                    webp_path.unlink()
                except OSError:
                    pass
    shutil.copyfile(str(canvas_png), str(assets_dir / ("%s.png" % scene_id)))
    return "png"


SITE_HTML = """<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <title>%(title)s</title>
  <meta name="description" content="%(desc)s" />
  <style>
    /* Theme vars from the project config (SPEC §7). */
    :root, .sw-root {
      --sw-bg: %(bg)s;
      --sw-ink: #241d2b;
      --sw-ink-soft: #6a6072;
      --sw-accent: %(accent)s;
    }
  </style>
</head>
<body>
  <div id="top"></div>
  <div id="world"></div>

  <script src="scrub-engine.js"></script>
  <script>
    mountScrollWorld(document.getElementById('world'), %(config)s);
  </script>
</body>
</html>
"""


def _cta_slot(raw):
    """Null-safe CTA: only emit {label, href} when a label exists."""
    if isinstance(raw, dict) and str(raw.get("label") or "").strip():
        return {"label": str(raw.get("label")), "href": str(raw.get("href") or "#")}
    return None


def render_site_index(manifest, poster_ext, encoded_conns,
                      mobile_poster_ext=None, encoded_conns_m=None):
    """SPEC §7 (+ §13 when the mobile chain is on). mobile_poster_ext=None ⇒
    mobile off: no clipMobile/stillMobile/connectorsMobile keys anywhere —
    the output stays byte-identical to v1."""
    config = manifest.get("config") or {}
    scenes = manifest.get("scenes") or []
    mobile = mobile_poster_ext is not None
    sections = []
    for i, scene in enumerate(scenes):
        section = {
            "id": scene["id"],
            "label": scene.get("label") or scene["id"],
            "still": "assets/%s.%s" % (scene["id"], poster_ext.get(scene["id"], "webp")),
            "clip": "assets/vid/%s.mp4" % scene["id"],
            "accent": scene.get("accent") or config.get("accentHex") or "#9B7EBD",
            "eyebrow": scene.get("eyebrow") or "",
            "title": scene.get("title") or "",
            "body": scene.get("body") or "",
            "tags": scene.get("tags") or [],
        }
        if mobile:
            # SPEC §13: native portrait chain — poster from the mobile dive's
            # frame 0, clip from the -m.mp4 encode.
            section["stillMobile"] = "assets/%s-m.%s" % (
                scene["id"], mobile_poster_ext.get(scene["id"], "webp"))
            section["clipMobile"] = "assets/vid/%s-m.mp4" % scene["id"]
        if i == len(scenes) - 1:  # last section carries the CTA (SPEC §7)
            cta = {}
            primary = _cta_slot(config.get("ctaPrimary"))
            secondary = _cta_slot(config.get("ctaSecondary"))
            if primary:
                cta["primary"] = primary
            if secondary:
                cta["secondary"] = secondary
            if cta:
                section["cta"] = cta
        sections.append(section)

    # Connectors in scene order; never-approved connector → null slot (the
    # engine crossfades directly across a null — SPEC §7).
    connectors = []
    for i in range(len(scenes) - 1):
        connectors.append(encoded_conns.get(i))

    site_config = {
        "brand": {"name": config.get("brandName") or manifest.get("name") or "",
                  "href": "#top"},
        "hint": "cuộn để bay vào",
        "diveScroll": 1.3,
        "connScroll": 0.9,
        "sections": sections,
        "connectors": connectors,
    }
    if mobile:
        # SPEC §13: skipped / never-approved mobile connector → null slot
        # (phones fall back to the landscape connector at that seam). A null
        # DESKTOP slot forces null here too: the engine only creates a conn
        # segment when connectors[i] is truthy (scrub-engine.js), so a mobile
        # clip behind a null desktop slot could never play on any device.
        site_config["connectorsMobile"] = [
            ((encoded_conns_m or {}).get(i) if connectors[i] else None)
            for i in range(len(scenes) - 1)]
    config_json = json.dumps(site_config, ensure_ascii=False, indent=2)
    config_json = config_json.replace("</", "<\\/")  # keep </script> unbreakable
    brand = config.get("brandName") or manifest.get("name") or ""
    return SITE_HTML % {
        "title": html.escape("%s — %s" % (brand, manifest.get("name") or "")),
        "desc": html.escape("Cuộn để bay xuyên thế giới của %s." % brand),
        "bg": _safe_hex(config.get("bgHex"), "#F5EDE0"),
        "accent": _safe_hex(config.get("accentHex"), "#9B7EBD"),
        "config": config_json,
    }


def build_worker(slug):
    try:
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
        pdir = project_dir(slug)
        site_dir = pdir / "site"
        assets_dir = site_dir / "assets"
        vid_dir = assets_dir / "vid"
        vid_dir.mkdir(parents=True, exist_ok=True)

        scenes = manifest.get("scenes") or []
        mobile = bool((manifest.get("config") or {}).get("mobile"))
        _append_build_log(slug, "Bắt đầu build (%d cảnh)…" % len(scenes))

        # 1) Encode approved dive clips (+ mobile -m.mp4 twins, SPEC §13).
        for scene in scenes:
            job = find_job(manifest, "dive_%s" % scene["id"])
            if job is None or job.get("status") != "approved" or not job.get("upload"):
                raise RuntimeError("Thiếu clip dive đã duyệt cho cảnh '%s'" % scene["id"])
            _append_build_log(slug, "Encode dive '%s'…" % scene["id"])
            encode_clip(pdir / job["upload"], vid_dir / ("%s.mp4" % scene["id"]))
            if mobile:
                job_m = find_job(manifest, "dive_m_%s" % scene["id"])
                if (job_m is None or job_m.get("status") != "approved"
                        or not job_m.get("upload")):
                    raise RuntimeError("Thiếu clip dive mobile đã duyệt cho cảnh '%s'"
                                       % scene["id"])
                _append_build_log(slug, "Encode dive mobile '%s'…" % scene["id"])
                encode_clip_mobile(pdir / job_m["upload"],
                                   vid_dir / ("%s-m.mp4" % scene["id"]))

        # 2) Encode approved connectors; unapproved → null slot in the config.
        encoded_conns = {}
        encoded_conns_m = {}
        for i in range(len(scenes) - 1):
            s_from, s_to = scenes[i], scenes[i + 1]
            job = find_job(manifest, "conn_%s_%s" % (s_from["id"], s_to["id"]))
            if job is not None and job.get("status") == "approved" and job.get("upload"):
                name = "conn%d" % (i + 1)
                _append_build_log(slug, "Encode connector %s → %s…" % (s_from["id"], s_to["id"]))
                encode_clip(pdir / job["upload"], vid_dir / ("%s.mp4" % name))
                encoded_conns[i] = "assets/vid/%s.mp4" % name
            else:
                encoded_conns[i] = None
                _append_build_log(
                    slug, "Bỏ qua connector %s → %s (đã bỏ qua / chưa duyệt) — engine sẽ crossfade"
                    % (s_from["id"], s_to["id"]))
            if mobile:
                job_m = find_job(manifest, "conn_m_%s_%s" % (s_from["id"], s_to["id"]))
                if encoded_conns[i] is None:
                    # SPEC §13: the engine only creates a conn segment when the
                    # DESKTOP slot is truthy (scrub-engine.js) — with the
                    # desktop conn skipped, a mobile conn could never play on
                    # any device, so don't encode it and ship a null slot.
                    encoded_conns_m[i] = None
                    if (job_m is not None and job_m.get("status") == "approved"
                            and job_m.get("upload")):
                        _append_build_log(
                            slug, "Connector mobile %s → %s đã duyệt nhưng KHÔNG được dùng: bản desktop bị bỏ qua nên engine bỏ hẳn mối nối này (mọi thiết bị crossfade thẳng)"
                            % (s_from["id"], s_to["id"]))
                    else:
                        _append_build_log(
                            slug, "Bỏ qua connector mobile %s → %s (bản desktop đã bị bỏ qua) — mọi thiết bị crossfade thẳng ở mối này"
                            % (s_from["id"], s_to["id"]))
                elif (job_m is not None and job_m.get("status") == "approved"
                        and job_m.get("upload")):
                    name_m = "conn%d-m" % (i + 1)
                    _append_build_log(slug, "Encode connector mobile %s → %s…"
                                      % (s_from["id"], s_to["id"]))
                    encode_clip_mobile(pdir / job_m["upload"],
                                       vid_dir / ("%s.mp4" % name_m))
                    encoded_conns_m[i] = "assets/vid/%s.mp4" % name_m
                else:
                    encoded_conns_m[i] = None
                    _append_build_log(
                        slug, "Bỏ qua connector mobile %s → %s — điện thoại sẽ dùng clip nối ngang ở mối này"
                        % (s_from["id"], s_to["id"]))

        # 3) Posters from the normalized canvases.
        poster_ext = {}
        for scene in scenes:
            canvas = pdir / "canvas" / ("canvas_%s.png" % scene["id"])
            if not canvas.exists():
                raise RuntimeError("Thiếu canvas cho cảnh '%s'" % scene["id"])
            ext = make_poster(canvas, assets_dir, scene["id"])
            poster_ext[scene["id"]] = ext
            _append_build_log(slug, "Poster '%s' → %s" % (scene["id"], ext))

        # 3b) Mobile posters (SPEC §13): frame 0 of each APPROVED mobile dive —
        # not the portrait canvas — so the poster matches the clip pixel-for-pixel.
        mobile_poster_ext = None
        if mobile:
            mobile_poster_ext = {}
            for scene in scenes:
                job_m = find_job(manifest, "dive_m_%s" % scene["id"])
                if job_m is None or not job_m.get("upload"):
                    raise RuntimeError("Thiếu clip dive mobile cho poster cảnh '%s'"
                                       % scene["id"])
                tmpdir = tempfile.mkdtemp(prefix="sw-poster-")
                try:
                    frame0 = Path(tmpdir) / "first.png"
                    extract_first_frame(pdir / job_m["upload"], frame0)
                    ext = make_poster(frame0, assets_dir, "%s-m" % scene["id"])
                finally:
                    shutil.rmtree(tmpdir, ignore_errors=True)
                mobile_poster_ext[scene["id"]] = ext
                _append_build_log(slug, "Poster mobile '%s' → %s" % (scene["id"], ext))

        # 4) Copy the vendored engine (never edited — AGENTS rule 2).
        shutil.copyfile(str(ENGINE_DIR / "scrub-engine.js"), str(site_dir / "scrub-engine.js"))
        _append_build_log(slug, "Đã chép scrub-engine.js")

        # 5) Generate site/index.html (SPEC §7; §13 keys only when mobile on).
        html_text = render_site_index(manifest, poster_ext, encoded_conns,
                                      mobile_poster_ext, encoded_conns_m)
        index_tmp = str(site_dir / "index.html") + ".tmp"
        with open(index_tmp, "w", encoding="utf-8") as f:
            f.write(html_text)
        os.replace(index_tmp, str(site_dir / "index.html"))
        _append_build_log(slug, "Đã tạo site/index.html")

        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            manifest["phase"] = "done"
            manifest["buildDone"] = True
            manifest.setdefault("buildLog", []).append(
                "[%s] Hoàn tất! Xem thử: /site/%s/index.html — thư mục: %s"
                % (time.strftime("%H:%M:%S"), slug, str(site_dir)))
            save_manifest(slug, manifest)
    except Exception as exc:
        # Build errors: logged with the done flag set; phase stays 'build'.
        with MANIFEST_LOCK:
            manifest = load_manifest(slug)
            if manifest is not None:
                manifest.setdefault("buildLog", []).append(
                    "[%s] LỖI build: %s" % (time.strftime("%H:%M:%S"), exc))
                manifest["buildDone"] = True
                save_manifest(slug, manifest)
    finally:
        with BUILDING_LOCK:
            BUILDING.discard(slug)


def handle_build(slug):
    if not have_ffmpeg():
        raise ApiError(500, "ffmpeg not found")
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        if manifest.get("phase") not in ("build", "done"):
            raise ApiError(400, "Chưa tới bước build (phase hiện tại: %s)" % manifest.get("phase"))
    with BUILDING_LOCK:
        if slug in BUILDING:
            raise ApiError(409, "Đang build rồi — theo dõi buildlog")
        BUILDING.add(slug)
    try:
        with MANIFEST_LOCK:
            manifest = require_manifest(slug)
            manifest["buildLog"] = []
            manifest["buildDone"] = False
            save_manifest(slug, manifest)
        thread = threading.Thread(target=build_worker, args=(slug,), daemon=True)
        thread.start()
    except Exception:
        with BUILDING_LOCK:
            BUILDING.discard(slug)
        raise
    return {"started": True}


def handle_buildlog(slug):
    with MANIFEST_LOCK:
        manifest = require_manifest(slug)
        return {
            "phase": manifest.get("phase"),
            "lines": list(manifest.get("buildLog") or []),
            "done": bool(manifest.get("buildDone")),
        }


# ---------------------------------------------------------------------------
# HTTP layer (SPEC §6). Bind 127.0.0.1 only.
# ---------------------------------------------------------------------------

class StudioHandler(BaseHTTPRequestHandler):
    server_version = "ScrollWorldStudio/" + VERSION
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("[%s] %s\n" % (self.log_date_time_string(), fmt % args))

    # -- response helpers ---------------------------------------------------
    def send_json(self, obj, status=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def send_err(self, status, message):
        self.send_json({"error": message}, status)

    def send_file(self, path):
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # File trong workspace bị ghi đè cùng tên khi upload thay-thế (uploads/,
        # canvas/, frames/) — cho cache là preview cũ hiển thị sai sau khi thay file.
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def read_body_bytes(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def read_body_json(self):
        raw = self.read_body_bytes()
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError(400, "Body không phải JSON hợp lệ")
        if not isinstance(data, dict):
            raise ApiError(400, "Body JSON phải là object")
        return data

    # -- GET ----------------------------------------------------------------
    def do_GET(self):
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/health":
                self.send_json({"ok": True, "ffmpeg": have_ffmpeg(),
                                "pillow": HAVE_PILLOW, "version": VERSION})
                return
            if path == "/api/templates":
                templates = require_templates()
                self.send_json(templates)
                return
            if path == "/api/projects":
                self.send_json(handle_list_projects())
                return
            if path.startswith("/api/projects/"):
                parts = path[len("/api/projects/"):].strip("/").split("/")
                if len(parts) == 1 and SLUG_RE.match(parts[0]):
                    self.send_json(require_manifest(parts[0]))
                    return
                if len(parts) == 2 and SLUG_RE.match(parts[0]) and parts[1] == "buildlog":
                    self.send_json(handle_buildlog(parts[0]))
                    return
                raise ApiError(404, "Không có endpoint này")
            if path.startswith("/files/") or path.startswith("/site/"):
                self.serve_workspace(path)
                return
            self.serve_static(path)
        except ApiError as exc:
            self.send_err(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # pragma: no cover - defensive
            try:
                self.send_err(500, "Lỗi máy chủ: %s" % exc)
            except Exception:
                pass

    # -- POST ---------------------------------------------------------------
    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            if path == "/api/projects":
                self.send_json(handle_create_project(self.read_body_json()))
                return
            match = re.match(r"^/api/projects/([a-z0-9-]+)/(.+)$", path)
            if not match:
                raise ApiError(404, "Không có endpoint này")
            slug, sub = match.group(1), match.group(2).rstrip("/")

            if sub == "setup":
                self.send_json(handle_setup(slug, self.read_body_json()))
                return
            if sub == "advance":
                self.read_body_bytes()  # drain any body
                self.send_json(handle_advance(slug))
                return
            if sub == "build":
                self.read_body_bytes()
                self.send_json(handle_build(slug))
                return
            if sub == "probe/confirm":
                self.send_json(handle_probe_confirm(slug, self.read_body_json()))
                return
            if sub.startswith("upload/"):
                job_id = sub[len("upload/"):]
                if not JOB_ID_RE.match(job_id):
                    raise ApiError(400, "jobId không hợp lệ")
                body = self.read_body_bytes()
                filename = self.headers.get("X-Filename") or ""
                job = handle_upload(slug, job_id, body, filename)
                self.send_json({"job": job})
                return
            job_match = re.match(r"^jobs/([A-Za-z0-9_.-]+)/(approve|reject|skip)$", sub)
            if job_match:
                job_id, action = job_match.group(1), job_match.group(2)
                if action == "approve":
                    self.read_body_bytes()
                    self.send_json({"job": handle_approve(slug, job_id)})
                elif action == "skip":
                    self.read_body_bytes()
                    self.send_json({"job": handle_skip(slug, job_id)})
                else:
                    self.send_json({"job": handle_reject(slug, job_id, self.read_body_json())})
                return
            raise ApiError(404, "Không có endpoint này")
        except ApiError as exc:
            self.send_err(exc.status, exc.message)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as exc:  # pragma: no cover - defensive
            try:
                self.send_err(500, "Lỗi máy chủ: %s" % exc)
            except Exception:
                pass

    # -- file serving -------------------------------------------------------
    def serve_workspace(self, path):
        """/files/<slug>/<path> → projects/<slug>/ ; /site/<slug>/<path> →
        projects/<slug>/site/ (default index.html). Traversal-safe."""
        parts = path.strip("/").split("/", 2)
        if len(parts) < 2:
            raise ApiError(404, "Thiếu slug dự án")
        kind, slug = parts[0], parts[1]
        rel = parts[2] if len(parts) > 2 else ""
        if not SLUG_RE.match(slug) or not project_dir(slug).is_dir():
            raise ApiError(404, "Không tìm thấy dự án '%s'" % slug)
        if kind == "site":
            base = project_dir(slug) / "site"
            if not rel:
                rel = "index.html"
        else:
            base = project_dir(slug)
            if not rel:
                raise ApiError(404, "Thiếu đường dẫn file")
        target = safe_join(base, rel)
        if target is not None and target.is_dir():
            target = safe_join(base, rel.rstrip("/") + "/index.html")
        if target is None or not target.is_file():
            raise ApiError(404, "Không tìm thấy file '%s'" % rel)
        self.send_file(target)

    def serve_static(self, path):
        rel = path.lstrip("/")
        if rel == "":
            rel = "index.html"
        target = safe_join(WEB_DIR, rel)
        if target is not None and target.is_dir():
            target = safe_join(WEB_DIR, rel.rstrip("/") + "/index.html")
        if target is None or not target.is_file():
            if rel == "index.html":
                raise ApiError(404, "Chưa có web/index.html — frontend chưa được tạo")
            raise ApiError(404, "Không tìm thấy '%s'" % rel)
        self.send_file(target)


class StudioServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer normally runs a reverse DNS lookup here. This server
        # only uses loopback, so the bound address is already sufficient.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def main():
    parser = argparse.ArgumentParser(description="Scroll-World Studio — server local")
    parser.add_argument("--port", type=int, default=8765, help="cổng HTTP (mặc định 8765)")
    args = parser.parse_args()

    PROJECTS_DIR.mkdir(parents=True, exist_ok=True)
    httpd = StudioServer(("127.0.0.1", args.port), StudioHandler)
    print("Scroll-World Studio: http://127.0.0.1:%d  (Ctrl+C để dừng)" % args.port)
    if not have_ffmpeg():
        print("CẢNH BÁO: không tìm thấy ffmpeg/ffprobe trên PATH — các bước video sẽ lỗi.")
    if not HAVE_PILLOW:
        print("CẢNH BÁO: thiếu Pillow — probe/ảnh cảnh sẽ lỗi (pip install Pillow).")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
