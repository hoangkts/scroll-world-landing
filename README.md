# Scroll-World Landing Studio — Interactive 3D/Video Scroll Websites

[![Live Demo](https://img.shields.io/badge/Live%20Demo-GitHub%20Pages-d8a46f?style=flat)](https://hoangkts.github.io/scroll-world-landing/)
[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python)](https://www.python.org/)
[![FFmpeg](https://img.shields.io/badge/Pipeline-FFmpeg%20%2B%20ffprobe%20%2B%20PSNR-green)](https://ffmpeg.org/)
[![Output](https://img.shields.io/badge/Output-Static%20Web%20Bundle-orange)](#quick-start)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Scroll-World Landing Studio** is a local, human-in-the-loop studio for producing **Apple-style scroll-driven 3D/video landing pages**—websites where scrolling smoothly flies the camera through a seamless miniature world or architectural space.

It automates every deterministic engineering step around AI image/video generation: generating structured **job tickets** (ready-to-paste prompts + handoff frames), verifying generated clips with **`ffprobe` and PSNR seam checks**, extracting handoff frames with **`ffmpeg`**, encoding optimized scroll-scrubbable video assets, and assembling a deployable **static website bundle**.

### Live Interactive Demo — Modern Pavilion (Scroll-Driven 3D Experience)

**[Launch Live Interactive Demo → https://hoangkts.github.io/scroll-world-landing/](https://hoangkts.github.io/scroll-world-landing/)**

Scroll smoothly through a cantilevered cliffside architectural pavilion rendered into keyframe-optimized H.264 streams—zero WebGL runtime required in the browser, mobile-optimized, deployed as a lightweight static bundle on GitHub Pages.

![Modern Pavilion — Scroll-Driven 3D Experience Demo](docs/media/scroll-world-demo.gif)

<details>
<summary>High-Resolution Hero Frame (1280×720)</summary>

![Modern Pavilion Hero Frame](docs/media/scroll-world-hero.png)

</details>

---

## How the Pipeline Works

```mermaid
flowchart LR
    Ticket["1. Studio generates Job Ticket<br/>(Prompt + Start/End Frames)"] --> Gen["2. Image / Video Generation<br/>(Gemini / Flow / Veo / Kling)"]
    Gen --> QA["3. Automated QA Gate<br/>(ffprobe + PSNR Seam Check)"]
    QA --> Handoff["4. FFmpeg Handoff Frame<br/>Extraction & Unlock Next Loop"]
    Handoff --> Build["5. Encode & Bundle<br/>Deployable Static Scroll Website"]
```

## Ideal Use Cases

- **Architecture & Real Estate:** Smooth fly-through tours of villas, interiors, and urban masterplans tied to scroll progress.
- **Product Launches & E-Commerce:** Interactive hero storytelling where users control camera rotation and macro reveals with the scroll wheel.
- **Museums, Resorts & Exhibitions:** Lightweight static storytelling pages deployable anywhere (Vercel, Netlify, Cloudflare Pages, GitHub Pages).

## Repository Layout

| Path | Description |
| :--- | :--- |
| `server.py` | Zero-bloat local Python studio server managing job tickets, uploads, verification, and builds |
| `engine/` | Scroll-scrubbing video playback engine (based on `oso95/scroll-world`, MIT) |
| `studio/` | Studio web UI assets |
| `web/` | Static site output template |
| `scripts/` | Media verification, extraction, and encoding helpers |
| `docs/` | Architecture, spec, and user guide (original design docs in Vietnamese) |

## Quickstart

**Prerequisites:** Python 3.10+, `ffmpeg`, and `ffprobe` on your `PATH`.

```bash
python3 server.py
```

Then open the local studio URL printed in your terminal to create a project, generate job tickets, drop in rendered clips for PSNR verification, and export your static landing page bundle.

## Credits & Attribution

The scroll-driven video playback engine in `engine/` is adapted from [`oso95/scroll-world`](https://github.com/oso95/scroll-world) (MIT License — preserved in [`engine/LICENSE-scroll-world.txt`](engine/LICENSE-scroll-world.txt)).

## License

Released under the [MIT License](LICENSE).

---

### Want a Custom Scroll-Driven 3D Landing Page for Your Brand or Project?

I design and deliver **high-converting, mobile-friendly scroll-world websites** for architecture studios, real estate developers, and product launches—hosted cleanly on Vercel/Cloudflare Pages.  
Connect via [GitHub (`@hoangkts`)](https://github.com/hoangkts).
