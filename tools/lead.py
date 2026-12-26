"""The house finish for the picture a listing leads with, so every mod's first picture belongs to one set.

    python tools/lead.py IN OUT [--focus X]
    python tools/lead.py --frames DIR OUT.webp [--focus X] [--fps N] [--hold FRAME:MS] [--boomerang]

IN is the finished render (no baked-in type: the store and DMM print the name). OUT is a 1920x1080 JPEG under the
store's picture limit, cut to fill the frame with the subject's centre at X (a fraction of IN's width, default 0.5)
as far as the frame allows, then given one fine film grain, the same on every mod. The grain is seeded, so the same
render always gives the same bytes. Pillow only, like the rest of the store's tools.

What makes a good lead (docs/manifest.md, "The lead picture"): the subject sits in the middle of the frame, because
DMM cuts the first picture to the middle on its store card (192 px tall) and behind the title on the mod's page
(about 4:1); only the gallery shows it whole.

--frames makes a moving lead: DIR's frames (PNG or JPEG, in name order) as one looping animated WebP that DMM and the
store play, fitted under DMM's 2 MiB per picture. A timing.json in DIR may say {"fps": 24, "hold": {"frame": 1, "ms":
1200}, "boomerang": false}; the flags override it. The loop starts on the hold frame, the cover the gesture lands on:
it is the still that stands in wherever a picture cannot move (Magician serves it beside the loop), and it holds as
one frame shown for MS, which costs nothing. The rest play at FPS and come back round to it. --boomerang plays the
frames forward then back: right for a camera push or a light sweep, wrong for anything with weight in it. It gets no
grain (see GRAIN). The loop is made by hand rather than by libwebp's animation encoder: the first frame whole (finer
the longer it stands), then each frame as a patch of only the blocks that need it, measured against what the decoder
will really be showing (see replenish), so whatever stands still is paid for once. The size is found by search: the
widest of 1920, 1600, 1280, 1120 and 960 px (never wider than the render) that keeps the quality at least 70, then the
best quality that fits at it. The loop is decoded and checked block by block against its frames before anything is
written (see ghosts).
"""
import array
import concurrent.futures
import contextlib
import functools
import json
import math
import io
import os
import re
import random
import struct
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageMath

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from store import MOVING_MAX, PICTURE_MAX  # noqa: E402

SIZE = (1920, 1080)
GRAIN = 3.2          # the grain's strength: its standard deviation, in 8-bit levels
GRAIN_SOFTEN = 0.55  # a slight blur, so the grain reads as film rather than pixel noise
TILE = 1021          # the grain is a seeded tile this big (prime, so its repeat never lines up with anything)
# Only the still wears it. On a moving lead lossy WebP keeps a fifth of the grain, as blotches in smooth light rather
# than as grain, and charges 4 to 15% of the bytes for it: without it a loop came out closer to its render in every
# measure, with no banding to hide.
QUALITIES = (92, 90, 88, 86, 84, 82, 80)
# A moving lead: the widths tried, widest first, and the least quality a width may keep before a narrower one is
# better. A width wider than the render is never tried: the upscale costs bytes and shows nothing more. Under the
# limit with some room, since DMM refuses a picture over it.
WIDTHS = (1920, 1600, 1280, 1120, 960, 864)
MOVING_QUALITY_FLOOR = 70
MOVING_BUDGET = MOVING_MAX - 48 * 1024
# The search tries every QUALITY_STEPth quality up to QUALITY_MAX, then the ones between the last that fits and the next.
QUALITY_STEP = 4
QUALITY_MAX = 92
# How far a decoded loop may stray from its frames: the worst 16 px block's mean difference, in 8-bit levels. A loop
# of whole frames measures 7 or 8 here, from the grain and the quality; a seam where libwebp's own animation encoder
# patched part of a frame measured 14, and ghosts from its patches piling up 62. Very fine detail (Maid Lash's frills)
# can cost a frame sent whole that much by itself, so a block past it still passes if it is within DRIFT of what the
# whole frame at the loop's quality gives there: that is the codec's price, and no patch of ours left it (see ghosts).
MAX_BLOCK = 10
# The second gate, beside MAX_BLOCK: the decoded loop's worst smear (see SMEAR). Both must hold, so it can only refuse
# a loop, never let through one MAX_BLOCK would not. Old encodes with plainly stale blocks of light that MAX_BLOCK
# passed (worst block 7.7) measured 5 to 12 here; loops of whole frames measure 2.4 to 3.6, replenish's 3.8 to 4.
MAX_SMEAR = 5
# The same for a loop that sends its passing blocks with less (see BRIEF): their softness alone measures 6 to 7. A
# single frame shown one frame late measured over 100.
MAX_SMEAR_BRIEF = 8
# How replenish decides what to send again. BLOCK is its grid, VP8's own 16 px macroblock, so a patch never splits
# one. A block's error is its mean difference from the frame, as ghosts measures it; its floor is the error it had
# just after it was last sent, the best the encode can do there (high in brick or grain, low in a smooth sky). A
# block is sent again once it is DRIFT levels worse than its floor, or STRAY off at all (under MAX_BLOCK, unless its
# floor is already near that). Measuring from the floor rather than from zero is what keeps a busy texture from being
# sent every frame for noise the encode could never take out anyway. Sending eagerly at a slightly lower quality beats
# sending late at a higher one: from DRIFT 2 to 1, the same smoothness cost 6% fewer bytes on the fog glove, 16% on the
# moving fog and 24% on Venator, and the same low-pass error 2 to 15% fewer. (With grain in the frames it had to be 2:
# the grain alone drifts by one.) Slow change (fog drifting a level a frame) would
# then move in steps, block by block, so every SETTLE frames each block that has moved at all, more than STIR levels
# since it was sent, is sent again with the others: a moving region refreshes as a whole a few times a second, like
# keyframes but only where something moves, and at 6 a slow beam visibly stepped. Every other frame rather than every
# third came out both smaller and closer on the v5 fog, where nearly everything moves.
BLOCK = 16
DRIFT = 1
STRAY = 8
SETTLE = 2
STIR = 0.75
# A block that changes again within BRIEF frames, by more than PASSING levels, is on screen too briefly to be looked at,
# so a loop that will not fit otherwise sends it with less when much of the picture is changing: the patch's quality
# falls towards BRIEF_QUALITY, and what moves is softened by up to BRIEF_SOFT px, the way a camera blurs it. Both come
# in with the share of the picture that is brief, in full at CROWD. When only a little moves it is where everyone is
# looking, and it costs little, so it stays sharp: without that, the threads of silk a whole scene was about turned to
# mush. Light sweeping over a thing that stands still is not movement and never softens it: what is left of a block's
# change once brightness and contrast are allowed for has to be over a level more than SHADED of its own detail (see
# moved). Whatever then stands still for HOLDS frames is sent once more at the loop's own quality. Shorter pauses are
# not worth a second sending (18 frames rather than 60 cost 12% more), nor is the end of the loop, as the first frame
# comes round again there, sharp. A 19 second loop whose whole picture changes several times over came out a quarter
# smaller at the same width.
BRIEF = 12
PASSING = 2
CROWD = 0.2
HOLDS = 120
SHADED = 0.4
BRIEF_QUALITY = 20
BRIEF_SOFT = 1.0
# What the search gives up when a loop will not keep the quality floor, the least first, as (ease, brief, narrowest).
# EASE is how many times DRIFT and STIR a block may stray before it is sent again: most of a long loop over a still
# set is light spilling a level or two over things that never move, and at twice DRIFT that is left alone (8 to 16%
# smaller over three stretches of a 19 second loop, inside both gates below). BRIEF spends less on what is only
# passing. NARROWEST is the last of WIDTHS it may try. A loop that fits at the first is made exactly as it always was.
THRIFTS = ((1, False, 960), (2, False, 960), (2, True, 960), (2, True, 864), (3, True, 864))
# A patch that would cover a quarter of the frame or more is weighed against the whole frame, sent opaque: the whole
# frame wins if it costs no more than WHOLE_SLACK times the patch, since it also brings every other block back to its
# best. Where everything moves (drifting fog, sweeping beams) a whole frame is often the cheaper of the two, as it has
# no soft edges or alpha to carry.
WHOLE_SHARE = 0.25
WHOLE_SLACK = 1.5
# The first frame's quality: whatever never moves keeps it for the whole loop, so it is sent finer the longer it
# lasts. It gets COVER_LIFT quality points for each doubling of the frames its blocks stay put, on average, up to
# COVER_MAX. On Venator (a figure against a still set) that took the cover to 92 and cut the loop's average error by a
# sixth for 3% fewer bytes, as the patches could then afford a slightly lower quality; on the v5 fog, where little
# stays put, it moved the cover only to 80.
COVER_LIFT = 4
COVER_MAX = 92
# The soft edge round a patch, so it never shows a seam: how far past its blocks it reaches (px) and how opaque it is
# there (of 255). A flat step rather than a smooth ramp, because WebP keeps alpha losslessly and a ramp cost over
# twice as much; a second step at 85 cost more and showed no better. (85 and 170 are the partial alphas blend is exact
# at.) It also keeps VP8's loop filter from smearing a patch's edge into the flat fill beside it, which with hard
# edges strayed by 12.
FEATHER = ((5, 170), (2, 255))
# A block's smear (see smears): the third-worst of its sixteen 4 px squares' mean error, each divided by how busy the
# frame is there. It sees what MAX_BLOCK's 16 px average misses or overrates: a stale block of light or a ghost of a
# glass edge in a smooth place reads high, the codec's fizz on a busy edge reads low. A block whose smear passes
# SMEAR is sent again even when its mean is fine; holding every block there costs about 0.1% more bytes.
SMEAR = 3


def frame(im, focus=0.5):
    """IN cut and scaled to fill SIZE, its horizontal centre as close to `focus` (0..1 of its width) as fits."""
    w, h = im.size
    target = SIZE[0] / SIZE[1]
    if w / h > target:  # wider than the frame: choose which part of the width to keep
        cw = round(h * target)
        left = min(max(round(focus * w - cw / 2), 0), w - cw)
        box = (left, 0, left + cw, h)
    else:               # taller: keep the middle
        ch = round(w / target)
        top = (h - ch) // 2
        box = (0, top, w, top + ch)
    return im.crop(box).resize(SIZE, Image.LANCZOS)


@functools.lru_cache(maxsize=4)
def grain_tile(seed=7, strength=GRAIN, soften=GRAIN_SOFTEN):
    """The grain: a seeded tile of soft gaussian noise centred on 128, standard deviation STRENGTH after softening."""
    rnd = random.Random(seed)
    raw = Image.new("L", (TILE, TILE))
    raw.putdata([min(255, max(0, round(128 + rnd.gauss(0, 40)))) for _ in range(TILE * TILE)])
    soft = raw.filter(ImageFilter.GaussianBlur(soften))
    # Rescale to the wanted strength around 128.
    hist = soft.histogram()
    n = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / n
    sd = (sum(c * (i - mean) ** 2 for i, c in enumerate(hist)) / n) ** 0.5
    k = strength / sd
    return soft.point(lambda v: min(255, max(0, round(128 + (v - mean) * k))))


def grain(im, strength=GRAIN, soften=GRAIN_SOFTEN):
    """IN with the house grain over it: the same monochrome grain added to each channel."""
    tile = grain_tile(7, strength, soften)
    g = Image.new("L", im.size)
    for x in range(0, im.width, TILE):
        for y in range(0, im.height, TILE):
            g.paste(tile, (x, y))
    g3 = Image.merge("RGB", (g, g, g))
    return ImageChops.add(im.convert("RGB"), g3, scale=1.0, offset=-128)


def jpeg(im):
    """The best-quality JPEG of IN under the store's picture limit."""
    for q in QUALITIES:
        b = io.BytesIO()
        im.save(b, "JPEG", quality=q, subsampling=0, optimize=True)
        if b.tell() <= PICTURE_MAX:
            return b.getvalue()
    raise SystemExit(f"no JPEG of it fits in {PICTURE_MAX // 1024} KiB, even at quality {QUALITIES[-1]}")


def lead(src, dst, focus=0.5):
    with Image.open(src) as im:
        data = jpeg(grain(frame(im.convert("RGB"), focus)))
    with open(dst, "wb") as f:
        f.write(data)
    return len(data)


FRAME_NAME = re.compile(r"^(.*?)(\d+)\.(png|jpe?g)$", re.IGNORECASE)


def frame_files(folder, say=lambda m: None):
    """The numbered frames in DIR (frame_0001.png, frame_0002.png...), in number order. Anything else beside them,
    like a contact sheet or a preview still, is left out and named, so it can never become a frame of the loop."""
    runs, others = {}, []
    for n in os.listdir(folder):
        m = FRAME_NAME.match(n)
        if m:
            runs.setdefault((m.group(1), m.group(3).lower()), []).append((int(m.group(2)), n))
        elif n.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            others.append(n)
    runs = {k: v for k, v in runs.items() if len(v) >= 2}
    if not runs:
        raise SystemExit(f"{folder}: a moving lead needs at least two numbered frames (frame_0001.png, frame_0002.png...)")
    if len(runs) > 1:
        names = ", ".join(f"{p}####.{e}" for p, e in sorted(runs))
        raise SystemExit(f"{folder}: more than one run of numbered frames ({names}); keep one run in the folder")
    (run,) = runs.values()
    run.sort()
    nums = [k for k, _ in run]
    missing = sorted(set(range(nums[0], nums[-1] + 1)) - set(nums))
    if missing:
        raise SystemExit(f"{folder}: frames {', '.join(map(str, missing[:8]))} are missing from the run")
    files = [os.path.join(folder, n) for _, n in run]
    sizes = {}
    for f in files:
        with Image.open(f) as im:
            sizes.setdefault(im.size, os.path.basename(f))
    if len(sizes) > 1:
        raise SystemExit(f"{folder}: the frames are not all one size ({', '.join(f'{w}x{h} from {n}' for (w, h), n in sizes.items())})")
    if others:
        say(f"  left out (not a numbered frame): {', '.join(sorted(others))}")
    return files


def timing_of(folder, fps=None, hold=None, boomerang=None):
    """The loop's timing: timing.json in the folder, overridden by what the command line says."""
    t = {}
    p = os.path.join(folder, "timing.json")
    if os.path.isfile(p):
        with open(p, encoding="utf-8") as f:
            t = json.load(f)
    fps = fps or t.get("fps") or 24
    h = t.get("hold") or {}
    hold = hold or ((h["frame"], h["ms"]) if h else (1, 0))
    boomerang = t.get("boomerang", False) if boomerang is None else boomerang
    if not 1 <= fps <= 60:
        raise SystemExit("fps is from 1 to 60")
    if hold[0] < 1 or hold[1] < 0:
        raise SystemExit("hold is FRAME:MS, the frame counted from 1")
    return fps, hold, bool(boomerang)


def sequence(n, fps, hold, boomerang):
    """The frames in play order with their durations in ms: the loop starts on the hold frame, which shows for its
    hold on top of its own frame time, and comes back round to it."""
    if hold[0] > n:
        raise SystemExit(f"the hold frame is {hold[0]} and there are {n} frames")
    order = list(range(n))
    if boomerang:
        order = order + order[-2:0:-1]
    start = order.index(hold[0] - 1)
    order = order[start:] + order[:start]
    step = 1000 / fps
    # Durations in whole ms that add up to the right total, so the loop's speed does not drift.
    ends = [round((i + 1) * step) for i in range(len(order))]
    durs = [e - s for s, e in zip([0] + ends[:-1], ends)]
    durs[0] += hold[1]
    return order, durs


def chunks(data):
    """The chunks of a RIFF WebP, as (fourcc, payload) pairs."""
    out, i = [], 12
    while i + 8 <= len(data):
        n = struct.unpack("<I", data[i + 4:i + 8])[0]
        out.append((data[i:i + 4], data[i + 8:i + 8 + n]))
        i += 8 + n + (n & 1)
    return out


def chunk(fourcc, payload):
    """One RIFF chunk: its fourcc, its size, the payload, padded to an even length."""
    return fourcc + struct.pack("<I", len(payload)) + payload + b"\0" * (len(payload) & 1)


def still(im, quality, method=6):
    """IM (RGB, or RGBA for a patch) as one lossy WebP picture: its ALPH and VP8 chunks, which are an animation
    frame's payload as they stand, and the picture as it decodes. Libwebp keeps the alpha losslessly, and at method 6
    it spent ten times as long on a patch's alpha as on its picture for next to nothing, so the alpha is packed on its
    own, over a flat picture that is thrown away, with method 4."""
    b = io.BytesIO()
    im.convert("RGB").save(b, "WEBP", quality=quality, method=method)
    data = b.getvalue()
    payload = b"".join(chunk(t, p) for t, p in chunks(data) if t == b"VP8 ")
    with Image.open(io.BytesIO(data)) as shown:
        shown = shown.convert("RGB")
    if im.mode == "RGBA":
        alpha, b = im.getchannel("A"), io.BytesIO()
        flat = Image.new("RGBA", im.size)
        flat.putalpha(alpha)
        flat.save(b, "WEBP", quality=0, method=4)
        payload = b"".join(chunk(t, p) for t, p in chunks(b.getvalue()) if t == b"ALPH") + payload
        shown.putalpha(alpha)
    return payload, shown


def block_errors(a, b, cells, block=BLOCK):
    """How far A strays from B in each BLOCK, the way ghosts measures a loop: the mean of the difference's luma, row
    by row over CELLS (columns, rows). A block cut short at the right or bottom edge is measured on what it holds."""
    w, h = a.size
    diff = Image.new("L", (cells[0] * block, cells[1] * block))
    diff.paste(ImageChops.difference(a, b).convert("L"))
    means = array.array("f", diff.convert("F").resize(cells, Image.BOX).tobytes())
    cut_w, cut_h = block / max(1, w - (cells[0] - 1) * block), block / max(1, h - (cells[1] - 1) * block)
    for i in range(len(means)):
        if i % cells[0] == cells[0] - 1:
            means[i] *= cut_w
        if i >= len(means) - cells[0]:
            means[i] *= cut_h
    return means


def busyness(im):
    """How busy IM is in each 4 px square: the mean step to the next pixel across and down, in levels (an "F" image)."""
    l = im.convert("L")
    across = ImageChops.difference(l, l.transform(l.size, Image.AFFINE, (1, 0, 1, 0, 1, 0)))
    down = ImageChops.difference(l, l.transform(l.size, Image.AFFINE, (1, 0, 0, 0, 1, 1)))
    size = (max(1, l.width // 4), max(1, l.height // 4))
    return ImageMath.lambda_eval(lambda e: e["a"] + e["d"], a=across.convert("F").resize(size, Image.BOX),
                                 d=down.convert("F").resize(size, Image.BOX))


def smears(a, b, busy, cells):
    """Each BLOCK's smear (see SMEAR), row by row over CELLS: how far A strays from B in its 4 px squares, the signed
    luma error averaged over each square (so the codec's fizz cancels and a stale patch does not), as a magnitude,
    divided by 1 + B's BUSYNESS there / 6, and the third-worst of the block's sixteen squares taken, so that a lone
    glint does not count and an edge or a patch, which always covers several, does."""
    size = busy.size
    err = ImageChops.subtract(a, b, 1, 128).convert("L").convert("F").resize(size, Image.BOX)
    q = ImageMath.lambda_eval(lambda e: abs(e["e"] - 128) / (1 + e["b"] / 6), e=err, b=busy)
    v = array.array("f", q.tobytes())
    w4, h4, per = size[0], size[1], BLOCK // 4
    out = []
    for r in range(cells[1]):
        for c in range(cells[0]):
            sq = sorted(v[y * w4 + x] for y in range(r * per, min((r + 1) * per, h4))
                        for x in range(c * per, min((c + 1) * per, w4)))
            out.append(sq[-3] if len(sq) >= 3 else (sq[-1] if sq else 0.0))
    return out


def blend(canvas, patch):
    """CANVAS (RGB) once the decoder lays PATCH (RGBA, its alphas 0, 85, 170 or 255) over it. This is libwebp's own
    arithmetic for an opaque canvas (BlendPixelNonPremult in anim_decode.c, which Chromium's decoder shares), worked
    out exactly in integers, so the canvas replenish keeps is the very one Pillow, the store and DMM show. At both
    partial alphas the blended alpha comes to 255, which turns libwebp's scale into the closed form below."""
    alpha = patch.getchannel("A")
    out = []
    for band in range(3):
        src, dst = patch.getchannel(band), canvas.getchannel(band)
        mixed = dst
        for a in (85, 170):
            weight = (255 * (256 - a)) >> 8
            # n * (2**24 // 255) >> 24 without leaving 32 bits: n = s*a + d*weight, at most 255 * 255.
            part = ImageMath.lambda_eval(lambda e: ((e["s"] * a + e["d"] * weight) * 257
                                                    + ((e["s"] * a + e["d"] * weight) >> 8)) >> 16,
                                         s=src, d=dst).convert("L")
            mixed = Image.composite(part, mixed, alpha.point(lambda v, a=a: 255 if v == a else 0))
        out.append(Image.composite(src, mixed, alpha.point(lambda v: 255 if v == 255 else 0)))
    return Image.merge("RGB", out)


def mux(size, frames):
    """The animated WebP: a VP8X header (animated, with alpha), ANIM (loop forever) and one ANMF per frame, each
    (x, y, width, height, ms, blend, payload) with x and y even, as the container wants."""
    def u24(v):
        return struct.pack("<I", v)[:3]
    body = chunk(b"VP8X", bytes([0x12, 0, 0, 0]) + u24(size[0] - 1) + u24(size[1] - 1))
    body += chunk(b"ANIM", bytes(4) + struct.pack("<H", 0))
    for x, y, w, h, ms, over, payload in frames:
        # The last byte's bit 1 says do not blend (the first frame replaces whatever was there); bit 0, disposal, is
        # always "leave it".
        head = u24(x // 2) + u24(y // 2) + u24(w - 1) + u24(h - 1) + u24(ms) + bytes([0 if over else 2])
        body += chunk(b"ANMF", head + payload)
    return b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + body


def cover_quality(frames, quality):
    """The first frame's quality (see COVER_LIFT): how long its blocks stay within DRIFT of the loop, on average,
    measured at quarter size, where a block that never leaves counts the whole loop."""
    small = [f.resize((max(1, f.width // 4), max(1, f.height // 4)), Image.BOX) for f in frames]
    cells = (-(-frames[0].width // BLOCK), -(-frames[0].height // BLOCK))
    lasts = [len(frames)] * (cells[0] * cells[1])
    for k in range(1, len(frames)):
        for i, e in enumerate(block_errors(small[k], small[0], cells, BLOCK // 4)):
            if lasts[i] == len(frames) and e > DRIFT:
                lasts[i] = k
    return max(quality, min(COVER_MAX, round(quality + COVER_LIFT * math.log2(sum(lasts) / len(lasts)))))


def moved(a, b, cells, block):
    """How far each block of A has moved to become B, row by row over CELLS: the spread left between them, in levels,
    once A is allowed the best change of brightness and contrast, less SHADED of B's own spread. Light passing over a
    thing that stands still measures nothing here, however far it swings or whichever side it comes from, since the
    shape stays; a thing that moves measures most of its own detail."""
    size = (cells[0] * block, cells[1] * block)
    x, y = (im.convert("L").crop((0, 0) + size).convert("F") for im in (a, b))
    mean = lambda f: ImageMath.lambda_eval(f, x=x, y=y).resize(cells, Image.BOX)  # noqa: E731
    left = ImageMath.lambda_eval(
        lambda e: (e["yy"] - e["y"] * e["y"]) - (e["xy"] - e["x"] * e["y"]) * (e["xy"] - e["x"] * e["y"])
        / (e["xx"] - e["x"] * e["x"] + 1),
        x=mean(lambda e: e["x"] + 0), y=mean(lambda e: e["y"] + 0), xx=mean(lambda e: e["x"] * e["x"]),
        yy=mean(lambda e: e["y"] * e["y"]), xy=mean(lambda e: e["x"] * e["y"]))
    spread = ImageMath.lambda_eval(lambda e: e["yy"] - e["y"] * e["y"], y=mean(lambda e: e["y"] + 0),
                                   yy=mean(lambda e: e["y"] * e["y"]))
    return [math.sqrt(max(v, 0)) - SHADED * math.sqrt(max(w, 0))
            for v, w in zip(array.array("f", left.tobytes()), array.array("f", spread.tobytes()))]


def lasting(frames, cells):
    """For each frame, how many frames each of its blocks lasts before it has changed by more than PASSING, and which
    of those blocks move rather than only change their light, looking no further than HOLDS ahead (a block that lasts
    HOLDS + 1 is at rest). Measured at quarter size. Nothing lasts past the end of the loop, where the
    first frame comes round again, sharp."""
    small = [f.resize((max(1, f.width // 4), max(1, f.height // 4)), Image.BOX) for f in frames]
    out = []
    for n in range(len(frames)):
        lasts, moves = [min(HOLDS + 1, len(frames) - n)] * (cells[0] * cells[1]), set()
        for ahead in range(1, min(HOLDS, len(frames) - 1 - n) + 1):
            if small[n + ahead].tobytes() == small[n + ahead - 1].tobytes():
                continue
            for i, e in enumerate(block_errors(small[n + ahead], small[n], cells, BLOCK // 4)):
                if lasts[i] > ahead and e > PASSING:
                    lasts[i] = ahead
            if ahead <= BRIEF:
                moves.update(i for i, e in enumerate(moved(small[n + ahead], small[n], cells, BLOCK // 4)) if e > 1)
        out.append((lasts, {i for i in moves if lasts[i] <= BRIEF}))
    return out


def passing(im, moves, cells):
    """IM with the blocks in MOVES softened by BRIEF_SOFT, and the rest as it is."""
    mask = Image.new("L", cells)
    mask.putdata([255 if i in moves else 0 for i in range(cells[0] * cells[1])])
    mask = mask.resize((cells[0] * BLOCK, cells[1] * BLOCK), Image.NEAREST).crop((0, 0) + im.size)
    return Image.composite(im.filter(ImageFilter.GaussianBlur(BRIEF_SOFT)), im, mask)


def replenish(frames, durs, quality, method=6, ease=1, brief=False):
    """The loop as an animated WebP made by hand: the first frame whole, then each frame as one patch over what the
    decoder already shows.

    libwebp's own animation encoder decides what to patch by comparing each frame with the one before it, not with
    what its decoder will have on screen, and its patches have hard edges: on slow light the small misses pile up into
    blocky ghosts until a keyframe clears them, so a moving loop needed nearly every frame whole. Here the encoder
    keeps the exact picture the decoder will be showing (it decodes every patch it sends and blends it as the decoder
    does) and sends again only the blocks where that picture has strayed from the frame (see DRIFT, SETTLE and
    SMEAR), or the whole frame when that is as cheap (WHOLE_SHARE). What is sent is measured against what is shown, so
    misses cannot pile up. Each patch reaches a few px past its blocks at part opacity (FEATHER), so its edge never
    shows, and whatever does not move is never sent again: a static set costs one frame, grain and all.

    Planning the whole loop at once was measured against this and lost: most of what a moving loop sends is blocks
    that change every frame or two (the hero turning), which no schedule can skip, and a rule that weighed each
    refresh by how long it would last saved about 3% only by letting slow light step again.

    EASE is how many times DRIFT and STIR a block may stray before it is sent again (see THRIFTS). BRIEF sends what is
    about to change again with less (see BRIEF).

    One displayed frame is one ANMF (a frame with nothing to send lengthens the one before), so DMM's WebView2 and the
    store play it like any animated WebP."""
    w, h = frames[0].size
    cols, rows = -(-w // BLOCK), -(-h // BLOCK)
    drift, stir = DRIFT * ease, STIR * ease
    payload, shown = still(frames[0], cover_quality(frames, quality), method)
    out = [[0, 0, w, h, durs[0], False, payload]]
    floor = block_errors(frames[0], shown, (cols, rows))
    age = [0] * len(floor)
    life = lasting(frames, (cols, rows)) if brief else None
    smear_floor = [0.0] * len(floor)  # a brief block's smear as it was sent, so its softness is not sent again
    coarse = set()  # the blocks last sent with less
    for n, (im, ms) in enumerate(zip(frames[1:], durs[1:])):
        errors = block_errors(im, shown, (cols, rows))
        settle = n % SETTLE == 0
        sent = []
        lasts, moves = life[n + 1] if brief else (None, ())
        for i, e in enumerate(errors):
            age[i] += 1
            if (e > min(floor[i] + drift, max(STRAY, floor[i] + 1))
                    or settle and age[i] >= SETTLE and e > floor[i] + stir):
                sent.append(i)
        # A block whose smear passes SMEAR goes too, and so does a block with two sent neighbours (across or down):
        # its soft edges would cost more than it does, so filling it makes the patch smaller as well as cleaner.
        busy = busyness(im)
        chosen = set(sent)
        chosen.update(i for i, v in enumerate(smears(shown, im, busy, (cols, rows)))
                      if v > (max(SMEAR, smear_floor[i] + 0.5) if brief else SMEAR))
        holes = set()
        for i in range(cols * rows):
            if i not in chosen:
                c, r = i % cols, i // cols
                if ((c and i - 1 in chosen) + (c < cols - 1 and i + 1 in chosen)
                        + (r and i - cols in chosen) + (r < rows - 1 and i + cols in chosen)) >= 2:
                    holes.add(i)
        if brief:
            # What was last sent with less and has come to rest goes again, once little is moving that would share
            # its patch and pull the quality down.
            if 8 * sum(lasts[i] <= BRIEF for i in chosen | holes) <= len(coarse):
                chosen |= {i for i in coarse if lasts[i] > HOLDS}
        sent = sorted(chosen | holes)
        if not sent:
            out[-1][4] += ms
            continue
        # The patch's rectangle: the blocks sent and one block round them for the soft edge, on the block grid.
        xs, ys = [i % cols for i in sent], [i // cols for i in sent]
        box = (max(min(xs) - 1, 0) * BLOCK, max(min(ys) - 1, 0) * BLOCK,
               min((max(xs) + 2) * BLOCK, w), min((max(ys) + 2) * BLOCK, h))
        alpha = Image.new("L", (box[2] - box[0], box[3] - box[1]))
        draw = ImageDraw.Draw(alpha)
        runs, start = [], None  # the blocks sent, as runs along each row
        for i in sent + [None]:
            if start is not None and (i is None or i != end + 1 or i % cols == 0):
                runs.append((start % cols, end % cols + 1, start // cols))
                start = None
            if i is not None:
                start, end = (i if start is None else start), i
        for reach, level in FEATHER:
            for c0, c1, r in runs:
                draw.rectangle((c0 * BLOCK - reach - box[0], r * BLOCK - reach - box[1],
                                c1 * BLOCK + reach - 1 - box[0], (r + 1) * BLOCK + reach - 1 - box[1]), fill=level)
        aim, q = im, quality  # what is sent, and how finely
        if brief:
            busy_now = sum(lasts[i] <= BRIEF for i in sent)
            thrift = min(1, busy_now / (CROWD * cols * rows))
            aim = Image.blend(im, passing(im, moves, (cols, rows)), thrift)
            q = round(quality + (min(BRIEF_QUALITY, quality) - quality) * thrift * (busy_now / len(sent)) ** 2)
            coarse.difference_update(sent)
            coarse.update(i for i in sent if q < quality - 8 or thrift > 0.5 and i in moves)
        patch = aim.crop(box)
        # What the transparent part holds is never seen, so it holds what VP8 guesses for free: each block with nothing
        # to show repeats the colour of the block before it (above it, at the start of a row), and one the soft edge
        # reaches into is its own mean colour round the edge.
        cells = (-(-patch.width // BLOCK), -(-patch.height // BLOCK))
        flat = patch.resize(cells, Image.BOX)
        fill = flat.load()
        shows = alpha.crop((0, 0, cells[0] * BLOCK, cells[1] * BLOCK)).resize(cells, Image.BOX).load()
        for r in range(cells[1]):
            for c in range(cells[0]):
                if not shows[c, r] and (c or r):
                    fill[c, r] = fill[c - 1, r] if c else fill[c, r - 1]
        flat = flat.resize((cells[0] * BLOCK, cells[1] * BLOCK), Image.NEAREST)
        patch = Image.composite(patch, flat.crop((0, 0) + patch.size), alpha.point(lambda v: 255 if v else 0))
        patch.putalpha(alpha)
        payload, decoded = still(patch, q, method)
        if len(sent) >= WHOLE_SHARE * cols * rows:
            whole, whole_shown = still(aim, q, method)
            if len(whole) <= WHOLE_SLACK * len(payload):
                shown = whole_shown
                if brief:
                    coarse = {i for i in range(cols * rows) if q < quality - 8 or thrift > 0.5 and i in moves}
                floor, age = block_errors(im, shown, (cols, rows)), [0] * len(floor)
                if brief:
                    smear_floor = smears(shown, im, busy, (cols, rows))
                out.append([0, 0, w, h, ms, False, whole])
                continue
        shown.paste(blend(shown.crop(box), decoded), box[:2])
        after = block_errors(im, shown, (cols, rows))
        for i in sent:
            floor[i], age[i] = after[i], 0
        if brief:
            left = smears(shown, im, busy, (cols, rows))
            for i in sent:
                smear_floor[i] = left[i]
        out.append([box[0], box[1], patch.width, patch.height, ms, True, payload])
    return mux((w, h), out)


def ghosts(data, frames, durs, quality=None, brief=False):
    """How far the decoded loop strays from the frames it was made from: the worst 16 px block's mean difference over
    every frame, in 8-bit levels. libwebp merges a frame into the one before when they come out the same, so frames
    are matched by time.

    With QUALITY, the loop's own, a block past MAX_BLOCK counts as MAX_BLOCK when the frame sent whole at that quality
    strays as far there (within DRIFT): dense detail costs that much however it is sent, and it is not a ghost. In a
    BRIEF loop that frame is one sent with less (see BRIEF), and a block may be as far off as it allows and STRAY more,
    which is as far as replenish lets one go before it sends it again."""
    starts = [sum(durs[:i]) for i in range(len(durs))]
    worst, t = 0, 0
    price = {}
    with Image.open(io.BytesIO(data)) as im:
        cells = (max(1, im.width // 16), max(1, im.height // 16))
        for i in range(im.n_frames):
            im.seek(i)
            shown = im.convert("RGB")
            k = max(j for j, s in enumerate(starts) if s <= t)
            diff = ImageChops.difference(shown, frames[k]).convert("L").resize(cells, Image.BOX)
            off = diff.getextrema()[1]
            if off > MAX_BLOCK and quality is not None:
                if k not in price:
                    whole = (still(frames[k].filter(ImageFilter.GaussianBlur(BRIEF_SOFT)), BRIEF_QUALITY)[1] if brief
                             else still(frames[k], quality)[1])
                    price[k] = ImageChops.difference(whole, frames[k]).convert("L").resize(cells, Image.BOX).tobytes()
                off = max(min(e, MAX_BLOCK) if e <= p + (STRAY if brief else DRIFT) else e for e, p in zip(diff.tobytes(), price[k]))
            worst = max(worst, off)
            t += im.info.get("duration", 0)
    return worst


def smeared(data, frames, durs):
    """The decoded loop's worst smear (see SMEAR) over every frame, matched by time as ghosts does."""
    starts = [sum(durs[:i]) for i in range(len(durs))]
    worst, t = 0.0, 0
    busy = {}
    with Image.open(io.BytesIO(data)) as im:
        cells = (-(-im.width // BLOCK), -(-im.height // BLOCK))
        for i in range(im.n_frames):
            im.seek(i)
            shown = im.convert("RGB")
            k = max(j for j, s in enumerate(starts) if s <= t)
            if k not in busy:
                busy[k] = busyness(frames[k])
            worst = max(worst, max(smears(shown, frames[k], busy[k], cells)))
            t += im.info.get("duration", 0)
    return round(worst, 1)


@functools.lru_cache(maxsize=1)
def moving_frames(files, focus, width):
    """FILES, in play order, cut to the lead's frame at WIDTH. No grain: see the note at GRAIN."""
    size, out = (width, round(width * SIZE[1] / SIZE[0])), {}
    for p in files:
        if p not in out:
            with Image.open(p) as im:
                f = frame(im.convert("RGB"), focus)
            out[p] = f if size == SIZE else f.resize(size, Image.LANCZOS)
    return [out[p] for p in files]


def trial(job):
    """One finished loop, for moving_lead's search: JOB is (files in play order, durations, focus, width, quality, ease,
    brief)."""
    files, durs, focus, width, quality, ease, brief = job
    return replenish(moving_frames(files, focus, width), durs, quality, ease=ease, brief=brief)


def moving_lead(folder, dst, focus=0.5, fps=None, hold=None, boomerang=None, say=lambda m: print(m, flush=True)):
    """DIR's frames as the house moving lead (see the module doc). Returns (bytes, width, quality, frames, seconds)."""
    files = frame_files(folder, say)
    fps, hold, boomerang = timing_of(folder, fps, hold, boomerang)
    order, durs = sequence(len(files), fps, hold, boomerang)
    with Image.open(files[0]) as im:
        native = min(im.width, round(im.height * SIZE[0] / SIZE[1]))  # the width frame() cuts before it scales
    widths = [w for w in WIDTHS if w <= native] or [WIDTHS[-1]]
    job = (tuple(files[i] for i in order), tuple(durs), focus)
    ease, brief, _ = THRIFTS[0]
    # A long loop's trials run side by side, each in its own process with its own copy of the frames.
    workers = min(6, (os.cpu_count() or 2) // 2) if len(files) >= 24 else 1
    with (concurrent.futures.ProcessPoolExecutor(workers) if workers > 1 else contextlib.nullcontext()) as pool:
        def ask(trials):
            """Each (width, quality) of TRIALS as a finished loop at the thrift in hand, in that order."""
            made = []
            jobs = [job + t + (ease, brief) for t in trials]
            for (w, q), data in zip(trials, pool.map(trial, jobs) if pool else map(trial, jobs)):
                say(f"  {w} px, quality {q}: {len(data) // 1024} KiB")
                made.append(data)
            return made

        def best(width, qualities):
            """The finest of QUALITIES that fits at WIDTH, as (quality, loop), or None. They are asked a few at a time,
            coarsest first: once one is too big, so is every finer one."""
            found = None
            for i in range(0, len(qualities), 3):
                some = qualities[i:i + 3]
                fits = [(q, d) for q, d in zip(some, ask([(width, q) for q in some])) if len(d) <= MOVING_BUDGET]
                found = fits[-1] if fits else found
                if len(fits) < len(some):
                    break
            return found

        # The widest width that keeps the quality floor, then the best quality at it. When none keeps it, the same again
        # giving up a little more each time (see THRIFTS); under the floor only when even the last cannot keep it.
        found = None
        sizes = {}
        for ease, brief, narrowest in THRIFTS:
            # A width that came out at twice the limit is not asked for again: no thrift halves a loop.
            some = [w for w in widths if w >= narrowest and sizes.get(w, 0) < 2 * MOVING_BUDGET] or widths[-1:]
            floors = ask([(w, MOVING_QUALITY_FLOOR) for w in some]) if pool else None
            for i, width in enumerate(some):
                data = floors[i] if pool else ask([(width, MOVING_QUALITY_FLOOR)])[0]
                sizes[width] = len(data)
                if len(data) <= MOVING_BUDGET:
                    found = MOVING_QUALITY_FLOOR, data
                    found = best(width, range(found[0] + QUALITY_STEP, QUALITY_MAX + 1, QUALITY_STEP)) or found
                    break
            if found:
                break
        else:
            found = best(width, range(MOVING_QUALITY_FLOOR - 40, MOVING_QUALITY_FLOOR, QUALITY_STEP))
        if found:
            found = best(width, range(found[0] + 1, min(found[0] + QUALITY_STEP, QUALITY_MAX + 1))) or found
    if not found:
        raise SystemExit(f"no encode fits {MOVING_BUDGET // 1024} KiB: the loop is too long or too busy; shorten it, "
                         "calm it, or denoise the frames. Nothing was written")
    q, data = found
    frames = moving_frames(job[0], focus, width)
    off, smear = ghosts(data, frames, durs, q, brief), smeared(data, frames, durs)
    smear_max = MAX_SMEAR_BRIEF if brief else MAX_SMEAR
    say(f"  decoded back: worst block {off} levels off, worst smear {smear}")
    if len(data) > MOVING_BUDGET or off > MAX_BLOCK or smear > smear_max:
        raise SystemExit(f"the loop decodes {off} levels off its frames with a smear of {smear} (the most is "
                         f"{MAX_BLOCK} and {smear_max}), or will not fit: nothing was written")
    with open(dst, "wb") as f:
        f.write(data)
    return len(data), width, q, len(frames), sum(durs) / 1000


def main(argv):
    args = list(argv)
    focus = 0.5
    if "--focus" in args:
        i = args.index("--focus")
        try:
            focus = float(args[i + 1])
        except (IndexError, ValueError):
            raise SystemExit("--focus takes a number from 0 to 1")
        if not 0 <= focus <= 1:
            raise SystemExit("--focus takes a number from 0 to 1")
        del args[i:i + 2]
    if "--frames" in args:
        args.remove("--frames")
        opts = {}
        for flag, conv in (("--fps", float), ("--hold", lambda v: tuple(int(x) for x in v.split(":")))):
            if flag in args:
                i = args.index(flag)
                try:
                    opts[flag[2:]] = conv(args[i + 1])
                except (IndexError, ValueError):
                    raise SystemExit(f"{flag} takes {'a number' if flag == '--fps' else 'FRAME:MS'}")
                del args[i:i + 2]
        if "--boomerang" in args:
            args.remove("--boomerang")
            opts["boomerang"] = True
        if len(args) != 2 or not args[1].lower().endswith(".webp"):
            print(__doc__.strip().splitlines()[3].strip(), file=sys.stderr)
            return 2
        n, width, q, frames, secs = moving_lead(args[0], args[1], focus, **opts)
        print(f"{args[1]}: {width}x{round(width * SIZE[1] / SIZE[0])}, {frames} frames, {secs:.2f} s a loop, "
              f"quality {q}, {n // 1024} KiB")
        return 0
    if len(args) != 2:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    size = lead(args[0], args[1], focus)
    print(f"{args[1]}: {SIZE[0]}x{SIZE[1]}, {size // 1024} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
