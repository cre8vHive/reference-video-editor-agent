---
name: reference-video-editor
description: >-
  Reference video editing, multi-style exports, animated captions, colour matching and 4K.
  Use this skill whenever the user wants to analyze a reference video (local file or URL)
  and raw footage, create a rhythm- and style-matched Edit Decision List (output/edl.json),
  normalize clips to match the reference resolution/FPS/aspect ratio and -14 LUFS audio,
  and render and verify output/final.mp4 without the user writing any code.
---

# Reference-Driven Video Editor Agent

Run an end-to-end, non-destructive, reference-driven video editing pipeline inside this
workspace on **Windows**, **macOS**, or **Linux**.

> **Hard Safety Rule:** Never overwrite, move, or delete original raw or reference video files.
> All generated files MUST go under `output/`.

## Inputs Convention

Users can supply inputs in any of these ways:
- **Reference video (local OR link):**
  - Drop a local file into `inputs/reference/`, provide a local path, **OR pass an `http://`/`https://` video link** (YouTube, Shorts, Reels, TikTok, Vimeo, direct `.mp4`/`.mov`, etc.) directly in chat.
  - Passing a URL to `--reference` in `scripts/analyze_videos.py` automatically downloads it into `output/downloads/` via `scripts/fetch_reference.py` (`yt-dlp` Python API + `.venv` FFmpeg).
  - If a link is private, login-protected, or gated by a CAPTCHA/anti-bot check, **do not attempt to bypass it** — report the error clearly and ask the user to download the file manually into `inputs/reference/`.
- **Raw footage:**
  - Drop one or more raw clips into `inputs/raw/`, place mixed files in `inputs/` or workspace root (confirm if ambiguous), or pass explicit file paths in chat.

## Local Python Path Helper

Use the workspace-local `.venv` Python executable:
- **Windows:** `.\.venv\Scripts\python.exe`
- **macOS / Linux:** `./.venv/bin/python`

## Exact 6-Step Workflow

### Step 1: Check / Bootstrap Environment & Identify Video Inputs

1. **First-time machine setup (if `.venv` does not exist yet):**
   - Windows (PowerShell):
     ```powershell
     py -3 -m venv .venv
     .\.venv\Scripts\python.exe -m pip install -r requirements.txt
     ```
   - macOS / Linux:
     ```bash
     python3 -m venv .venv
     ./.venv/bin/python -m pip install -r requirements.txt
     ```
   *(Never install into the global system Python, and on Windows always use `python.exe -m pip` instead of calling `pip.exe` directly.)*

2. Run the environment and video discovery script:
   - Windows: `.\.venv\Scripts\python.exe scripts/env_check.py --json`
   - macOS / Linux: `./.venv/bin/python scripts/env_check.py --json`

3. Verify `ready: true` (`Python 3`, local `.venv` `ffmpeg` and `ffprobe`, `numpy`, `scipy`, `Pillow`, `static_ffmpeg`, `yt_dlp`).
4. Inspect the discovered `reference`, `raw`, and `unknown` lists (plus any file paths or URLs the user passed in their message).
   - If there are no videos yet, ask the user to drop their reference video into `inputs/reference/` (or paste a link) and raw clips into `inputs/raw/`.
   - If any local filenames are ambiguous (`unknown` is non-empty, or multiple reference candidates exist), **stop and ask the user to confirm** which file is the reference video and which file(s) are the raw footage before proceeding.

### Step 2: Confirm Clean Output Isolation

All generated files live inside `output/`:
- `output/downloads/` — reference videos downloaded from URLs (when a link is provided)
- `output/analysis/` — `analysis.json`, `summary.md`, and `keyframes/`
- `output/edl.json` (and `output/edl_making_video.json` for making-video variants)
- `output/clips/` — normalized intermediate clips
- `output/final.mp4` (and `output/making_video.mp4` for making-video variants)
- `output/verification.json` — `ffprobe` & integrity verification report

Never modify, rename, move, or delete anything in `inputs/` or any user-supplied source path.

### Step 3: Deep Reference & Raw Footage Analysis

Run the analyzer (`--reference` accepts **either** a local file path **or** an `http://`/`https://` URL):

```bash
# Windows: .\.venv\Scripts\python.exe | macOS/Linux: ./.venv/bin/python
<VENV_PYTHON> scripts/analyze_videos.py \
  --reference "<REF_PATH_OR_URL>" \
  --raw "<RAW_1>" "<RAW_2>"
```

*(When `--reference` is a URL, `output/analysis/analysis.json` stores the local downloaded path at `reference.metadata.file` — use that local path for `"reference_video"` in `output/edl.json` and for `--reference` in `verify_video.py`.)*

Then inspect the results thoroughly:
1. Read `output/analysis/summary.md` and `output/analysis/analysis.json` to get:
   - Exact reference resolution, aspect ratio, FPS, duration, and integrated audio loudness (LUFS).
   - Reference scene cut timestamps, shot lengths, and pacing style (`fast-cut`, `dynamic`, `steady`).
   - Audio beat/onset peaks, estimated BPM, and per-second energy profile.
2. **Visually inspect** every generated contact sheet (`output/analysis/keyframes/*_contact_sheet.jpg`) using `read_file` so you understand the reference video's visual rhythm, framing, lighting, hook/climax structure, and which exact moments in each raw clip are sharpest, best composed, and most energetic.

### Step 4: Draft EDL & Present Edit Plan for Approval

### Style plans, captions and 4K

After analysis and visual contact sheet review, use the workspace Python to run
`scripts/plan_styles.py --styles reference cinematic viral --enhance --4k`.
Read each `output/styles/<style>/edl.json`, check the proposed shot ranges,
speed, framing, grading and transitions against the contact sheets, and adjust
as needed. For speech, prefer continuous takes at normal speed. Add timed text
via `--captions output/cues.json` or use `--whisper tiny` for automatic captions.
Run `scripts/render_styles.py --styles reference cinematic viral` for dry-run only.
Present the shot list, overlaps, final runtime, audio, text and export settings
for approval. Only after approval, repeat that command with `--render`.
Check each style's `verification.json` before sharing its `final.mp4`.
Use a fresh `--out output/run2` and corresponding `--plans output/run2` for revisions.
See README.md for options and limits. For standalone verification of deliberate
resolution changes use `scripts/verify_video.py VIDEO --edl PLAN`.

### Manual EDL workflow

Choose the editing style based on the user's request and footage type (and preserve both versions under distinct filenames when the user asks for multiple styles):
- **`single-flow` (default for skits, comedy, dialogue, or continuous takes):** Prefer minimal, unbroken continuous shots (e.g., 1 continuous setup shot → 1 continuous main take) so speech, singing, and reactions flow smoothly with zero abrupt mid-scene cuts. Save to `output/edl.json` → `output/final.mp4`.
- **`making-video` style (when the user asks for "making video style", "BTS", or "montage"):** Use a rapid-cut highlight montage (~6–12 punchy `1.0s–2.7s` clips selected from the strongest visual & audio energy peaks across the raw footage). Save to `output/edl_making_video.json` → `output/making_video.mp4` (preserving `output/final.mp4` when both versions exist).

#### EDL JSON Schema (`output/edl.json`)

```json
{
  "project": "Descriptive Project Name",
  "reference_video": "output/downloads/ref_example.mp4",
  "target": {
    "width": 1080,
    "height": 1920,
    "fps": 30.0,
    "aspect_mode": "cover",
    "audio_lufs": -14.0,
    "audio_tp": -1.5,
    "audio_lra": 11.0,
    "audio_sample_rate": 48000,
    "audio_channels": 2,
    "crf": 18,
    "preset": "medium"
  },
  "background_audio": {
    "source": null,
    "start": 0.0,
    "volume": 0.35,
    "replace_clip_audio": false
  },
  "clips": [
    {
      "id": "act_01_setup",
      "source": "inputs/raw/clip1.mp4",
      "start": 0.3,
      "end": 10.7,
      "speed": 1.6,
      "aspect_mode": "cover",
      "audio_mode": "mute",
      "volume": 1.0,
      "transition_in": { "type": "cut", "duration": 0.0 },
      "transition_out": { "type": "cut", "duration": 0.0 },
      "transition_to_next": { "type": "cut", "duration": 0.0 },
      "reason": "Continuous setup matching reference Act 1"
    }
  ]
}
```

- Supported `transition_to_next.type` values: `"cut"` (hard cut) or FFmpeg `xfade` transitions (`"fade"`, `"fadeblack"`, `"dissolve"`, `"wipeleft"`, `"wiperight"`, `"slideleft"`, `"slideright"`, `"smoothleft"`, `"smoothright"`, `"zoomin"`).
- Supported `aspect_mode`: `"cover"` (fill frame via center-crop, no black bars) or `"contain"` (fit with letterboxing).
- Supported `audio_mode`: `"clip"` (normalize clip audio to `-14 LUFS`) or `"mute"` (synthesize clean silent track, recommended for near-silent room-tone clips).
- Validate the EDL with a dry run first:
  ```bash
  <VENV_PYTHON> scripts/render_edl.py --edl output/edl.json --dry-run
  ```
- **Present the proposed edit plan clearly to the user** (shot-by-shot table showing source clip, in/out timestamps, duration, transitions, target specs, and total runtime) and wait for their go-ahead before rendering, unless the user explicitly asked to render immediately.

### Step 5: Normalize Clips & Assemble Final MP4

Once approved, render the video:

```bash
<VENV_PYTHON> scripts/render_edl.py \
  --edl output/edl.json \
  --out output/final.mp4
```

This automatically normalizes every selected clip to the reference video's resolution, aspect ratio, FPS (`yuv420p`, `libx264`), and `-14 LUFS` integrated audio loudness (`TP=-1.5 dBTP`, `48 kHz` stereo AAC), then assembles the final MP4 with `+faststart`.

### Step 6: Verify Rendered MP4 with `ffprobe` & Deliver

`render_edl.py` runs verification automatically, or run standalone verification:

```bash
<VENV_PYTHON> scripts/verify_video.py output/final.mp4 --reference "<REF_LOCAL_PATH>"
```

Confirm all checks **PASS** (non-empty, valid video & audio streams, resolution & FPS match the approved export target, A/V drift <= 0.15s, zero FFmpeg decode errors, `-14 LUFS` loudness), then report the summary and clickable link to the rendered video.
