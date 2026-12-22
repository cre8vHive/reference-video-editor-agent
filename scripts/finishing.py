"""Per-shot filters and timed ASS overlays for the assembled timeline."""
import re
import subprocess
from tempfile import TemporaryDirectory
from pathlib import Path

from media_env import WORKSPACE_ROOT


def upscale(ffmpeg, executable, source, destination, start, length, fps):
    """Run the optional Vulkan Real-ESRGAN CLI on one selected range at a time."""
    with TemporaryDirectory(dir=destination.parent) as tmp:
        frames, enhanced = Path(tmp)/"frames", Path(tmp)/"enhanced"
        frames.mkdir()
        enhanced.mkdir()
        subprocess.run([ffmpeg, "-v", "error", "-ss", str(start), "-t", str(length),
                        "-threads", "1", "-i", str(source), "-vf", f"fps={fps}",
                        str(frames/"%08d.png")], check=True)
        subprocess.run([str(executable), "-i", str(frames), "-o", str(enhanced),
                        "-n", "realesr-animevideov3", "-s", "2", "-f", "png"],
                       cwd=executable.parent, check=True)
        if not any(frames.iterdir()) or any(not (enhanced/f.name).is_file() for f in frames.iterdir()):
            raise RuntimeError("Real-ESRGAN did not produce all requested frames")
        subprocess.run([ffmpeg, "-v", "error", "-framerate", str(fps), "-i",
                        str(enhanced/"%08d.png"), "-ss", str(start), "-t", str(length),
                        "-i", str(source), "-map", "0:v", "-map", "1:a:0?",
                        "-c:v", "ffv1", "-c:a", "pcm_s16le", str(destination)], check=True)


def filters(clip, target, duration):
    parts = []
    if target.get("stabilize"):
        parts.append("deshake")
    if target.get("enhance"):
        parts.extend(["hqdn3d=2:1.5:3:2", "unsharp=5:5:0.55"])
    grade = clip.get("grade")
    if grade:
        b, c, s = [float(grade.get(k, v)) for k, v in
                   (("brightness", 0), ("contrast", 1), ("saturation", 1))]
        r, g, blue = map(float, grade.get("balance", [0]*3))
        parts.extend([f"eq=brightness={b}:contrast={c}:saturation={s}",
                      f"colorbalance=rm={r}:gm={g}:bm={blue}"])
    effect = clip.get("effect")
    w, h = int(target["width"]), int(target["height"])
    fps = float(target["fps"])
    if effect == "punch":
        parts.append(f"zoompan=z='1+0.14*on/{max(1, duration*fps)}':x='iw/2-iw/zoom/2':"
                     f"y='ih/2-ih/zoom/2':d=1:s={w}x{h}:fps={fps}")
    elif effect == "shake":
        parts.append(f"scale={w+48}:{h+48},crop={w}:{h}:24+18*sin(41*t):24+16*cos(33*t),setsar=1")
    elif effect == "blur":
        parts.append("tmix=frames=3:weights='1 2 4'")
    elif effect:
        raise ValueError(f"Unknown effect {effect}")
    return ",".join(parts)


def stamp(seconds):
    minutes, cs = divmod(round(float(seconds)*100), 6000)
    hours, minute = divmod(minutes, 60)
    return f"{hours}:{minute:02}:{cs//100:02}.{cs%100:02}"


def subtitles(options, target, cues):
    w, h = int(target["width"]), int(target["height"])
    size = int(options.get("size", min(w, h)*.07))
    font = options.get("font", "Arial")
    colour = options.get("color", "FFFFFF").lstrip("#")
    if not re.fullmatch(r"[\w .-]+", font) or not re.fullmatch("[0-9a-fA-F]{6}", colour):
        raise ValueError("Expected a font name and six-digit RGB colour")
    bgr = colour[4:] + colour[2:4] + colour[:2]
    lines = [f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Main,{font},{size},&H00{bgr},&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,{max(1,size//18)},0,2,10,10,0,1
[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text"""]
    for cue in cues:
        start, end = float(cue["start"]), float(cue["end"])
        if not 0 <= start < end:
            raise ValueError("Invalid caption interval")
        x, y = w//2, round(h*float(cue.get("y", options.get("y", .82))))
        pos = rf"\pos({x},{y})"
        animations = {
            "none": pos, "fade": pos+r"\fad(90,90)",
            "slide": rf"\move({x},{y+size},{x},{y},0,180)",
            "pop": pos+r"\fscx65\fscy65\t(0,100,\fscx100\fscy100)",
            "bounce": pos+r"\fscx75\fscy75\t(0,90,\fscx115\fscy115)\t(90,175,\fscx100\fscy100)",
        }
        tag = animations[cue.get("animation", options.get("animation", "fade"))]
        text = str(cue["text"]).translate(str.maketrans("\\{}","＼（）"))
        text = r"\N".join(text.splitlines())
        if cue.get("highlight"):
            tag += r"\1c&H00FFFF&"
        lines.append(f"Dialogue: 0,{stamp(start)},{stamp(end)},Main,,0,0,0,,{{{tag}}}{text}")
    return "\n".join(lines)+"\n"


def caption_video(ffmpeg, source, destination, options, target):
    cues = list(options.get("cues", []))
    if options.get("whisper"):
        from faster_whisper import WhisperModel
        model = WhisperModel(options["whisper"], device="cpu", compute_type="int8",
                             download_root=str(WORKSPACE_ROOT/"output/models"))
        segments, _ = model.transcribe(str(source), word_timestamps=True,
                                       language=options.get("language"))
        keywords = {word.casefold() for word in options.get("keywords", [])}
        for segment in segments:
            for word in segment.words or []:
                if word.end > word.start:
                    text = word.word.strip()
                    cues.append(dict(start=word.start, end=word.end, text=text,
                                     highlight=text.strip(".,!?").casefold() in keywords))
    # Relative basename avoids FFmpeg filter escaping of Windows drive letters.
    ass = destination.with_suffix(".ass")
    ass.write_text(subtitles(options, target, cues), encoding="utf-8")
    subprocess.run([ffmpeg, "-v", "error", "-n", "-i", str(source), "-vf", "ass="+ass.name,
                    "-c:v", "libx264", "-crf", str(target["crf"]), "-preset", target["preset"],
                    "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
                    str(destination)], cwd=destination.parent, check=True)
