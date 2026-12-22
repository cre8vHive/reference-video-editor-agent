"""Verify rendered MP4 with ffprobe, full decode check, A/V sync alignment, and loudness measurement."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, Optional

from analyze_videos import measure_loudness, probe_video
from media_env import get_ffmpeg_binaries, run_cmd


def verify_video_file(video_path: Path, reference_path: Optional[Path] = None, max_av_drift: float = 0.15, target=None) -> Dict[str, Any]:
    ffmpeg, ffprobe = get_ffmpeg_binaries()
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    if video_path.stat().st_size == 0:
        raise RuntimeError(f"Video file is empty (0 bytes): {video_path}")

    meta = probe_video(ffprobe, video_path)
    has_audio = bool(meta["audio"].get("present"))
    loudness = measure_loudness(ffmpeg, video_path, has_audio)

    # Full decode integrity check for zero corruption
    dec = run_cmd([ffmpeg, "-hide_banner", "-v", "error", "-i", str(video_path), "-f", "null", "-"], check=False)
    decode_errors = [line.strip() for line in dec.stderr.splitlines() if line.strip()]

    v_dur = float(meta["video"]["duration_sec"] or 0.0)
    a_dur = float(meta["audio"]["duration_sec"]) if has_audio and meta["audio"].get("duration_sec") is not None else None
    av_drift = round(abs(v_dur - a_dur), 4) if a_dur is not None else None

    checks = {
        "file_non_empty": video_path.stat().st_size > 0,
        "has_video_stream": True,
        "has_audio_stream": has_audio,
        "zero_decode_errors": len(decode_errors) == 0 and dec.returncode == 0,
        "av_duration_aligned": (av_drift is not None and av_drift <= max_av_drift),
    }

    ref_comparison = None
    if target or (reference_path and reference_path.exists()):
        rv = target or probe_video(ffprobe, reference_path)["video"]
        vv = meta["video"]
        ref_comparison = {
            "resolution_match": (vv["width"] == rv["width"] and vv["height"] == rv["height"]),
            "fps_match": abs(float(vv["fps"]) - float(rv["fps"])) <= 0.1,
            "target_resolution": f"{rv['width']}x{rv['height']}",
            "actual_resolution": f"{vv['width']}x{vv['height']}",
            "target_fps": rv["fps"],
            "actual_fps": vv["fps"],
        }
        checks["matches_target_resolution"] = ref_comparison["resolution_match"]
        checks["matches_target_fps"] = ref_comparison["fps_match"]

    level = loudness.get("integrated_lufs")
    goal = float((target or {}).get("audio_lufs", -14))
    checks["loudness_within_1_lu"] = level is not None and abs(level-goal) <= 1
    passed = all(checks.values())
    return {
        "passed": passed,
        "file": str(video_path.resolve()),
        "checks": checks,
        "video_duration_sec": v_dur,
        "audio_duration_sec": a_dur,
        "av_drift_sec": av_drift,
        "loudness": loudness,
        "metadata": meta,
        "reference_comparison": ref_comparison,
        "decode_errors": decode_errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify output video integrity, A/V sync, and loudness.")
    parser.add_argument("video", type=Path, help="Path to rendered video (e.g. output/final.mp4).")
    parser.add_argument("--reference", type=Path, default=None, help="Optional reference video to compare specs against.")
    parser.add_argument("--max-drift", type=float, default=0.15, help="Max allowed A/V duration drift in seconds.")
    parser.add_argument("--json", action="store_true", help="Output JSON.")
    parser.add_argument("--edl", type=Path, help="Compare against the planned export target")
    args = parser.parse_args()
    target = json.loads(args.edl.read_text(encoding="utf-8"))["target"] if args.edl else None

    result = verify_video_file(args.video.resolve(), args.reference.resolve() if args.reference else None, args.max_drift)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        v = result["metadata"]["video"]
        l = result["loudness"]
        print("=== Video Verification Report ===")
        print(f"File          : {result['file']}")
        print(f"Resolution    : {v['width']}x{v['height']} ({v['aspect_ratio']}) @ {v['fps']} fps ({v['codec']}/{v['pix_fmt']})")
        print(f"Video Dur     : {result['video_duration_sec']} s")
        print(f"Audio Dur     : {result['audio_duration_sec']} s (drift: {result['av_drift_sec']} s)")
        print(f"Loudness      : {l.get('integrated_lufs')} LUFS (TP: {l.get('true_peak_dbtp')} dBTP)")
        print("Checks:")
        for k, ok in result["checks"].items():
            print(f"  [{'PASS' if ok else 'FAIL'}] {k}")
        if result["decode_errors"]:
            print("Decode Errors:")
            for err in result["decode_errors"][:10]:
                print(f"  - {err}")
        print(f"\nOverall: {'PASS' if result['passed'] else 'FAIL'}")

    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
