"""Sample small RGB previews to estimate edit boundaries, colour and motion."""
import numpy as np
from scipy.ndimage import zoom
from scipy.signal import find_peaks

from media_env import run_cmd

RATE = 12


def previews(ffmpeg, path, rate=RATE, start=0, length=None):
    cmd = [ffmpeg, "-v", "error", "-ss", str(start), "-i", str(path)]
    if length:
        cmd += ["-t", str(length)]
    data = run_cmd(cmd + ["-vf", f"fps={rate},scale=48:32", "-pix_fmt", "rgb24",
                          "-f", "rawvideo", "-"], capture_text=False).stdout
    return np.frombuffer(data, np.uint8).reshape(-1, 32, 48, 3)


def boundaries(frames, cuts, duration):
    """Retain frame-accurate scene cuts unless a sampled transition spans them."""
    events = [(t, "cut", 0) for t in cuts]
    if len(frames) < 5:
        return events
    light = frames.mean(axis=(1, 2, 3))
    delta = np.abs(np.diff(frames.astype(np.int16), axis=0)).mean(axis=(1, 2, 3))
    candidates = []
    for sign, kind in [(1, "fadewhite"), (-1, "fadeblack")]:
        peaks, info = find_peaks(light * sign, prominence=55, width=0.5)
        for i, width in zip(peaks, info["widths"]):
            if width <= RATE / 2 and (light[i] > 230 if sign == 1 else light[i] < 22):
                candidates.append((i, kind, max(2, width * 2)))
    # Gradual transition between two relatively stable frames.
    edges = np.flatnonzero(np.diff(np.r_[False, delta > 5, False]))
    for a, b in edges.reshape(-1, 2):
        if not 3 <= b - a <= RATE or delta[a:b].max() > 2.2 * delta[a:b].mean():
            continue
        left, right = frames[[a, b]].astype(float)
        mid = frames[(a+b)//2].astype(float)
        distance = np.abs(right-left).mean()
        if distance < 28:
            continue
        if np.abs(mid - (left + right)/2).mean() < distance * .25:
            kind = "fade"
        else:
            # Which side of the midpoint has already switched to the new frame?
            diff = np.abs(mid-left) - np.abs(mid-right)
            x = diff[:, :24].mean() - diff[:, 24:].mean()
            y = diff[:16].mean() - diff[16:].mean()
            if max(abs(x), abs(y)) < distance:
                continue
            kind = ("wiperight" if x > 0 else "wipeleft") if abs(x) > abs(y) else (
                "wipedown" if y > 0 else "wipeup")
        candidates.append(((a+b)/2, kind, b-a))
    for i, kind, width in candidates:
        t, span = round(i/RATE, 4), round(width/RATE, 4)
        if min(t, duration-t) < .18:
            continue
        events = [e for e in events if abs(e[0]-t) > span/2 + .09]
        events.append((t, kind, span))
    return sorted(events)


def punch(frames):
    if len(frames) < 3:
        return False
    first, last = frames[[0, -1]].astype(float)
    error = np.abs(first-last).mean()
    if error < 6:
        return False
    enlarged = zoom(first[2:-2, 3:-3], (32/28, 48/42, 1), order=1)
    return np.abs(enlarged-last).mean() < .72 * error


def grade(ref, raw):
    """Bound the correction to avoid extreme casts on very different subjects."""
    def stats(images):
        rgb = images.astype(float)/255
        gray = rgb.mean(axis=-1, keepdims=True)
        return gray.mean(), gray.std(), (rgb-gray).std(), (rgb-gray).mean(axis=(0,1,2))

    if not len(raw) or not len(ref):
        return {}
    a, b, c, tint = stats(ref)
    x, y, z, base = stats(raw)
    return dict(brightness=round(float(np.clip(a-x, -.16, .16)), 4),
                contrast=round(float(np.clip((b+.05)/(y+.05), .75, 1.3)), 4),
                saturation=round(float(np.clip((c+.04)/(z+.04), .65, 1.45)), 4),
                balance=np.clip(tint-base, -.15, .15).round(4).tolist())
