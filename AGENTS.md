# Cre8vHive Reference-Driven Video Editor Agent

This workspace is an automated, no-code, reference-driven video editing workspace (works on both **Windows** and **macOS/Linux**).

## Core Safety & Operational Rules (Always Enforced)

1. **Never overwrite, move, or delete original video files.** All generated artifacts (downloaded reference videos, analysis JSON, keyframes, contact sheets, EDLs, normalized clips, verification reports, and rendered `.mp4` files) MUST be written strictly inside `output/`.
2. **Use the local virtual environment (`.venv`) only.**
   - Windows: `.\.venv\Scripts\python.exe` (always use `-m pip`, never `pip.exe` directly on Windows).
   - macOS / Linux: `./.venv/bin/python`.
   - If `.venv` does not exist yet on a teammate's machine, create it automatically (`py -3 -m venv .venv` on Windows or `python3 -m venv .venv` on macOS/Linux) and install `requirements.txt` inside `.venv` without modifying the global OS. Local `ffmpeg` and `ffprobe` are bundled inside `.venv` via `static-ffmpeg`.
3. **Always confirm ambiguous inputs (supports local files OR reference URLs).** Before analyzing or editing, inspect `inputs/` (and the workspace root) using `scripts/env_check.py`, plus any local paths or **reference video link (`http://`/`https://`)** given in chat. When the reference is a URL (YouTube, Reels, TikTok, Vimeo, direct `.mp4`, etc.), `scripts/analyze_videos.py` automatically downloads it into `output/downloads/` via `yt-dlp` (never attempt to bypass login/CAPTCHA gates — if blocked, tell the user). If local filenames are ambiguous, ask the user to confirm which file is the reference video vs. raw footage before proceeding.
4. **Always inspect visual keyframes and show the edit plan before rendering.** After running `scripts/analyze_videos.py`, visually inspect the generated contact sheets (`output/analysis/keyframes/*_contact_sheet.jpg`) with `read_file`, draft `output/edl.json`, and present a clear, concise summary of the proposed edit plan to the user for confirmation before calling `scripts/render_edl.py`.
5. **Always verify the final render.** Confirm the rendered video (`output/final.mp4` or style-specific output like `output/making_video.mp4`) passes `scripts/verify_video.py` (`ffprobe` stream check, A/V duration alignment, zero decode corruption, `-14 LUFS` loudness) before telling the user it is ready to watch.
6. **Support the two built-in editing styles & preserve versions:**
   - **`single-flow` (default for skits/dialogue/narrative reels):** Minimal, unbroken continuous takes (e.g., 1 smooth setup take → 1 unbroken main performance take) so live audio, pacing, and reactions flow naturally without abrupt mid-scene cuts.
   - **`making-video` (when the user asks for "making video style", "BTS", or "montage"):** Fast-cut highlight montage (~6–12 punchy `1.0s–2.7s` clips pulled from the highest-energy moments across raw footage).
   - When rendering a second style or variant for the same project, save to a distinct filename (e.g., `output/making_video.mp4` alongside `output/final.mp4`) so earlier outputs are preserved unless the user asks to overwrite.
7. **Follow the `reference-video-editor` skill** at `.agents/skills/reference-video-editor/SKILL.md` for the full 6-step procedure.
