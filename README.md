# Cre8vHive — Reference-Driven Video Editing Agent

An automated, no-code, cross-platform (**Windows & macOS/Linux**) video editing agent powered by Antigravity, Python 3, `yt-dlp`, and local FFmpeg/FFprobe inside `.venv`.

## Quick Start for Teammates (Zero Code Required)

1. **Clone this repo** to any folder on your machine:
   ```bash
   git clone https://github.com/cre8vHive/reference-video-editor-agent.git
   ```
2. **Open the cloned folder as your workspace in Antigravity.**
   Antigravity automatically discovers `AGENTS.md` and `.agents/skills/reference-video-editor/SKILL.md`.
   *(On your first run, the agent automatically sets up a local `.venv` with FFmpeg, FFprobe, and all Python dependencies from `requirements.txt` — no global installs required.)*
3. **Add your raw clips** into `inputs/raw/` (and optionally a local reference video into `inputs/reference/`).
4. **Prompt the agent in Antigravity:**
   - **With a reference Reel / YouTube / video link:**
     ```text
     Run my reference video editor agent.
     Reference link: <PASTE_REEL_OR_VIDEO_URL>
     Use the raw clips in inputs/raw
     ```
   - **With a local reference video in `inputs/reference/`:**
     ```text
     Run my reference video editor agent on the files in inputs/
     ```
   - **For a fast-cut montage / BTS edit:**
     Add *"in making video style"* to either prompt.

## Folder Layout

```text
.
├── inputs/
│   ├── reference/          # Optional: drop a local reference video here (ignored by Git)
│   └── raw/                # Drop your raw footage clips here (ignored by Git)
├── output/                 # All generated downloads, analysis, EDLs, and MP4s (ignored by Git)
├── scripts/
│   ├── media_env.py        # Local FFmpeg/FFprobe resolver & non-destructive safety checks
│   ├── env_check.py        # Environment verification & input video discovery
│   ├── fetch_reference.py  # Download reference videos from URLs into output/downloads/
│   ├── analyze_videos.py   # ffprobe, loudness, scene cuts, audio beats, & keyframe contact sheets
│   ├── render_edl.py       # Clip normalization (-14 LUFS, res/FPS/aspect) & FFmpeg assembly
│   └── verify_video.py     # ffprobe A/V sync, decode corruption, & loudness verification
├── .agents/
│   └── skills/
│       └── reference-video-editor/
│           └── SKILL.md    # Reusable Antigravity agent skill
├── AGENTS.md               # Always-on workspace agent rules
├── requirements.txt        # Local .venv Python & static-ffmpeg dependencies
└── README.md
```

## Built-In Editing Styles

- **Single-Flow (default for skits/performances):** Smooth, unbroken continuous takes with minimal cuts (`output/final.mp4`).
- **Making Video Style:** Fast-cut 6–12 clip highlight montage synced to energy peaks (`output/making_video.mp4`) — just say *"making video style"*.
- Both styles are preserved under separate filenames when generated for the same project.

## Style plans, captions and 4K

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

### Presets and timing

| Style | How it cuts |
|---|---|
| reference | Scene cuts plus sampled fades, dips, flashes, wipes, punch-ins and per-shot colour matching |
| single-flow | Full takes in supplied order |
| cinematic | Four-second shots with fades and warm grading |
| viral | Short beat-aligned cuts with alternating punch-ins |
| professional | Smooth horizontal joins every three seconds |
| making-video | Highlights around 1.8 seconds, snapped to nearby beat peaks |
| dynamic | Zoom transitions, shake and beat alignment |
| minimal | Five-second shots with straight cuts |

The reference detector uses 12 small previews per second. Fast camera motion
can resemble a transition. Colour matching adjusts brightness, contrast,
saturation and midtones. Complex graphics and exact font identification require
manual review. Beat timing comes from the reference, while audio defaults to the
selected raw clips. The planner favours unused, energetic ranges. It may reuse
footage or slow a short take to fill a long shot. Review the speed field.
Set a clip's `effect` to `punch`, `shake` or `blur` for manual control.

### Captions

Install automatic transcription only if needed with the local Python
`-m pip install -r requirements-captions.txt`. A model name downloads weights to
`output/models` on first use. A local model directory also works. Whisper uses
CPU int8 and timestamps words on the finished audio mix. Review speech accuracy.
For authored text use a UTF-8 JSON array in `output/cues.json` such as

```json
[
  {"start": 0.1, "end": 1.6, "text": "Behind the scenes", "animation": "slide", "y": 0.25},
  {"start": 1.6, "end": 2.2, "text": "Action!", "animation": "bounce", "highlight": true}
]
```

Times are seconds on the final timeline. The EDL `captions` object supports
`font`, `size` in pixels, RGB `color`, fractional vertical position `y`,
`language`, `keywords` for Whisper highlighting, and `animation` (none, fade,
pop, bounce, slide). Use an installed font with the required glyphs and FFmpeg
with libass. Manual cues and Whisper can coexist in an edited EDL.

### Export

Default resolution follows the reference. `--4k` chooses 3840×2160, 2160×3840
or 2160×2160 based on orientation. Cover crops the centre. Set target
`aspect_mode` to `contain` to keep the full frame. `--enhance` enables denoising
and sharpening. Set target `stabilize` to true for FFmpeg deshake.
Standard scaling uses Lanczos. For optional 2× AI preprocessing, pass
`--realesrgan PATH` directly to the render command with a trusted local
realesrgan-ncnn-vulkan executable, Vulkan support and the realesr-animevideov3
model. This animation-oriented model can stylize live footage. Temporary PNG
frames and lossless video require substantial disk space for one shot.

Verification checks the planned resolution and FPS, full decode, A/V drift
and integrated loudness within 1 LU of the target. Silent tracks fail loudness.
Use `--overwrite` with render_edl.py only for an explicitly authorized replacement.
Run the synthetic integration suite with the workspace Python and
`-B tests/test_styles.py`. It requires no personal footage or model download.

## Safety Guarantee

Original video files in `inputs/` are **never** overwritten, moved, or deleted. All work happens strictly inside `output/`.
