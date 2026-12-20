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
store play, fitted under DMM's 2 MiB per picture. A timing.json in DIR may say {"fps": 24, "hold": {"frame": 1,
"ms": 1200}, "boomerang": false}; the flags override it. The loop starts on the hold frame, the cover the gesture
lands on: it is the still that stands in wherever a picture cannot move (Magician serves it beside the loop), and it
holds as one frame shown for MS, which costs nothing. The rest play at FPS and come back round to it. --boomerang
plays the frames forward then back: right for a camera push or a light sweep, wrong for anything with weight in it.
Every frame gets the same seeded grain, so the grain only costs bytes where the picture moves. The size is found by
search: the widest of 1920, 1600, 1280, 1120 and 960 px that keeps the quality at least 70, then the best quality
that fits at it.
"""
import json
import io
import os
import random
import sys

from PIL import Image, ImageChops, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from store import MOVING_MAX, PICTURE_MAX  # noqa: E402

SIZE = (1920, 1080)
GRAIN = 3.2          # the grain's strength: its standard deviation, in 8-bit levels
GRAIN_SOFTEN = 0.55  # a slight blur, so the grain reads as film rather than pixel noise
TILE = 1021          # the grain is a seeded tile this big (prime, so its repeat never lines up with anything)
QUALITIES = (92, 90, 88, 86, 84, 82, 80)
# A moving lead: the widths tried, widest first, and the least quality a width may keep before a narrower one is
# better. Under the limit with some room, since DMM refuses a picture over it.
WIDTHS = (1920, 1600, 1280, 1120, 960)
MOVING_QUALITY_FLOOR = 70
MOVING_BUDGET = MOVING_MAX - 48 * 1024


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


def grain_tile(seed=7):
    """The grain: a seeded tile of soft gaussian noise centred on 128, standard deviation GRAIN after softening."""
    rnd = random.Random(seed)
    raw = Image.new("L", (TILE, TILE))
    raw.putdata([min(255, max(0, round(128 + rnd.gauss(0, 40)))) for _ in range(TILE * TILE)])
    soft = raw.filter(ImageFilter.GaussianBlur(GRAIN_SOFTEN))
    # Rescale to the wanted strength around 128.
    hist = soft.histogram()
    n = sum(hist)
    mean = sum(i * c for i, c in enumerate(hist)) / n
    sd = (sum(c * (i - mean) ** 2 for i, c in enumerate(hist)) / n) ** 0.5
    k = GRAIN / sd
    return soft.point(lambda v: min(255, max(0, round(128 + (v - mean) * k))))


def grain(im):
    """IN with the house grain over it: the same monochrome grain added to each channel."""
    tile = grain_tile()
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


def frame_files(folder):
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith((".png", ".jpg", ".jpeg")))
    if len(names) < 2:
        raise SystemExit(f"{folder}: a moving lead needs at least two frames (PNG or JPEG)")
    return [os.path.join(folder, n) for n in names]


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


def encode(frames, durs, quality, method):
    """The loop as an animated WebP. Method 4 is the search's: method 6 is about 6% smaller and eight times slower, so
    it makes only the file that ships. Mixing lossless frames in gained nothing on rendered footage."""
    b = io.BytesIO()
    frames[0].save(b, "WEBP", save_all=True, append_images=frames[1:], duration=durs, loop=0, quality=quality,
                   method=method, minimize_size=method == 6, kmin=12, kmax=48)
    return b.getvalue()


def moving_lead(folder, dst, focus=0.5, fps=None, hold=None, boomerang=None, say=lambda m: print(m, flush=True)):
    """DIR's frames as the house moving lead (see the module doc). Returns (bytes, width, quality, frames, seconds)."""
    files = frame_files(folder)
    fps, hold, boomerang = timing_of(folder, fps, hold, boomerang)
    order, durs = sequence(len(files), fps, hold, boomerang)
    def frames_at(width):
        size = (width, round(width * SIZE[1] / SIZE[0]))
        out = []
        for p in files:
            with Image.open(p) as im:
                f = frame(im.convert("RGB"), focus)
            out.append(grain(f if size == SIZE else f.resize(size, Image.LANCZOS)))
        return [out[i] for i in order]

    def fits(frames, q, width):
        n = len(encode(frames, durs, q, 4))
        say(f"  {width} px, quality {q}: {n // 1024} KiB")
        return n <= MOVING_BUDGET

    # The widest width that fits at the quality floor (one quick encode each), then the best quality at it.
    width = frames = None
    for w in WIDTHS:
        frames = frames_at(w)
        if fits(frames, MOVING_QUALITY_FLOOR, w):
            width, lo, hi, q = w, MOVING_QUALITY_FLOOR + 1, 92, MOVING_QUALITY_FLOOR
            break
    else:
        w, lo, hi, q = WIDTHS[-1], 30, MOVING_QUALITY_FLOOR - 1, None
        width = w
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(frames, mid, width):
            q, lo = mid, mid + 1
        else:
            hi = mid - 1
    if q is None:
        raise SystemExit(f"no width fits {MOVING_BUDGET // 1024} KiB even at quality 30: the loop is too long or too "
                         "busy; shorten it, calm it, or denoise the frames")
    data = encode(frames, durs, q, 6)
    while len(data) > MOVING_BUDGET and q > 30:
        q -= 2
        data = encode(frames, durs, q, 6)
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
