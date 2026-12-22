"""Local FFmpeg integration tests using generated, disposable media only."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"scripts"))
from media_env import get_ffmpeg_binaries
from style_analysis import boundaries, grade, previews
from plan_styles import STYLES, plan


class Styles(unittest.TestCase):
    def test_transitions(self):
        frames = np.zeros((24, 32, 48, 3), np.uint8)
        for i in range(7):
            frames[8+i:, :, :8*i] = 150
        self.assertEqual(boundaries(frames, [], 2)[0][1], "wiperight")
        frames[8:15] = np.arange(7)[:, None, None, None]*25
        self.assertEqual(boundaries(frames, [], 2)[0][1], "fade")
        self.assertGreater(grade(frames[-1:], frames[:1])["brightness"], 0)

    def test_batch(self):
        ff, _ = get_ffmpeg_binaries()
        (ROOT/"output").mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/"output") as tmp:
            folder = Path(tmp)
            video = folder/"fixture.mp4"
            subprocess.run([ff, "-v", "error", "-f", "lavfi", "-i",
                            "testsrc2=size=320x180:rate=24:duration=3", "-f", "lavfi",
                            "-i", "sine=duration=3", "-c:v", "libx264", "-c:a", "aac", str(video)], check=True)
            item = dict(metadata=dict(file=str(video), duration_sec=3,
                                      video=dict(width=320, height=180, fps=24)),
                        audio_rhythm={}, scenes=dict(cut_timestamps=[1, 2]))
            report = dict(reference=item, raw_footage=[item])
            frames = previews(ff, video)
            for name in STYLES:
                edl = plan(name, report, frames, ff, enhance=True)
                if name == "reference":
                    self.assertEqual(len(edl["clips"]), 3)
                    edl["clips"][1]["transition_to_next"] = dict(type="fade", duration=.2)
                edl["captions"]["cues"] = [dict(start=.1, end=.95, text="Test", highlight=True)]
                (folder/name).mkdir()
                (folder/name/"edl.json").write_text(json.dumps(edl), encoding="utf8")
            subprocess.run([sys.executable, "-B", str(ROOT/"scripts/render_styles.py"),
                            "--plans", tmp, "--render"], check=True)
            for name in STYLES:
                result = json.loads((folder/name/"verification.json").read_text())
                self.assertTrue(result["passed"])
                self.assertLess(abs(result["video_duration_sec"]-(2.8 if name=="reference" else 3)), .12)
            self.assertEqual(plan("minimal", report, frames, ff, uhd=True)["target"]["width"], 3840)


if __name__ == "__main__":
    unittest.main()
