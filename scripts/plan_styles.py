"""Generate editable, independent timelines from analyze_videos.py reports."""
import argparse
import json
from pathlib import Path

from media_env import WORKSPACE_ROOT, ensure_safe_output_path, get_ffmpeg_binaries
from style_analysis import RATE, boundaries, grade, previews, punch

# Nominal shot length, join, effect, caption animation
STYLES = {
    "reference": (None, "cut", None, "fade"),
    "single-flow": (None, "cut", None, "fade"),
    "cinematic": (4, "fade", None, "fade"),
    "viral": (1.15, "cut", "punch", "pop"),
    "professional": (3, "smoothleft", None, "slide"),
    "making-video": (1.8, "cut", None, "pop"),
    "dynamic": (1.5, "zoomin", "shake", "bounce"),
    "minimal": (5, "cut", None, "fade"),
}


def timeline(style, ref, raw, frames):
    duration = ref["metadata"]["duration_sec"]
    step, join, _, _ = STYLES[style]
    if style == "single-flow":
        return [(r["metadata"]["duration_sec"], "cut", 0) for r in raw]
    if style == "reference":
        events = boundaries(frames, ref["scenes"]["cut_timestamps"], duration)
    else:
        beats = ref["audio_rhythm"].get("beat_peaks_sec", [])
        events = []
        for i in range(1, int(duration/step)+1):
            t = step*i
            if style in ("viral", "dynamic", "making-video") and beats:
                beat = min(beats, key=lambda b: abs(b-t))
                if abs(beat-t) <= .22:
                    t = beat
            if t < duration-.4:
                events.append((t, join, .32 if join != "cut" else 0))
    shots = []
    prev = 0
    for t, kind, span in events + [(duration, "cut", 0)]:
        if t < duration and min(t-prev, duration-t) < .15:
            continue
        shots.append((t-prev, kind, span))
        prev = t
    return shots


def select_range(item, length, used):
    """Prefer unused footage, then favour loud moments within it."""
    limit = item["metadata"]["duration_sec"] - length
    energy = item["audio_rhythm"].get("energy_per_second", [])
    candidates = {0: 0, limit: 0}
    for a, b in used:
        candidates[max(0, a-length)] = 0
        candidates[min(b, limit)] = 0
    for sample in energy:
        t = max(0, min(limit, sample["sec"] + .5 - length/2))
        candidates[t] = max(candidates.get(t, 0), sample["energy"])

    def score(t):
        overlap = sum(max(0, min(t+length, b)-max(t, a)) for a, b in used)
        return (round(overlap, 4), -candidates[t], t)

    start = min(candidates, key=score)
    used.append((start, start+length))
    return start


def plan(style, report, frames, ffmpeg, uhd=False, enhance=False):
    ref, raw = report["reference"], report["raw_footage"]
    video = ref["metadata"]["video"]
    w, h = video["width"], video["height"]
    if uhd:
        w, h = (3840, 2160) if w > h else (2160, 3840 if h > w else 2160)
    target = dict(width=w, height=h, fps=video["fps"], enhance=enhance, audio_lufs=-14)
    shots = timeline(style, ref, raw, frames)
    clips = []
    used = {}
    elapsed = previous = 0
    _, _, effect, animation = STYLES[style]
    for i, (duration, kind, span) in enumerate(shots):
        # Centre each overlap on the reference boundary.
        overlap = min(span, .4*duration, .4*shots[i+1][0]) if span else 0
        wanted = duration + (previous+overlap)/2
        choices = raw[i % len(raw):] + raw[:i % len(raw)]
        item = next((r for r in choices if r["metadata"]["duration_sec"] >= wanted-.0001),
                    max(raw, key=lambda r: r["metadata"]["duration_sec"]))
        meta = item["metadata"]
        length = min(wanted, meta["duration_sec"])
        start = select_range(item, length, used.setdefault(meta["file"], []))
        clip = dict(source=meta["file"], start=round(start, 5), end=round(start+length, 5),
                    speed=length/wanted, transition_to_next=dict(type=kind, duration=overlap))
        if style == "reference":
            segment = frames[round(elapsed*RATE):round((elapsed+duration)*RATE)]
            samples = previews(ffmpeg, meta["file"], max(2, 2/length), start, length)
            clip["grade"] = grade(segment, samples)
            if punch(segment):
                clip["effect"] = "punch"
        elif style == "cinematic":
            clip["grade"] = dict(contrast=1.1, saturation=.85, balance=[.03, 0, -.03])
        elif effect and i % 2 == 0:
            clip["effect"] = effect
        clips.append(clip)
        previous = overlap
        elapsed += duration
    return dict(project=style, reference_video=ref["metadata"]["file"], target=target,
                captions=dict(animation=animation), clips=clips)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--analysis", type=Path, default=WORKSPACE_ROOT/"output/analysis/analysis.json")
    parser.add_argument("--styles", nargs="+", choices=STYLES, default=["reference"])
    parser.add_argument("--out", type=Path, default=WORKSPACE_ROOT/"output/styles")
    parser.add_argument("--4k", dest="uhd", action="store_true")
    parser.add_argument("--enhance", action="store_true")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--whisper", help="Local faster-whisper model directory or model name")
    group.add_argument("--captions", type=Path, help="JSON list of timed captions")
    args = parser.parse_args()
    report = json.loads(args.analysis.read_text(encoding="utf-8"))
    ffmpeg, _ = get_ffmpeg_binaries()
    frames = previews(ffmpeg, report["reference"]["metadata"]["file"]) if "reference" in args.styles else None
    for style in dict.fromkeys(args.styles):
        edl = plan(style, report, frames, ffmpeg, args.uhd, args.enhance)
        if args.whisper:
            edl["captions"]["whisper"] = args.whisper
        if args.captions:
            edl["captions"]["cues"] = json.loads(args.captions.read_text(encoding="utf-8"))
        path = ensure_safe_output_path(args.out/style/"edl.json")
        with path.open("x", encoding="utf-8") as output:
            json.dump(edl, output, indent=2)
        print(f"{path} ({len(edl['clips'])} shots)")


if __name__ == "__main__":
    main()
