# SPDX-License-Identifier: GPL-3.0-or-later
"""Deterministic classic Blender add-on archive. Run from any directory."""

from pathlib import Path
import hashlib, zipfile

root = Path(__file__).resolve().parents[1]


def build():
    package = root / "blender_easy_lens"
    path = root / "dist" / "BlenderEasyLens-0.9.2.zip"
    path.parent.mkdir(exist_ok=True)
    assets = [p for p in package.iterdir() if p.suffix in (".py", ".js", ".glsl")]
    assets.extend(package / "data" / f"portrait.{ext}" for ext in ("jpg", "json"))
    assets.append(package / "data" / "CREDITS.md")
    with zipfile.ZipFile(path, "w") as z:
        for p in sorted(assets) + [root / "LICENSE"]:
            name = str(p.relative_to(root).as_posix()) if p.parent != root else "blender_easy_lens/LICENSE"
            info = zipfile.ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            z.writestr(info, p.read_bytes() if p.suffix == ".jpg" else p.read_text(encoding="utf-8").encode())
    sig = hashlib.sha256(path.read_bytes()).hexdigest() + "  " + path.name + "\n"
    path.with_suffix(".zip.sha256").write_bytes(sig.encode())
    print(sig.strip())


if __name__ == "__main__":
    build()
