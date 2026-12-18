# SPDX-License-Identifier: GPL-3.0-or-later
from pathlib import Path
import sys, json, unittest, struct, tempfile, zipfile
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "blender_easy_lens"))
import comfy_client as job, logic_core


class Tests(unittest.TestCase):
    def test_invalid_graph(self):
        with self.assertRaisesRegex(ValueError, "node 1"):
            logic_core.validate(dict(nodes=[dict(type="ON", src="START", out=[[(0, 0)]])]))

    def test_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)

            def mock(url, data):
                if url.endswith("/prompt"):
                    (p / "cancel").touch()
                    return {"prompt_id": "only-me"}
                self.assertTrue(url.endswith("/queue"))
                self.assertEqual(data, {"delete": ["only-me"]})

            with patch.object(job, "request", mock):
                self.assertIn(
                    "queued", job.job("http://localhost:8188", root / "examples/swatch.json", p, print)
                )

    def test_empty_queue_response(self):
        with patch.object(job, "build_opener") as opener:
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b""
            self.assertEqual(job.request("http://127.0.0.1:8188/queue", {"delete": ["only-me"]}), {})
            with self.assertRaises(json.JSONDecodeError):
                job.request("http://127.0.0.1:8188/prompt", {"prompt": {}})

    def test_invalid_endpoint(self):
        for url in [
            "file:///tmp",
            "http://example.net",
            "https://me:pwd@example.org",
            "https://example.com/?key=foo",
        ]:
            with self.assertRaises(ValueError):
                job.endpoint(url)

    def test_external_resources(self):
        j = b'{"images":[{"uri":"other.png"}]}'
        with self.assertRaises(ValueError):
            job.check_glb(struct.pack("<4sIII4s", b"glTF", 2, len(j) + 20, len(j), b"JSON") + j)

    def test_archive(self):
        with zipfile.ZipFile(root / "dist" / "BlenderEasyLens-0.9.2.zip") as z:
            self.assertIsNone(z.testzip())
            self.assertIn(b"Abderrahman Ait Ali", z.read("blender_easy_lens/data/CREDITS.md"))
            self.assertTrue(
                all(n.startswith("blender_easy_lens/") and "__pycache__" not in n for n in z.namelist())
            )
            self.assertEqual(len(json.loads(z.read("blender_easy_lens/data/portrait.json"))), 96)
            self.assertIn("blender_easy_lens/LICENSE", z.namelist())


if __name__ == "__main__":
    unittest.main()
