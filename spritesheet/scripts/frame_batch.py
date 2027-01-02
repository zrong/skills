"""精确帧提取和单独色键处理。所有帧共用原画布，不自动归一颜色。"""

import argparse
from fractions import Fraction
import hashlib
from itertools import groupby
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from chroma import BG_HSV_RANGES, remove_bg_chroma


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def decode(request, tmp):
    plan = json.loads(request.read_text(encoding="utf-8"))
    if plan["format"] != "frame-request/1" or not plan["sources"]:
        raise ValueError("需要非空 frame-request/1")
    seen = set()
    for pos, source in enumerate(plan["sources"]):
        video = (request.parent / source["path"]).resolve(strict=True)
        sha = source["sha256"]
        if sha in seen or digest(video) != sha:
            raise ValueError("重复来源或原片 SHA-256 不符")
        seen.add(sha)
        pairs = [(r["source_frame_index"], r["pts"]) for r in source["frames"]]
        if not pairs or any(
            type(i) is not int or i < 0 or type(t) is not int for i, t in pairs
        ):
            raise ValueError("帧号须为非负整数，PTS 须为整数")
        if any(i >= j or t >= u for (i, t), (j, u) in zip(pairs, pairs[1:])):
            raise ValueError("帧号与 PTS 必须严格递增")
        # 用连续区间缩短过滤表达式。先按解码呈现顺序选帧，再核对真实时间戳。
        tests = []
        for _, group in groupby(enumerate(pairs), lambda p: p[1][0] - p[0]):
            ids = [pair[0] for _, pair in group]
            tests.append(f"between(n,{ids[0]},{ids[-1]})")
        folder = tmp / str(pos)
        folder.mkdir()
        filters = "select='" + "+".join(tests) + "',showinfo"
        proc = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-nostats",
                "-loglevel",
                "info",
                "-xerror",
                "-copyts",
                "-protocol_whitelist",
                "file",
                "-noautorotate",
                "-i",
                str(video),
                "-map",
                "0:v:0",
                "-vf",
                filters,
                "-fps_mode",
                "passthrough",
                "-start_number",
                "0",
                str(folder / "%08d.png"),
            ],
            capture_output=True,
            text=True,
            errors="replace",
        )
        if proc.returncode:
            raise ValueError("FFmpeg 解码失败 " + proc.stderr[-500:])
        lines = [
            line
            for line in proc.stderr.splitlines()
            if line.startswith("[Parsed_showinfo_")
        ]
        clocks = re.findall(r"config in time_base: (\d+/\d+)", "\n".join(lines))
        stamps = re.findall(r"\bn:\s*(\d+)\s+pts:\s*(-?\d+)", "\n".join(lines))
        if len(clocks) != 1 or Fraction(clocks[0]) != Fraction(source["time_base"]):
            raise ValueError("原片时间基准缺失或变化")
        if [(int(n), int(t)) for n, t in stamps] != list(
            enumerate(t for _, t in pairs)
        ):
            raise ValueError("实际解码 PTS 与请求不符，检查原帧号和区间")
        if digest(video) != sha:
            raise ValueError("解码期间原片变化")
        for n, (index, pts) in enumerate(pairs):
            yield (
                folder / f"{n:08d}.png",
                dict(
                    source_sha256=sha,
                    source_frame_index=index,
                    time_base=source["time_base"],
                    pts=pts,
                ),
            )


def images(source):
    if source.is_file() and source.suffix.lower() == ".json":
        data = json.loads(source.read_text(encoding="utf-8"))
        if data["format"] != "frames/1" or data["method"] != "none":
            raise ValueError("仅可继续处理未裁剪的原帧清单")
        for row in data["frames"]:
            path = (source.parent / row["path"]).resolve(strict=True)
            if not path.is_relative_to(source.parent) or digest(path) != row["sha256"]:
                raise ValueError("原始帧路径或指纹不符")
            yield (
                path,
                {
                    k: row[k]
                    for k in ("source_sha256", "source_frame_index", "pts", "time_base")
                },
            )
        return
    paths = sorted(source.glob("*.png")) if source.is_dir() else [source]
    for i, path in enumerate(paths):
        yield (
            path,
            dict(source_sha256=digest(path), source_frame_index=i, name=path.name),
        )


def save(path, frame):
    if not cv2.imwrite(str(path), frame):
        raise ValueError("PNG 写入失败")


def build(args, tmp, stage):
    source = args.input.resolve(strict=True)
    inputs = decode(source, tmp) if args.command == "extract" else images(source)
    rows = []
    canvas = None
    left = top = float("inf")
    right = bottom = 0
    for n, (path, row) in enumerate(inputs):
        raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if (
            raw is None
            or raw.dtype != np.uint8
            or raw.ndim != 3
            or raw.shape[2] not in (3, 4)
        ):
            raise ValueError(f"第 {n} 张须为 8 位 RGB 或 RGBA 图像")
        h, w = raw.shape[:2]
        if canvas and (w, h) != canvas:
            raise ValueError("尺寸不一致，先明确各来源的画布与坐标变换")
        canvas = w, h
        method = args.bg_color
        if method == "none":
            frame = raw
        else:
            if method == "alpha":
                if raw.shape[2] != 4:
                    raise ValueError("没有原生 alpha 通道")
                frame = raw
            else:
                if raw.shape[2] == 4 and raw[:, :, 3].min() < 255:
                    raise ValueError("已有透明像素，请用 alpha 模式保留")
                frame = remove_bg_chroma(raw[:, :, :3], method)
            alpha = frame[:, :, 3]
            if alpha.max() == 0 or alpha.min() == 255:
                raise ValueError(f"第 {n} 张全透明或无透明像素，请核实背景和主体")
            x, y, bw, bh = cv2.boundingRect(alpha)
            left, top, right, bottom = (
                min(left, x),
                min(top, y),
                max(right, x + bw),
                max(bottom, y + bh),
            )
        row["path"] = f"{n:08d}.png"
        save(stage / row["path"], frame)
        rows.append(row)
    if not rows:
        raise ValueError("没有可处理的帧")
    w, h = canvas
    trim = [left, top, right - left, bottom - top] if args.crop else [0, 0, w, h]
    for row in rows:
        path = stage / row["path"]
        if args.crop:
            frame = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            save(path, frame[top:bottom, left:right])
        row["sha256"] = digest(path)
    result = dict(
        format="frames/1",
        canvas={"width": w, "height": h},
        method=args.bg_color,
        trim=trim,
        frames=rows,
    )
    (stage / "frames.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return len(rows)


def run(args):
    root = Path.cwd() / "outputs"
    dest = args.output.resolve()
    if root.is_symlink() or args.output.is_symlink() or root not in dest.parents:
        raise ValueError("输出须在当前工作目录 outputs 下")
    if args.bg_color == "none" and (args.crop or args.command != "extract"):
        raise ValueError("none 仅用于不裁剪的原帧提取")
    temp = root / "tmp" / "spritesheet"
    if not temp.resolve().is_relative_to(root):
        raise ValueError("临时目录超出 outputs")
    temp.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=temp) as work:
        stage = Path(work) / "batch"
        stage.mkdir()
        count = build(args, Path(work), stage)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            if (
                not dest.is_dir()
                or {f.name for f in dest.iterdir()} != {f.name for f in stage.iterdir()}
                or any(
                    (dest / f.name).is_symlink() or digest(dest / f.name) != digest(f)
                    for f in stage.iterdir()
                )
            ):
                raise ValueError("已有结果不同或损坏，请选择新目录")
            state = "unchanged"
        else:
            stage.rename(dest)
            state = "created"
    return dict(status=state, output=str(dest / "frames.json"), count=count)


def main(argv):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["extract", "matte"])
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument(
        "--bg-color", choices=[*BG_HSV_RANGES, "alpha", "none"], required=True
    )
    p.add_argument("--crop", action="store_true")
    p.add_argument("--non-interactive", action="store_true")
    try:
        print(json.dumps(run(p.parse_args(argv)), ensure_ascii=False))
    except (
        KeyError,
        TypeError,
        ValueError,
        ZeroDivisionError,
        OSError,
        cv2.error,
    ) as e:
        print(json.dumps(dict(status="error", error=str(e)), ensure_ascii=False))
        sys.exit(2)
