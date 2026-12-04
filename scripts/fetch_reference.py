"""Download a reference video from a URL (YouTube, Reels, TikTok, Vimeo, direct MP4, etc.) into output/downloads/."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse

import requests
import yt_dlp

from media_env import VIDEO_EXTENSIONS, WORKSPACE_ROOT, ensure_safe_output_path, get_ffmpeg_binaries


def is_url(value: str) -> bool:
    """Return True if value looks like an http(s) URL."""
    try:
        parsed = urlparse(value.strip())
        return parsed.scheme in {"http", "https"} and bool(parsed.netloc)
    except Exception:
        return False


def _sanitize_slug(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", text).strip("_")
    return (slug[:max_len] or "video").lower()


def _download_direct_video(url: str, downloads_dir: Path) -> Path:
    """Stream-download a direct video file URL when Content-Type is video/*."""
    parsed = urlparse(url)
    ext = Path(parsed.path).suffix.lower()
    if ext not in VIDEO_EXTENSIONS:
        ext = ".mp4"
    url_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()[:10]
    stem = _sanitize_slug(Path(parsed.path).stem or "reference")
    dest = downloads_dir / f"ref_{stem}_{url_hash}{ext}"

    with requests.get(url, stream=True, timeout=60, allow_redirects=True) as resp:
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if not (ctype.startswith("video/") or "octet-stream" in ctype or Path(parsed.path).suffix.lower() in VIDEO_EXTENSIONS):
            raise RuntimeError(
                f"URL did not return a direct video stream (Content-Type: '{ctype or 'unknown'}'). "
                "The link may require login, a CAPTCHA, or be an unsupported webpage."
            )
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if chunk:
                    fh.write(chunk)

    if not dest.exists() or dest.stat().st_size == 0:
        raise RuntimeError(f"Direct download produced an empty file from {url}")
    return dest.resolve()


def download_reference_url(
    url: str,
    downloads_dir: Path = WORKSPACE_ROOT / "output" / "downloads",
    workspace: Path = WORKSPACE_ROOT,
) -> Dict[str, Any]:
    """Download a reference video URL cleanly into output/downloads/ using yt-dlp (Python API)."""
    if not is_url(url):
        raise ValueError(f"Not a valid http(s) URL: {url}")

    safe_dir = ensure_safe_output_path(downloads_dir / ".keep", workspace_root=workspace).parent
    ffmpeg_path, _ = get_ffmpeg_binaries()
    ffmpeg_dir = str(Path(ffmpeg_path).parent)

    url_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()[:8]
    outtmpl = str(safe_dir / f"ref_%(id).32s_{url_hash}.%(ext)s")

    ydl_opts = {
        "format": "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best[ext=mp4]/best",
        "merge_output_format": "mp4",
        "outtmpl": outtmpl,
        "restrictfilenames": True,
        "noplaylist": True,
        "ffmpeg_location": ffmpeg_dir,
        "quiet": True,
        "no_warnings": True,
        "overwrites": True,
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                raise RuntimeError("yt-dlp returned empty metadata.")
            # Resolve actual downloaded path (handling post-merge .mp4 extension)
            requested = info.get("requested_downloads") or []
            candidate = None
            if requested and requested[0].get("filepath"):
                candidate = Path(requested[0]["filepath"])
            else:
                prepared = Path(ydl.prepare_filename(info))
                mp4_cand = prepared.with_suffix(".mp4")
                candidate = mp4_cand if mp4_cand.exists() else prepared

            if not candidate or not candidate.exists():
                # Fallback scan for matching hash in downloads_dir
                matches = sorted(safe_dir.glob(f"*_{url_hash}.*"), key=lambda p: p.stat().st_mtime, reverse=True)
                candidate = matches[0] if matches else None

            if not candidate or not candidate.exists() or candidate.stat().st_size == 0:
                raise RuntimeError("Downloaded file was not found after yt-dlp finished.")

            return {
                "url": url,
                "local_path": str(candidate.resolve()),
                "title": info.get("title"),
                "extractor": info.get("extractor_key") or info.get("extractor"),
                "uploader": info.get("uploader"),
                "duration_sec": info.get("duration"),
            }
    except Exception as ydl_err:
        # Fallback for plain direct video URLs that yt-dlp might reject
        parsed = urlparse(url)
        if Path(parsed.path).suffix.lower() in VIDEO_EXTENSIONS:
            local_path = _download_direct_video(url, safe_dir)
            return {
                "url": url,
                "local_path": str(local_path),
                "title": local_path.stem,
                "extractor": "direct_http",
                "uploader": None,
                "duration_sec": None,
            }
        raise RuntimeError(
            f"Failed to download reference video from URL: {ydl_err}. "
            "If the link is private, login-protected, or behind a CAPTCHA, please download it manually "
            "and place it in inputs/reference/."
        ) from ydl_err


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch a reference video from a URL into output/downloads/.")
    parser.add_argument("--url", required=True, help="HTTP(S) link to the reference video.")
    parser.add_argument("--out", type=Path, default=WORKSPACE_ROOT / "output" / "downloads", help="Destination folder inside output/.")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE_ROOT, help="Workspace root.")
    parser.add_argument("--json", action="store_true", help="Output result as JSON.")
    args = parser.parse_args()

    result = download_reference_url(args.url, args.out, args.workspace.resolve())
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"Downloaded reference video:")
        print(f"  Title     : {result.get('title')}")
        print(f"  Source    : {result.get('url')}")
        print(f"  Saved to  : {result.get('local_path')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
