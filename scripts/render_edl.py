"""Normalize raw clips according to output/edl.json and assemble output/final.mp4 using FFmpeg."""

from __future__ import annotations

import argparse
import tempfile
from importlib.util import find_spec
from finishing import filters, caption_video, subtitles, upscale
import json
import math
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from analyze_videos import probe_video
from media_env import WORKSPACE_ROOT, ensure_safe_output_path, get_ffmpeg_binaries, run_cmd
from verify_video import verify_video_file

VALID_XFADES = {
    "fade",
    "fadeblack",
    "fadewhite",
    "dissolve",
    "wipeleft",
    "wiperight",
    "wipeup",
    "wipedown",
    "slideleft",
    "slideright",
    "smoothleft",
    "smoothright",
    "circleopen",
    "circleclose",
    "zoomin",
}


def build_atempo_chain(speed: float) -> str:
    """Build chained FFmpeg atempo filters for arbitrary positive playback speed."""
    if abs(speed - 1.0) < 1e-4:
        return "anull"
    filters = []
    remaining = float(speed)
    while remaining > 2.0:
        filters.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        filters.append("atempo=0.5")
        remaining /= 0.5
    filters.append(f"atempo={remaining:.5f}")
    return ",".join(filters)


def resolve_source_path(source_str: str, workspace: Path) -> Path:
    p = Path(source_str)
    if p.is_absolute():
        return p.resolve()
    return (workspace / p).resolve()


def build_video_scale_filter(width: int, height: int, fps: float, aspect_mode: str, speed: float) -> str:
    """Normalize resolution, aspect ratio, FPS, SAR, and pixel format."""
    parts = []
    if abs(speed - 1.0) > 1e-4:
        parts.append(f"setpts=PTS/{speed:.5f}")

    if aspect_mode == "contain":
        parts.append(
            f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black"
        )
    else:
        # Default 'cover': fill frame cleanly without distortion or black bars
        parts.append(
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,"
            f"crop={width}:{height}"
        )

    parts.append(f"fps={fps:.6g}")
    parts.append("setsar=1")
    parts.append("format=yuv420p")
    return ",".join(parts)


def measure_clip_loudnorm(
    ffmpeg: str,
    source: Path,
    start: float,
    raw_duration: float,
    speed: float,
    volume: float,
    target_i: float,
    target_tp: float,
    target_lra: float,
) -> Optional[Dict[str, float]]:
    """Run pass-1 loudnorm analysis on a trimmed clip segment."""
    af_parts = []
    if abs(speed - 1.0) > 1e-4:
        af_parts.append(build_atempo_chain(speed))
    if abs(volume - 1.0) > 1e-4:
        af_parts.append(f"volume={volume:.4f}")
    af_parts.append(f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json")

    res = run_cmd(
        [
            ffmpeg,
            "-hide_banner",
            "-ss",
            f"{start:.4f}",
            "-t",
            f"{raw_duration:.4f}",
            "-i",
            str(source),
            "-vn",
            "-af",
            ",".join(af_parts),
            "-f",
            "null",
            "-",
        ],
        check=False,
    )
    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", res.stderr, flags=re.DOTALL)
    if not matches:
        return None
    data = json.loads(matches[-1])
    try:
        vals = {
            "measured_I": float(data["input_i"]),
            "measured_TP": float(data["input_tp"]),
            "measured_LRA": float(data["input_lra"]),
            "measured_thresh": float(data["input_thresh"]),
            "offset": float(data["target_offset"]),
        }
        if any(math.isinf(v) or math.isnan(v) for v in vals.values()):
            return None
        # Very quiet/silent clips should not be boosted by +60 dB of noise
        if vals["measured_I"] < -55.0:
            return None
        return vals
    except Exception:
        return None


def normalize_clip(
    ffmpeg: str,
    ffprobe: str,
    clip: Dict[str, Any],
    clip_idx: int,
    target: Dict[str, Any],
    clips_dir: Path,
    workspace: Path,
) -> Dict[str, Any]:
    source = resolve_source_path(clip["source"], workspace)
    if not source.exists():
        raise FileNotFoundError(f"Clip #{clip_idx} source not found: {source}")

    meta = probe_video(ffprobe, source)
    src_dur = float(meta["duration_sec"])
    start = float(clip.get("start", 0.0))
    end = float(clip.get("end", src_dur))
    speed = float(clip.get("speed", 1.0))
    if speed <= 0:
        raise ValueError(f"Clip #{clip_idx} speed must be > 0, got {speed}")
    if start < 0 or end <= start or end > src_dur + 0.05:
        raise ValueError(
            f"Clip #{clip_idx} ({source.name}) invalid range [{start}, {end}] for duration {src_dur}s"
        )
    end = min(end, src_dur)
    raw_dur = end - start
    out_dur = raw_dur / speed

    width = int(target["width"])
    height = int(target["height"])
    fps = float(target["fps"])
    aspect_mode = clip.get("aspect_mode", target.get("aspect_mode", "cover"))
    sr = int(target.get("audio_sample_rate", 48000))
    ch = int(target.get("audio_channels", 2))
    target_i = float(target.get("audio_lufs", -14.0))
    target_tp = float(target.get("audio_tp", -1.5))
    target_lra = float(target.get("audio_lra", 11.0))
    crf = int(target.get("crf", 18))
    preset = str(target.get("preset", "medium"))

    has_audio = bool(meta["audio"].get("present")) and clip.get("audio_mode", "clip") != "mute"
    volume = float(clip.get("volume", 1.0))

    vf = build_video_scale_filter(width, height, fps, aspect_mode, speed)

    extra = filters(clip, target, out_dur)
    if extra:
        vf += "," + extra

    # Optional individual clip fade-in / fade-out (dip to black)
    t_in = clip.get("transition_in") or {}
    t_out = clip.get("transition_out") or {}
    if t_in.get("type") == "fade" and float(t_in.get("duration", 0)) > 0:
        fd = min(float(t_in["duration"]), out_dur * 0.45)
        vf += f",fade=t=in:st=0:d={fd:.3f}"
    if t_out.get("type") == "fade" and float(t_out.get("duration", 0)) > 0:
        fd = min(float(t_out["duration"]), out_dur * 0.45)
        vf += f",fade=t=out:st={max(0.0, out_dur - fd):.3f}:d={fd:.3f}"

    out_clip = clips_dir / f"clip_{clip_idx:03d}.mp4"
    cmd: List[str] = [
        ffmpeg,
        "-hide_banner",
        "-v",
        "error",
        "-y",
        "-ss",
        f"{start:.4f}",
        "-t",
        f"{raw_dur:.4f}",
        # Avoid a decoder stall on short H.264 trims with FFmpeg 8.
        "-threads", "1",
        "-i",
        str(source),
    ]

    if has_audio:
        af_parts = []
        if abs(speed - 1.0) > 1e-4:
            af_parts.append(build_atempo_chain(speed))
        if abs(volume - 1.0) > 1e-4:
            af_parts.append(f"volume={volume:.4f}")

        # Two-pass loudnorm when clip is long enough (>= 1.2s), single-pass otherwise
        measured = (
            measure_clip_loudnorm(ffmpeg, source, start, raw_dur, speed, volume, target_i, target_tp, target_lra)
            if out_dur >= 1.2
            else None
        )
        if measured:
            af_parts.append(
                f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:"
                f"measured_I={measured['measured_I']:.2f}:"
                f"measured_TP={measured['measured_TP']:.2f}:"
                f"measured_LRA={measured['measured_LRA']:.2f}:"
                f"measured_thresh={measured['measured_thresh']:.2f}:"
                f"offset={measured['offset']:.2f}:linear=true"
            )
        else:
            af_parts.append(f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}")

        if t_in.get("type") == "fade" and float(t_in.get("duration", 0)) > 0:
            fd = min(float(t_in["duration"]), out_dur * 0.45)
            af_parts.append(f"afade=t=in:st=0:d={fd:.3f}")
        if t_out.get("type") == "fade" and float(t_out.get("duration", 0)) > 0:
            fd = min(float(t_out["duration"]), out_dur * 0.45)
            af_parts.append(f"afade=t=out:st={max(0.0, out_dur - fd):.3f}:d={fd:.3f}")

        af_parts.append(f"aresample={sr}")
        af_parts.append("asetpts=PTS-STARTPTS")
        af_parts.append(f"apad=whole_dur={out_dur:.4f}")
        af_parts.append(f"atrim=0:{out_dur:.4f}")

        cmd += [
            "-vf",
            vf,
            "-af",
            ",".join(af_parts),
            "-t",
            f"{out_dur:.4f}",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-r",
            f"{fps:.6g}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            str(sr),
            "-ac",
            str(ch),
            str(out_clip),
        ]
    else:
        # Synthesize clean silent stereo audio track matching exact clip duration
        ch_layout = "stereo" if ch == 2 else "mono"
        cmd += [
            "-f",
            "lavfi",
            "-t",
            f"{out_dur:.4f}",
            "-i",
            f"anullsrc=channel_layout={ch_layout}:sample_rate={sr}",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-vf",
            vf,
            "-t",
            f"{out_dur:.4f}",
            "-c:v",
            "libx264",
            "-preset",
            preset,
            "-crf",
            str(crf),
            "-pix_fmt",
            "yuv420p",
            "-r",
            f"{fps:.6g}",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            str(sr),
            "-ac",
            str(ch),
            "-shortest",
            str(out_clip),
        ]

    run_cmd(cmd)
    clip_meta = probe_video(ffprobe, out_clip)
    return {
        "path": out_clip,
        "duration": float(clip_meta["video"]["duration_sec"]),
        "transition_to_next": clip.get("transition_to_next") or {"type": "cut", "duration": 0.0},
    }


def assemble_clips(
    ffmpeg: str,
    normalized_clips: List[Dict[str, Any]],
    out_path: Path,
    target: Dict[str, Any],
    background_audio: Optional[Dict[str, Any]],
    workspace: Path,
) -> None:
    """Assemble normalized clips with hard cuts or xfade transitions, plus optional background audio."""
    fps = float(target["fps"])
    sr = int(target.get("audio_sample_rate", 48000))
    ch = int(target.get("audio_channels", 2))
    crf = int(target.get("crf", 18))
    preset = str(target.get("preset", "medium"))
    target_i = float(target.get("audio_lufs", -14.0))
    target_tp = float(target.get("audio_tp", -1.5))
    target_lra = float(target.get("audio_lra", 11.0))

    if len(normalized_clips) == 1:
        assembled_tmp = normalized_clips[0]["path"]
        total_dur = normalized_clips[0]["duration"]
    else:
        has_xfade = any(
            (c["transition_to_next"].get("type", "cut") in VALID_XFADES)
            and float(c["transition_to_next"].get("duration", 0.0)) > 0.01
            for c in normalized_clips[:-1]
        )

        assembled_tmp = out_path.parent / "_assembled_tmp.mp4"
        if not has_xfade:
            # Fast, frame-accurate concat filter re-encode (prevents timestamp drift)
            cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y"]
            for c in normalized_clips:
                cmd += ["-i", str(c["path"])]
            concat_inputs = "".join(f"[{i}:v][{i}:a]" for i in range(len(normalized_clips)))
            fc = f"{concat_inputs}concat=n={len(normalized_clips)}:v=1:a=1[vout][aout]"
            cmd += [
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                preset,
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-r",
                f"{fps:.6g}",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(assembled_tmp),
            ]
            run_cmd(cmd)
            total_dur = sum(c["duration"] for c in normalized_clips)
        else:
            # Chain xfade + acrossfade filters
            cmd = [ffmpeg, "-hide_banner", "-v", "error", "-y"]
            for c in normalized_clips:
                cmd += ["-i", str(c["path"])]

            filter_lines = []
            for i in range(len(normalized_clips)):
                filter_lines.append(f"[{i}:v]fps={fps:.6g},settb=AVTB[v{i}]")
                filter_lines.append(f"[{i}:a]aformat=sample_rates={sr}:channel_layouts={'stereo' if ch == 2 else 'mono'}[a{i}]")

            cur_v = "v0"
            cur_a = "a0"
            cur_dur = normalized_clips[0]["duration"]

            for i in range(1, len(normalized_clips)):
                tr = normalized_clips[i - 1]["transition_to_next"]
                tr_type = tr.get("type", "cut")
                tr_dur = float(tr.get("duration", 0.0))
                if tr_type not in VALID_XFADES or tr_dur <= 0.01:
                    filter_lines.append(
                        f"[{cur_v}][{cur_a}][v{i}][a{i}]concat=n=2:v=1:a=1[join{i}][ax{i}];[join{i}]fps={fps:.6g},settb=AVTB[vx{i}]"
                    )
                    cur_v, cur_a = f"vx{i}", f"ax{i}"
                    cur_dur += normalized_clips[i]["duration"]
                    continue

                next_dur = normalized_clips[i]["duration"]
                tr_dur = min(tr_dur, cur_dur * 0.45, next_dur * 0.45)
                offset = max(0.0, cur_dur - tr_dur)

                out_v = f"vx{i}"
                out_a = f"ax{i}"
                filter_lines.append(
                    f"[{cur_v}][v{i}]xfade=transition={tr_type}:duration={tr_dur:.4f}:offset={offset:.4f}[{out_v}]"
                )
                filter_lines.append(f"[{cur_a}][a{i}]acrossfade=d={tr_dur:.4f}:c1=tri:c2=tri[{out_a}]")
                cur_v = out_v
                cur_a = out_a
                cur_dur = offset + next_dur

            cmd += [
                "-filter_complex",
                ";".join(filter_lines),
                "-map",
                f"[{cur_v}]",
                "-map",
                f"[{cur_a}]",
                "-c:v",
                "libx264",
                "-preset",
                preset,
                "-crf",
                str(crf),
                "-pix_fmt",
                "yuv420p",
                "-r",
                f"{fps:.6g}",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                str(assembled_tmp),
            ]
            run_cmd(cmd)
            total_dur = cur_dur

    # Optional background audio mix + final master loudnorm + faststart
    bg_source = background_audio.get("source") if background_audio else None
    if bg_source:
        bg_path = resolve_source_path(bg_source, workspace)
        if not bg_path.exists():
            raise FileNotFoundError(f"Background audio source not found: {bg_path}")
        bg_start = float(background_audio.get("start", 0.0))
        bg_vol = float(background_audio.get("volume", 0.35))
        replace_audio = bool(background_audio.get("replace_clip_audio", False))

        if replace_audio:
            fc = (
                f"[1:a]atrim=start={bg_start:.4f}:duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
                f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra},"
                f"aresample={sr},asetpts=PTS-STARTPTS,atrim=0:{total_dur:.4f}[aout]"
            )
        else:
            fc = (
                f"[1:a]atrim=start={bg_start:.4f}:duration={total_dur:.4f},asetpts=PTS-STARTPTS,"
                f"volume={bg_vol:.4f},aresample={sr}[bg];"
                f"[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2,"
                f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra},"
                f"aresample={sr},asetpts=PTS-STARTPTS,atrim=0:{total_dur:.4f}[aout]"
            )
        run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-i",
                str(assembled_tmp),
                "-stream_loop",
                "-1",
                "-i",
                str(bg_path),
                "-filter_complex",
                fc,
                "-map",
                "0:v:0",
                "-map",
                "[aout]",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                str(sr),
                "-ac",
                str(ch),
                "-movflags",
                "+faststart",
                "-shortest",
                str(out_path),
            ]
        )
    else:
        # Finalize with +faststart and exact A/V stream alignment
        run_cmd(
            [
                ffmpeg,
                "-hide_banner",
                "-v",
                "error",
                "-y",
                "-i",
                str(assembled_tmp),
                "-c:v",
                "copy",
                "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra},aresample={sr}",
                "-c:a", "aac", "-b:a", "192k",
                "-movflags",
                "+faststart",
                "-shortest",
                str(out_path),
            ]
        )

    tmp_file = out_path.parent / "_assembled_tmp.mp4"
    if tmp_file.exists() and tmp_file.resolve() != out_path.resolve():
        tmp_file.unlink()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Render output/edl.json into output/final.mp4.")
    parser.add_argument("--edl", type=Path, default=WORKSPACE_ROOT / "output" / "edl.json", help="Path to EDL JSON.")
    parser.add_argument("--out", type=Path, default=WORKSPACE_ROOT / "output" / "final.mp4", help="Output MP4 path.")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE_ROOT, help="Workspace root.")
    parser.add_argument("--dry-run", action="store_true", help="Validate EDL without rendering.")
    parser.add_argument("--overwrite", action="store_true", help="Replace an existing output")
    parser.add_argument("--realesrgan", type=Path, help="Path to trusted realesrgan-ncnn-vulkan executable")
    args = parser.parse_args(argv)
    if args.realesrgan and not args.realesrgan.is_file():
        parser.error("Real-ESRGAN executable not found")

    workspace = args.workspace.resolve()
    edl_path = args.edl.resolve()
    if not edl_path.exists():
        raise FileNotFoundError(f"EDL not found: {edl_path}")

    edl = json.loads(edl_path.read_text(encoding="utf-8"))
    clips = edl.get("clips", [])
    if not clips:
        raise ValueError("EDL contains no clips.")

    ref_str = edl.get("reference_video")
    ref_path = resolve_source_path(ref_str, workspace) if ref_str else None
    protected = [resolve_source_path(c["source"], workspace) for c in clips]
    if ref_path:
        protected.append(ref_path)

    bg = (edl.get("background_audio") or {}).get("source")
    if bg:
        protected.append(resolve_source_path(bg, workspace))
    out_path = ensure_safe_output_path(args.out, protected, workspace)
    if out_path.suffix.lower() != ".mp4":
        raise ValueError("Expected an MP4 output")

    ffmpeg, ffprobe = get_ffmpeg_binaries()

    # Fill missing target specs automatically from reference_video if provided
    target = dict(edl.get("target") or {})
    if ref_path and ref_path.exists():
        ref_meta = probe_video(ffprobe, ref_path)["video"]
        target.setdefault("width", ref_meta["width"])
        target.setdefault("height", ref_meta["height"])
        target.setdefault("fps", ref_meta["fps"])
    target.setdefault("width", 1080)
    target.setdefault("height", 1920)
    target.setdefault("fps", 30.0)
    target.setdefault("aspect_mode", "cover")
    target.setdefault("audio_lufs", -14.0)
    target.setdefault("audio_tp", -1.5)
    target.setdefault("audio_lra", 11.0)
    target.setdefault("audio_sample_rate", 48000)
    target.setdefault("audio_channels", 2)
    target.setdefault("crf", 18)
    target.setdefault("preset", "medium")

    options = edl.get("captions") or {}
    subtitles(options, target, options.get("cues", []))
    if options.get("whisper") and not find_spec("faster_whisper"):
        raise RuntimeError("Install requirements-captions.txt inside .venv for automatic captions")
    if out_path.exists() and not args.overwrite:
        raise FileExistsError(f"Choose another output or explicitly pass --overwrite: {out_path}")
    for clip, path in zip(clips, protected):
        if not path.is_file():
            raise FileNotFoundError(path)
        if not 0.001 <= float(clip.get("speed", 1)) <= 1000:
            raise ValueError("Invalid speed")
        if args.realesrgan and "end" not in clip:
            raise ValueError("AI upscaling requires explicit trim endpoints")
        if "end" in clip and not 0 <= float(clip.get("start", 0)) < float(clip["end"]):
            raise ValueError("Invalid trim interval")
        filters(clip, target, 1)
        if (clip.get("transition_to_next") or {}).get("type", "cut") not in VALID_XFADES | {"cut"}:
            raise ValueError("Unsupported transition")
    if args.dry_run:
        print(f"EDL valid: {len(clips)} clips -> {out_path} ({target['width']}x{target['height']} @ {target['fps']} fps)")
        return 0

    print(f"Rendering {len(clips)} clips to {out_path.name} ({target['width']}x{target['height']} @ {target['fps']} fps, {target['audio_lufs']} LUFS)...")
    with tempfile.TemporaryDirectory(dir=out_path.parent) as tmp:
        clips_dir = Path(tmp)
        normalized = []
        for idx, clip in enumerate(clips, start=1):
            print(f"  [{idx}/{len(clips)}] Normalizing {Path(clip['source']).name} [{clip.get('start', 0)}s -> {clip.get('end')}s]...")
            if args.realesrgan:
                source = protected[idx-1]
                start = float(clip.get("start", 0))
                length = float(clip["end"]) - start
                intermediate = clips_dir / "upscaled.mkv"
                meta = probe_video(ffprobe, source)
                if start+length > meta["duration_sec"]+.05:
                    raise ValueError("Trim exceeds source duration")
                upscale(ffmpeg, args.realesrgan.resolve(), source, intermediate,
                        start, length, meta["video"]["fps"])
                clip = dict(clip, source=str(intermediate), start=0, end=length)
            normalized.append(normalize_clip(ffmpeg, ffprobe, clip, idx, target, clips_dir, workspace))
            if args.realesrgan:
                intermediate.unlink()

        print("Assembling final timeline...")
        assemble_clips(ffmpeg, normalized, clips_dir / "mix.mp4", target, edl.get("background_audio"), workspace)

        result = clips_dir / "mix.mp4"
        if options.get("cues") or options.get("whisper"):
            caption_video(ffmpeg, result, clips_dir / "captioned.mp4", options, target)
            result = clips_dir / "captioned.mp4"
        result.replace(out_path)

    print("Verifying final output with ffprobe...")
    ver = verify_video_file(out_path, ref_path, target=target)
    ver_path = ensure_safe_output_path(out_path.with_suffix(".verification.json") if out_path.name != "final.mp4" else out_path.parent / "verification.json", protected, workspace)
    ver_path.write_text(json.dumps(ver, indent=2), encoding="utf-8")

    print(
        f"\nVerification: {'PASS' if ver['passed'] else 'FAIL'} | "
        f"V={ver['video_duration_sec']}s A={ver['audio_duration_sec']}s "
        f"(drift={ver['av_drift_sec']}s) | Loudness={ver['loudness'].get('integrated_lufs')} LUFS"
    )
    if ver["passed"]:
        print(f"Output ready: {out_path}")
    return 0 if ver["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
