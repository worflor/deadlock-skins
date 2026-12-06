"""Tests for tools/lead.py: python -m unittest discover -s tools -p "test_*.py" -v"""
import os
import sys
import tempfile
import unittest

from PIL import Image, ImageStat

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


if __name__ == "__main__":
    unittest.main()
