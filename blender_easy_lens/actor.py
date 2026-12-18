# SPDX-License-Identifier: GPL-3.0-or-later
"""Local video playback. No contact with Snap or the network."""

from pathlib import Path
import json, tempfile, subprocess, os, shutil, time
import bpy, numpy as np
from mathutils import Matrix, Vector

W, H, FPS = 450, 800, 24
BYTES = W * H * 4
CLIPS = {
    "man-rust-henley-brick-alley": "Alley",
    "man-patterned-shirt-surprised": "Street",
    "man-checkered-shirt-white-wall": "Studio",
}
CLIPS.update(
    {"man-long-hair-cinema": "Cinema", "local-palm": "Palm", "local-sweep": "Sweep", "local-count": "Count"}
)
CLIPS.update(
    {
        "local-mural": "Mural",
        "local-crossing": "Crossing",
        "local-distance": "Distance",
        "local-signal": "Signal",
        "local-table": "Table",
    }
)
from . import hands, body, table


def ffmpeg():
    tool = shutil.which(
        "ffmpeg",
        path=os.environ.get("PATH", "") + os.pathsep + "/opt/homebrew/bin" + os.pathsep + "/usr/local/bin",
    )
    if not tool:
        raise ValueError("Install FFmpeg for tracked actors.")
    return tool


def assets():
    pref = bpy.context.preferences.addons.get(__package__)
    path = getattr(pref.preferences, "assets", "") if pref else ""
    return Path(
        bpy.path.abspath(path) if path else os.environ.get("BEL_HOME") or (Path.home() / ".blender-easy-lens")
    )


def tracker_home():
    return Path.home() / ".blender-easy-lens" / "Tracking"


def helper(*args):
    pref = bpy.context.preferences.addons.get(__package__)
    exe = (pref.preferences.tracker if pref else "") or os.getenv("BEL_PYTHON", "")
    if not exe:
        exe = str(tracker_home() / "venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    model = assets() / "Tracking" / "face_landmarker.task"
    if not model.is_file():
        model = tracker_home() / model.name
    if not exe or not Path(exe).is_file() or not model.is_file():
        raise ValueError("Configure tracking Python and model. See README.")
    import hashlib

    if (
        hashlib.sha256(model.read_bytes()).hexdigest()
        != "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
    ):
        raise ValueError("Tracking model differs from the tested version.")
    model2 = model.with_name("hand_landmarker.task")
    if (
        not model2.is_file()
        or hashlib.sha256(model2.read_bytes()).hexdigest()
        != "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"
    ):
        raise ValueError("Missing or mismatched hand model. Run setup_tracking.py.")
    model3 = model.with_name("pose_landmarker_lite.task")
    if (
        not model3.is_file()
        or hashlib.sha256(model3.read_bytes()).hexdigest()
        != "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a"
    ):
        raise ValueError("Missing or mismatched pose model. Run setup_tracking.py.")
    return [exe, "-I", str(Path(__file__).with_name("tracker.py")), str(model), *args]


def read_stream(pipe, inbox):
    # No Blender API calls on this worker. Retain only the newest complete frame.
    while True:
        header = pipe.read(4)
        if len(header) != 4:
            break
        size = int.from_bytes(header, "little")
        if not 0 < size <= 2_000_000:
            break
        meta = pipe.read(size)
        packet = pipe.read(BYTES)
        if len(packet) != BYTES or len(meta) != size:
            break
        inbox.append((meta, packet))


class Actor:
    worker = None
    reader = None
    stream = None
    scratch = None
    packet = None
    elapsed = 0
    choice = ""

    def analyse(self, path, fit=False):
        self.close()
        self.scratch = tempfile.TemporaryDirectory(prefix="bel-actor-")
        self.video = Path(path).resolve()
        if self.video.suffix.lower() != ".mp4" or not self.video.is_file():
            raise ValueError("Choose a local MP4.")
        self.out = Path(self.scratch.name) / "take.json"
        env = os.environ.copy()
        env["PATH"] = str(Path(ffmpeg()).parent) + os.pathsep + env.get("PATH", "")
        self.worker = subprocess.Popen(
            helper("clip", str(self.video), str(self.out), "fit" if fit else "crop"),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.label = "Tracking MP4…"

    def start_camera(self, source="camera", fit=False):
        import threading, collections

        self.close()
        self.inbox = collections.deque(maxlen=1)
        self.stream = subprocess.Popen(
            helper("stream", str(source), "fit" if fit else "crop"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.reader = threading.Thread(target=read_stream, args=(self.stream.stdout, self.inbox), daemon=True)
        self.reader.start()
        self.elapsed = 0
        self.event_on = False
        self.event_held = False
        self.last_cue = -100
        self.last_time = time.monotonic()
        self.clock = 0
        self.label = "Camera" if source == "camera" else "Input test"

    raw = None
    proc = None
    texture = None
    cursor = 0
    count = 0
    track = ()
    fingers = ()
    bodies = ()
    has_hands = False
    current = -1
    playing = False
    label = "Studio light"
    revision = 0
    portrait = None
    raw_dir = None
    standalone = False
    imported = False

    def close(self):
        self.revision += 1
        self.standalone = False
        self.imported = False
        table.cancel(self)
        if self.worker:
            if self.worker.poll() is None:
                self.worker.kill()
            self.worker.wait()
            self.worker = None
        if self.stream:
            if self.stream.poll() is None:
                self.stream.kill()
            self.stream.wait()
            self.reader.join(timeout=1)
            self.stream.stdout.close()
            self.stream = self.reader = None
            self.packet = None
            self.inbox.clear()
        if self.scratch:
            self.scratch.cleanup()
            self.scratch = None
        self.event_key = None
        self.cues = []
        self.current_pose = None
        self.position = 1
        if self.proc:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait()
        if self.raw:
            self.raw.close()
        if self.raw_dir:
            self.raw_dir.cleanup()
            self.raw_dir = None
        self.portrait = None
        self.raw = self.proc = self.texture = None
        self.count = self.cursor = 0
        self.current = -1
        self.track = ()
        self.fingers = ()
        self.bodies = ()
        self.has_hands = False
        self.playing = False
        self.label = "Studio light"

    def decode(self, src, track, title):
        if Path(track).stat().st_size > 96 * 1024 * 1024:
            raise ValueError("Track is too large.")
        data = Path(track).read_text()
        self.close()
        payload = json.loads(data)
        fit = isinstance(payload, dict) and payload.get("framing") == "fit"
        if isinstance(payload, dict):
            if payload.get("version") not in (2, 3) or not 1 <= len(payload.get("frames", [])) <= 720:
                raise ValueError("Invalid track format.")
            self.track = []
            self.fingers = []
            self.bodies = []
            for packet in payload["frames"]:
                if payload["version"] == 3:
                    face, hand, poses = packet
                    self.bodies.append(body.unpack(poses))
                else:
                    face, hand = packet
                self.track.append(face)
                self.fingers.append(hands.unpack(hand))
            self.has_hands = True
        else:
            self.track = payload
            self.fingers = [[] for r in self.track]
        if (
            not self.track
            or len(self.track) > 720
            or any(
                row is not None
                and (
                    len(row) not in (15, 36)
                    or not all(isinstance(x, (float, int)) and abs(x) < 100000 for x in row)
                )
                for row in self.track
            )
        ):
            self.close()
            raise ValueError("Invalid actor track.")
        style = f"decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2" if fit else f"increase,crop={W}:{H}"
        cmd = [
            ffmpeg(),
            "-nostdin",
            "-loglevel",
            "error",
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            str(Path(src).resolve()),
            "-t",
            "30",
            "-vf",
            f"fps={FPS},scale={W}:{H}:force_original_aspect_ratio={style},setsar=1,vflip",
            "-an",
            "-pix_fmt",
            "rgba",
            "-f",
            "rawvideo",
            "pipe:1",
        ]
        if os.name == "nt":
            self.raw_dir = tempfile.TemporaryDirectory(prefix="bel-frames-")
            self.raw = open(Path(self.raw_dir.name) / "frames.raw", "w+b")
        else:
            self.raw = tempfile.TemporaryFile()
        self.proc = subprocess.Popen(
            cmd, stdout=self.raw, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL
        )
        self.label = title

    def select(self, key):
        self.close()
        self.choice = key
        if key == "local-sample":
            self.sample()
            return
        base = assets() / "Actors" / CLIPS[key]
        if base.with_suffix(".mp4").is_file() and base.with_suffix(".json").is_file():
            self.decode(base.with_suffix(".mp4"), base.with_suffix(".json"), CLIPS[key])
        elif key.startswith("man-"):
            self.sample()
        else:
            self.label = "Use Track MP4"

    def sample(self):
        root = Path(__file__).parent / "data"
        img = bpy.data.images.load(str(root / "portrait.jpg"), check_existing=False)
        try:
            img.colorspace_settings.name = "Non-Color"
            if tuple(img.size) != (4320, 5120):
                raise ValueError("Invalid sample atlas")
            data = np.empty(4320 * 5120 * 4, "f")
            img.pixels.foreach_get(data)
            np.multiply(data, 255.0, out=data)
            np.rint(data, out=data)
            self.portrait = data.reshape(8, 640, 12, 360, 4).astype("uint8")
        finally:
            bpy.data.images.remove(img)
        self.track = json.loads((root / "portrait.json").read_text())
        self.fingers = [[] for _ in self.track]
        self.bodies = [[] for _ in self.track]
        self.count = len(self.track)
        self.playing = True
        self.seek(0)
        self.label = "Garden · recorded portrait"

    def seek(self, k):
        self.cursor = min(max(0, int(k)), max(0, self.count - 1))
        self.zero = time.monotonic() - self.cursor / FPS

    def toggle(self):
        if self.count:
            self.playing = not self.playing
            self.seek(self.cursor)

    def tick(self):
        if self.stream:
            if self.inbox:
                meta, self.packet = self.inbox.pop()
                face, hand, people = json.loads(meta)
                self.bodies = [body.unpack(people)]
                self.current = -1
                self.track = [face]
                self.fingers = [hands.unpack(hand)]
                self.has_hands = True
                self.count = 1
                now = time.monotonic()
                self.elapsed = min(0.15, now - self.last_time)
                self.clock += self.elapsed
                self.last_time = now
                return True
            if self.stream.poll() is not None:
                self.close()
                self.label = "Camera stopped. Check access."
                return True
            return False
        if self.worker:
            code = self.worker.poll()
            if code is None:
                return False
            self.worker = None
            if code or not self.out.exists():
                self.close()
                self.label = "Tracking failed"
            else:
                self.decode(self.video, self.out, self.video.stem[:16])
                self.imported = True
            return True
        if self.proc:
            code = self.proc.poll()
            if code is None:
                return False
            self.proc = None
            self.count = min(len(self.track), os.fstat(self.raw.fileno()).st_size // BYTES)
            if code or not self.count:
                self.close()
                self.label = "Decode failed"
                return True
            self.playing = True
            self.seek(0)
            return True
        if not self.playing:
            return False
        old = self.cursor
        self.cursor = int((time.monotonic() - self.zero) * FPS) % self.count
        return self.cursor != old

    def people(self):
        return self.bodies[self.cursor] if self.count and self.bodies else []

    def hands(self):
        return self.fingers[self.cursor] if self.count and self.fingers else []

    def row(self):
        return self.track[self.cursor] if self.count else None

    def draw(self, x, y, w, h):
        if self.standalone:
            return
        import gpu
        from gpu_extras.presets import draw_texture_2d

        if self.count:
            if self.current != self.cursor or self.texture is None:
                if self.portrait is not None:
                    y0, x0 = divmod(self.cursor, 12)
                    arr = self.portrait[7 - y0, :, x0, :, :].astype("f").ravel()
                elif self.stream:
                    arr = np.frombuffer(self.packet, np.uint8).astype("f")
                else:
                    self.raw.seek(self.cursor * BYTES)
                    arr = np.frombuffer(self.raw.read(BYTES), np.uint8).astype("f")
                arr *= 1 / 255
                self.texture = gpu.types.GPUTexture(
                    (360, 640) if self.portrait is not None else (W, H),
                    format="RGBA8",
                    data=gpu.types.Buffer("FLOAT", arr.size, arr),
                )
                self.current = self.cursor
            draw_texture_2d(self.texture, (x, y), w, h)

    def pose(self):
        if not self.count:
            return Matrix.Translation((0, -10, -68)), 555.0
        return self.from_face(self.row())

    @staticmethod
    def from_face(d):
        if d is None:
            return None, 680.0
        x, y, scale = d[:3]
        scale = max(scale, 1.0)
        rot = Matrix((d[3:6], d[6:9], d[9:12])).to_quaternion().to_matrix()
        focus = 810.0
        eyes = Vector(((x - W / 2) / scale, (y - H / 2) / scale, -focus / scale))
        origin = eyes - rot @ Vector((0, 9.3, 7.6))
        return Matrix.Translation(origin) @ rot.to_4x4(), focus
