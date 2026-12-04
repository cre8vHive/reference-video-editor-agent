"""Check environment readiness (Python, .venv, ffmpeg, ffprobe) and discover input videos."""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import sys
from pathlib import Path

from media_env import WORKSPACE_ROOT, discover_videos, get_ffmpeg_binaries, run_cmd


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify video agent environment and list input videos.")
    parser.add_argument("--workspace", type=Path, default=WORKSPACE_ROOT, help="Workspace root folder.")
    parser.add_argument("--json", action="store_true", help="Print output as JSON.")
    args = parser.parse_args()

    workspace = args.workspace.resolve()
    report = {
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "python_executable": sys.executable,
        "in_venv": sys.prefix != sys.base_prefix,
        "workspace": str(workspace),
        "ffmpeg": None,
        "ffprobe": None,
        "packages": {},
        "videos": discover_videos(workspace),
        "ready": True,
        "errors": [],
    }

    try:
        ff, fp = get_ffmpeg_binaries()
        ff_ver = run_cmd([ff, "-version"]).stdout.splitlines()[0]
        fp_ver = run_cmd([fp, "-version"]).stdout.splitlines()[0]
        report["ffmpeg"] = {"path": ff, "version": ff_ver}
        report["ffprobe"] = {"path": fp, "version": fp_ver}
    except Exception as exc:
        report["ready"] = False
        report["errors"].append(f"FFmpeg/FFprobe error: {exc}")

    for pkg in ("numpy", "scipy", "PIL", "static_ffmpeg", "yt_dlp"):
        try:
            mod = importlib.import_module(pkg)
            ver = getattr(mod, "__version__", None)
            if ver is None and pkg == "yt_dlp":
                ver = getattr(getattr(mod, "version", None), "__version__", "installed")
            report["packages"][pkg] = ver or "installed"
        except Exception as exc:
            report["packages"][pkg] = f"MISSING ({exc})"
            report["ready"] = False
            report["errors"].append(f"Missing package {pkg}")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("=== Video Agent Environment Check ===")
        print(f"OS         : {report['os']}")
        print(f"Python     : {report['python_version']} ({'venv' if report['in_venv'] else 'global'})")
        print(f"Executable : {report['python_executable']}")
        print(f"FFmpeg     : {report['ffmpeg']['version'] if report['ffmpeg'] else 'NOT FOUND'}")
        print(f"FFprobe    : {report['ffprobe']['version'] if report['ffprobe'] else 'NOT FOUND'}")
        print(f"Packages   : {report['packages']}")
        print("\n=== Discovered Videos ===")
        for role in ("reference", "raw", "unknown"):
            items = report["videos"][role]
            print(f"  {role.upper()} ({len(items)}):")
            for item in items:
                print(f"    - {item}")
        print(f"\nStatus: {'READY' if report['ready'] else 'NOT READY'}")
        if report["errors"]:
            for err in report["errors"]:
                print(f"  ERROR: {err}")

    return 0 if report["ready"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
