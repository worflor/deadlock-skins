"""A listing's own page: a mod can wear a page made for it, and the store still says the facts on it.

The mod's folder holds a `dress` folder (listing.dress names it) with a `page.html` and the files that page uses. The
store serves the folder at the mod's address, puts page.html in the place of the usual page's middle, and fills in what
it knows wherever the page has a slot, an HTML comment such as <!--store:actions-->. So the links, sizes, dates,
rating, release notes and checksums come from the manifest on every build, and the page can't go stale or leave one
out. The page's head, the foot and the store's styles stay the store's: its styles are in the cascade layer `store`,
so whatever the dress says outside a layer wins.
"""
import html
import os
import re

PAGE = "page.html"
# What the store fills in, how to find it on the page it made (a pattern with a group is a part of a small paragraph, and
# becomes one of its own), and what it is.
SLOTS = {
    "crumb": (r'<nav class="crumb".*?</nav>', "the way back to the store"),
    "rating": (r'<svg width="0" height="0".*?</svg><div class="rating">.*?</div>(?=\s*<h1)', "the rating"),
    "meta": (r'<p class="meta">.*?</p>', "who it is for, by whom, the version, its date and the build"),
    "pick": (r'<fieldset class="pick".*?</fieldset>', "the versions to pick from"),
    "actions": (r'<p class="actions">.*?</p>', "the install and download buttons"),
    "one-click": (r'<p class="small">(One click .*?)\n', "what the install button needs"),
    "by-hand": (r'<p class="small">One click [^\n]*\n(.*?)</p>', "how to install the zip by hand"),
    "releases": (r'<section class="sec" aria-labelledby="releases">.*?</section>', "the release notes and every download"),
    "files": (r'<section class="sec" aria-labelledby="file">.*?</section>', "the files and their checksums"),
    "feedback": (r'<section class="sec fb-sec" id="thoughts" aria-labelledby="thoughts-title">.*?</section>', "anonymous feedback"),
    "made": (None, "how the page's pictures were made"),
}
OPTIONAL = {"crumb", "rating", "pick", "feedback"}      # `pick` and `rating` are asked for when the mod has them
SLOT = re.compile(r"<!--store:([a-z-]+)-->")
KINDS = {".css", ".js", ".json", ".jpg", ".jpeg", ".png", ".webp", ".svg", ".mp4", ".webm", ".woff2", ".txt"}
FILE_MAX, ALL_MAX = 8 * 1024 * 1024, 32 * 1024 * 1024      # the repository holds them


def files(folder):
    """Every file the dress brings, as the path it is served at under the mod's address."""
    out = []
    for d, _, names in os.walk(folder):
        out += [os.path.relpath(os.path.join(d, n), folder).replace(os.sep, "/") for n in names]
    return sorted(f for f in out if f != PAGE)


def words(text):
    """What a reader reads: no tags, no comments, single spaces."""
    text = re.sub(r"<!--.*?-->|<(script|style)\b.*?</\1>", " ", text, flags=re.S)
    text = html.unescape(re.sub(r"<[^>]+>", "\x00", text))
    return re.sub(r"[\s\x00]+", " ", text).strip()


def unsaid(copy, page):
    """The lines of the mod's copy (its page.html, which the mod manager shows) that its own page doesn't have."""
    have = words(page)
    said = lambda bit: words(bit) in have
    out = []
    for _, line in re.findall(r"<(p|li|h[2-6])\b[^>]*>(.*?)</\1>", copy, re.S):
        if not said(line) and not all(said(bit) for bit in re.split(r"</?(?:em|strong|b|i)>", line)):
            out.append(words(line))
    return out


def made(page):
    """How each picture on the page says it was made (data-made, a word of listing.made), None where one doesn't."""
    kinds = [re.search(r"""\bdata-made=["']?([a-z]+)""", tag) for tag in re.findall(r"<(?:img|video|canvas)\b[^>]*>", page)]
    return [k and k[1] for k in kinds]


def problems(folder, copy, picks=False, rated=True, kinds=()):
    """What is wrong with a dress, as sentences. COPY is the mod's page.html, PICKS whether its newest release has
    versions to pick from, RATED whether it has a rating, KINDS the ways a picture can be made."""
    path = os.path.join(folder, PAGE)
    if not os.path.isfile(path):
        return [f"it has no {PAGE}"]
    with open(path, encoding="utf-8") as f:
        page = f.read()
    out, own = [], files(folder)
    slots = SLOT.findall(page)
    for s in sorted(set(slots) - set(SLOTS)):
        out.append(f"{PAGE} has the slot {s}, which the store doesn't fill (it fills {', '.join(SLOTS)})")
    for s, (_, what) in SLOTS.items():
        needs = s not in OPTIONAL or (s == "pick" and picks) or (s == "rating" and rated)
        if slots.count(s) > 1 or (needs and s not in slots):
            out.append(f"{PAGE} needs <!--store:{s}--> once: {what}")
    if page.count("<main") != 1 or page.count("</main>") != 1:
        out.append(f"{PAGE} needs one <main>")
    if re.search(r"<(?:html|head|body|title|meta)\b", page):
        out.append(f"{PAGE} is the page's middle: the store writes its head")
    if any(k not in kinds for k in made(page)):
        out.append(f"every picture on {PAGE} says how it was made: data-made, one of {', '.join(kinds)}")
    total = 0
    for rel in own:
        size = os.path.getsize(os.path.join(folder, *rel.split("/")))
        total += size
        if not re.fullmatch(r"(?:[a-z0-9][a-z0-9._-]*/)*[a-z0-9][a-z0-9._-]*", rel) or os.path.splitext(rel)[1] not in KINDS:
            out.append(f"{rel} is not a file it can bring ({', '.join(sorted(KINDS))}, in lower case)")
        if size > FILE_MAX:
            out.append(f"{rel} is over {FILE_MAX >> 20} MiB: the repository holds it")
    if total > ALL_MAX:
        out.append(f"its files are over {ALL_MAX >> 20} MiB together: the repository holds them")
    for rel in [PAGE, *(f for f in own if f.endswith((".css", ".js")))]:
        with open(os.path.join(folder, *rel.split("/")), encoding="utf-8") as f:
            text = re.sub(r"<!--.*?-->|/\*.*?\*/", "", f.read(), flags=re.S)
        used = re.findall(r"""<(?:img|script|source|video|audio|link|use)\b[^>]*?\s(?:src|href|poster)=["']?([^"'\s>]+)""", text)
        used += re.findall(r"""url\(\s*["']?([^"')]+)""", text) if not rel.endswith(".js") else re.findall(r"""\bfrom\s+["']([^"']+)""", text)
        for u in used:
            if re.match(r"[a-z]+:|//", u) and not u.startswith("data:"):
                out.append(f"{rel} loads {u}: the page brings its own files, so nobody else sees who reads it")
            elif not u.startswith(("data:", "#", "/")) and "${" not in u:
                at = os.path.normpath(os.path.join(os.path.dirname(rel), re.split(r"[?#]", u)[0])).replace(os.sep, "/")
                if at not in own and not at.startswith("../"):
                    out.append(f"{rel} uses {u}, which is not in the folder")
    out += [f"{PAGE} doesn't have this line of the mod's copy: {x!r}" for x in unsaid(copy, page)]
    return out


def fit(page, own, plate_css="", kinds=None):
    """PAGE, the one the store made, with OWN (the dress's page.html) in the place of its middle. PLATE_CSS is the
    rating's, which looks the same on every page and so stays out of the layer. KINDS has the words for several
    pictures made each way. ValueError when PAGE has changed."""
    middle = re.search(r'<main class="wrap">.*</main>', page, re.S)
    style = re.search(r"<style>(.*?)</style>", page, re.S)
    if not middle or not style or not style[1].rstrip().endswith(plate_css.strip()):
        raise ValueError("the generator's page has changed, and a listing's own page has no place in it")

    def fill(m):
        if m[1] == "made":
            says = [kinds[k] for k in dict.fromkeys(made(own))]
            says = ", ".join(says[:-1]) + " and " + says[-1] if len(says) > 1 else "".join(says)
            return f'<p class="small">How the pictures were made: {html.escape(says, quote=False)}.</p>' if says else ""
        find = re.compile(SLOTS[m[1]][0], re.S)
        found = find.findall(middle[0])
        if len(found) != 1:
            raise ValueError(f"the generator's page has {len(found)} of what the slot {m[1]} holds")
        return f'<p class="small">{found[0]}</p>' if find.groups else found[0]

    base = style[1].rstrip().removesuffix(plate_css.strip())
    links, main = own[:own.index("<main")].strip(), own[own.index("<main"):].strip()
    head = f"<style>@layer store {{\n{base}\n}}</style>\n{links}\n" + (f"<style>\n{plate_css.strip()}\n</style>" if plate_css else "")
    main = SLOT.sub(fill, main)
    return (page[:style.start()] + head + page[style.end():middle.start()] + main + page[middle.end():])
