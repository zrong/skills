"""纯本机批处理回归，测试视频不依赖用户文件。"""

import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

import cv2
import numpy as np

CLI = Path(__file__).resolve().parents[1] / "scripts/spritesheet.py"


class FrameBatchTests(unittest.TestCase):
    def setUp(self):
        tmp = Path.cwd() / "outputs/tmp/sprite-tests"
        tmp.mkdir(parents=True, exist_ok=True)
        folder = TemporaryDirectory(dir=tmp)
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)

    def run_cli(self, command, src, method, name, *flags, fail=False):
        dest = self.base / name
        r = subprocess.run(
            [
                sys.executable,
                str(CLI),
                command,
                "--input",
                str(src),
                "--output",
                str(dest),
                "--bg-color",
                method,
                "--non-interactive",
                *flags,
            ],
            text=True,
            capture_output=True,
        )
        self.assertEqual(r.returncode, 2 if fail else 0, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def test_uniform_trim_and_exact_pixels(self):
        seq = self.base / "src"
        seq.mkdir()
        for i in (0, 1):
            data = np.zeros((40, 40, 4), np.uint8)
            data[5:20, 10 + i : 20 + i] = [11, 190, 46, 122]
            cv2.imwrite(str(seq / f"{i}.png"), data)
        for state in ("created", "unchanged"):
            result = self.run_cli("matte", seq, "alpha", "out", "--crop")
            self.assertEqual(result["status"], state)
        info = json.loads(Path(result["output"]).read_text())
        self.assertEqual(info["trim"], [10, 5, 11, 15])
        self.assertNotIn(str(self.base), json.dumps(info))
        saved = self.base / "out" / info["frames"][0]["path"]
        self.assertEqual(cv2.imread(str(saved), -1)[0, 0].tolist(), [11, 190, 46, 122])
        saved.write_bytes(b"original")
        self.run_cli("matte", seq, "alpha", "out", "--crop", fail=True)
        self.assertEqual(saved.read_bytes(), b"original")
        self.run_cli("matte", seq / "0.png", "green", "no", fail=True)

    def test_reject_empty(self):
        for i, color in enumerate(([0, 255, 0], [0, 0, 255])):
            path = self.base / f"{i}.png"
            cv2.imwrite(str(path), np.full((48, 48, 3), color, np.uint8))
            self.run_cli("matte", path, "green", "out", fail=True)
        self.assertFalse((self.base / "out").exists())

    def test_extract_then_key(self):
        video = self.base / "a.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=0x00ff00:s=128x96:r=10:d=1",
                "-vf",
                "drawbox=x=20:y=12:w=50:h=46:color=red:t=fill,setpts=PTS+2/TB+floor(N/3)",
                "-fps_mode",
                "passthrough",
                "-c:v",
                "libx264",
                str(video),
            ],
            check=True,
        )
        info = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-of",
                    "json",
                    "-show_entries",
                    "stream=time_base:frame=pts",
                    str(video),
                ]
            )
        )
        stamps = [entry["pts"] for entry in info["frames"]]
        self.assertGreater(stamps[0], 0)
        self.assertGreater(len({b - a for a, b in zip(stamps, stamps[1:])}), 1)
        rows = [{"source_frame_index": i, "pts": stamps[i]} for i in (1, 2, 5, 9)]
        src = {
            "path": video.name,
            "time_base": info["streams"][0]["time_base"],
            "sha256": hashlib.sha256(video.read_bytes()).hexdigest(),
            "frames": rows,
        }
        request = self.base / "request.json"

        def write_request():
            request.write_text(
                json.dumps({"format": "frame-request/1", "sources": [src]})
            )

        write_request()
        raw = self.run_cli("extract", request, "none", "raw")
        result = self.run_cli("matte", raw["output"], "green", "key", "--crop")
        info = json.loads(Path(result["output"]).read_text())
        self.assertEqual(
            [{k: f[k] for k in ("source_frame_index", "pts")} for f in info["frames"]],
            rows,
        )
        self.assertEqual(info["frames"][0]["source_sha256"], src["sha256"])
        self.assertLess(info["trim"][2], 128)
        rows[2]["pts"] += 1
        write_request()
        self.assertIn(
            "PTS", self.run_cli("extract", request, "none", "bad", fail=True)["error"]
        )
        src["sha256"] = "0" * 64
        write_request()
        self.assertIn(
            "SHA-256",
            self.run_cli("extract", request, "none", "bad", fail=True)["error"],
        )
        self.assertFalse((self.base / "bad").exists())
