"""Shared environment, FFmpeg/FFprobe resolution, and safety helpers."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".mts", ".m2ts", ".wmv"}
IGNORED_DIRS = {"output", ".venv", ".agents", ".agent", ".git", "scripts", "__pycache__"}

REFERENCE_KEYWORDS = ("ref", "reference", "template", "example", "style", "inspo", "sample_ref")
RAW_KEYWORDS = ("raw", "clip", "footage", "broll", "b-roll", "cam", "shot", "take", "img_", "vid_", "pxl_", "dji_", "gopro")


def get_ffmpeg_binaries() -> Tuple[str, str]:
    """Return (ffmpeg_path, ffprobe_path), preferring local .venv static-ffmpeg."""
    try:
        import static_ffmpeg.run as sf_run  # type: ignore

        ffmpeg_path, ffprobe_path = sf_run.get_or_fetch_platform_executables_else_raise()
        if Path(ffmpeg_path).exists() and Path(ffprobe_path).exists():
            return str(ffmpeg_path), str(ffprobe_path)
    except Exception:
        pass

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    if ffmpeg_path and ffprobe_path:
        return ffmpeg_path, ffprobe_path

    raise RuntimeError(
        "ffmpeg and/or ffprobe not found. Run using the workspace .venv "
        "or install static-ffmpeg inside .venv."
    )


def run_cmd(cmd: List[str], check: bool = True, capture_text: bool = True) -> subprocess.CompletedProcess:
    """Execute a subprocess safely without shell interpolation."""
    return subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=capture_text,
        encoding="utf-8" if capture_text else None,
        errors="replace" if capture_text else None,
        check=check,
    )


def classify_video_file(path: Path, workspace_root: Path = WORKSPACE_ROOT) -> str:
    """Classify a video as 'reference', 'raw', or 'unknown' from folder & filename."""
    rel_parts = [p.lower() for p in path.resolve().relative_to(workspace_root.resolve()).parts]
    parent_parts = rel_parts[:-1]
    stem = path.stem.lower()

    if "reference" in parent_parts or "ref" in parent_parts:
        return "reference"
    if "raw" in parent_parts or "footage" in parent_parts:
        return "raw"

    ref_hit = any(k in stem for k in REFERENCE_KEYWORDS)
    raw_hit = any(k in stem for k in RAW_KEYWORDS)
    if ref_hit and not raw_hit:
        return "reference"
    if raw_hit and not ref_hit:
        return "raw"
    return "unknown"


def discover_videos(workspace_root: Path = WORKSPACE_ROOT) -> Dict[str, List[str]]:
    """Discover video files in inputs/ and workspace root without touching output/ or .venv/."""
    found: List[Path] = []
    search_roots = [workspace_root / "inputs", workspace_root]
    seen = set()

    for root in search_roots:
        if not root.exists():
            continue
        if root == workspace_root:
            # Only immediate files at workspace root so we don't scan ignored folders
            candidates = [p for p in root.iterdir() if p.is_file()]
        else:
            candidates = [
                p
                for p in root.rglob("*")
                if p.is_file() and not any(part.lower() in IGNORED_DIRS for part in p.relative_to(workspace_root).parts)
            ]

        for p in sorted(candidates):
            if p.suffix.lower() in VIDEO_EXTENSIONS:
                rp = str(p.resolve())
                if rp not in seen:
                    seen.add(rp)
                    found.append(p.resolve())

    grouped: Dict[str, List[str]] = {"reference": [], "raw": [], "unknown": []}
    for p in found:
        role = classify_video_file(p, workspace_root)
        grouped[role].append(str(p))
    return grouped


def ensure_safe_output_path(
    target_path: Path,
    protected_paths: Optional[List[Path]] = None,
    workspace_root: Path = WORKSPACE_ROOT,
) -> Path:
    """Ensure target_path is inside output/ and never overwrites any original video."""
    resolved_target = target_path.resolve()
    output_dir = (workspace_root / "output").resolve()

    if protected_paths:
        for p in protected_paths:
            if p and p.resolve() == resolved_target:
                raise ValueError(f"Refusing to overwrite protected input file: {resolved_target}")

    try:
        resolved_target.relative_to(output_dir)
    except ValueError as exc:
        raise ValueError(
            f"Safety rule violation: output path must reside inside '{output_dir}', got '{resolved_target}'"
        ) from exc

    resolved_target.parent.mkdir(parents=True, exist_ok=True)
    return resolved_target


def parse_fps(rate_str: str) -> float:
    """Parse an ffprobe rational frame rate string like '30000/1001' into float."""
    if not rate_str or rate_str in {"0/0", "N/A"}:
        return 30.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        den_f = float(den)
        return float(num) / den_f if den_f else 30.0
    return float(rate_str)
