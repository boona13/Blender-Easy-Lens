# SPDX-License-Identifier: GPL-3.0-or-later
"""Screen placement, planar clip anchors and a synthetic receiver for the local Tabletop rig."""

import hashlib, json, math, os, subprocess, tempfile
from functools import lru_cache
from pathlib import Path
import numpy as np
from mathutils import Matrix

W, H, F = 450, 800, 810.0


def active(c):
    return c.mode == "TABLE" and c.body_slot == "OFF" and not c.use_hand


def read_at(file, offset):
    if hasattr(os, "pread"):
        return os.pread(file.fileno(), W * H * 4, offset)
    old = file.tell()
    try:
        file.seek(offset)
        return file.read(W * H * 4)
    finally:
        file.seek(old)


def identify(a):
    if not a.raw or not a.count:
        return None
    if not getattr(a, "clip_signature", None):
        # Sample the same three frames as the worker, leaving the decoder position intact.
        sig = hashlib.sha256()
        for i in (0, a.count // 2, a.count - 1):
            sig.update(read_at(a.raw, i * W * H * 4))
        a.clip_signature = sig.hexdigest()
    return a.clip_signature


@lru_cache(maxsize=4)
def parsed(data):
    try:
        payload = json.loads(data)
        if not 1 <= len(payload["rows"]) <= 720:
            return None
        for sample in payload["rows"]:
            if sample is None:
                continue
            x, y, scale, angle = sample
            if not (0 <= x < W and 0 <= y < H and 0.2 < scale < 5 and abs(angle) < 4):
                return None
        return payload["clip"], payload["rows"]
    except (ValueError, KeyError, TypeError):
        return None


def cancel(a):
    if getattr(a, "solve_proc", None):
        if a.solve_proc.poll() is None:
            a.solve_proc.kill()
        a.solve_proc.wait()
        a.solve_file.close()
        a.solve_proc = None
    a.clip_signature = None
    a.solve_msg = ""


def begin(a, c):
    from .actor import helper

    if not active(c) or not a.raw or not a.count or a.stream:
        raise ValueError("Use a recorded MP4 clip.")
    exe = helper()[0]
    cancel(a)
    a.playing = False
    c.place = False
    fd = a.raw.fileno()
    fp = tempfile.TemporaryFile()
    try:
        a.solve_proc = subprocess.Popen(
            [
                exe,
                "-I",
                str(Path(__file__).with_name("plane_worker.py")),
                str(a.raw.name if os.name == "nt" else fd),
                str(a.count),
                str(a.cursor),
                str(c.pin_x * W),
                str(c.pin_y * H),
            ],
            pass_fds=() if os.name == "nt" else (fd,),
            stdin=subprocess.DEVNULL,
            stdout=fp,
            stderr=subprocess.DEVNULL,
        )
    except Exception:
        fp.close()
        raise
    a.solve_file = fp
    a.solve_msg = "Tracking patch…"


def poll(a, c):
    job = getattr(a, "solve_proc", None)
    if not job or job.poll() is None:
        return False
    try:
        a.solve_file.seek(0)
        data = a.solve_file.read(90000).decode()
        pack = parsed(data)
        if not job.returncode and pack and pack[0] == identify(a) and len(pack[1]) == a.count:
            good = sum(r is not None for r in pack[1])
            if good >= min(4, a.count) and good > 1:
                c.plane_track = data
                a.solve_msg = ""
                return True
        a.solve_msg = "No lock. Pick more texture."
    finally:
        a.solve_file.close()
        a.solve_proc = None
    return True


def placement(a, c):
    msg = getattr(a, "solve_msg", "")
    x, y, scale, turn = c.pin_x * W, c.pin_y * H, 1, 0
    if c.plane_track and not a.stream:
        pack = parsed(c.plane_track)
        if pack and pack[0] == identify(a) and a.count == len(pack[1]):
            track = pack[1][a.cursor]
            if not track:
                return None, "Surface lost. Pick another point."
            x, y, scale, turn = track
            if not msg:
                msg = "Surface tracked"
        else:
            return None, "Different clip. Place again or clear."
    F = c.focal
    z = c.plane_dist / scale
    m = Matrix.Translation(((x - W / 2) * z / F, (H / 2 - y) * z / F, -z))
    m = (
        m
        @ Matrix.Rotation(c.plane_roll - turn, 4, "Z")
        @ Matrix.Rotation(c.plane_tilt, 4, "X")
        @ Matrix.Rotation(c.plane_yaw, 4, "Y")
    )
    return m, msg or ("Manual placement" if not a.stream else "Manual camera placement")


def click(a, c, px, py):
    cancel(a)
    c.pin_x = max(0, min(0.9999, px))
    c.pin_y = max(0, min(0.9999, py))
    c.plane_track = ""
    c.place = False


def geometry(c, m, verts, shades):
    points = []
    cols = []

    def quad(l, r, b, t, y, color):
        points.extend(((l, y, b), (r, y, b), (r, y, t), (l, y, b), (r, y, t), (l, y, t)))
        cols.extend((color,) * 6)

    radius = c.size * 0.66
    if c.plane_clip:
        e = c.size * 3
        quad(-e, e, -e, e, -0.001, (0, 0, 0, 0))
    if c.plane_grid:
        k = radius / 5
        for i in range(-5, 6):
            t = i * k
            v = 0.016 * k if i else 0.03 * k
            color = (0.15, 1, 0.86, 0.74) if i else (1, 0.89, 0.33, 0.96)
            quad(t - v, t + v, -radius, radius, 0.005, color)
            quad(-radius, radius, t - v, t + v, 0.005, color)
    opacity = c.shadow * math.exp(-max(0, c.plane_lift) * 4 / c.size)
    if opacity > 0.002:
        # Draw a single smooth contact patch on the same receiver as the depth mask.
        for j in range(48):
            for i in [None, j, j + 1]:
                a = math.pi * (i or 0) / 24
                f = 0 if i is None else radius
                points.append((f * math.cos(a), 0.012, f * 0.84 * math.sin(a)))
                cols.append((0.025, 0.012, 0.048, opacity if i is None else 0))
    if points:
        matrix = np.asarray(m, dtype="f")
        verts.append(np.asarray(points, "f") @ matrix[:3, :3].T + matrix[:3, 3])
        shades.append(np.asarray(cols, "f"))


def controls(panel, c, a):
    b = panel.box()
    b.label(text="Tabletop  /  Live only", icon="MESH_PLANE")
    row = b.row(align=True)
    row.prop(c, "place", toggle=True, text="Click in preview" if c.place else "Place")
    if not a.stream:
        button = row.row(align=True)
        button.enabled = bool(a.count) and not getattr(a, "solve_proc", None) and not c.plane_track
        button.operator("bel.control", text="Track patch").operation = "TRACK_PATCH"
    row.operator("bel.control", text="Clear").operation = "CLEAR_PATCH"
    if c.plane_track and not a.stream:
        pack = parsed(c.plane_track)
        if pack:
            b.label(text=f"Lock   {sum(v is not None for v in pack[1])} / {len(pack[1])} frames")
    b.prop(c, "focal")
    b.label(text="Horizontal FOV %.1f°" % math.degrees(2 * math.atan(W / (2 * c.focal))))
    for k in ("plane_dist", "plane_tilt", "plane_roll", "plane_yaw", "plane_lift", "shadow"):
        b.prop(c, k)
    row = b.row(align=True)
    row.prop(c, "plane_grid")
    row.prop(c, "plane_clip")
