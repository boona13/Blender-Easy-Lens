# SPDX-License-Identifier: GPL-3.0-or-later
"""Install the optional local tracking worker. Run with CPython 3.12, outside Blender."""

from pathlib import Path
import hashlib, os, sys, subprocess, urllib.request, venv

MODELS = {
    "face_landmarker": (
        "face_landmarker",
        "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff",
    ),
    "hand_landmarker": (
        "hand_landmarker",
        "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1",
    ),
    "pose_landmarker_lite": (
        "pose_landmarker",
        "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a",
    ),
}


def download(root):
    for name, (category, digest) in MODELS.items():
        p = root / (name + ".task")
        if p.exists() and hashlib.sha256(p.read_bytes()).hexdigest() == digest:
            continue
        url = f"https://storage.googleapis.com/mediapipe-models/{category}/{name}/float16/1/{name}.task"
        print("Downloading", name, flush=True)
        with urllib.request.urlopen(url, timeout=60) as f:
            data = f.read(32 * 1024 * 1024)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Checksum mismatch for " + name)
        temp = p.with_suffix(".partial")
        temp.write_bytes(data)
        temp.replace(p)


def main():
    root = Path.home() / ".blender-easy-lens" / "Tracking"
    root.mkdir(parents=True, exist_ok=True)
    download(root)
    env = root / "venv"
    if not env.exists():
        venv.create(env, with_pip=True)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run(
        [
            str(python),
            "-m",
            "pip",
            "install",
            "--only-binary=:all:",
            "-r",
            str(Path(__file__).resolve().parents[1] / "requirements.txt"),
        ],
        check=True,
    )
    subprocess.run(
        [str(python), "-I", "-c", 'import cv2,mediapipe,numpy;print("Tracking ready",mediapipe.__version__)'],
        check=True,
    )
    print("Restart Blender. Tracking Python:", python)


if __name__ == "__main__":
    main()
