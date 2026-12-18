# SPDX-License-Identifier: GPL-3.0-or-later
"""Face, hand and body analysis in an isolated Python environment. No network I/O."""

from pathlib import Path
import base64, cv2, numpy as np, mediapipe as mp, os, sys, subprocess, shutil, json, math
import importlib.util

# Python -I excludes user site packages and the script folder.
mod = importlib.util.spec_from_file_location("handtrack", Path(__file__).with_name("handtrack.py"))
ht = importlib.util.module_from_spec(mod)
mod.loader.exec_module(ht)
spec = importlib.util.spec_from_file_location("pose_worker", Path(__file__).with_name("pose_worker.py"))
pw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pw)


def pose_path():
    return Path(sys.argv[1]).with_name("pose_landmarker_lite.task")


cv2.setNumThreads(1)


def hands():
    return ht.detector(Path(sys.argv[1]).with_name("hand_landmarker.task"))


W, H, FPS = 450, 800, 24
vf = f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
if sys.argv[-1] == "fit":
    vf = f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1"


def detector():
    return mp.tasks.vision.FaceLandmarker.create_from_options(
        mp.tasks.vision.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=sys.argv[1]),
            running_mode=mp.tasks.vision.RunningMode.VIDEO,
            num_faces=2,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
        )
    )


def face_crop():
    v = mp.tasks.vision
    return v.FaceLandmarker.create_from_options(
        v.FaceLandmarkerOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=sys.argv[1]),
            running_mode=v.RunningMode.IMAGE,
            num_faces=1,
            min_face_detection_confidence=0.45,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
        )
    )


def face_mesh(p):
    # Coordinates in quarter pixels. The reference depth is the line between the eyes.
    z = sum(p[i].z for i in (33, 133, 263, 362)) * 0.25
    verts = np.array([(pt.x * W, (1 - pt.y) * H, (z - pt.z) * W) for pt in p[:468]])
    return base64.b64encode(np.clip(np.rint(verts * 4), -32000, 32000).astype("<i2").tobytes()).decode()


class Track:
    def __init__(self):
        self.prev = {}
        self.bodies = pw.Tracks()
        self.fingers = ht.Hands()

    def find(self, engine, palm, poses, extra, crop, rgb, ms):
        people = self.bodies.find(poses, rgb, ms, extra)
        fingers = self.fingers.find(palm, rgb, ms)
        for h in fingers:
            candidates = [
                (np.linalg.norm(np.subtract(h["p"][0][:2], b["p"][j][:2])) / b["unit"], b["slot"])
                for b in people
                for j in (15, 16)
                if b["p"][j][3] > 0.32
            ]
            if candidates and min(candidates)[0] < 24:
                h["owner"] = min(candidates)[1]
        r = engine.detect_for_video(
            mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)), ms
        )
        candidates = []
        for i in range(
            min(len(r.face_landmarks), len(r.facial_transformation_matrixes), len(r.face_blendshapes))
        ):
            nose = r.face_landmarks[i][1]
            for j, b in enumerate(people):
                dx = nose.x * W - b["p"][0][0]
                dy = (1 - nose.y) * H - b["p"][0][1]
                dist = math.hypot(dx, dy) / b["unit"]
                if dist < 19:
                    candidates.append((dist, i, j))
        seen = set()
        for _, i, j in sorted(candidates):
            b = people[j]
            if i in seen or "face" in b:
                continue
            seen.add(i)
            b["face"] = self.decode(r, i, b["slot"])
            b["mesh"] = face_mesh(r.face_landmarks[i])
        for b in people:
            if "face" in b or b["p"][0][3] < 0.62:
                continue
            x, y = b["p"][0][:2]
            radius = min(202, round(19 * b["unit"]))
            if radius < 25:
                continue
            x0 = max(0, round(x) - radius)
            x1 = min(W, round(x) + radius)
            y0 = max(0, round(H - y) - radius)
            y1 = min(H, round(H - y) + radius)
            if min(x1 - x0, y1 - y0) < 36:
                continue
            patch = np.ascontiguousarray(rgb[y0:y1, x0:x1])
            f = crop.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=patch))
            if not f.face_landmarks or not f.facial_transformation_matrixes or not f.face_blendshapes:
                continue
            for pt in f.face_landmarks[0]:
                pt.x = (pt.x * (x1 - x0) + x0) / W
                pt.y = (pt.y * (y1 - y0) + y0) / H
                pt.z *= (x1 - x0) / W
            nose = f.face_landmarks[0][1]
            if math.hypot(nose.x * W - x, (1 - nose.y) * H - y) > 10 * b["unit"]:
                continue
            b["face"] = self.decode(f, 0, b["slot"])
            b["mesh"] = face_mesh(f.face_landmarks[0])
        first = next((b["face"] for b in people if "face" in b), None)
        if first is None and r.face_landmarks and r.facial_transformation_matrixes and r.face_blendshapes:
            first = self.decode(r, 0, "solo")
        for key in list(self.prev):
            if key not in {b["slot"] for b in people if "face" in b} and (
                key != "solo" or seen or first is None
            ):
                del self.prev[key]
        return [first, fingers, people]

    def decode(self, r, i, key):
        p = r.face_landmarks[i]
        rot = np.array(r.facial_transformation_matrixes[i], float)[:3, :3]
        u, _, vt = np.linalg.svd(rot)
        rot = u @ vt
        s = {b.category_name: b.score for b in r.face_blendshapes[i]}

        def pt(i):
            return np.asarray([p[i].x * W, (1 - p[i].y) * H])

        left, right = (pt(33) + pt(133)) / 2, (pt(263) + pt(362)) / 2
        center = (left + right) / 2
        px = np.linalg.norm(left - right) / 6.28 / max(0.63, np.linalg.norm(rot[:2, 0]))
        px = 0.72 * px + 0.28 * np.linalg.norm(center - pt(152)) / 10.65 / max(
            0.7, np.linalg.norm(rot[:2, 1])
        )
        values = np.array(
            [
                *center,
                px,
                *rot.flatten(),
                s.get("jawOpen", 0),
                0.5 * (s.get("mouthSmileLeft", 0) + s.get("mouthSmileRight", 0)),
                s.get("browInnerUp", 0),
            ]
        )
        if key in self.prev:
            values[:12] = 0.78 * values[:12] + 0.22 * self.prev[key][:12]
        self.prev[key] = values
        # Relative depth in image pixels. Side labels refer to the unturned image.
        ez = (p[33].z + p[133].z + p[263].z + p[362].z) * 0.25
        anchors = []
        for ids in ((33, 133), (263, 362), (1,), (234,), (454,), (168,), (152,)):
            xy = np.mean([pt(i) for i in ids], axis=0)
            z = np.mean([p[i].z for i in ids])
            anchors.extend([*xy, (ez - z) * W])
        return values.round(6).tolist() + np.round(anchors, 3).tolist()


def clip(src, dst):
    track = Track()
    rows = []
    cmd = [
        shutil.which("ffmpeg"),
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        str(Path(src).resolve()),
        "-t",
        "30",
        "-vf",
        vf,
        "-an",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    ]
    with (
        detector() as engine,
        hands() as palm,
        pw.engine(pose_path()) as poses,
        pw.recovery(pose_path()) as extra,
        face_crop() as crop,
        subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc,
    ):
        while True:
            data = proc.stdout.read(W * H * 3)
            if not data:
                break
            rgb = np.frombuffer(data, np.uint8).reshape(H, W, 3)
            ms = round(len(rows) * 1000 / FPS)
            rows.append(track.find(engine, palm, poses, extra, crop, rgb, ms))
        if proc.wait() != 0 or not rows:
            raise ValueError("Cannot decode the video")
    Path(dst).write_text(
        json.dumps(
            dict(version=3, framing="fit" if sys.argv[-1] == "fit" else "crop", frames=rows),
            separators=(",", ":"),
        )
    )
    print(
        len(rows),
        "frames,",
        sum(bool(r[0]) for r in rows),
        "faces,",
        sum(bool(r[1]) for r in rows),
        "with hands,",
        sum(bool(r[2]) for r in rows),
        "with body,",
        sum(len(r[2]) == 2 for r in rows),
        "with two",
        flush=True,
    )


def stream(source):
    import struct, time

    # Simulated input exercises the same processing and packet protocol as the camera.
    cam = cv2.VideoCapture(0 if source == "camera" else source)
    if not cam.isOpened():
        raise RuntimeError("No video source")
    track = Track()
    try:
        with (
            detector() as engine,
            hands() as palm,
            pw.engine(pose_path()) as poses,
            pw.recovery(pose_path()) as extra,
            face_crop() as crop,
        ):
            started = time.monotonic()
            last = -1
            i = 0
            while True:
                ok, frame = cam.read()
                if not ok:
                    break
                dt = time.monotonic() - started
                if source != "camera":
                    time.sleep(max(0, i / FPS - dt))
                i += 1
                h, w = frame.shape[:2]
                ww = min(w, round(h * W / H))
                hh = min(h, round(w * H / W))
                x = (w - ww) // 2
                y = (h - hh) // 2
                if sys.argv[-1] == "fit":
                    scale = min(W / w, H / h)
                    ww = max(1, round(scale * w))
                    hh = max(1, round(scale * h))
                    canvas = np.zeros((H, W, 3), np.uint8)
                    x = (W - ww) // 2
                    y = (H - hh) // 2
                    canvas[y : y + hh, x : x + ww] = cv2.resize(frame, (ww, hh), interpolation=cv2.INTER_AREA)
                    frame = canvas
                else:
                    frame = cv2.resize(frame[y : y + hh, x : x + ww], (W, H), interpolation=cv2.INTER_AREA)
                rgb = cv2.cvtColor(cv2.flip(frame, 1), cv2.COLOR_BGR2RGB)
                last = max(last + 1, int((time.monotonic() - started) * 1000))
                row = track.find(engine, palm, poses, extra, crop, rgb, last)
                header = json.dumps(row, separators=(",", ":")).encode()
                sys.stdout.buffer.write(struct.pack("<I", len(header)) + header)
                sys.stdout.buffer.write(cv2.cvtColor(cv2.flip(rgb, 0), cv2.COLOR_RGB2RGBA).tobytes())
                sys.stdout.buffer.flush()
    finally:
        cam.release()


if __name__ == "__main__":
    if sys.argv[2] == "clip":
        clip(sys.argv[3], sys.argv[4])
    elif sys.argv[2] == "stream":
        stream(sys.argv[3])
