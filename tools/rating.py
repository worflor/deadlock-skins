"""The rating: what a mod changes and what it leaves alone, on one plate at the top of its page.

A manifest's `listing.rating` says how much of each thing the mod changes, and in a sentence how (docs/manifest.md).
What kind of mod it is follows from that, so the plate can't call something a weapon skin that isn't one, and
`against` holds the rating to the files the mod ships.
"""
import html

# id, what the tile says, the words for 0, 1 and 2, and the glyph on a 24 grid. `s` is drawn with a stroke, `f` is filled.
TILES = [
    ("hero", "Hero", ("unchanged", "altered", "new"),
     '<circle class="f" cx="12" cy="7.2" r="4.4"/><path class="f" d="M3.4 21.2c0-5.2 3.8-8 8.6-8s8.6 2.8 8.6 8z"/>'),
    ("weapon", "Weapon", ("unchanged", "altered", "new"),
     '<path class="f" d="M2.2 8.1 3.6 6h1.8l.9 1h14.4c.6 0 1.1.5 1.1 1.1v2.2c0 .6-.5 1.1-1.1 1.1h-6.4l-.7 2.6c-.3 1-1.1 1.6-2.1 1.6H9.300l-1.300 4.700c-.1.4-.5.7-.9.700H3.500c-.6 0-1-.5-.9-1.100l1.700-7.500c.1-.6 0-1.100-.4-1.600L2.500 9.300c-.4-.4-.5-.8-.3-1.200zM10.300 13.400h1.200c.2 0 .4-.1.500-.4l.4-1.600h-1.600z"/>'),
    ("animation", "Animation", ("unchanged", "altered", "new"),
     '<circle class="f" cx="15.800" cy="4.300" r="2.400"/><path class="s" d="M13 8.600 10.400 14l4 2.500-.7 5M10.400 14l-2.300 4-4.600.300M13 8.600l-4.300-.2L6.200 11.600M13 8.600l3.300 3.200 3.700-.900"/>'),
    ("effects", "Effects", ("unchanged", "altered", "new"),
     '<circle class="f" cx="12" cy="12" r="3.700"/><path class="s" d="M12 5V2M12 22v-3M5 12H2M22 12h-3M7.050 7.050 4.930 4.930M19.070 19.070l-2.120-2.120M7.050 16.950l-2.120 2.120M19.070 4.930l-2.120 2.120"/>'),
    ("sounds", "Sounds", ("unchanged", "altered", "new"),
     '<path class="f" d="M2.500 9.600c0-.6.4-1 1-1h3.300l4.800-4.100c.6-.5 1.400-.1 1.400.7v13.600c0 .8-.8 1.200-1.400.7l-4.800-4.100H3.500c-.6 0-1-.4-1-1z"/><path class="s" d="M16.300 8.700a4.700 4.700 0 0 1 0 6.600M19.100 5.600a9 9 0 0 1 0 12.800"/>'),
    ("music", "Music", ("unchanged", "altered", "new"),
     '<ellipse class="f" cx="6.200" cy="18.200" rx="3.400" ry="2.800"/><ellipse class="f" cx="17.200" cy="16.200" rx="3.400" ry="2.800"/><path class="f" d="M7.400 5.700 20.600 3.200v4.200L9.600 9.500v8.700H7.400zM18.400 6h2.200v10.200h-2.200z"/>'),
    ("voice", "Voice", ("unchanged", "altered", "new"),
     '<path class="f" fill-rule="evenodd" d="M4.500 3h15A2.500 2.500 0 0 1 22 5.500v9a2.500 2.500 0 0 1-2.500 2.500h-7.300l-4.700 4.300c-.5.400-1.200.1-1.200-.6V17H4.500A2.500 2.500 0 0 1 2 14.500v-9A2.500 2.500 0 0 1 4.500 3zM6.700 8.300v3.400h1.900V8.300zM11.050 6.200v7.600h1.900V6.200zM15.400 8.300v3.400h1.900V8.300z"/>'),
    ("hud", "HUD", ("unchanged", "altered", "new"),
     '<path class="s" d="M3 8.500V4h5M16 4h5v4.500M21 15.500V20h-5M8 20H3v-4.500"/><path class="f" d="M7 14.200h10v2.300H7z"/><circle class="f" cx="12" cy="9.800" r="2.300"/>'),
    ("ai", "genAI", ("none", "some", "a lot"), None),            # a wordmark, not a glyph
]
GEN = "AI-generated media, such as image gen, video gen, 3D model gen and voice gen."
NO_GEN = "While this mod doesn’t have it, I may experiment with it in the future, but it will be clearly labelled here."
# what a tile that is left alone says, when the mod has no better way to put it
ALONE = {"hero": "Valve’s own model.", "weapon": "Valve’s own.", "animation": "Valve’s own animations.", "effects": "Valve’s own effects.",
         "sounds": "Valve’s own sounds.", "music": "The game’s own music.", "voice": "Every line is Valve’s own.", "hud": "Valve’s own portraits and icons."}


def level(r, k):
    """How far the mod goes with K: 0 left alone (also when it isn't mentioned), 1 altered, 2 new."""
    words = next(t[2] for t in TILES if t[0] == k)
    return words.index(r[k]["is"]) if k in r else 0


def how(r, k):
    return r.get(k, {}).get("how", "")


def kind(r):
    """The big word and the small word over it, from what the mod changes most."""
    n = lambda k: level(r, k)
    if n("hero") == 2:
        return ("Full", "Skin") if n("weapon") else ("Hero", "Skin")
    if n("weapon"):
        return ("Weapon", "Skin")
    if n("hero"):
        return ("Hero", "Skin")
    for k, a in (("voice", "Voice"), ("music", "Music"), ("sounds", "Sound"), ("effects", "Effects"), ("hud", "HUD")):
        if n(k):
            return (a, "Pack")
    raise ValueError("a mod that changes nothing has no rating")


def mark(k, n):
    """The glyph. A new thing's has its light split: drawn a hair to either side in cyan and pink, then in ink."""
    if k == "ai":
        return '<i class="gen" aria-hidden="true"><small>gen</small>AI</i>'
    split = f'<use href="#r-{k}" x="-1" color="#19D3FF"/><use href="#r-{k}" x="1" color="#FF4FB0"/>' if n == 2 else ""
    return f'<svg viewBox="0 0 24 24" aria-hidden="true">{split}<use href="#r-{k}"/></svg>'


def glyphs():
    return ('<svg width="0" height="0" style="position:absolute" aria-hidden="true">'
            + "".join(f'<symbol id="r-{k}" viewBox="0 0 24 24">{g}</symbol>' for k, _, _, g in TILES if g) + "</svg>")


def plate(r, uid="r"):
    small, big = kind(r)
    ai, says = level(r, "ai"), r["says"]
    order = sorted(TILES, key=lambda t: not (t[0] == "ai" and ai))           # generated media goes first when there is any
    E = html.escape

    def tile(i, k, name, words, note, n):
        return (f'<li><button type="button" class="r-{n}" aria-label="{name}: {words[n]}" aria-describedby="{uid}-{k}">'
                f'{mark(k, n)}<span aria-hidden="true">{words[n].capitalize() if k == "ai" else name}</span></button>'
                f'<div class="tip" role="tooltip" id="{uid}-{k}" style="--n:{i}"><b>{name}: {words[n]}</b> {note}</div></li>')
    out = [f'<li class="kind"><button type="button" aria-label="{small} {big.lower()}" aria-describedby="{uid}-kind"><small>{small}</small><strong>{big}</strong></button>'
           f'<div class="tip" role="tooltip" id="{uid}-kind" style="--n:-1"><b>{small} {big.lower()}</b> {E(says, False)}</div></li>']
    for i, (k, name, words, _) in enumerate(order):
        n, note = level(r, k), how(r, k)
        if k == "ai":
            note = f"{GEN}<span>{f'In this mod: {E(note, False)}.' if n else NO_GEN}</span>"
        else:
            note = E(note or ALONE[k], False)
        out.append(tile(i, k, name, words, note, n))
    told = f'<p class="told">Contains AI-generated media: {E(how(r, "ai"), False)}.</p>' if ai else ""
    return f'<div class="rating"><ul aria-label="What this mod changes">{"".join(out)}</ul>{told}</div>'


def line(r):
    """The same thing in words, for places that show no pictures (Deadlock Mod Manager)."""
    has = lambda n: ", ".join(t[1] if t[1] == "HUD" else t[1].lower() for t in TILES if t[0] != "ai" and level(r, t[0]) == n)
    a, b = kind(r)
    bits = [f"{a} {b.lower()}."]
    for n, w in ((2, "New"), (1, "Altered"), (0, "Unchanged")):
        if has(n):
            bits.append(f"{w}: {has(n)}.")
    bits.append(f"Contains AI-generated media: {how(r, 'ai')}." if level(r, "ai") else "No AI-generated media.")
    return " ".join(bits)


def against(r, files):
    """What the rating says beside what the mod's files are. A list of what doesn't add up."""
    has = {
        "animation": any(f.endswith(".vnmclip_c") for f in files),
        "effects": any(f.startswith("particles/") for f in files),
        "voice": any(f.startswith("sounds/vo/") for f in files),
        "hud": any(f.startswith("panorama/") for f in files),
        "sounds or music": any(f.startswith("sounds/") and not f.startswith("sounds/vo/") for f in files),
        "hero or weapon": any(f.startswith(("models/", "materials/")) and not f.endswith(".vnmclip_c") for f in files),
    }
    says = lambda what: any(level(r, k) for k in what.split(" or "))
    return ([f"it changes {k} and the rating doesn't say so" for k, v in has.items() if v and not says(k)]
            + [f"the rating says it changes {k}, and no file of it does" for k, v in has.items() if says(k) and not v])
