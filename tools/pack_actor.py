# SPDX-License-Identifier: GPL-3.0-or-later
"""Pack a four-second portrait and its measured face track. Run outside Blender."""

import argparse, json, os, subprocess, tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--start", type=float, default=0)
    parser.add_argument("--crop", default="crop=ih*9/16:ih", help="FFmpeg crop filter for a 9:16 frame")
    args = parser.parse_args()
    addon = Path(__file__).resolve().parents[1] / "blender_easy_lens"
    worker = Path.home() / ".blender-easy-lens" / "Tracking"
    exe = worker / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    with tempfile.TemporaryDirectory() as d:
        out = Path(d)
        clip = out / "portrait.mp4"
        track = out / "track.json"
        cmd = ["ffmpeg", "-nostdin", "-v", "error"]
        subprocess.run(
            [
                *cmd,
                "-i",
                str(args.source.resolve()),
                "-ss",
                str(args.start),
                "-t",
                "4",
                "-an",
                "-vf",
                args.crop + ",fps=24,scale=450:800:flags=lanczos",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                str(clip),
            ],
            check=True,
        )
        subprocess.run(
            [
                str(exe),
                "-I",
                str(addon / "tracker.py"),
                str(worker / "face_landmarker.task"),
                "clip",
                str(clip),
                str(track),
                "crop",
            ],
            check=True,
        )
        frames = [entry[0] for entry in json.loads(track.read_text())["frames"]]
        if len(frames) != 96 or not all(frames):
            raise ValueError("Choose 4 seconds with a face continuously visible.")
        subprocess.run(
            [
                *cmd,
                "-i",
                str(clip),
                "-vf",
                "scale=360:640:flags=lanczos,tile=12x8",
                "-frames:v",
                "1",
                "-q:v",
                "2",
                "-pix_fmt",
                "yuvj444p",
                str(out / "portrait.jpg"),
            ],
            check=True,
        )
        (addon / "data" / "portrait.jpg").write_bytes((out / "portrait.jpg").read_bytes())
        (addon / "data" / "portrait.json").write_text(json.dumps(frames, separators=(",", ":")))
        print("Review data/CREDITS.md and the portrait label before distributing.")


if __name__ == "__main__":
    main()
