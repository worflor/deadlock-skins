"""Tests for tools/lead.py: python -m unittest discover -s tools -p "test_*.py" -v"""
import os
import sys
import tempfile
import unittest

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lead  # noqa: E402
import store  # noqa: E402


class Lead(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)

    def path(self, name):
        return os.path.join(self.dir.name, name)

    def test_the_lead_is_a_full_frame_jpeg_under_the_store_limit(self):
        Image.new("RGB", (3000, 1500), (200, 160, 150)).save(self.path("in.png"))
        size = lead.lead(self.path("in.png"), self.path("out.jpg"))
        self.assertLessEqual(size, store.PICTURE_MAX)
        with Image.open(self.path("out.jpg")) as im:
            self.assertEqual((im.format, im.size), ("JPEG", lead.SIZE))

    def test_the_same_render_gives_the_same_bytes(self):
        Image.new("RGB", (1920, 1080), (90, 90, 90)).save(self.path("in.png"))
        lead.lead(self.path("in.png"), self.path("a.jpg"))
        lead.lead(self.path("in.png"), self.path("b.jpg"))
        with open(self.path("a.jpg"), "rb") as a, open(self.path("b.jpg"), "rb") as b:
            self.assertEqual(a.read(), b.read())

    def test_the_grain_is_fine_and_the_same_strength_everywhere(self):
        flat = Image.new("RGB", lead.SIZE, (128, 128, 128))
        out = lead.grain(flat)
        sd = ImageStat.Stat(out.convert("L")).stddev[0]
        self.assertAlmostEqual(sd, lead.GRAIN, delta=0.6)
        self.assertAlmostEqual(ImageStat.Stat(out.convert("L")).mean[0], 128, delta=0.5)

    def test_the_focus_moves_the_cut_to_the_subject(self):
        # A wide render with a white subject at three quarters of its width: the lead centres it.
        im = Image.new("RGB", (3840, 1080), (0, 0, 0))
        im.paste((255, 255, 255), (2830, 440, 2930, 640))
        framed = lead.frame(im, focus=2880 / 3840)
        bbox = framed.convert("L").point(lambda v: 255 if v > 128 else 0).getbbox()
        self.assertAlmostEqual((bbox[0] + bbox[2]) / 2, lead.SIZE[0] / 2, delta=4)

    def test_the_focus_stops_at_the_edge(self):
        im = Image.new("RGB", (3840, 1080), (0, 0, 0))
        im.paste((255, 255, 255), (3800, 500, 3840, 580))
        framed = lead.frame(im, focus=1.0)
        self.assertEqual(framed.getpixel((lead.SIZE[0] - 5, 540)), (255, 255, 255))

    def test_a_tall_render_keeps_its_middle(self):
        im = Image.new("RGB", (1080, 1920), (0, 0, 0))
        im.paste((255, 255, 255), (0, 950, 1080, 970))
        framed = lead.frame(im)
        self.assertEqual(framed.size, lead.SIZE)
        self.assertGreater(framed.getpixel((960, 540))[0], 200)

    def test_a_moving_lead_starts_on_its_hold_and_loops_under_dmms_limit(self):
        folder = self.path("frames")
        os.mkdir(folder)
        for i in range(12):
            im = Image.new("RGB", (480, 270), (20, 20, 20))
            im.paste((230, 230, 230) if i == 4 else (40 + i * 10, 90, 160), (100 + i * 10, 100, 180 + i * 10, 170))
            im.save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        with open(os.path.join(folder, "timing.json"), "w") as f:
            f.write('{"fps": 24, "hold": {"frame": 5, "ms": 1000}}')
        n, width, q, frames, secs = lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
        self.assertLessEqual(n, lead.MOVING_BUDGET)
        self.assertEqual((width, frames), (1920, 12), "a calm loop keeps the full width")
        self.assertAlmostEqual(secs, 12 / 24 + 1, places=2)
        with open(self.path("loop.webp"), "rb") as f:
            self.assertTrue(store.moving(f.read(32)))
        with Image.open(self.path("loop.webp")) as im:
            self.assertEqual((im.n_frames, im.size), (12, lead.SIZE))
            self.assertGreater(im.convert("RGB").getpixel((720, 540))[0], 180,
                               "the loop opens on the hold frame, the still Magician serves beside it")
            self.assertGreaterEqual(im.info["duration"], 1000)

    def test_only_the_numbered_frames_go_in_the_loop(self):
        # A render folder also holds its contact sheet, and it sorts ahead of frame_0001: it must never be a frame.
        folder = self.path("frames")
        os.mkdir(folder)
        for i in range(3):
            Image.new("RGB", (64, 36), (i * 40, 0, 0)).save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        Image.new("RGB", (192, 36)).save(os.path.join(folder, "contact-sheet.jpg"))
        said = []
        files = lead.frame_files(folder, said.append)
        self.assertEqual([os.path.basename(f) for f in files], ["frame_0001.png", "frame_0002.png", "frame_0003.png"])
        self.assertIn("contact-sheet.jpg", said[0])
        os.remove(os.path.join(folder, "frame_0002.png"))
        with self.assertRaisesRegex(SystemExit, "missing"):
            lead.frame_files(folder)
        Image.new("RGB", (64, 36)).save(os.path.join(folder, "frame_0002.png"))
        for i in range(2):
            Image.new("RGB", (64, 36)).save(os.path.join(folder, f"draft_{i + 1:03d}.png"))
        with self.assertRaisesRegex(SystemExit, "more than one run"):
            lead.frame_files(folder)
        for i in range(2):
            os.remove(os.path.join(folder, f"draft_{i + 1:03d}.png"))
        Image.new("RGB", (32, 18)).save(os.path.join(folder, "frame_0004.png"))
        with self.assertRaisesRegex(SystemExit, "not all one size"):
            lead.frame_files(folder)

    def test_a_light_sweeping_across_decodes_without_ghosts(self):
        # A bright band crossing a grained, textured frame: with long runs between keyframes, libwebp's patches
        # leave blocks of old light behind it.
        base = lead.grain(Image.radial_gradient("L").resize((640, 360)).convert("RGB"))
        frames = []
        for i in range(48):
            band = Image.new("L", (640, 360), 0)
            band.paste(200, (i * 14 - 80, 0, i * 14, 360))
            frames.append(ImageChops.screen(base, Image.merge("RGB", (band,) * 3)))
        durs = [42] * 48
        data = lead.encode(frames, durs, 78, 4)
        self.assertLessEqual(lead.ghosts(data, frames, durs), lead.MAX_BLOCK)
        self.assertGreater(lead.ghosts(data, frames[::-1], durs), lead.MAX_BLOCK,
                           "a loop that shows other pictures than its frames is caught")

    def test_the_loop_keeps_its_speed_and_a_boomerang_comes_back(self):
        order, durs = lead.sequence(5, 24, (3, 800), False)
        self.assertEqual(order, [2, 3, 4, 0, 1])
        self.assertEqual(sum(durs), round(5 * 1000 / 24) + 800)
        order, _ = lead.sequence(4, 24, (1, 0), True)
        self.assertEqual(order, [0, 1, 2, 3, 2, 1])


if __name__ == "__main__":
    unittest.main()
