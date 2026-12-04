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

## Safety Guarantee

Original video files in `inputs/` are **never** overwritten, moved, or deleted. All work happens strictly inside `output/`.
