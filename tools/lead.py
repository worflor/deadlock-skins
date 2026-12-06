"""The house finish for the picture a listing leads with, so every mod's first picture belongs to one set.

    python tools/lead.py IN OUT [--focus X]

IN is the finished render (no baked-in type: the store and DMM print the name). OUT is a 1920x1080 JPEG under the
store's picture limit, cut to fill the frame with the subject's centre at X (a fraction of IN's width, default 0.5)
as far as the frame allows, then given one fine film grain, the same on every mod. The grain is seeded, so the same
render always gives the same bytes. Pillow only, like the rest of the store's tools.

What makes a good lead (docs/manifest.md, "The lead picture"): the subject sits in the middle of the frame, because
DMM cuts the first picture to the middle on its store card (192 px tall) and behind the title on the mod's page
(about 4:1); only the gallery shows it whole.
"""
import io
import os
import random
import sys

from PIL import Image, ImageChops, ImageFilter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from store import PICTURE_MAX  # noqa: E402

SIZE = (1920, 1080)
GRAIN = 3.2          # the grain's strength: its standard deviation, in 8-bit levels
GRAIN_SOFTEN = 0.55  # a slight blur, so the grain reads as film rather than pixel noise
TILE = 1021          # the grain is a seeded tile this big (prime, so its repeat never lines up with anything)
QUALITIES = (92, 90, 88, 86, 84, 82, 80)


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
    if len(args) != 2:
        print(__doc__.strip().splitlines()[2].strip(), file=sys.stderr)
        return 2
    size = lead(args[0], args[1], focus)
    print(f"{args[1]}: {SIZE[0]}x{SIZE[1]}, {size // 1024} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
