"""Tests for tools/lead.py: python -m unittest discover -s tools -p "test_*.py" -v"""
import concurrent.futures
import io
import os
import sys
import tempfile
import unittest

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageStat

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

    def test_a_moving_lead_has_no_grain(self):
        p = self.path("flat.png")
        Image.new("RGB", (1920, 1080), (128, 128, 128)).save(p)
        (f,) = lead.moving_frames((p,), 0.5, 1280)
        self.assertEqual(f.size, (1280, 720))
        self.assertEqual(f.getextrema(), ((128, 128),) * 3)

    def test_a_trial_in_its_own_process_makes_the_same_loop(self):
        files = []
        for i in range(3):
            im = Image.new("RGB", (960, 540), (30, 40, 60))
            ImageDraw.Draw(im).ellipse((100 + i * 20, 200, 260 + i * 20, 360), fill=(220, 180, 90))
            files.append(self.path(f"frame_{i + 1:04d}.png"))
            im.save(files[-1])
        job = (tuple(files), (42, 42, 42), 0.5, 960, 75, 1, True)
        with concurrent.futures.ProcessPoolExecutor(1) as pool:
            self.assertEqual(pool.submit(lead.trial, job).result(), lead.trial(job))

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
            im = Image.new("RGB", (1280, 720), (20, 20, 20))
            im.paste((230, 230, 230) if i == 4 else (40 + i * 10, 90, 160), (260 + i * 20, 260, 420 + i * 20, 400))
            im.save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        with open(os.path.join(folder, "timing.json"), "w") as f:
            f.write('{"fps": 24, "hold": {"frame": 5, "ms": 1000}}')
        n, width, q, frames, secs = lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
        self.assertLessEqual(n, lead.MOVING_BUDGET)
        self.assertEqual((width, frames), (1280, 12), "a calm loop keeps the render's full width")
        self.assertAlmostEqual(secs, 12 / 24 + 1, places=2)
        with open(self.path("loop.webp"), "rb") as f:
            self.assertTrue(store.moving(f.read(32)))
        with Image.open(self.path("loop.webp")) as im:
            self.assertEqual(im.size, (1280, 720))
            self.assertGreater(im.convert("RGB").getpixel((480, 360))[0], 180,
                               "the loop opens on the hold frame, the still Magician serves beside it")
            self.assertGreaterEqual(im.info["duration"], 1000)
            total = 0
            for i in range(im.n_frames):
                im.seek(i)
                im.load()
                total += im.info["duration"]
            self.assertEqual(total, round(secs * 1000))

    def test_a_moving_lead_is_never_wider_than_its_render(self):
        folder = self.path("frames")
        os.mkdir(folder)
        for i in range(3):
            Image.new("RGB", (1000, 562), (60 + i * 20, 60, 60)).save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        _, width, _, _, _ = lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
        self.assertEqual(width, 960, "1000 px of render is not upscaled to 1120")

    def test_a_loop_that_cannot_fit_leaves_faint_changes_alone_before_quality_goes(self):
        folder = self.path("frames")
        os.mkdir(folder)
        for i in range(3):
            Image.new("RGB", (960, 540), (60 + i * 20, 60, 60)).save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        real, asked = lead.trial, []

        def attempt(fits_at):
            def run(job):
                asked.append((job[-3], job[-2:]))
                return real(job) if job[-2:] == fits_at else bytes(lead.MOVING_BUDGET + 1)
            return run
        try:
            lead.trial = attempt((1, False))
            lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
            self.assertEqual({t for _, t in asked}, {(1, False)}, "a loop that fits is made as it always was")
            asked.clear()
            lead.trial = attempt(lead.THRIFTS[-1][:2])
            _, _, q, _, _ = lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
            self.assertGreaterEqual(q, lead.MOVING_QUALITY_FLOOR)
            self.assertTrue(all(q >= lead.MOVING_QUALITY_FLOOR for q, _ in asked))
            self.assertEqual(list(dict.fromkeys(t for _, t in asked)), list(dict.fromkeys(t[:2] for t in lead.THRIFTS)),
                             "it gives up the least first")
        finally:
            lead.trial = real

    def test_an_eased_block_may_drift_further_but_not_far(self):
        def sent(step, ease):
            frames = [Image.new("RGB", (160, 96), (90 + (step if i else 0),) * 3) for i in range(2)]
            return len(lead.replenish(frames, [42, 42], 80, 4, ease=ease))
        still = sent(0, 1)
        self.assertGreater(sent(30, 2), still, "a real change is always sent")
        self.assertGreaterEqual(sent(2, 1), sent(2, 2))

    def test_light_on_a_still_thing_is_not_movement(self):
        cells = (20, 6)
        still = Image.effect_noise((320, 96), 60).convert("RGB")
        dimmed = [still.point(lambda v, k=k: round(v * (1 - 0.08 * k)) + 3 * k) for k in range(6)]
        lasts, moves = lead.lasting(dimmed, cells)[0]
        self.assertLessEqual(max(lasts), lead.BRIEF, "the light changes everywhere")
        self.assertEqual(moves, set(), "and nothing moves")
        slid = [ImageChops.offset(still, 8 * k, 0) for k in range(6)]
        self.assertGreater(len(lead.lasting(slid, cells)[0][1]), 100, "the same picture sliding is all movement")

    def test_a_crowd_of_movement_costs_less_and_a_lone_thing_moving_stays_sharp(self):
        noise = Image.effect_noise((960, 540), 60).filter(ImageFilter.GaussianBlur(1)).convert("RGB")

        def loop(size):
            """A patch of noise SIZE across, sliding over grey."""
            frames = []
            for k in range(6):
                im = Image.new("RGB", (960, 540), (110, 110, 110))
                im.paste(ImageChops.offset(noise, 8 * k, 0).crop((0, 0) + size), (320, 160))
                frames.append(im)
            return frames, [lead.replenish(frames, [42] * 6, 80, 4, brief=b) for b in (False, True)]

        def off(data, frames):
            with Image.open(io.BytesIO(data)) as im:
                im.seek(2)
                return sum(lead.block_errors(im.convert("RGB"), frames[2], (60, 34)))
        _, (plain, thrifty) = loop((640, 380))
        self.assertLess(len(thrifty), 0.7 * len(plain))
        frames, (plain, thrifty) = loop((48, 48))
        self.assertLess(off(thrifty, frames), 1.1 * off(plain, frames))

    def test_a_loop_that_smears_is_refused_even_when_its_blocks_pass(self):
        folder = self.path("frames")
        os.mkdir(folder)
        for i in range(3):
            Image.new("RGB", (960, 540), (60 + i * 20, 60, 60)).save(os.path.join(folder, f"frame_{i + 1:04d}.png"))
        real = lead.smeared
        lead.smeared = lambda *a: lead.MAX_SMEAR + 1
        try:
            with self.assertRaises(SystemExit):
                lead.moving_lead(folder, self.path("loop.webp"), say=lambda *_: None)
        finally:
            lead.smeared = real
        self.assertFalse(os.path.exists(self.path("loop.webp")), "nothing is written")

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
        # A bright band crossing a grained, textured frame: libwebp's own encoder, with long runs between keyframes,
        # left blocks of old light behind it.
        base = lead.grain(Image.radial_gradient("L").resize((640, 360)).convert("RGB"))
        frames = []
        for i in range(48):
            band = Image.new("L", (640, 360), 0)
            band.paste(200, (i * 14 - 80, 0, i * 14, 360))
            frames.append(ImageChops.screen(base, Image.merge("RGB", (band,) * 3)))
        durs = [42] * 48
        data = lead.replenish(frames, durs, 78, 4)
        self.assertLessEqual(lead.ghosts(data, frames, durs), lead.MAX_BLOCK)
        self.assertGreater(lead.ghosts(data, frames[::-1], durs), lead.MAX_BLOCK,
                           "a loop that shows other pictures than its frames is caught")

    def test_dense_detail_is_not_a_ghost_and_a_stale_block_in_it_is(self):
        # Texture so fine that a frame sent whole strays past MAX_BLOCK: that is the codec's price, not a ghost. A
        # block of that texture showing the wrong picture is still caught.
        frame = Image.new("RGB", (160, 96))
        frame.putdata([((x * 97 + y * 57) % 256, (x * 31 + y * 151) % 256, (x * 199 + y * 23) % 256)
                       for y in range(96) for x in range(160)])
        whole = lead.mux((160, 96), [[0, 0, 160, 96, 500, False, lead.still(frame, 60)[0]]])
        self.assertGreater(lead.ghosts(whole, [frame], [500]), lead.MAX_BLOCK, "the texture is as hard as it must be")
        self.assertLessEqual(lead.ghosts(whole, [frame], [500], 60), lead.MAX_BLOCK)
        meant = frame.copy()
        meant.paste(ImageChops.invert(frame.crop((48, 32, 64, 48))), (48, 32))
        self.assertGreater(lead.ghosts(whole, [meant], [500], 60), lead.MAX_BLOCK, "a stale block is still a ghost")

    def test_what_stands_still_is_sent_once(self):
        # A grained still set with one small square moving: after the first frame only the square's corner of the
        # picture is ever sent, a few hundred bytes a frame.
        base = lead.grain(Image.radial_gradient("L").resize((640, 360)).convert("RGB"))
        frames = []
        for i in range(24):
            f = base.copy()
            f.paste((240, 200, 120), (40 + i * 4, 40, 72 + i * 4, 72))
            frames.append(f)
        durs = [42] * 24
        data = lead.replenish(frames, durs, 80, 4)
        anmf = [payload for fourcc, payload in lead.chunks(data) if fourcc == b"ANMF"]
        self.assertLess(sum(len(p) for p in anmf[1:]), 23 * 1024, "each patch a few hundred bytes")
        self.assertLessEqual(lead.ghosts(data, frames, durs), lead.MAX_BLOCK)
        for fourcc, payload in lead.chunks(data):
            if fourcc == b"ANMF" and payload[15] == 0:  # a patch, blended over what is there
                x, y = int.from_bytes(payload[0:3], "little") * 2, int.from_bytes(payload[3:6], "little") * 2
                w, h = int.from_bytes(payload[6:9], "little") + 1, int.from_bytes(payload[9:12], "little") + 1
                self.assertLessEqual(y + h, 72 + 2 * lead.BLOCK, "a patch covers what moved, not the set")
                self.assertLessEqual(w, 640)

    def test_the_cover_is_finer_the_longer_it_stands(self):
        base = lead.grain(Image.radial_gradient("L").resize((320, 180)).convert("RGB"))
        moving = [lead.grain(Image.radial_gradient("L").resize((320, 180)).rotate(i * 9).convert("RGB")) for i in range(24)]
        self.assertEqual(lead.cover_quality([base] * 24, 75), lead.COVER_MAX, "a still set keeps its cover all loop")
        self.assertLess(lead.cover_quality(moving, 75), 80, "a cover that is gone in a frame gets little more")
        self.assertGreaterEqual(lead.cover_quality(moving, 75), 75)

    def test_a_frame_where_everything_moved_goes_whole(self):
        # Every block changes at once: a patch would carry the whole frame plus its alpha, so the frame goes whole,
        # opaque and unblended, and the loop still decodes clean.
        frames = [lead.grain(Image.radial_gradient("L").resize((320, 180)).convert("RGB"))]
        frames.append(lead.grain(ImageChops.invert(frames[0])))
        durs = [500, 42]
        data = lead.replenish(frames, durs, 80, 4)
        second = [p for fourcc, p in lead.chunks(data) if fourcc == b"ANMF"][1]
        self.assertEqual((int.from_bytes(second[6:9], "little") + 1, int.from_bytes(second[9:12], "little") + 1, second[15]),
                         (320, 180, 2))
        self.assertLessEqual(lead.ghosts(data, frames, durs), lead.MAX_BLOCK)

    def test_a_smear_sees_a_stale_patch_and_not_the_codecs_fizz(self):
        # A smooth frame: a block left 8 levels too bright is a stale patch the eye sees at once, yet MAX_BLOCK reads
        # it as 8, under its limit. Fizz of +-12 levels on a busy texture averages to 12 there and is invisible.
        smooth = Image.linear_gradient("L").resize((64, 64)).convert("RGB")
        stale = smooth.copy()
        stale.paste(ImageChops.add(smooth.crop((16, 16, 32, 32)), Image.new("RGB", (16, 16), (8, 8, 8))), (16, 16))
        busy = lead.grain(Image.new("RGB", (64, 64), (120, 120, 120)), 30, 0.3)
        fizz = Image.merge("RGB", [ImageChops.add(b, Image.effect_noise((64, 64), 12).point(lambda v: v // 8), 1, -16)
                                   for b in busy.split()])
        cells = (4, 4)
        self.assertGreater(lead.smears(stale, smooth, lead.busyness(smooth), cells)[5], lead.SMEAR)
        self.assertLess(max(lead.smears(fizz, busy, lead.busyness(busy), cells)), lead.SMEAR)
        # A lone glint, one 4 px square, does not count: an edge or a patch always covers several.
        glint = smooth.copy()
        glint.paste((255, 255, 255), (36, 36, 40, 40))
        self.assertLess(lead.smears(glint, smooth, lead.busyness(smooth), cells)[10], lead.SMEAR)

    def test_a_block_between_two_sent_blocks_is_sent_too(self):
        # Two squares move a block apart: the block between them goes in the same patch, so the patch has one soft
        # edge round all three rather than one round each.
        base = lead.grain(Image.new("RGB", (160, 96), (60, 70, 80)))
        moved = base.copy()
        moved.paste((220, 200, 120), (32, 32, 48, 48))
        moved.paste((220, 200, 120), (64, 32, 80, 48))
        data = lead.replenish([base, moved], [500, 42], 80, 4)
        patch = [p for fourcc, p in lead.chunks(data) if fourcc == b"ANMF"][1]
        x0, y0 = int.from_bytes(patch[0:3], "little") * 2, int.from_bytes(patch[3:6], "little") * 2
        body = lead.chunk(b"VP8X", bytes([0x10, 0, 0, 0]) + patch[6:12]) + patch[16:]
        alpha = Image.open(io.BytesIO(b"RIFF" + (4 + len(body)).to_bytes(4, "little") + b"WEBP" + body)).getchannel("A")
        self.assertEqual(alpha.getpixel((56 - x0, 40 - y0)), 255, "the block between the two is part of the patch")
        self.assertLessEqual(lead.ghosts(data, [base, moved], [500, 42]), lead.MAX_BLOCK)

    def test_frames_with_nothing_to_send_lengthen_the_one_before(self):
        f = lead.grain(Image.new("RGB", (320, 180), (90, 100, 110)))
        data = lead.replenish([f] * 5, [1500, 42, 41, 42, 42], 80, 4)
        with Image.open(io.BytesIO(data)) as im:
            im.load()
            self.assertEqual((im.n_frames, im.info["duration"]), (1, 1500 + 42 + 41 + 42 + 42))

    def test_the_blend_is_the_decoders_to_the_level(self):
        # Every alpha a patch uses, over every kind of canvas: what blend works out must be what the decoder shows,
        # or replenish would be measuring against a picture nobody sees.
        canvas = Image.radial_gradient("L").resize((64, 64)).convert("RGB")
        patch = Image.linear_gradient("L").resize((64, 64)).rotate(90).convert("RGB")
        alpha = Image.new("L", (64, 64))
        for k, level in enumerate((0, 85, 170, 255)):
            alpha.paste(level, (k * 16, 0, k * 16 + 16, 64))
        patch.putalpha(alpha)
        first, shown = lead.still(canvas, 90, 4)
        payload, decoded = lead.still(patch, 90, 4)
        data = lead.mux((64, 64), [[0, 0, 64, 64, 100, False, first], [0, 0, 64, 64, 100, True, payload]])
        with Image.open(io.BytesIO(data)) as im:
            im.seek(1)
            self.assertEqual(ImageChops.difference(im.convert("RGB"), lead.blend(shown, decoded)).getbbox(), None)

    def test_the_loop_keeps_its_speed_and_a_boomerang_comes_back(self):
        order, durs = lead.sequence(5, 24, (3, 800), False)
        self.assertEqual(order, [2, 3, 4, 0, 1])
        self.assertEqual(sum(durs), round(5 * 1000 / 24) + 800)
        order, _ = lead.sequence(4, 24, (1, 0), True)
        self.assertEqual(order, [0, 1, 2, 3, 2, 1])


if __name__ == "__main__":
    unittest.main()
