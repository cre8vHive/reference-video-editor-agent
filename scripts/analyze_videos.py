"""Analyze reference and raw video files: ffprobe metadata, loudness, scene cuts, audio beats/peaks, and keyframes."""

from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy.signal import find_peaks, stft

from fetch_reference import download_reference_url, is_url
from media_env import WORKSPACE_ROOT, ensure_safe_output_path, get_ffmpeg_binaries, parse_fps, run_cmd


def probe_video(ffprobe: str, path: Path) -> Dict[str, Any]:
    """Run ffprobe and extract clean normalized video/audio metadata."""
    res = run_cmd(
        [
            ffprobe,
            "-v",
            "quiet",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ]
    )
    data = json.loads(res.stdout)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v_stream:
        raise RuntimeError(f"No video stream found in {path}")

    width = int(v_stream.get("width", 0))
    height = int(v_stream.get("height", 0))

    # Account for display rotation metadata (common in mobile videos)
    rotation = 0
    tags = v_stream.get("tags", {}) or {}
    if "rotate" in tags:
        try:
            rotation = int(float(tags["rotate"])) % 360
        except Exception:
            rotation = 0
    for side in v_stream.get("side_data_list", []) or []:
        if "rotation" in side:
            try:
                rotation = int(float(side["rotation"])) % 360
            except Exception:
                pass

    disp_width, disp_height = (height, width) if rotation in {90, 270} else (width, height)
    gcd_val = math.gcd(disp_width, disp_height) if disp_width and disp_height else 1
    aspect_ratio = f"{disp_width // gcd_val}:{disp_height // gcd_val}" if gcd_val else "unknown"
    dar = v_stream.get("display_aspect_ratio") or aspect_ratio

    fps_str = v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1"
    fps_val = round(parse_fps(fps_str), 3)

    v_dur = float(v_stream.get("duration") or fmt.get("duration") or 0.0)
    a_dur = float(a_stream.get("duration") or fmt.get("duration") or 0.0) if a_stream else None
    fmt_dur = float(fmt.get("duration") or v_dur or 0.0)

    return {
        "file": str(path.resolve()),
        "filename": path.name,
        "duration_sec": round(fmt_dur, 4),
        "size_bytes": int(fmt.get("size", 0) or 0),
        "bitrate_kbps": round(float(fmt.get("bit_rate", 0) or 0) / 1000.0, 1),
        "video": {
            "codec": v_stream.get("codec_name"),
            "pix_fmt": v_stream.get("pix_fmt"),
            "coded_width": width,
            "coded_height": height,
            "rotation": rotation,
            "width": disp_width,
            "height": disp_height,
            "aspect_ratio": aspect_ratio,
            "display_aspect_ratio": dar,
            "aspect_float": round(disp_width / disp_height, 4) if disp_height else 0.0,
            "fps_fraction": fps_str,
            "fps": fps_val,
            "duration_sec": round(v_dur, 4),
            "nb_frames": int(v_stream["nb_frames"]) if str(v_stream.get("nb_frames", "")).isdigit() else None,
        },
        "audio": (
            {
                "present": True,
                "codec": a_stream.get("codec_name"),
                "sample_rate": int(a_stream.get("sample_rate", 0) or 0),
                "channels": int(a_stream.get("channels", 0) or 0),
                "channel_layout": a_stream.get("channel_layout"),
                "duration_sec": round(a_dur, 4) if a_dur is not None else None,
            }
            if a_stream
            else {"present": False}
        ),
    }


def measure_loudness(ffmpeg: str, path: Path, has_audio: bool) -> Dict[str, Any]:
    """Measure integrated LUFS, true peak, and LRA using FFmpeg loudnorm."""
    if not has_audio:
        return {"has_audio": False, "integrated_lufs": None, "true_peak_dbtp": None, "lra_lu": None}

    res = run_cmd(
        [
            ffmpeg,
            "-hide_banner",
            "-i",
            str(path),
            "-af",
            "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json",
            "-f",
            "null",
            "-",
        ],
        check=False,
    )
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, flags=re.DOTALL)
    if not matches:
        return {"has_audio": True, "integrated_lufs": None, "true_peak_dbtp": None, "lra_lu": None, "note": "loudnorm parse fallback"}

    data = json.loads(matches[-1])

    def _to_float(val: Any) -> Optional[float]:
        try:
            f = float(val)
            return None if math.isinf(f) or math.isnan(f) else round(f, 2)
        except Exception:
            return None

    return {
        "has_audio": True,
        "integrated_lufs": _to_float(data.get("input_i")),
        "true_peak_dbtp": _to_float(data.get("input_tp")),
        "lra_lu": _to_float(data.get("input_lra")),
        "threshold": _to_float(data.get("input_thresh")),
    }


def detect_scenes(ffmpeg: str, path: Path, duration: float, threshold: float = 0.30) -> Dict[str, Any]:
    """Detect scene cut timestamps using FFmpeg scene change score."""

    def _run_scene(thresh: float) -> List[float]:
        res = run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-i",
                str(path),
                "-vf",
                f"select='gt(scene,{thresh})',showinfo",
                "-f",
                "null",
                "-",
            ],
            check=False,
        )
        pts = [float(m) for m in re.findall(r"pts_time:([0-9]+\.?[0-9]*)", res.stderr)]
        # Deduplicate cuts closer than 0.20s
        cleaned: List[float] = []
        for t in sorted(pts):
            if 0.15 < t < max(0.2, duration - 0.15):
                if not cleaned or (t - cleaned[-1]) >= 0.20:
                    cleaned.append(round(t, 3))
        return cleaned

    used_threshold = threshold
    cuts = _run_scene(used_threshold)
    # If a multi-second video has zero cuts at default threshold, try a softer pass to detect subtle cuts
    if not cuts and duration >= 4.0 and threshold > 0.18:
        softer = _run_scene(0.18)
        if softer:
            cuts = softer
            used_threshold = 0.18

    boundaries = [0.0] + cuts + [round(duration, 3)]
    shots = []
    for idx in range(len(boundaries) - 1):
        start = boundaries[idx]
        end = boundaries[idx + 1]
        length = round(end - start, 3)
        if length > 0.05:
            shots.append(
                {
                    "shot_index": len(shots) + 1,
                    "start": start,
                    "end": end,
                    "duration": length,
                    "midpoint": round((start + end) / 2.0, 3),
                }
            )

    durations = [s["duration"] for s in shots] or [round(duration, 3)]
    avg_len = round(float(np.mean(durations)), 3)
    median_len = round(float(np.median(durations)), 3)
    if avg_len < 1.5:
        pacing = "fast-cut"
    elif avg_len < 3.5:
        pacing = "dynamic"
    else:
        pacing = "steady"

    return {
        "threshold_used": used_threshold,
        "cut_timestamps": cuts,
        "shot_count": len(shots),
        "avg_shot_length_sec": avg_len,
        "median_shot_length_sec": median_len,
        "min_shot_length_sec": round(min(durations), 3),
        "max_shot_length_sec": round(max(durations), 3),
        "pacing_style": pacing,
        "shots": shots,
    }


def analyze_audio_beats(ffmpeg: str, path: Path, has_audio: bool, sr: int = 22050) -> Dict[str, Any]:
    """Extract mono PCM audio and compute RMS energy curve + spectral-flux beat/onset peaks."""
    if not has_audio:
        return {
            "has_audio": False,
            "estimated_bpm": None,
            "beat_peaks_sec": [],
            "energy_peaks_sec": [],
            "energy_per_second": [],
        }

    proc = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(path),
            "-ac",
            "1",
            "-ar",
            str(sr),
            "-f",
            "f32le",
            "pipe:1",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    samples = np.frombuffer(proc.stdout, dtype=np.float32)
    if samples.size < sr // 4:
        return {
            "has_audio": True,
            "estimated_bpm": None,
            "beat_peaks_sec": [],
            "energy_peaks_sec": [],
            "energy_per_second": [],
        }

    # Short-time Fourier Transform for onset strength (positive spectral flux)
    nperseg = 1024
    hop = 512
    _, times, Zxx = stft(samples, fs=sr, nperseg=nperseg, noverlap=nperseg - hop)
    mag = np.abs(Zxx)
    log_mag = np.log1p(10.0 * mag)
    flux = np.maximum(0.0, np.diff(log_mag, axis=1)).mean(axis=0)
    flux_times = times[1:]

    if flux.size == 0 or np.max(flux) <= 1e-8:
        beat_peaks_sec: List[float] = []
    else:
        flux_norm = (flux - np.min(flux)) / (np.max(flux) - np.min(flux) + 1e-8)
        min_dist_frames = max(1, int(0.28 * sr / hop))
        prominence = max(0.12, float(np.std(flux_norm)) * 0.75)
        peak_idx, _ = find_peaks(flux_norm, distance=min_dist_frames, prominence=prominence)
        beat_peaks_sec = [round(float(flux_times[i]), 3) for i in peak_idx]

    # Estimate BPM from inter-beat intervals (clamped to realistic 60-180 BPM range)
    estimated_bpm = None
    if len(beat_peaks_sec) >= 3:
        diffs = np.diff(beat_peaks_sec)
        valid_diffs = diffs[(diffs >= 0.30) & (diffs <= 1.20)]
        if valid_diffs.size > 0:
            bpm = 60.0 / float(np.median(valid_diffs))
            while bpm < 65.0:
                bpm *= 2.0
            while bpm > 180.0:
                bpm /= 2.0
            estimated_bpm = round(bpm, 1)

    # RMS energy per 0.5s window and per 1.0s summary
    win_half = sr // 2
    n_half = max(1, samples.size // win_half)
    rms_half = np.array(
        [float(np.sqrt(np.mean(samples[i * win_half : (i + 1) * win_half] ** 2))) for i in range(n_half)]
    )
    rms_max = float(np.max(rms_half)) if rms_half.size else 1.0
    rms_norm = rms_half / (rms_max + 1e-8)
    e_idx, _ = find_peaks(rms_norm, distance=2, prominence=0.15)
    energy_peaks_sec = [round(float(i * 0.5 + 0.25), 2) for i in e_idx]

    n_sec = max(1, math.ceil(samples.size / sr))
    energy_per_second = []
    for sec in range(n_sec):
        seg = samples[sec * sr : (sec + 1) * sr]
        val = float(np.sqrt(np.mean(seg**2))) / (rms_max + 1e-8) if seg.size else 0.0
        energy_per_second.append({"sec": sec, "energy": round(min(1.0, val), 3)})

    return {
        "has_audio": True,
        "estimated_bpm": estimated_bpm,
        "beat_peaks_sec": beat_peaks_sec[:120],
        "energy_peaks_sec": energy_peaks_sec[:80],
        "energy_per_second": energy_per_second,
    }


def extract_keyframes_and_sheet(
    ffmpeg: str,
    path: Path,
    duration: float,
    shots: List[Dict[str, Any]],
    out_dir: Path,
    interval: float = 2.0,
    max_frames: int = 24,
) -> Dict[str, Any]:
    """Extract periodic + shot-midpoint keyframes and build a labeled contact sheet JPEG."""
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem)
    kf_dir = out_dir / "keyframes" / stem
    kf_dir.mkdir(parents=True, exist_ok=True)

    # Combine shot midpoints and periodic timestamps
    timestamps: List[float] = []
    for s in shots:
        timestamps.append(float(s["midpoint"]))

    step = max(interval, duration / max(1, max_frames))
    t = 0.25 if duration > 0.5 else 0.0
    while t < max(0.1, duration - 0.1):
        timestamps.append(round(t, 2))
        t += step

    # Sort and thin to max_frames
    unique_ts: List[float] = []
    for ts in sorted(timestamps):
        if not unique_ts or (ts - unique_ts[-1]) >= 0.45:
            unique_ts.append(round(min(max(0.0, ts), max(0.0, duration - 0.05)), 2))

    if len(unique_ts) > max_frames:
        indices = np.linspace(0, len(unique_ts) - 1, max_frames, dtype=int)
        unique_ts = [unique_ts[i] for i in indices]

    frame_files: List[Dict[str, Any]] = []
    for idx, ts in enumerate(unique_ts, start=1):
        out_jpg = kf_dir / f"kf_{idx:02d}_{ts:06.2f}s.jpg"
        run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{ts:.3f}",
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "scale='min(480,iw)':-2",
                "-q:v",
                "4",
                str(out_jpg),
            ],
            check=False,
        )
        if out_jpg.exists():
            frame_files.append({"timestamp_sec": ts, "path": str(out_jpg.resolve())})

    sheet_path: Optional[Path] = None
    if frame_files:
        cols = 4
        rows = math.ceil(len(frame_files) / cols)
        thumb_w = 320
        with Image.open(frame_files[0]["path"]) as first_im:
            aspect = first_im.height / max(1, first_im.width)
        thumb_h = max(120, int(round(thumb_w * aspect)))
        pad = 10
        header_h = 26

        canvas_w = cols * thumb_w + (cols + 1) * pad
        canvas_h = rows * (thumb_h + header_h) + (rows + 1) * pad
        sheet = Image.new("RGB", (canvas_w, canvas_h), (18, 18, 22))
        draw = ImageDraw.Draw(sheet)

        for idx, item in enumerate(frame_files):
            r = idx // cols
            c = idx % cols
            x = pad + c * (thumb_w + pad)
            y = pad + r * (thumb_h + header_h + pad)
            with Image.open(item["path"]) as im:
                im_resized = im.convert("RGB").resize((thumb_w, thumb_h), Image.Resampling.LANCZOS)
                sheet.paste(im_resized, (x, y + header_h))
            label = f"#{idx + 1:02d}  t={item['timestamp_sec']:.2f}s  ({path.name[:24]})"
            draw.rectangle([x, y, x + thumb_w, y + header_h], fill=(32, 34, 42))
            draw.text((x + 6, y + 6), label, fill=(240, 244, 250))

        sheet_path = out_dir / "keyframes" / f"{stem}_contact_sheet.jpg"
        sheet.save(sheet_path, quality=88)

    return {
        "frame_count": len(frame_files),
        "contact_sheet": str(sheet_path.resolve()) if sheet_path else None,
        "frames": frame_files,
    }


def analyze_single_video(
    ffmpeg: str,
    ffprobe: str,
    path: Path,
    role: str,
    out_dir: Path,
    scene_threshold: float,
    keyframe_interval: float,
) -> Dict[str, Any]:
    meta = probe_video(ffprobe, path)
    has_audio = bool(meta["audio"].get("present"))
    loudness = measure_loudness(ffmpeg, path, has_audio)
    scenes = detect_scenes(ffmpeg, path, meta["duration_sec"], threshold=scene_threshold)
    audio_rhythm = analyze_audio_beats(ffmpeg, path, has_audio)
    keyframes = extract_keyframes_and_sheet(
        ffmpeg, path, meta["duration_sec"], scenes["shots"], out_dir, interval=keyframe_interval
    )
    return {
        "role": role,
        "metadata": meta,
        "loudness": loudness,
        "scenes": scenes,
        "audio_rhythm": audio_rhythm,
        "keyframes": keyframes,
    }


def write_markdown_summary(report: Dict[str, Any], summary_path: Path) -> None:
    ref = report["reference"]
    rm = ref["metadata"]
    rv = rm["video"]
    rs = ref["scenes"]
    rl = ref["loudness"]
    ra = ref["audio_rhythm"]

    lines = [
        "# Video Analysis Summary",
        "",
        "## Reference Video",
        f"- **File:** `{rm['filename']}`",
    ]
    if ref.get("source_url"):
        lines.append(f"- **Source URL:** `{ref['source_url']}`")
    lines.extend([
        f"- **Resolution:** `{rv['width']}x{rv['height']}` (aspect `{rv['aspect_ratio']}`, DAR `{rv['display_aspect_ratio']}`)",
        f"- **Frame Rate:** `{rv['fps']} fps` (`{rv['fps_fraction']}`)",
        f"- **Duration:** `{rm['duration_sec']} s`",
        f"- **Audio Loudness:** `{rl.get('integrated_lufs')} LUFS` (True Peak: `{rl.get('true_peak_dbtp')} dBTP`, LRA: `{rl.get('lra_lu')} LU`)",
        f"- **Scene Cuts:** `{len(rs['cut_timestamps'])}` cuts -> `{rs['shot_count']}` shots (avg `{rs['avg_shot_length_sec']}s`, median `{rs['median_shot_length_sec']}s`, pacing: **{rs['pacing_style']}**)",
        f"- **Cut Timestamps (s):** `{rs['cut_timestamps']}`",
        f"- **Audio Beats / Energy:** Est. BPM `{ra.get('estimated_bpm')}`, `{len(ra.get('beat_peaks_sec', []))}` beat peaks",
        f"- **Contact Sheet:** `{ref['keyframes'].get('contact_sheet')}`",
        "",
        "## Raw Footage",
    ])
    for idx, raw in enumerate(report["raw_footage"], start=1):
        m = raw["metadata"]
        v = m["video"]
        s = raw["scenes"]
        l = raw["loudness"]
        lines.extend(
            [
                f"### Raw #{idx}: `{m['filename']}`",
                f"- **Resolution / FPS / Duration:** `{v['width']}x{v['height']}` (`{v['aspect_ratio']}`), `{v['fps']} fps`, `{m['duration_sec']} s`",
                f"- **Audio:** `{m['audio'].get('present')}` (Loudness: `{l.get('integrated_lufs')} LUFS`)",
                f"- **Detected Shots:** `{s['shot_count']}` (cuts: `{s['cut_timestamps']}`)",
                f"- **Contact Sheet:** `{raw['keyframes'].get('contact_sheet')}`",
                "",
            ]
        )

    summary_path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze reference and raw video files.")
    parser.add_argument("--reference", required=True, type=str, help="Local path OR HTTP(S) URL to reference video.")
    parser.add_argument("--raw", required=True, nargs="+", type=Path, help="Path(s) to raw footage video(s).")
    parser.add_argument("--out", type=Path, default=WORKSPACE_ROOT / "output" / "analysis", help="Output analysis directory.")
    parser.add_argument("--scene-threshold", type=float, default=0.30, help="FFmpeg scene detection threshold (0.1-0.6).")
    parser.add_argument("--keyframe-interval", type=float, default=2.0, help="Periodic keyframe interval in seconds.")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE_ROOT, help="Workspace root for safety checks.")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    raw_paths = [p.resolve() for p in args.raw]
    for rp in raw_paths:
        if not rp.exists():
            raise FileNotFoundError(f"Raw video not found: {rp}")

    source_url: Optional[str] = None
    if is_url(args.reference):
        print(f"Downloading reference video from URL: {args.reference} ...")
        dl_info = download_reference_url(args.reference, workspace / "output" / "downloads", workspace)
        ref_path = Path(dl_info["local_path"]).resolve()
        source_url = args.reference
        print(f"  Saved reference to: {ref_path}")
    else:
        ref_path = Path(args.reference).resolve()
        if not ref_path.exists():
            raise FileNotFoundError(f"Reference video not found: {ref_path}")

    out_dir = ensure_safe_output_path(args.out / "analysis.json", [ref_path] + raw_paths, workspace).parent
    ffmpeg, ffprobe = get_ffmpeg_binaries()

    print(f"[1/{len(raw_paths) + 1}] Analyzing reference video: {ref_path.name} ...")
    ref_report = analyze_single_video(
        ffmpeg, ffprobe, ref_path, "reference", out_dir, args.scene_threshold, args.keyframe_interval
    )
    if source_url:
        ref_report["source_url"] = source_url

    raw_reports = []
    for idx, rp in enumerate(raw_paths, start=2):
        print(f"[{idx}/{len(raw_paths) + 1}] Analyzing raw footage: {rp.name} ...")
        raw_reports.append(
            analyze_single_video(
                ffmpeg, ffprobe, rp, "raw", out_dir, args.scene_threshold, args.keyframe_interval
            )
        )

    full_report = {
        "reference": ref_report,
        "raw_footage": raw_reports,
    }

    analysis_json = out_dir / "analysis.json"
    summary_md = out_dir / "summary.md"
    analysis_json.write_text(json.dumps(full_report, indent=2), encoding="utf-8")
    write_markdown_summary(full_report, summary_md)

    print(f"\nAnalysis complete!")
    print(f"  JSON    : {analysis_json}")
    print(f"  Summary : {summary_md}")
    print(f"  Ref sheet: {ref_report['keyframes'].get('contact_sheet')}")
    for raw in raw_reports:
        print(f"  Raw sheet: {raw['keyframes'].get('contact_sheet')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
