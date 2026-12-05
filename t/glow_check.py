#!/usr/bin/env python3
"""Checks for glow.py. Images are built under /tmp on each run.

The stand-in total lives only in this file. light.py stays the shell
the student edits.
"""

import ast
import io
import math
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import glow  # noqa: E402
import light  # noqa: E402

SENTENCE = (
    "pixels is a list of rows, each row a list of whole numbers from 0 to 255, "
    "and the job is to add every number and return that total."
)

DATA0 = """\
735 367 855 461
866 386 981 493
894 288 971 361
781 259 866 346
876 200 948 282
718 190 799 258
636 173 716 248
535 199 635 256 37.04
502 233 577 305 45.92
513 292 620 377
632 294 727 395
562 384 644 524 -14.18
447 380 546 484 -29.42
"""

DATA0_ANGLES = [
    0, 0, 0, 0, 0, 0, 0, 37.04, 45.92, 0, 0, -14.18, -29.42,
]


def stand_in(pixels):
    """Test double for light_value. Not the function the student writes."""
    total = 0
    for row in pixels:
        for value in row:
            total += value
    return total


def fill(path, size, color):
    Image.new("RGB", size, color).save(path)


def sample_pixels(box, size):
    found = set()
    for row in glow.sample_points(box):
        for x, y in row:
            found.add(glow.nearest(x, y, size[0], size[1]))
    return found


def perl_corners(x1, y1, x2, y2, degrees):
    ang = degrees * math.pi / 180
    script = f"""
$ENV{{SS_LIBRARY}} = 1;
do '/home/todd/git/sw/ss/bin/ss';
die $@ if $@;
my @c = box_corners({x1}, {y1}, {x2}, {y2}, {ang:.17g});
for my $p (@c) {{
    printf "%.10f %.10f\\n", $p->[0], $p->[1];
}}
"""
    out = subprocess.run(
        ["perl", "-e", script],
        check=True,
        capture_output=True,
        text=True,
    )
    corners = []
    for line in out.stdout.splitlines():
        sx, sy = line.split()
        corners.append((float(sx), float(sy)))
    return corners


def inside_polygon(x, y, corners):
    hit = False
    n = len(corners)
    j = n - 1
    for i in range(n):
        xi, yi = corners[i]
        xj, yj = corners[j]
        if ((yi > y) != (yj > y)) and (
            x < (xj - xi) * (y - yi) / (yj - yi) + xi
        ):
            hit = not hit
        j = i
    return hit


class GlowCheck(unittest.TestCase):
    def test_light_value_adds(self):
        self.assertEqual(light.light_value([[1, 2], [3]]), 6)
        glow_mod = ast.parse((ROOT / "glow.py").read_text(encoding="utf-8"))
        for node in ast.walk(glow_mod):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                self.assertNotEqual(node.func.id, "sum")

    def test_data0_boxes(self):
        boxes = glow.parse_boxes(DATA0)
        self.assertEqual(len(boxes), 13)
        self.assertEqual([box[4] for box in boxes], DATA0_ANGLES)
        self.assertEqual(boxes[0][:4], (735, 367, 855, 461))
        self.assertEqual(boxes[7][:4], (535, 199, 635, 256))
        self.assertEqual(boxes[-1][:4], (447, 380, 546, 484))
        messy = "# tiles\n\n" + DATA0 + "\n# end\n"
        self.assertEqual(glow.parse_boxes(messy), boxes)

    def test_bad_lines(self):
        with self.assertRaises(glow.GlowError) as caught:
            glow.parse_boxes("1 2 3 4 5 extra\n")
        self.assertIn("line 1", str(caught.exception))
        with self.assertRaises(glow.GlowError) as caught:
            glow.parse_boxes("10 20 30 40.5\n")
        self.assertIn("integers", str(caught.exception))
        with self.assertRaises(glow.GlowError) as caught:
            glow.parse_boxes("1 2 3\n")
        self.assertIn("line 1", str(caught.exception))
        with self.assertRaises(glow.GlowError) as caught:
            glow.parse_boxes("1 2 3 4 nope\n")
        self.assertIn("degrees", str(caught.exception))

    def test_flat_field_drops_by_half(self):
        # (77 + 150 + 29) * c >> 8 == c, so 254 then 127 is an exact half.
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "000002.png", (120, 90), (127, 127, 127))
            fill(frames / "000001.png", (120, 90), (254, 254, 254))
            boxes = tmp / "boxes.txt"
            boxes.write_text(
                "10 12 40 36\n50 20 92 48 -14.18\n",
                encoding="utf-8",
            )
            out = tmp / "glow.csv"
            glow.run(boxes, frames, out, stand_in)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "frame,tile1,tile2")
            white = lines[1].split(",")
            gray = lines[2].split(",")
            self.assertEqual(white[0], "000001.png")
            self.assertEqual(gray[0], "000002.png")
            self.assertEqual(int(gray[1]) * 2, int(white[1]))
            self.assertEqual(int(gray[2]) * 2, int(white[2]))
            self.assertGreater(int(white[1]), 0)
            self.assertGreater(int(white[2]), 0)

    def test_reversed_corners_cover_the_span(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "a.png", (80, 60), (254, 254, 254))
            boxes = tmp / "boxes.txt"
            boxes.write_text("10 8 34 28\n34 8 10 28\n", encoding="utf-8")
            out = tmp / "glow.csv"
            glow.run(boxes, frames, out, stand_in)
            row = out.read_text(encoding="utf-8").splitlines()[1].split(",")
            self.assertEqual(row[1], row[2])
            self.assertEqual(int(row[1]), 24 * 20 * 254)
            forward = sample_pixels((10, 8, 34, 28, 0.0), (80, 60))
            reverse = sample_pixels((34, 8, 10, 28, 0.0), (80, 60))
            self.assertEqual(forward, reverse)
            self.assertEqual(len(forward), 24 * 20)

    def test_tilt_matches_ss_and_stays_inside(self):
        x1, y1, x2, y2, degrees = 562, 384, 644, 524, -14.18
        box = (x1, y1, x2, y2, degrees)
        got = perl_corners(x1, y1, x2, y2, degrees)
        cx, cy, w, h, ang, _cols, _rows = glow.box_geometry(box)
        local = ((-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2))
        expect = [glow.rot_pt(lx, ly, cx, cy, ang) for lx, ly in local]
        self.assertEqual(len(got), 4)
        for perl_pt, py_pt in zip(got, expect):
            self.assertAlmostEqual(perl_pt[0], py_pt[0], places=6)
            self.assertAlmostEqual(perl_pt[1], py_pt[1], places=6)

        size = (1200, 900)
        pixels = sample_pixels(box, size)
        for row in glow.sample_points(box):
            for x, y in row:
                self.assertTrue(inside_polygon(x, y, got))
        outside = glow.rot_pt(w / 2 + 2, 0, cx, cy, ang)
        self.assertFalse(inside_polygon(outside[0], outside[1], got))
        self.assertNotIn(glow.nearest(outside[0], outside[1], *size), pixels)

        # Odd width and height put a sample on the center, so the inside
        # pixel is one of the matrix samples. -29.42 is the other way.
        odd = (100, 80, 181, 161, -29.42)
        ox, oy, ow, oh, oang, cols, rows = glow.box_geometry(odd)
        self.assertEqual(cols % 2, 1)
        self.assertEqual(rows % 2, 1)
        center = glow.rot_pt(0, 0, ox, oy, oang)
        odd_pixels = sample_pixels(odd, size)
        self.assertIn(glow.nearest(center[0], center[1], *size), odd_pixels)
        odd_corners = [
            glow.rot_pt(lx, ly, ox, oy, oang)
            for lx, ly in (
                (-ow / 2, -oh / 2),
                (ow / 2, -oh / 2),
                (ow / 2, oh / 2),
                (-ow / 2, oh / 2),
            )
        ]
        self.assertTrue(inside_polygon(center[0], center[1], odd_corners))
        past = glow.rot_pt(ow / 2 + 2, 0, ox, oy, oang)
        self.assertNotIn(glow.nearest(past[0], past[1], *size), odd_pixels)

    def test_tilt_changes_which_pixels_are_read(self):
        tilted = (30, 25, 70, 65, -14.18)
        upright = (30, 25, 70, 65, 0.0)
        size = (110, 100)
        wanted = sample_pixels(tilted, size)
        other = sample_pixels(upright, size)
        self.assertNotEqual(wanted, other)
        image = Image.new("RGB", size, (0, 0, 0))
        pix = image.load()
        for x, y in wanted:
            pix[x, y] = (254, 254, 254)
        matrix = glow.sample_matrix(image, tilted)
        self.assertTrue(all(value == 254 for row in matrix for value in row))
        missed = glow.sample_matrix(image, upright)
        self.assertTrue(any(value == 0 for row in missed for value in row))

    def test_manifest_times_and_missing_rows(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "000001.jpg", (20, 20), (10, 10, 10))
            fill(frames / "000002.jpg", (20, 20), (10, 10, 10))
            fill(frames / "000003.jpg", (20, 20), (10, 10, 10))
            (frames / "manifest.tsv").write_text(
                "# device\t/dev/video0\n"
                "index\tfile\tt_planned_s\tt_actual_s\tgap_s\tdiff\tclass\tepoch\tiso\n"
                "1\t000001.jpg\t0.000\t1.500\t0.000\t\tframe\t10.000\t2026-12-04T00:00:00.000\n"
                "2\t000002.jpg\t30.000\t31.512\t30.000\t\tframe\t40.000\t2026-12-04T00:00:30.000\n",
                encoding="utf-8",
            )
            boxes = tmp / "boxes.txt"
            boxes.write_text("2 2 8 8\n", encoding="utf-8")
            out = tmp / "out.csv"
            glow.run(boxes, frames, out, stand_in)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "frame,t_s,tile1")
            self.assertEqual(lines[1].split(",")[0:2], ["000001.jpg", "0.000"])
            self.assertEqual(lines[2].split(",")[0:2], ["000002.jpg", "30.012"])
            self.assertEqual(lines[3].split(",")[0:2], ["000003.jpg", ""])

    def test_no_manifest_omits_time(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "b.png", (16, 16), (1, 1, 1))
            fill(frames / "a.png", (16, 16), (1, 1, 1))
            boxes = tmp / "boxes.txt"
            boxes.write_text("1 1 4 5\n", encoding="utf-8")
            out = tmp / "out.csv"
            glow.run(boxes, frames, out, stand_in)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[0], "frame,tile1")
            self.assertEqual([line.split(",")[0] for line in lines[1:]], ["a.png", "b.png"])

    def test_size_warning_and_bad_returns(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "000001.png", (30, 20), (8, 8, 8))
            fill(frames / "000002.png", (12, 12), (8, 8, 8))
            boxes = tmp / "boxes.txt"
            boxes.write_text("1 1 6 6\n2 2 5 5\n", encoding="utf-8")
            out = tmp / "out.csv"
            err = io.StringIO()
            with redirect_stderr(err):
                glow.run(boxes, frames, out, stand_in)
            self.assertIn("000002.png is 12x12", err.getvalue())
            self.assertIn("first frame is 30x20", err.getvalue())
            self.assertTrue(out.is_file())

            def bad_bool(_pixels):
                return True

            out.unlink()
            with self.assertRaises(glow.GlowError) as caught:
                glow.run(boxes, frames, out, bad_bool)
            self.assertIn("000001.png tile1", str(caught.exception))
            self.assertIn("bool", str(caught.exception))
            self.assertFalse(out.exists())

            def bad_text(_pixels):
                return "no"

            with self.assertRaises(glow.GlowError) as caught:
                glow.run(boxes, frames, out, bad_text)
            self.assertIn("000001.png tile1", str(caught.exception))
            self.assertFalse(out.exists())

            def bad_second(pixels):
                # 2 2 5 5 is the second box and has three rows.
                if len(pixels) == 3:
                    return []
                return 1

            with self.assertRaises(glow.GlowError) as caught:
                glow.run(boxes, frames, out, bad_second)
            self.assertIn("tile2", str(caught.exception))
            self.assertFalse(out.exists())

            def non_finite(_pixels):
                return float("nan")

            with self.assertRaises(glow.GlowError) as caught:
                glow.run(boxes, frames, out, non_finite)
            self.assertIn("non-finite", str(caught.exception))
            self.assertFalse(out.exists())

    def test_unimplemented_writes_nothing(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            frames.mkdir()
            fill(frames / "000001.png", (20, 20), (3, 3, 3))
            fill(frames / "000002.png", (20, 20), (3, 3, 3))
            boxes = tmp / "boxes.txt"
            boxes.write_text("1 1 8 8\n", encoding="utf-8")
            out = tmp / "out.csv"
            seen = {"n": 0}

            def boom(_pixels):
                seen["n"] += 1
                if seen["n"] > 1:
                    raise NotImplementedError(SENTENCE)
                return 1

            with self.assertRaises(NotImplementedError):
                glow.run(boxes, frames, out, boom)
            self.assertFalse(out.exists())
            self.assertFalse((tmp / "out.csv.tmp").exists())

            proc = subprocess.run(
                [sys.executable, str(ROOT / "glow.py"), str(boxes), str(frames), str(out)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            lines = out.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines, [
                "frame,tile1",
                "000001.png,147",
                "000002.png,147",
            ])

    def test_ignores_subdirectories(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            frames = tmp / "frames"
            quiet = frames / "uninteresting"
            quiet.mkdir(parents=True)
            fill(frames / "000001.png", (16, 16), (4, 4, 4))
            fill(quiet / "000002.png", (16, 16), (4, 4, 4))
            boxes = tmp / "boxes.txt"
            boxes.write_text("1 1 4 4\n", encoding="utf-8")
            out = tmp / "out.csv"
            glow.run(boxes, frames, out, stand_in)
            body = out.read_text(encoding="utf-8").splitlines()[1:]
            self.assertEqual(len(body), 1)
            self.assertTrue(body[0].startswith("000001.png,"))

    def test_mark_paints_key_and_boxes(self):
        self.assertEqual(len({glow.box_color(i) for i in range(13)}), 13)
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            Image.new("RGB", (90, 70), (0, 0, 0)).save(tmp / "frame.png")
            (tmp / "boxes.txt").write_text(
                "20 16 56 44\n"
                "48 20 84 52 37.04\n"
                "18 30 46 58 -14.18\n",
                encoding="utf-8",
            )
            out = tmp / "marked.png"
            glow.mark_boxes(tmp / "frame.png", tmp / "boxes.txt", out)
            with Image.open(out) as marked:
                header = glow.KEY_H + len(glow.RULE)
                self.assertEqual(marked.size, (90, 70 + header))
                pix = marked.load()
                for index in range(3):
                    color = glow.box_color(index)
                    x0 = index * 90 // 3
                    x1 = (index + 1) * 90 // 3
                    for y in range(glow.KEY_H):
                        for x in range(x0, x1):
                            self.assertEqual(
                                pix[x, y], color, f"band {index} at {x},{y}"
                            )
                for x in range(90):
                    self.assertEqual(pix[x, glow.KEY_H], glow.RULE[0])
                    self.assertEqual(pix[x, glow.KEY_H + 1], glow.RULE[1])
                    self.assertEqual(pix[x, glow.KEY_H + 2], glow.RULE[2])
                # The frame starts under the band. Its top-left pixel was black.
                self.assertEqual(pix[0, header], (0, 0, 0))
                # Upright top edge is y=16 on the frame.
                self.assertEqual(pix[38, header + 16], glow.box_color(0))
                self.assertTrue(self.color_on_frame(marked, 1))
                self.assertTrue(self.color_on_frame(marked, 2))

            proc = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "glow.py"),
                    "--mark",
                    str(tmp / "frame.png"),
                    str(tmp / "boxes.txt"),
                    str(tmp / "cli.png"),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue((tmp / "cli.png").is_file())

    def test_mark_splits_width_and_keeps_a_short_frame(self):
        with tempfile.TemporaryDirectory(prefix="glow-", dir="/tmp") as tmp:
            tmp = Path(tmp)
            Image.new("RGB", (10, 6), (1, 2, 3)).save(tmp / "frame.png")
            (tmp / "boxes.txt").write_text(
                "6 2 9 5\n6 2 9 5\n6 2 9 5\n",
                encoding="utf-8",
            )
            out = tmp / "marked.png"
            glow.mark_boxes(tmp / "frame.png", tmp / "boxes.txt", out)
            header = glow.KEY_H + len(glow.RULE)
            with Image.open(out) as marked:
                self.assertEqual(marked.size, (10, 6 + header))
                pix = marked.load()
                # 10 / 3 leaves the extra pixel on the last slice: 3, 3, 4.
                spans = ((0, 3), (3, 6), (6, 10))
                for index, (x0, x1) in enumerate(spans):
                    color = glow.box_color(index)
                    for y in range(glow.KEY_H):
                        for x in range(x0, x1):
                            self.assertEqual(pix[x, y], color)
                self.assertEqual(pix[0, header], (1, 2, 3))
            Image.new("RGB", (20, 4), (0, 0, 0)).save(tmp / "short.png")
            glow.mark_boxes(tmp / "short.png", tmp / "boxes.txt", tmp / "short-out.png")
            with Image.open(tmp / "short-out.png") as short:
                self.assertEqual(short.size, (20, 4 + header))

    def color_on_frame(self, image, index):
        color = glow.box_color(index)
        pix = image.load()
        width, height = image.size
        for y in range(glow.KEY_H + len(glow.RULE), height):
            for x in range(width):
                if pix[x, y] == color:
                    return True
        return False


if __name__ == "__main__":
    unittest.main()
