#!/usr/bin/env python3
"""Sample ss boxes through a frame series and write one CSV row per frame.

Each tile is a rectangle that may be tilted. glow.py builds a matrix of
brightness samples and calls light_value in light.py. That function is
where the total is calculated.
"""

import csv
import math
import os
import sys
from pathlib import Path

from PIL import Image

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from light import light_value


class GlowError(Exception):
    pass


def parse_boxes(text):
    """Read ss stdout. Four integers, plus an optional clockwise degree."""
    boxes = []
    for lineno, line in enumerate(text.splitlines(), 1):
        raw = line.strip()
        if not raw or raw.startswith("#"):
            continue
        parts = raw.split()
        if len(parts) not in (4, 5):
            raise GlowError(f"line {lineno}: expected 4 or 5 fields: {raw}")
        try:
            x1, y1, x2, y2 = (int(part, 10) for part in parts[:4])
        except ValueError:
            raise GlowError(
                f"line {lineno}: first four fields must be integers: {raw}"
            ) from None
        degrees = 0.0
        if len(parts) == 5:
            try:
                degrees = float(parts[4])
            except ValueError:
                raise GlowError(
                    f"line {lineno}: fifth field must be degrees: {raw}"
                ) from None
            if not math.isfinite(degrees):
                raise GlowError(
                    f"line {lineno}: fifth field must be degrees: {raw}"
                )
        boxes.append((x1, y1, x2, y2, degrees))
    return boxes


def rot_pt(lx, ly, cx, cy, ang):
    """Same rotation ss uses. ang is radians, clockwise on a screen."""
    c = math.cos(ang)
    s = math.sin(ang)
    return (cx + lx * c - ly * s, cy + lx * s + ly * c)


def box_geometry(box):
    x1, y1, x2, y2, degrees = box
    cx = (x1 + x2) / 2
    cy = (y1 + y2) / 2
    w = x2 - x1
    h = y2 - y1
    ang = degrees * math.pi / 180
    # Count uses the absolute span. Signed w and h still walk the box,
    # so a reversed corner pair covers the same pixels.
    cols = max(1, round(abs(w)))
    rows = max(1, round(abs(h)))
    return cx, cy, w, h, ang, cols, rows


def sample_points(box):
    """Screen position of each sample, one row of (x, y) per matrix row."""
    cx, cy, w, h, ang, cols, rows = box_geometry(box)
    points = []
    for r in range(rows):
        row = []
        for c in range(cols):
            lx = -w / 2 + (c + 0.5) / cols * w
            ly = -h / 2 + (r + 0.5) / rows * h
            row.append(rot_pt(lx, ly, cx, cy, ang))
        points.append(row)
    return points


def nearest(x, y, width, height):
    px = math.floor(x + 0.5)
    py = math.floor(y + 0.5)
    if px < 0:
        px = 0
    elif px >= width:
        px = width - 1
    if py < 0:
        py = 0
    elif py >= height:
        py = height - 1
    return px, py


def luma(red, green, blue):
    return (77 * red + 150 * green + 29 * blue) >> 8


def sample_matrix(image, box):
    width, height = image.size
    pix = image.load()
    matrix = []
    for row in sample_points(box):
        samples = []
        for x, y in row:
            px, py = nearest(x, y, width, height)
            red, green, blue = pix[px, py][:3]
            samples.append(luma(red, green, blue))
        matrix.append(samples)
    return matrix


def list_frames(directory):
    frames = []
    for entry in Path(directory).iterdir():
        if not entry.is_file():
            continue
        if entry.suffix.lower() in (".jpg", ".png"):
            frames.append(entry.name)
    frames.sort()
    return frames


def load_manifest(directory):
    """Map a frame name to t_actual_s. None when manifest.tsv is absent."""
    path = Path(directory) / "manifest.tsv"
    if not path.is_file():
        return None
    times = {}
    header = None
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if header is None:
                header = parts
                if "t_actual_s" not in header or "file" not in header:
                    raise GlowError(
                        "manifest.tsv has no t_actual_s column: " + path.name
                    )
                continue
            file_i = header.index("file")
            time_i = header.index("t_actual_s")
            if len(parts) <= max(file_i, time_i):
                continue
            name = os.path.basename(parts[file_i])
            if not name or name in times:
                continue
            try:
                times[name] = float(parts[time_i])
            except ValueError:
                continue
    return times


def check_value(value, frame, tile):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        kind = type(value).__name__
        raise GlowError(
            f"{frame} tile{tile}: light_value returned {kind}"
        )
    if isinstance(value, float) and not math.isfinite(value):
        raise GlowError(
            f"{frame} tile{tile}: light_value returned a non-finite number"
        )
    return value


def format_value(value):
    if isinstance(value, int):
        return str(value)
    return format(value, ".12g")


def write_csv(path, header, rows):
    path = Path(path)
    if not path.parent.is_dir():
        raise GlowError(f"cannot write {path}: directory does not exist")
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.writer(fh, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        raise GlowError(f"cannot write {path}: {exc}") from exc


def run(boxes_path, frames_dir, out_path, light_fn):
    boxes_path = Path(boxes_path)
    frames_dir = Path(frames_dir)
    try:
        text = boxes_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise GlowError(f"cannot read {boxes_path}: {exc}") from exc
    boxes = parse_boxes(text)
    if not boxes:
        raise GlowError(f"no boxes in {boxes_path}")
    if not frames_dir.is_dir():
        raise GlowError(f"not a directory: {frames_dir}")
    frames = list_frames(frames_dir)
    if not frames:
        raise GlowError(f"no jpg or png frames in {frames_dir}")

    manifest = load_manifest(frames_dir)
    origin = None
    if manifest is not None:
        for name in frames:
            if name in manifest:
                origin = manifest[name]
                break

    header = ["frame"]
    if manifest is not None:
        header.append("t_s")
    header.extend(f"tile{i}" for i in range(1, len(boxes) + 1))

    rows = []
    first_size = None
    for name in frames:
        path = frames_dir / name
        try:
            with Image.open(path) as src:
                image = src.convert("RGB")
        except OSError as exc:
            raise GlowError(f"cannot open {name}: {exc}") from exc
        if first_size is None:
            first_size = image.size
        elif image.size != first_size:
            print(
                f"glow.py: {name} is {image.width}x{image.height}, "
                f"first frame is {first_size[0]}x{first_size[1]}",
                file=sys.stderr,
            )
        values = []
        for tile, box in enumerate(boxes, 1):
            pixels = sample_matrix(image, box)
            value = check_value(light_fn(pixels), name, tile)
            values.append(format_value(value))
        row = [name]
        if manifest is not None:
            if origin is None or name not in manifest:
                row.append("")
            else:
                row.append(f"{manifest[name] - origin:.3f}")
        row.extend(values)
        rows.append(row)
    write_csv(out_path, header, rows)


def main(argv):
    if len(argv) != 4:
        print(
            "usage: glow.py boxes.txt frames_dir out.csv",
            file=sys.stderr,
        )
        return 2
    try:
        run(argv[1], argv[2], argv[3], light_value)
    except NotImplementedError as exc:
        print(exc, file=sys.stderr)
        return 1
    except GlowError as exc:
        print(f"glow.py: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
