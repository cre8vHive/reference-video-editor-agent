"""Dry-run or render every approved style in a plan directory."""
import argparse
from pathlib import Path

from media_env import WORKSPACE_ROOT
from plan_styles import STYLES
from render_edl import main as render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plans", type=Path, default=WORKSPACE_ROOT/"output/styles")
    parser.add_argument("--styles", nargs="+", choices=STYLES)
    parser.add_argument("--render", action="store_true", help="Render after successful preflight")
    parser.add_argument("--realesrgan", type=Path)
    args = parser.parse_args()
    names = args.styles or [s for s in STYLES if (args.plans/s/"edl.json").is_file()]
    if not names:
        parser.error("No style plans found")
    commands = []
    for name in dict.fromkeys(names):
        folder = args.plans/name
        cmd = ["--edl", str(folder/"edl.json"), "--out", str(folder/"final.mp4")]
        if args.realesrgan:
            cmd += ["--realesrgan", str(args.realesrgan)]
        render(cmd + ["--dry-run"])
        commands.append(cmd)
    if args.render:
        for cmd in commands:
            if render(cmd):
                raise SystemExit(1)


if __name__ == "__main__":
    main()
