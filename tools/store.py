"""The store's one tool: check the mods' manifests, build the site and catalog from them, guard routine pull requests.

    python tools/store.py check   [--site DIR] [--offline] [--allow-draft] [--assets DIR] [--baseline FILE]
                                  [--event FILE] [--privacy-file FILE] [--magician DIR] [--previous URL]
    python tools/store.py build   --out DIR [--allow-draft] [--assets DIR] [--magician DIR]
    python tools/store.py guard   --base REV [--head REV] --event FILE
    python tools/store.py gate    --event FILE
    python tools/store.py smoke   [--base-url URL] [--tries N] [--full] [--verify-zips FILE]
    python tools/store.py watch   [--base-url URL] [--standing FILE]
    python tools/store.py record  --mod ID --zip FILE --baseline FILE [--write]
    python tools/store.py proofs  --mod ID --ledger proofs.tsv [--write]
    python tools/store.py magician

Python 3.11 or later, standard library only; `build` and `check` (which builds) also need Pillow, for the pinned
Magician's `source` tool. The contract it enforces is docs/manifest.md; the schema is schema/mod.schema.json.
Exit 0 when everything holds, 1 when something does not (each failure on its own line), 2 on a usage error.

CI on GitHub runs `check` on every pull request and on main, then deploys exactly the tree `check` built. Understudy
runs the same `check` on a candidate checkout before it pushes a branch.
"""
import datetime
import hashlib
import html
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import additions  # noqa: E402
import dress  # noqa: E402
import feedback  # noqa: E402
import rating  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_ID = "deadlock-skins.mod/1"
CACHE = os.path.join(ROOT, ".cache")
UA = "deadlock-skins-store-check"
# The fields a routine pull request may change: proofs and the compatibility each release claims from them.
ROUTINE_RELEASE_FIELDS = {"proven_on", "pending_on", "valve_check"}
# A picture the repository holds (a teaser, or a listing's own pictures) stays small. A release's previews live in
# its zip.
PICTURE_MAX = 1024 * 1024
# A moving picture (an animated WebP) is served byte for byte, so its limit is DMM's per picture, and lead.py --frames
# encodes it to fit.
MOVING_MAX = 2 * 1024 * 1024
# The commissions panel on the front page (store.json page.front): commissions.status is one of these, and
# commissions.strip holds the panel's strip line for each.
COMMISSION_STATES = ("open", "waitlist", "closed")
# What the theme shows, such as the panel's fair-play slider and portrait: theme/media/<name>, served at media/theme/<name>.
THEME_MEDIA = "theme/media"
# DMM's source directory, the list of independent sources the mod manager offers to add, with how often each was added.
# While this store is first in it, the front page says so (distinction_html). It sends no CORS header for other sites, so
# a browser cannot ask it: every build reads it, and between builds `watch` asks it every half hour and rebuilds only
# when the line would read differently (a dirty flag, not a timer).
DIRECTORY = "https://api.deadlockmods.app/api/v2/source-directory"
# What the front page's distinction was built from, served beside it so `watch` can compare without building.
DISTINCTION_FILE = "distinction.json"
# The count so far (tools/additions.py), which the distinction draws its climb from.
HISTORY = "https://raw.githubusercontent.com/{repo}/stats/additions.csv"
# The longest a changed count may wait for a rebuild while the standing itself holds.
REFRESH_HOURS = 6
THEME_MEDIA_URL = "media/theme/"
# "proven on build 6868", "tested on Deadlock builds 6865 and 6866", "works on build 6871": a claim that bytes were
# seen working on a build. "Built for build N" is not one (it says what the release was made against).
CLAIM = re.compile(r"\b(?:proven|tested|works|working|verified)\b[^.\n]{0,60}?\bbuilds?\s+"
                   r"(\d{4,5}(?:(?:\s*,\s*|\s*,?\s+and\s+)\d{4,5})*)", re.I)


class Problems:
    def __init__(self):
        self.items = []

    def add(self, where, msg):
        if f"{where}: {msg}" not in self.items:
            self.items.append(f"{where}: {msg}")

    def __bool__(self):
        return bool(self.items)


def say(msg=""):
    sys.stdout.write(msg + "\n")
    sys.stdout.flush()


def die(msg, code=1):
    sys.stderr.write(msg + "\n")
    sys.exit(code)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


def dump_json(value):
    return json.dumps(value, indent=2, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------------------------------------------- the schema

def validate(value, schema, root, where="$"):
    """The part of JSON Schema 2020-12 that schema/mod.schema.json uses; any other keyword is refused, so the schema
    can never say more than this checks."""
    known = {"$schema", "$id", "title", "description", "$defs", "$ref", "type", "properties", "required",
             "additionalProperties", "items", "enum", "const", "pattern", "minLength", "minItems", "maxItems",
             "uniqueItems", "minimum", "maximum"}
    unknown = set(schema) - known
    if unknown:
        raise ValueError(f"the schema uses {sorted(unknown)}, which tools/store.py does not check")
    out = []
    if "$ref" in schema:
        ref = schema["$ref"]
        if not ref.startswith("#/$defs/"):
            raise ValueError(f"unsupported $ref {ref}")
        return validate(value, root["$defs"][ref[len("#/$defs/"):]], root, where)
    t = schema.get("type")
    types = {"object": dict, "array": list, "string": str, "boolean": bool}
    if t == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            return [f"{where}: must be an integer"]
    elif t:
        if not isinstance(value, types[t]):
            return [f"{where}: must be {'an' if t[0] in 'aeiou' else 'a'} {t}"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{where}: must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{where}: must be one of {schema['enum']}")
    if isinstance(value, str):
        if "pattern" in schema and not re.search(schema["pattern"], value):
            out.append(f"{where}: {value!r} does not match {schema['pattern']}")
        if len(value) < schema.get("minLength", 0):
            out.append(f"{where}: must not be empty")
    if isinstance(value, int) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            out.append(f"{where}: must be at least {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            out.append(f"{where}: must be at most {schema['maximum']}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{where}: needs at least {schema['minItems']} item(s)")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append(f"{where}: at most {schema['maxItems']} item(s)")
        if schema.get("uniqueItems") and len({json.dumps(v, sort_keys=True) for v in value}) != len(value):
            out.append(f"{where}: must not repeat an item")
        if "items" in schema:
            for i, v in enumerate(value):
                out += validate(v, schema["items"], root, f"{where}[{i}]")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        for k in schema.get("required", []):
            if k not in value:
                out.append(f"{where}: missing {k}")
        extra = schema.get("additionalProperties")
        for k in value:
            if k not in props and extra is False:
                out.append(f"{where}: unknown field {k}")
            elif k not in props and isinstance(extra, dict):
                out += validate(value[k], extra, root, f"{where}.{k}")
        for k, v in value.items():
            if k in props:
                out += validate(v, props[k], root, f"{where}.{k}")
    return out


# ---------------------------------------------------------------------------------------------------- the repo

def store_spec():
    return load_json(os.path.join(ROOT, "store.json"))


def manifest_paths(root=ROOT):
    base = os.path.join(root, "skins")
    if not os.path.isdir(base):
        return []
    return sorted(os.path.join(base, d, "manifest.json") for d in os.listdir(base)
                  if os.path.isfile(os.path.join(base, d, "manifest.json")))


def load_manifests(problems, root=ROOT):
    schema = load_json(os.path.join(root, "schema", "mod.schema.json"))
    mods = []
    base = os.path.join(root, "skins")
    for d in sorted(os.listdir(base)) if os.path.isdir(base) else []:
        if not os.path.isdir(os.path.join(base, d)):
            continue
        p = os.path.join(base, d, "manifest.json")
        rel = f"skins/{d}/manifest.json"
        if not os.path.isfile(p):
            problems.add(f"skins/{d}", "a mod folder needs a manifest.json")
            continue
        try:
            m = load_json(p)
        except ValueError as e:
            problems.add(rel, f"does not parse: {e}")
            continue
        errors = validate(m, schema, schema)
        for e in errors:
            problems.add(rel, e)
        if errors:
            continue
        if m["id"] != d:
            problems.add(rel, f"id {m['id']!r} must be the folder's name, {d!r}")
            continue
        m["_dir"] = os.path.join(base, d)
        m["_rel"] = rel
        mods.append(m)
    # catalog order: what is out first, then what is coming. store.json's catalog_order is the shop window: the mods
    # it names lead, in its order. Anything it leaves out follows: oldest first, so a new mod joins at the end and the
    # front page does not reshuffle, and what is coming in the order it was announced.
    rank = {mid: i for i, mid in enumerate(catalog_order(root))}
    mods.sort(key=lambda m: (0, rank.get(m["id"], len(rank)), m["releases"][0]["date"], m["id"]) if m["releases"]
              else (1, rank.get(m["id"], len(rank)), (m["listing"].get("teaser") or {}).get("date", ""), m["id"]))
    return mods


def catalog_order(root=ROOT):
    """store.json's catalog_order: the mod ids it puts first, in order. Nothing when there is no store.json (a test's
    folder) or no such list; check_store says when the list itself is wrong."""
    p = os.path.join(root, "store.json")
    order = load_json(p).get("catalog_order", []) if os.path.isfile(p) else []
    return [i for i in order if isinstance(i, str)] if isinstance(order, list) else []


def front_block(spec, root=None):
    """The front page's own block (page.front, under the add-source button), filled in: the commissions panel
    (commissions_block), and {distinction}, the line that shows only while this store is DMM's most-added source
    (distinction_html). ValueError says what is wrong."""
    block = commissions_block(spec, root)
    return block and block.replace("{distinction}", distinction_html(spec.get("_standing"), spec.get("_history", ())))


def directory_standing(spec, offline=False):
    """Where this store stands in DMM's source directory, read once a build: {rank, tied, adds, sources, checked}, rank
    counted as in sport (two sources level on adds share a rank, and the next one down skips it), and what only
    tools/additions.py keeps: {all_adds, best_other, mods, verified}. None offline, or when
    the directory cannot be read: the front page then says nothing rather than guess."""
    if offline:
        return None
    try:
        with http(DIRECTORY, timeout=20) as r:
            entries = json.load(r)["entries"]
        adds = [int(e["addCount"]) for e in entries]
        # By address as well as id: nothing stops another site from calling its source by the same id.
        (entry,) = [e for e in entries if e["sourceId"] == spec["source_id"]
                    and e["descriptorUrl"] == spec["base_url"] + "dmm-source.json"]
        mine = int(entry["addCount"])
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
        say(f"directory: not read ({e}); the front page says nothing about it")
        return None
    standing = {"rank": 1 + sum(1 for n in adds if n > mine), "tied": sum(1 for n in adds if n == mine) > 1,
                "adds": mine, "sources": len(adds),
                "checked": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                "all_adds": sum(adds), "best_other": max((int(e["addCount"]) for e in entries if e is not entry), default=0),
                "mods": entry.get("modCount"), "verified": entry.get("verified")}
    say(f"directory: #{standing['rank']}{' (tied)' if standing['tied'] else ''} of {standing['sources']}, "
        f"{mine} additions")
    return standing


def additions_history(spec, offline=False):
    """The additions record as [(datetime, additions)], oldest first. Empty offline, or when it cannot be read: the
    distinction then stands without its climb."""
    if offline:
        return []
    try:
        with http(HISTORY.format(repo=spec["repo"]), timeout=20) as r:
            rows = additions.parse(io.TextIOWrapper(r, encoding="utf-8", newline=""))
        return [(additions.when(row), int(row["additions"])) for row in rows]
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError) as e:
        say(f"additions record: not read ({e}); the front page's line goes without its climb")
        return []


def distinction_rank(standing):
    """What the distinction calls STANDING: "#1", "Joint #1" when level at the top, or None anywhere else."""
    if not standing or standing["rank"] != 1:
        return None
    return "Joint #1" if standing["tied"] else "#1"


def distinction_html(standing, history=()):
    """The distinction under the add-source button: one quiet line, there only while it is true. Off the top, or with no
    standing to go by, it is nothing at all, and it comes back by itself. Nobody keeps it. The place is what it says;
    every so often a sheen crosses it and leaves the count there until the next one (theme/woflo.css). Under it, a
    thank-you, with the count's own climb when HISTORY (additions_history) has one."""
    rank = distinction_rank(standing)
    if not rank:
        return ""
    # DMM counts a copy when it adds the source and says nothing of removals, so the words are "adds", never "members".
    # The stylesheet draws the count, so the page's own text, and a screen reader, have only the place.
    return (f'<p class="distinction"><span class="dist-line"><span class="dist-place"><span class="dist-rank">{rank}</span> '
            f'<span class="dist-title">most-added independent DMM source</span></span>'
            f'<span class="dist-count" aria-hidden="true"><span class="dist-rank" data-say="{standing["adds"]}"></span> '
            f'<span class="dist-title" data-say="adds so far"></span></span></span>'
            f'<span class="dist-sub">{climb_svg(standing, history)}{HEART}<span>thanks to all of you</span></span></p>')


HEART = ('<svg class="heart" viewBox="0 0 12 12" width="13" height="13" aria-hidden="true" focusable="false">'
         + "".join(f'<path{c} d="M6 10.6C2.6 8.2 .9 6.3 .9 4.1C.9 2.4 2.2 1.2 3.7 1.2C4.7 1.2 5.5 1.7 6 2.5C6.5 1.7 7.3 1.2 '
                   f'8.3 1.2C9.8 1.2 11.1 2.4 11.1 4.1C11.1 6.3 9.4 8.2 6 10.6Z"/>'
                   for c in (' class="ghost cyan"', ' class="ghost red"', "")) + "</svg>")


def climb_svg(standing, history):
    """The count's climb over HISTORY to where it is now, as a small arrow; nothing when there is no climb to draw."""
    now = datetime.datetime.fromisoformat(standing["checked"])
    drawn = additions.climb([p for p in history if p[0] < now] + [(now, standing["adds"])])
    if not drawn:
        return ""
    line, tip = drawn
    ink = lambda i, colour, most: (
        f'<linearGradient id="climb-{i}" gradientUnits="userSpaceOnUse" x1="2" y1="0" x2="59" y2="0">'
        f'<stop offset="0" stop-color="{colour}" stop-opacity="0"/>'
        f'<stop offset=".85" stop-color="{colour}" stop-opacity="{most}"/></linearGradient>')
    pen = lambda i, cls="": (f'<g{cls} stroke="url(#climb-{i})"><path class="line" pathLength="1" d="{line}"/>'
                             f'<path class="tip" d="{tip}"/></g>')
    star = lambda x, y, r, q: (f'<path class="spark" d="M{x} {y - r}Q{x + q} {y - q} {x + r} {y}Q{x + q} {y + q} {x} {y + r}'
                               f'Q{x - q} {y + q} {x - r} {y}Q{x - q} {y - q} {x} {y - r}Z"/>')
    return ('<svg class="climb" viewBox="0 0 62 26" width="62" height="26" aria-hidden="true" focusable="false"><defs>'
            + ink("w", "#F5F5F5", .72) + ink("c", "#0FF", .55) + ink("r", "#F33", .55) + "</defs>"
            + pen("c", ' class="ghost cyan"') + pen("r", ' class="ghost red"') + pen("w")
            + f'<path class="glint" pathLength="1" d="{line}"/>' + star(65, -4, 3, .5) + star(50, -3, 2, .3) + "</svg>")


def commissions_block(spec, root=None):
    """page.front with store.json's commissions setting filled in: {commissions} is the status, {commissions_strip}
    its strip line."""
    root = root or ROOT
    page = spec.get("page") or {}
    c = spec.get("commissions")
    if not page.get("front"):
        if c is not None:
            raise ValueError("commissions needs page.front, the block that shows it")
        return None
    p = os.path.join(root, page["front"])
    if not os.path.isfile(p):
        raise ValueError(f"page.front {page['front']} is not in the repository")
    block = read_text(p)
    tokens = ("{commissions}", "{commissions_strip}")
    if c is None:
        if any(t in block for t in tokens):
            raise ValueError(f"{page['front']} shows the commissions setting, and store.json has no commissions")
        return block
    if not isinstance(c, dict) or set(c) != {"status", "strip"}:
        raise ValueError("commissions needs exactly status and strip")
    strip = c["strip"]
    if not isinstance(strip, dict) or set(strip) != set(COMMISSION_STATES) or not all(
            isinstance(v, str) and v.strip() and not re.search(r"[<>&{}]", v) for v in strip.values()):
        raise ValueError(f"commissions.strip needs plain words for each of {', '.join(COMMISSION_STATES)}")
    if c["status"] not in COMMISSION_STATES:
        raise ValueError(f"commissions.status must be one of {', '.join(COMMISSION_STATES)}, not {c['status']!r}")
    if block.count('data-status="{commissions}"') != 1 or block.count("{commissions}") != 1 \
            or block.count("{commissions_strip}") != 1:
        raise ValueError(f'{page["front"]} needs data-status="{{commissions}}" and {{commissions_strip}}, once each')
    return block.replace("{commissions}", c["status"]).replace("{commissions_strip}", html.escape(strip[c["status"]]))


def theme_media(root=None):
    """The theme's pictures and scripts: [(served path, file)]."""
    root = root or ROOT
    d = os.path.join(root, *THEME_MEDIA.split("/"))
    return [(THEME_MEDIA_URL + n, os.path.join(d, n)) for n in sorted(os.listdir(d))] if os.path.isdir(d) else []


def check_store(spec, mods, problems, root=None):
    """store.json's own settings, which Magician does not read, and the theme's pictures and scripts."""
    try:
        front_block(spec, root)
    except ValueError as e:
        problems.add("store.json", str(e))
    for rel, p in theme_media(root):
        name = os.path.basename(p)
        with open(p, "rb") as f:
            head = f.read(12)
        kind = os.path.splitext(name)[1]
        if not re.fullmatch(r"[a-z0-9][a-z0-9._-]*\.(?:jpg|png|webp|js)", name) or not (
                head.startswith(b"\xff\xd8\xff") if kind == ".jpg" else
                head.startswith(b"\x89PNG\r\n\x1a\n") if kind == ".png" else
                head[:4] == b"RIFF" and head[8:] == b"WEBP" if kind == ".webp" else b"\0" not in head):
            problems.add(f"{THEME_MEDIA}/{name}", "a theme picture is a .jpg JPEG, a .png PNG or a .webp WebP, and a "
                                                  "theme script is a .js, each with a lowercase name")
        if os.path.getsize(p) > PICTURE_MAX:
            problems.add(f"{THEME_MEDIA}/{name}", f"over {PICTURE_MAX // 1024} KiB: the repository holds it, so keep it small")
    order = spec.get("catalog_order", [])
    if not isinstance(order, list) or not all(isinstance(i, str) for i in order):
        problems.add("store.json", "catalog_order is a list of mod ids, in the order the catalog shows them")
    else:
        ids = {m["id"] for m in mods}
        for i in sorted(set(order) - ids):
            problems.add("store.json", f"catalog_order names {i!r}, which is not a mod in skins/")
        if len(set(order)) != len(order):
            problems.add("store.json", "catalog_order names a mod twice")
    if any(m["id"] == THEME_MEDIA_URL.split("/")[1] for m in mods):
        problems.add("skins", f"a mod called {THEME_MEDIA_URL.split('/')[1]} would share {THEME_MEDIA_URL} with the theme's pictures")


def released(mods):
    """The mods that have a release: everything but what is coming."""
    return [m for m in mods if m["releases"]]


def parts(r):
    """A release as the zips it is made of, the one a player gets unasked first, each in the shape of a release that is
    one zip: a release is one zip, unless its player picks one of several versions (`choice`), each a download of its
    own (`downloads`). Everything that fetches, reads, checks and serves a zip goes through this."""
    if "downloads" not in r:
        return [r]
    by_id = {c["id"]: c for c in r["components"]}
    whole = {k: v for k, v in r.items() if k not in ("choice", "downloads")}
    return [dict(whole, components=[by_id[r["choice"]["default"]]])] + [
        dict(whole, components=[by_id[d["component"]]], asset=d["asset"], served=d["served"], valve_check=d["valve_check"])
        for d in r["downloads"]]


def part_key(m, i, n, part):
    """What a release's zip goes by in `infos` and `assets`: (mod, release), and for a later part its component too."""
    return (m["id"], i) if n == 0 else (m["id"], i, part["components"][0]["id"])


def choice_problem(r):
    """What is wrong with a release's choice and its downloads, or None."""
    c, ids = r.get("choice"), [x["id"] for x in r["components"]]
    if (c is None) != ("downloads" not in r):
        return "a choice and the downloads of its other versions come together"
    if c is None:
        return None
    if c["of"] != ids:
        return "choice.of must list the release's components, in their order: each is one of its versions"
    if c["default"] not in ids:
        return "choice.default must be one of choice.of"
    if [d["component"] for d in r["downloads"]] != [x for x in ids if x != c["default"]]:
        return "downloads must hold each version but the default (that one is asset), in the components' order"
    if any(x["optional"] for x in r["components"]):
        return "a version a player picks is not optional"
    return None


def asset_url(spec, m, r):
    return f"https://github.com/{spec['repo']}/releases/download/{r['asset']['tag']}/{urllib.parse.quote(r['asset']['name'])}"


def served_url(spec, r):
    return spec["base_url"] + "files/" + urllib.parse.quote(r["asset"]["name"])


# GitHub Pages publishes a site of up to 1 GB. The pages and pictures take 50 MB of it, and grow.
SITE_ZIPS = 800 * 10**6


def on_site(mods, room=SITE_ZIPS):
    """The names of the zips the site holds itself: every mod's newest release, always, then the earlier releases from
    the newest back, as long as they fit in ROOM bytes. A release's zips stay together. The others are downloaded from
    their GitHub releases, which hold every zip (`leave_site`)."""
    newest = [m["releases"][-1] for m in released(mods)]
    earlier = sorted((r for m in released(mods) for r in m["releases"][:-1]),
                     key=lambda r: (r["date"], r["asset"]["name"]), reverse=True)
    names = set()
    for n, r in enumerate(newest + earlier):
        zips = [p["asset"] for p in parts(r)]
        room -= sum(a["size"] for a in zips)
        if n >= len(newest) and room < 0:
            break
        names.update(a["name"] for a in zips)
    return names


def off_site(spec, mods):
    """{zip name: its GitHub address} of every zip the site doesn't hold."""
    here = on_site(mods)
    return {p["asset"]["name"]: asset_url(spec, m, p) for m in released(mods) for r in m["releases"] for p in parts(r)
            if p["asset"]["name"] not in here}


NOT_FOUND = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>Not here</title>
<style>body{margin:0;min-height:100vh;display:grid;place-content:center;gap:.6rem;text-align:center;background:#0a0a0a;color:#eee;font:1.1rem/1.5 "Trebuchet MS",sans-serif}a{color:inherit}</style>
<p>There's nothing at this address.</p>
<p><a href="{home}">{title}</a></p>
<script>
// an earlier release's zip is downloaded from its GitHub release once it has left this site
const moved = new Map({moved});
const to = moved.get(decodeURIComponent(location.pathname.split("/files/")[1] || ""));
if (to) location.replace(to);
</script>
</html>
"""


def leave_site(spec, mods, site, files):
    """Take the zips the site has no room for out of the built tree. Each page links them at their GitHub release, and
    the site's own not-found page sends their old address there. DMM installs only a listing's newest release, and its
    history keeps the old address: a source may not name a download host it didn't declare when players added it."""
    moved = off_site(spec, mods)
    for m in released(mods):
        page_path = site / m["id"] / "index.html"
        page = page_path.read_text(encoding="utf-8")
        for r in m["releases"][:-1]:
            for name in (p["asset"]["name"] for p in parts(r)):
                if name not in moved:
                    continue
                link = f'href="../files/{html.escape(urllib.parse.quote(name))}" download'
                if link not in page:
                    die(f"{m['id']}: the generator's link to {name} has changed")
                page = page.replace(link, f'href="{html.escape(moved[name])}"')
        page_path.write_text(page, encoding="utf-8", newline="\n")
    for name in moved:
        (site / "files" / name).unlink()
        files.discard(f"files/{name}")
    moves = json.dumps(sorted(moved.items()), ensure_ascii=False).replace("<", "\\u003c")
    words = {"home": html.escape(urllib.parse.urlsplit(spec["base_url"]).path), "title": html.escape(spec["page"]["title"]), "moved": moves}
    (site / "404.html").write_text(re.sub(r"\{(home|title|moved)\}", lambda x: words[x[1]], NOT_FOUND), encoding="utf-8", newline="\n")
    files.add("404.html")


def check_coming(m, problems):
    """A mod that is coming: announced, with pictures and copy, and nothing to install yet."""
    where, L = m["_rel"], m["listing"]
    if m["releases"] or m["proofs"]:
        problems.add(where, "a mod that is coming has no releases or proofs yet: `record` its first release, which makes "
                            "it released")
    if L["sections"] or L["preselect"]:
        problems.add(where, "listing.sections and listing.preselect come with a release's zip; a mod that is coming has "
                            "neither yet")
    if "pictures" in L:
        problems.add(where, "listing.pictures are a released mod's; a mod that is coming shows its teaser")
    t = L.get("teaser")
    if not t:
        problems.add(where, "a mod that is coming needs listing.teaser: its picture and the day it was announced")
        return
    check_picture(m, t["image"], "listing.teaser.image", problems)
    extras = t.get("pictures", [])
    if t["image"] in extras or len({os.path.splitext(p)[0] for p in extras}) != len(extras):
        problems.add(where, "listing.teaser.pictures need distinct file stems and cannot repeat the lead image")
    for p in extras:
        check_picture(m, p, "listing.teaser.pictures", problems)
    check_made(m, problems)


def moving(data):
    """Whether the bytes are an animated WebP (a RIFF WEBP whose VP8X header sets the animation flag)."""
    return (len(data) > 20 and data[:4] == b"RIFF" and data[8:12] == b"WEBP" and data[12:16] == b"VP8X"
            and bool(data[20] & 0x02))


def check_picture(m, name, field, problems):
    """A picture the repository holds: in the mod's folder, a JPEG or PNG and small, or a moving picture (an animated
    WebP) within DMM's limit per picture."""
    where, p = m["_rel"], os.path.join(m["_dir"], name)
    if not os.path.isfile(p):
        problems.add(where, f"{field} {name} is not in the folder")
        return
    with open(p, "rb") as f:
        head = f.read(32)
    if name.lower().endswith(".webp"):
        if not moving(head):
            problems.add(where, f"{name} is not an animated WebP: a still is a JPEG or PNG")
        elif os.path.getsize(p) > MOVING_MAX:
            problems.add(where, f"{name} is over {MOVING_MAX // 1024} KiB, DMM's limit per picture: encode it with "
                                "`python tools/lead.py --frames`, which fits it")
        return
    if not (head.startswith(b"\xff\xd8\xff") or head.startswith(b"\x89PNG\r\n\x1a\n")):
        problems.add(where, f"{name} is not a JPEG or PNG")
    if os.path.getsize(p) > PICTURE_MAX:
        problems.add(where, f"{name} is over {PICTURE_MAX // 1024} KiB: the repository holds it, so keep it small "
                            "(the store serves it as a JPEG of at most 1920 px either way)")


def served_picture(site, rel_stem, data, source):
    """Writes a picture the store serves itself: a still as `<stem>.jpg`; a moving picture as itself, `<stem>.webp`,
    with a JPEG of its first frame beside it, as Magician serves one. Returns (the served rels, the shown rel, size)."""
    jpg, size = source.jpeg(data, 1920, source.MEDIA_TARGET)
    (site / (rel_stem + ".jpg")).write_bytes(jpg)
    if not moving(data):
        return [rel_stem + ".jpg"], rel_stem + ".jpg", size
    (site / (rel_stem + ".webp")).write_bytes(data)
    from PIL import Image
    with Image.open(io.BytesIO(data)) as im:
        size = im.size
    return [rel_stem + ".jpg", rel_stem + ".webp"], rel_stem + ".webp", size


def shown_pictures(m):
    """The store's pictures in order: a teaser gallery, a released listing's own, or the release previews."""
    L = m["listing"]
    if m["status"] == "upcoming":
        t = L.get("teaser")
        return [t["image"], *t.get("pictures", [])] if t else []
    return list(L["pictures"]) if L.get("pictures") else [p for r in m["releases"] for p in r["previews"]]


def check_made(m, problems):
    shown = set(shown_pictures(m))
    made = set(m["listing"]["made"])
    for p in sorted(shown - made):
        problems.add(m["_rel"], f"listing.made does not say how {p} was made")
    for p in sorted(made - shown):
        problems.add(m["_rel"], f"listing.made names {p}, which the store does not show")


def check_rating(m, infos, problems):
    """A mod that is out says what it changes, and the files of its newest release agree with it."""
    r = m["listing"].get("rating")
    where = m["_rel"]
    if r is None:
        if m["releases"]:
            problems.add(where, "listing.rating is missing: a mod that is out says what it changes (docs/manifest.md)")
        return
    try:
        rating.kind(r)
    except ValueError as e:
        problems.add(where, f"listing.rating: {e}")
        return
    if rating.level(r, "ai") and not rating.how(r, "ai"):
        problems.add(where, "listing.rating.ai needs `how`: what was generated")
    if not rating.level(r, "ai") and "ai" in m["listing"]["made"].values():
        problems.add(where, 'listing.rating says "ai" is none, and listing.made has a picture made with it')
    info = infos.get((m["id"], len(m["releases"]) - 1))
    if info:
        for x in rating.against(r, [path for pak in info["paks"].values() for path, _, _ in pak["listing"]]):
            problems.add(where, f"listing.rating: {x}")


def rate(page, m, where):
    """PAGE with the mod's rating at the top of it."""
    r = m["listing"].get("rating")
    if r is None:
        return page
    head = '<header class="top">'
    if page.count(head) != 1 or page.count("</style>") != 1 or page.count("</body>") != 1:
        die(f"{where}: the generator's page has changed, and the rating has no place in it")
    read = lambda name: read_text(os.path.join(ROOT, "theme", name)).strip()
    page = page.replace("</style>", read("rating.css") + "</style>", 1)
    page = page.replace(head, f"{head}\n{rating.glyphs()}{rating.plate(r)}", 1)
    return page.replace("</body>", f"<script>\n{read('rating.js')}\n</script>\n</body>", 1)


def add_feedback(page, m, spec, where):
    """Put the feedback panel in the listing's download action."""
    actions = list(re.finditer(r'<p class="actions">(.*?)</p>', page, re.S))
    if len(actions) != 1 or "</style>" not in page or page.count("</body>") != 1:
        die(f"{where}: the generator's page has changed, and feedback has no place in it")
    row = actions[0]
    downloads = list(re.finditer(r'<a\b(?=[^>]*\sdownload(?:\s|>))[^>]*>.*?</a>', row[1], re.S))
    if len(downloads) != 1:
        die(f"{where}: the generator's download button has changed")
    download = downloads[0]
    read = lambda name: read_text(os.path.join(ROOT, "theme", name)).strip()
    fb_css = read("feedback.css")
    # Own pages can have multiple style blocks. Keep rating rules last when present.
    style_end = page.rindex("</style>")
    rating_css = read("rating.css") if m["listing"].get("rating") else ""
    css_at = style_end - len(rating_css) if rating_css and page[:style_end].endswith(rating_css) else style_end
    action = (spec.get("feedback") or {}).get("action", feedback.ACTION)
    panel = feedback.section(m, spec["base_url"], action)
    group = (
        '<div class="fb-download-group" id="thoughts" data-fb-disclosure>'
        f'<div class="fb-split" data-fb-split>{download[0]}'
        '<button class="btn fb-toggle" type="button" aria-controls="thoughts-panel" '
        'aria-expanded="false" data-fb-toggle>Thoughts?</button></div>'
        f'{panel}</div>'
    )
    content = row[1][:download.start()] + group + row[1][download.end():]
    page = page[:css_at] + fb_css + "\n" + page[css_at:row.start()] + f'<div class="actions">{content}</div>' + page[row.end():]
    script = read("semantic-honeypot-v3.js") + "\n" + read("feedback.js")
    return page.replace("</body>", f'<script type="module">\n{script}\n</script>\n</body>', 1)


def dressed(m):
    """The folder of the mod's own page, or None when it wears the store's."""
    d = m["listing"].get("dress")
    return os.path.join(m["_dir"], d) if d else None


def put_on(page, m, site, files, source):
    """PAGE with the mod's own page in the place of its middle, and the files that page uses served beside it."""
    folder = dressed(m)
    css = read_text(os.path.join(ROOT, "theme", "rating.css")).strip() if m["listing"].get("rating") else ""
    try:
        page = dress.fit(page, read_text(os.path.join(folder, dress.PAGE)), css, {k: v[2] for k, v in source.MADE.items()})
    except ValueError as e:
        die(f"{m['id']}: {e}")
    for rel in dress.files(folder):
        to = Path(site) / m["id"] / rel
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(os.path.join(folder, *rel.split("/")), to)
        files.add(f"{m['id']}/{rel}")
    return page


def check_dress(m, problems):
    """A mod's own page has a place for every fact the store says on it, all of the mod's copy, and its own files."""
    folder, copy = dressed(m), os.path.join(m["_dir"], m["listing"]["page"])
    if not folder or not os.path.isfile(copy):
        return
    if m["status"] != "released":
        problems.add(m["_rel"], "listing.dress is for a released mod: the usual page says what coming and early mean")
        return
    kinds = load_json(os.path.join(ROOT, "schema", "mod.schema.json"))["properties"]["listing"]["properties"]["made"]["additionalProperties"]["enum"]
    for x in dress.problems(folder, read_text(copy), "choice" in m["releases"][-1], m["listing"].get("rating") is not None, kinds):
        problems.add(m["_rel"], f"listing.dress: {x}")


def rate_words(description, m):
    """The same for a place that shows words only (Deadlock Mod Manager): under the tagline, over everything else."""
    r = m["listing"].get("rating")
    if r is None:
        return description
    line = rating.line(r)
    first, gap, rest = description.partition("\n\n")
    return f"{first}\n\n{line}\n\n{rest}" if gap and first.startswith("#") else f"{line}\n\n{description}"


def check_conventions(spec, m, problems):
    """What the schema cannot say: names that must agree with each other."""
    where = m["_rel"]
    if not os.path.isfile(os.path.join(m["_dir"], m["listing"]["page"])):
        problems.add(where, f"listing.page {m['listing']['page']} is not in the folder")
    check_dress(m, problems)
    known_components = {c["id"] for r in m["releases"] for c in r["components"]}
    for cid in m["listing"].get("component_copy", {}):
        if cid not in known_components:
            problems.add(where, f"listing.component_copy names unknown component {cid}")
    archived = m["listing"].get("archived_pictures", [])
    for picture in archived:
        check_picture(m, picture, "listing.archived_pictures:", problems)
        if picture in shown_pictures(m):
            problems.add(where, f"{picture} is both shown and archived")
    if m["status"] == "upcoming":
        check_coming(m, problems)
        return
    if "teaser" in m["listing"]:
        problems.add(where, "listing.teaser is for a mod that is coming; once it is out its release's pictures take its "
                            "place: remove listing.teaser and its picture")
    if not m["releases"]:
        problems.add(where, f"a {m['status']} mod needs a release (a mod that is not out yet is \"upcoming\")")
        return
    versions = [r["version"] for r in m["releases"]]
    if len(set(versions)) != len(versions):
        problems.add(where, "two releases share a version")
    key = lambda v: tuple(int(x) for x in v.split("."))
    if [key(v) for v in versions] != sorted(key(v) for v in versions):
        problems.add(where, "releases must be oldest first")
    if [r["date"] for r in m["releases"]] != sorted(r["date"] for r in m["releases"]):
        problems.add(where, "release dates must not go backwards")
    for p in m["listing"].get("pictures", []):
        check_picture(m, p, "listing.pictures:", problems)
    check_made(m, problems)
    for i, r in enumerate(m["releases"]):
        w = f"{where} releases[{i}] ({r['version']})"
        wrong = choice_problem(r)
        if wrong:
            problems.add(w, wrong)
            continue
        for x in parts(r):
            if x["asset"]["tag"] != f"{m['id']}-{r['version']}":
                problems.add(w, f"asset.tag must be {m['id']}-{r['version']}")
            if x["asset"]["url"] != asset_url(spec, m, x):
                problems.add(w, f"asset.url must be {asset_url(spec, m, x)}")
            if x["served"] != served_url(spec, x):
                problems.add(w, f"served must be {served_url(spec, x)}")
            if x["asset"]["sha256"] in {y["asset"]["sha256"] for e in m["releases"][:i] if not choice_problem(e) for y in parts(e)}:
                problems.add(w, "the same zip as an earlier release")
        names = [x["asset"]["name"].lower() for x in parts(r)]
        if len(set(names)) != len(names):
            problems.add(w, "two of its downloads share a file name")
        ids = [c["id"] for c in r["components"]]
        if len(set(ids)) != len(ids) or [c["order"] for c in r["components"]] != list(range(len(ids))):
            problems.add(w, "components need distinct ids and orders 0, 1, 2 ... in list order")
        if all(c["optional"] for c in r["components"]):
            problems.add(w, "one component at least must always be installed")
        for c in r["components"]:
            plain, legacy = f"pak{c['slot']:02d}_dir.vpk", f"files/{c['order']:04d}-{c['id']}/pak{c['slot']:02d}_dir.vpk"
            if c["pak"] not in (plain, legacy):
                problems.add(w, f"component {c['id']}: pak must be {plain} (or, in a zip from before the release went "
                                f"plain, {legacy})")
        if set(r["pending_on"]) & set(r["proven_on"]):
            problems.add(w, "a build cannot be both proven_on and pending_on")
    unknown = set(m["listing"]["preselect"]) - {c["id"] for c in m["releases"][-1]["components"] if c["optional"]}
    if unknown:
        problems.add(where, f"listing.preselect names {sorted(unknown)}, which are not optional components")
    if m["status"] == "early" and not m["releases"][-1]["proven_on"]:
        problems.add(where, "an early release still needs a proof on one build: the store says which")


# ---------------------------------------------------------------------------------------------------- GitHub

def github_token():
    for k in ("GITHUB_TOKEN", "GH_TOKEN"):
        if os.environ.get(k):
            return os.environ[k]
    if shutil.which("gh"):
        r = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    return None


class StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
    """GitHub answers an asset download with a redirect to a signed storage URL; the token must not follow it there."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urllib.parse.urlsplit(newurl).hostname != urllib.parse.urlsplit(req.full_url).hostname:
            new.headers = {k: v for k, v in new.headers.items() if k.lower() != "authorization"}
            new.unredirected_hdrs = {}
        return new


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, f"redirects to {newurl}", headers, fp)


def http(url, token=None, accept=None, timeout=60, follow=True, method="GET"):
    """Request `url` with `method`. With follow=False a redirect is an error: what the store serves must answer where it says it is."""
    headers = {"User-Agent": UA}
    if accept:
        headers["Accept"] = accept
    if token:
        headers["Authorization"] = f"Bearer {token}"
    opener = urllib.request.build_opener(StripAuthOnRedirect() if follow else NoRedirect())
    return opener.open(urllib.request.Request(url, headers=headers, method=method), timeout=timeout)


def api(path, token):
    with http("https://api.github.com/" + path.lstrip("/"), token, "application/vnd.github+json") as r:
        return json.load(r)


def release_state(repo, tag, token, cache):
    """The release a manifest names, as GitHub has it: published (anyone can download it), draft (only someone with
    push access sees it) or missing."""
    if tag in cache:
        return cache[tag]
    try:
        rel = api(f"repos/{repo}/releases/tags/{urllib.parse.quote(tag)}", token)
        state = "published"
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise
        rel, state = None, "missing"
        if token:
            page = 1
            while rel is None:
                items = api(f"repos/{repo}/releases?per_page=100&page={page}", token)
                rel = next((x for x in items if x.get("tag_name") == tag and x.get("draft")), None)
                if len(items) < 100:
                    break
                page += 1
            if rel is not None:
                state = "draft"
    cache[tag] = (state, rel)
    return cache[tag]


# ---------------------------------------------------------------------------------------------------- assets

def cached_asset(r):
    return os.path.join(CACHE, "assets", r["asset"]["sha256"], r["asset"]["name"])


def fetch_asset(spec, r, token, states, assets_dir=None, allow_draft=False):
    """The release zip, from the cache, a local folder or GitHub, refused unless its size and sha256 are the
    manifest's. Returns (path, state)."""
    a = r["asset"]
    path = cached_asset(r)
    state, rel = release_state(spec["repo"], a["tag"], token, states) if token is not False else ("unknown", None)
    if os.path.isfile(path) and os.path.getsize(path) == a["size"] and sha256_file(path) == a["sha256"]:
        return path, state
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if assets_dir and os.path.isfile(os.path.join(assets_dir, a["name"])):
        shutil.copyfile(os.path.join(assets_dir, a["name"]), path + ".part")
    else:
        if state == "missing":
            raise RuntimeError(missing_release(a["tag"]))
        if state == "draft" and not allow_draft:
            raise RuntimeError(f"release {a['tag']} is a draft: publish it before the store can serve it")
        if state == "draft":
            match = [x for x in rel["assets"] if x["name"] == a["name"]]
            if not match:
                raise RuntimeError(f"draft release {a['tag']} has no asset {a['name']}")
            src = http(match[0]["url"], token, "application/octet-stream", timeout=600)
        else:
            src = http(a["url"], None, timeout=600)
        with src, open(path + ".part", "wb") as f:
            shutil.copyfileobj(src, f, 1 << 20)
    if os.path.getsize(path + ".part") != a["size"] or sha256_file(path + ".part") != a["sha256"]:
        os.remove(path + ".part")
        raise RuntimeError(f"{a['name']} does not have the manifest's size and sha256")
    os.replace(path + ".part", path)
    return path, state


def missing_release(tag):
    return f"no published release {tag} (a draft is invisible without push access: publish it)"


def check_asset_record(r, state, rel, problems, where, allow_draft, names=None):
    """GitHub's own record of the asset (its size and, for newer uploads, the sha256 it computed) against the
    manifest, so a re-uploaded asset is caught even when the cache holds the old bytes. `names` are all the zips the
    release is made of, when it is several."""
    if state == "missing":
        problems.add(where, missing_release(r["asset"]["tag"]))
        return
    if state == "draft" and not allow_draft:
        problems.add(where, f"release {r['asset']['tag']} is a draft; publish it first")
    match = [x for x in (rel or {}).get("assets", []) if x["name"] == r["asset"]["name"]]
    if not match:
        problems.add(where, f"release {r['asset']['tag']} has no asset {r['asset']['name']}")
        return
    x = match[0]
    if x.get("size") != r["asset"]["size"]:
        problems.add(where, f"GitHub says {x['name']} is {x.get('size')} bytes, the manifest {r['asset']['size']}")
    digest = x.get("digest")
    if digest and digest != "sha256:" + r["asset"]["sha256"]:
        problems.add(where, f"GitHub's sha256 for {x['name']} is not the manifest's")
    extra = sorted(y["name"] for y in rel["assets"] if y["name"] not in (names or [r["asset"]["name"]]))
    if extra:
        problems.add(where, f"release {r['asset']['tag']} carries other assets too: {extra}")


# ---------------------------------------------------------------------------------------------------- the zip

def vpk_listing(stream):
    """A single-file VPK v2 directory: [(path, crc32, size)], read from a stream positioned at the pak's start;
    returns the listing and the bytes read so far (the caller hashes the rest)."""
    head = stream.read(28)
    sig, version, tree = struct.unpack_from("<III", head)
    if sig != 0x55AA1234 or version != 2:
        raise ValueError("not a VPK v2")
    data = stream.read(tree)
    pos, out = 0, []

    def cstr():
        nonlocal pos
        end = data.index(b"\0", pos)
        s = data[pos:end].decode("utf-8")
        pos = end + 1
        return s

    while True:
        ext = cstr()
        if not ext:
            break
        while True:
            folder = cstr()
            if not folder:
                break
            while True:
                name = cstr()
                if not name:
                    break
                crc, preload, _archive, _offset, length, term = struct.unpack_from("<IHHIIH", data, pos)
                pos += 18
                if term != 0xFFFF:
                    raise ValueError("bad VPK directory entry")
                pos += preload
                path = (name if folder == " " else f"{folder}/{name}") + ("" if ext == " " else f".{ext}")
                out.append((path, crc, preload + length))
    return out, head + data


PLAIN_TOP = ("README.md", "README.txt", "CHANGELOG.md")
SCENE_DATA = "hero-page-scene.vpk"   # the full hero-page scenes' data: our files only, under scene/<map path>
PLAIN_IMAGES = (".png", ".jpg", ".jpeg", ".webp")


def plain_member(rel):
    """What a release zip holds now (Magician's bundle.py), so one zip serves the store, DMM and Divine Skins: the paks
    at the top, README.md, README.txt and CHANGELOG.md, images under previews/, and for a release with full
    hero-page scenes their data, hero-page-scene.vpk (a vpk no game loads as an addon: the README's pasted block reads
    it). No JSON, no checksum file, no script or program: Divine refuses those, and no mod manager reads them from a
    zip."""
    if "/" not in rel:
        return rel in PLAIN_TOP or rel == SCENE_DATA or bool(re.fullmatch(r"pak\d{2}_dir\.vpk", rel))
    d, f = rel.split("/", 1)
    return d == "previews" and "/" not in f and f.lower().endswith(PLAIN_IMAGES)


def read_zip(path):
    """What the store needs from a release zip: its single top folder, the paks (sha256, size, listing), the
    changelog and previews; for a zip from before the release went plain (`legacy`), its mod-manager metadata and
    scenes too. `foreign` lists what a plain zip holds that a release zip may not."""
    z = zipfile.ZipFile(path)
    names = z.namelist()
    tops = {n.split("/", 1)[0] for n in names}
    if len(tops) != 1:
        raise ValueError("a release zip has one top-level folder")
    top = tops.pop()
    rel = lambda n: n[len(top) + 1:]
    info = {"top": top, "names": [rel(n) for n in names if not n.endswith("/")], "paks": {}}
    for n in names:
        if re.fullmatch(r"(files/[^/]+/)?pak\d{2}_dir\.vpk", rel(n)):
            h = hashlib.sha256()
            with z.open(n) as f:
                listing, first = vpk_listing(f)
                h.update(first)
                for b in iter(lambda: f.read(1 << 20), b""):
                    h.update(b)
            info["paks"][rel(n)] = {"sha256": h.hexdigest(), "size": z.getinfo(n).file_size, "listing": listing}
    read = lambda r: z.read(f"{top}/{r}").decode("utf-8") if f"{top}/{r}" in names else None
    info["legacy"] = f"{top}/mod-interchange.json" in names
    # only a legacy zip's metadata is read: in a plain zip a JSON file is something it should not hold, not a source
    info["interchange"] = json.loads(read("mod-interchange.json") or "null") if info["legacy"] else None
    info["config"] = json.loads(read("mod.config.json") or "null") if info["legacy"] else None
    info["changelog"] = read("CHANGELOG.md") or ""
    info["text"] = {r: read(r) for r in info["names"] if r.endswith((".md", ".txt", ".json", ".sh", ".cmd"))}
    info["scenes"] = sorted(m.group(1) for r in info["names"] if (m := re.fullmatch(r"scene/([a-z0-9_]+)/scene-patch\.txt", r)))
    if f"{top}/{SCENE_DATA}" in names and not info["legacy"]:
        with z.open(f"{top}/{SCENE_DATA}") as f:
            listing, _ = vpk_listing(f)
        heroes = {m.group(1) for p, _, _ in listing if (m := re.fullmatch(r"scene/maps/ui/hero_prefabs/([a-z0-9_]+)/.+", p))}
        info["scenes"] = sorted(heroes)
        info["scene_stray"] = [p for p, _, _ in listing if not p.startswith("scene/maps/ui/hero_prefabs/")]
    info["foreign"] = [] if info["legacy"] else [r for r in info["names"] if not plain_member(r)]
    return info


def release_from_zip(info):
    """The release entry a zip implies, everything but the store's own fields (asset, served, valve_check, proofs)."""
    inter, config = info["interchange"], info["config"]
    if not inter or not config:
        raise ValueError("not a Magician bundle zip (no mod-interchange.json or mod.config.json)")
    ext = inter["mods"][0].get("extensions", {}).get("magician", {})
    required = {l["name"]: l.get("required", True) for l in config.get("layers", [])}
    comps = []
    for mod in sorted(inter["mods"], key=lambda x: x["order"]):
        vpks = [f for f in mod["files"] if f["path"].endswith(".vpk")]
        if len(vpks) != 1:
            raise ValueError(f"mod {mod['name']!r} needs exactly one pak")
        f = vpks[0]
        m = re.fullmatch(r"files/(\d{4})-([a-z0-9-]+)/pak(\d{2})_dir\.vpk", f["path"])
        if not m:
            raise ValueError(f"pak path {f['path']!r} is not files/NNNN-<id>/pakNN_dir.vpk")
        comps.append({"id": m.group(2), "name": mod["name"], "description": mod["description"], "order": mod["order"],
                      "optional": not required.get(m.group(2), True), "pak": f["path"], "slot": int(m.group(3)),
                      "sha256": f["sha256"], "size": f["size"]})
    return {"version": ext.get("release"), "date": (inter.get("createdAt") or "")[:10], "build": ext.get("version"),
            "built_for": ext.get("game_build"), "components": comps, "scenes": sorted(ext.get("scenes", [])),
            "previews": [s.split("/", 1)[1] for s in config.get("screenshots", [])]}


def release_from_facts(facts, info):
    """The release entry a plain zip implies, everything but the store's own fields: the zip says nothing of itself, so
    its components, release, build and dates come from the release facts bundle.py wrote beside it
    (<zip>.release.json), each pak checked byte for byte against the zip's."""
    if not isinstance(facts, dict) or facts.get("format") != "magician-release":
        raise ValueError("not a release facts file (bundle.py writes <zip>.release.json, format magician-release)")
    if info["foreign"]:
        raise ValueError(f"a release zip holds paks, README, CHANGELOG and previews only, not {info['foreign'][0]}")
    comps = []
    for c in sorted(facts["components"], key=lambda c: c["order"]):
        m = re.fullmatch(r"pak(\d{2})_dir\.vpk", c["pak"])
        if not m:
            raise ValueError(f"pak {c['pak']!r} is not pakNN_dir.vpk at the zip's top")
        pak = info["paks"].get(c["pak"])
        if pak is None:
            raise ValueError(f"the zip has no {c['pak']}")
        if (pak["sha256"], pak["size"]) != (c["sha256"], c["size"]):
            raise ValueError(f"{c['pak']} in the zip is not the pak the release facts describe")
        comps.append({"id": c["id"], "name": c["name"], "description": c["description"], "order": c["order"],
                      "optional": bool(c["optional"]), "pak": c["pak"], "slot": int(m.group(1)), "sha256": c["sha256"],
                      "size": c["size"]})
    if set(info["paks"]) != {c["pak"] for c in comps}:
        raise ValueError("the zip carries paks the release facts do not list")
    for p in facts.get("previews", []):
        if f"previews/{p}" not in info["names"]:
            raise ValueError(f"no previews/{p} in the zip")
    scenes = sorted(s["hero"] for s in facts.get("scenes", []))
    if scenes != info["scenes"]:
        raise ValueError(f"the release facts name scenes {scenes} and the zip's {SCENE_DATA} holds {info['scenes']}")
    return {"version": facts["release"], "date": facts.get("date") or "", "build": facts["build"],
            "built_for": facts.get("game_build"), "components": comps, "scenes": scenes, "previews": list(facts.get("previews", []))}


def listing_lines(r, info):
    lines = []
    for c in r["components"]:
        for path, crc, size in info["paks"][c["pak"]]["listing"]:
            lines.append(f"{c['id']}\t{path}\t{crc:08x}\t{size}\n")
    return sorted(lines)


def listing_sha256(r, info):
    return hashlib.sha256("".join(listing_lines(r, info)).encode()).hexdigest()


def read_baseline(path):
    """Magician's baseline of a build (`magician baseline`): the path, crc32 and size of every file Valve ships."""
    build, files = None, set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.startswith("#"):
                m = re.search(r"build=(\d+)", line)
                build = int(m.group(1)) if m else build
                continue
            c = line.rstrip("\n").split("\t")
            if len(c) == 3:
                files.add((c[0].lower(), int(c[1], 16), int(c[2])))
    if not build or not files:
        raise ValueError(f"{path} is not a Magician baseline")
    return build, files


def valve_identical(r, info, baseline_files):
    return sorted(path for c in r["components"] for path, crc, size in info["paks"][c["pak"]]["listing"]
                  if (path.lower(), crc, size) in baseline_files)


def check_release_zip(m, i, info, problems, baseline, part=None):
    """One zip against the manifest: the release's own, or `part`, one of the several it is made of."""
    r = part or m["releases"][i]
    where = f"{m['_rel']} releases[{i}] ({r['version']})"
    if info.get("legacy", True):
        try:
            implied = release_from_zip(info)
        except (ValueError, KeyError, TypeError) as e:
            problems.add(where, f"{r['asset']['name']}: {e}")
            return
        for k, v in implied.items():
            if r[k] != v:
                problems.add(where, f"{k} is {r[k]!r} in the manifest and {v!r} in the zip")
    else:
        # A plain zip says nothing of itself: the manifest is the record, and the zip must hold what it names and
        # nothing a release zip may not.
        for x in info["foreign"]:
            problems.add(where, f"{r['asset']['name']}: a release zip takes no {x} (paks, README, CHANGELOG and previews only)")
        # A full hero-page scene rides as data the README's block builds from; the pak carries the in-pak page.
        if r["scenes"] != info["scenes"]:
            problems.add(where, f"the manifest names scenes {r['scenes']} and the zip's {SCENE_DATA} holds {info['scenes']}")
        for x in info.get("scene_stray", []):
            problems.add(where, f"{SCENE_DATA} holds {x}, which is no hero-page scene file")
        for c in r["components"]:
            if not re.fullmatch(r"pak\d{2}_dir\.vpk", c["pak"]):
                problems.add(where, f"component {c['id']}: a plain zip has its paks at the top, not {c['pak']}")
    for c in r["components"]:
        pak = info["paks"].get(c["pak"])
        if pak is None:
            problems.add(where, f"the zip has no {c['pak']}")
        elif (pak["sha256"], pak["size"]) != (c["sha256"], c["size"]):
            problems.add(where, f"{c['pak']} in the zip is not the sha256 and size the manifest gives")
    if set(info["paks"]) != {c["pak"] for c in r["components"]}:
        problems.add(where, "the zip carries paks the manifest does not list")
    for p in r["previews"]:
        if f"previews/{p}" not in info["names"]:
            problems.add(where, f"no previews/{p} in the zip")
    if any(c["pak"] not in info["paks"] for c in r["components"]):
        return
    v = r["valve_check"]
    lines = listing_lines(r, info)
    if v["listing_sha256"] != listing_sha256(r, info) or v["files"] != len(lines):
        problems.add(where, "valve_check was recorded for other paks than these (listing_sha256 or files differ): "
                            "run `store.py record` where the game's baseline is")
    if v["identical"]:
        problems.add(where, f"valve_check found {v['identical']} file(s) byte-identical to Valve's: they cannot ship")
    if baseline:
        build, files = baseline
        same = valve_identical(r, info, files)
        if same:
            problems.add(where, f"{len(same)} file(s) byte-identical to Valve's on build {build}, e.g. {same[0]}")


# ---------------------------------------------------------------------------------------------------- proofs

def proof_id(build, pairs):
    """Magician's first proof id (crates/magician/src/proofs.rs, proof_id): the build and the proof's sorted
    (owner, sha256) pairs."""
    h = hashlib.sha256(str(build).encode())
    for owner, sha in sorted(set(pairs)):
        h.update(f"\n{owner}\t{sha}".encode())
    return h.hexdigest()[:16]


def mount_order(files):
    """Magician's mount order (tools/source.py, mount_order): a pak by its slot only as "pak" (the number is the
    player's choice, the bytes are not), a hero-page file by its maps/ui/ path, anything else by its name."""
    def mount(file):
        leaf = file.rsplit("/", 1)[-1].lower()
        if re.fullmatch(r"pak(?!00)\d{2}_dir\.vpk", leaf):
            return leaf, "pak"
        if "maps/ui/" in file:
            location = file[file.index("maps/ui/"):]
            return location, location
        return leaf, leaf
    return [(location, sha) for _, location, sha in sorted((*mount(file), sha) for file, sha in files)]


def mounted_proof_id(build, files, resources=None):
    """Magician's mounted proof id (tools/source.py and proofs.rs, mounted_proof_id), what `magician prove` writes
    now: the build, each (location, sha256) in mount order, then the effective resource digest when it has one."""
    h = hashlib.sha256(f"magician.proofs/2\n{build}".encode())
    for location, sha in mount_order(files):
        h.update(f"\n{location}\t{sha}".encode())
    if resources is not None:
        h.update(f"\nresources\t{resources}".encode())
    return h.hexdigest()[:16]


def proofs_by_id(rows):
    out = {}
    for p in rows:
        out.setdefault((p["build"], p["proof"]), []).append(p)
    return out


def adds_up(build, pid, rows):
    """A proof counts only when its rows hash to its id, in either of Magician's forms. A row lost or changed, or a
    resource digest that differs between its rows, and it counts for nothing."""
    resources = {p.get("resources") for p in rows}
    if len(resources) != 1:
        return False
    (res,) = resources
    if mounted_proof_id(build, [(p["file"], p["sha256"]) for p in rows], res) == pid:
        return True
    return res is None and proof_id(build, [(p["owner"], p["sha256"]) for p in rows]) == pid


def proven_builds(rows, shas, scenes=()):
    """The builds a complete proof holds exactly these paks on, as Magician's generator counts them: the proof may
    also hold the hero-page scene maps the release declares (built on the player's machine, so never in the zip),
    and nothing else."""
    want = sorted(("pak", s) for s in shas)
    scene_maps = {f"maps/ui/hero_prefabs/{hero}.vpk" for hero in scenes}
    out = set()
    for (b, pid), group in proofs_by_id(rows).items():
        held = [(loc, sha) for loc, sha in mount_order([(p["file"], p["sha256"]) for p in group]) if loc not in scene_maps]
        if adds_up(b, pid, group) and sorted(held) == want:
            out.add(b)
    return sorted(out)


def release_proven(rows, r):
    """The builds a release is proven on: where each of its zips is, since a player installs one of them."""
    return sorted(set.intersection(*(set(proven_builds(rows, [c["sha256"] for c in x["components"]], x["scenes"]))
                                     for x in parts(r))))


def check_proofs(m, problems):
    where = m["_rel"]
    rows = m["proofs"]
    keys = [tuple(sorted(p.items())) for p in rows]
    if len(set(keys)) != len(keys):
        problems.add(where, "a proof row is listed twice")
    if rows != sorted(rows, key=lambda p: (p["build"], p["proof"], p["owner"], p["file"])):
        problems.add(where, "proofs must be sorted by build, proof, owner and file (store.py proofs writes them so)")
    shipped = {c["sha256"] for r in m["releases"] for c in r["components"]}
    for (b, pid), group in proofs_by_id(rows).items():
        if not adds_up(b, pid, group):
            problems.add(where, f"proof {pid} on build {b} does not add up to its id: a row is missing or changed")
        if not {p["sha256"] for p in group} & shipped:
            problems.add(where, f"proof {pid} on build {b} holds none of these releases' paks")
    for i, r in enumerate(m["releases"]):
        if choice_problem(r):
            continue
        got = release_proven(rows, r)
        if r["proven_on"] != got:
            problems.add(f"{where} releases[{i}] ({r['version']})",
                         f"proven_on says {r['proven_on']}, the proofs prove these paks on {got}")


def html_text(t):
    t = re.sub(r"<!--.*?-->", " ", t, flags=re.S)
    t = re.sub(r"<[^>]+>", " ", t)
    return t.replace("&nbsp;", " ").replace("&amp;", "&")


def claims(text):
    out = set()
    for m in CLAIM.finditer(" ".join(text.split())):
        out.update(int(x) for x in re.findall(r"\d{4,5}", m.group(1)))
    return out


def check_claims(m, infos, problems):
    """Every 'works on build X' the store shows must be a build a complete proof holds these bytes on."""
    cur = m["releases"][-1] if m["releases"] else {"version": "a mod that is not out", "proven_on": []}
    # the page copy is checked as the store shows it, after the build (check_site): a block the build leaves out
    # (the Install block) is not a claim anyone reads
    for what, text in (("listing.tagline", m["listing"]["tagline"]), ("listing.blurb", m["listing"]["blurb"])):
        bad = sorted(claims(text) - set(cur["proven_on"]))
        if bad:
            problems.add(m["_rel"], f"{what} claims build(s) {bad} that {cur['version']} has no proof on")
    for i, r in enumerate(m["releases"]):
        info = infos.get((m["id"], i))
        if not info:
            continue
        sec = re.search(rf"^##\s+v?{re.escape(r['version'])}\b.*?(?=^##\s|\Z)", info["changelog"], flags=re.M | re.S)
        bad = sorted(claims(sec.group(0) if sec else "") - set(r["proven_on"]))
        if bad:
            problems.add(f"{m['_rel']} releases[{i}] ({r['version']})",
                         f"the zip's changelog claims build(s) {bad} that these paks have no proof on")


def read_ledger(path):
    """A source repository's proofs.tsv (magician proofs/1), as public rows: the evidence path stays private. A tenth
    column, where a row has one, is the proof's effective resource digest: public, and part of the proof's id."""
    rows = []
    with open(path, encoding="utf-8") as f:
        lines = f.readlines()
    for line in lines:
        c = line.rstrip("\r\n").split("\t")
        if line.startswith("#") or len(c) not in (9, 10) or not c[0].isdigit():
            continue
        row = {"build": int(c[0]), "date": c[1], "proof": c[2], "owner": c[3], "file": c[4].replace("\\", "/"),
               "crc32": c[5], "sha256": c[6], "evidence_sha256": c[8]}
        if len(c) == 10 and c[9]:
            row["resources"] = c[9]
        rows.append(row)
    return rows


def without_a_fingerprint(rows):
    """The (build, proof) ids of the proofs in ROWS whose evidence has no sha256 (`-`: a pass folder with no index).
    Nobody can check such a proof, so it isn't published. A row with a fingerprinted twin (two copies of a ledger
    merged) loses nothing."""
    row = lambda p: (p["build"], p["proof"], p["owner"], p["file"])
    known = {row(p) for p in rows if p["evidence_sha256"] != "-"}
    return {(p["build"], p["proof"]) for p in rows if row(p) not in known}


def public_proofs(m, ledger_rows):
    """Every row of every proof that holds one of the manifest's paks, merged with what the manifest has (a row
    stands alone, so a union is the merge), sorted. A proof the manifest had for a pak no release ships any more (an
    unpublished release recorded again with rebuilt paks) goes: check refuses it, and it proves nothing shipped."""
    bare = without_a_fingerprint(ledger_rows)
    ledger_rows = [p for p in ledger_rows if p["evidence_sha256"] != "-" and (p["build"], p["proof"]) not in bare]
    shipped = {c["sha256"] for r in m["releases"] for c in r["components"]}
    holds = lambda rows: {k for k, group in proofs_by_id(rows).items() if {p["sha256"] for p in group} & shipped}
    keep, still = holds(ledger_rows), holds(m["proofs"])
    rows = {tuple(sorted(p.items())): p for p in m["proofs"] if (p["build"], p["proof"]) in still}
    for p in ledger_rows:
        if (p["build"], p["proof"]) in keep:
            rows.setdefault(tuple(sorted(p.items())), p)
    return sorted(rows.values(), key=lambda p: (p["build"], p["proof"], p["owner"], p["file"]))


# ---------------------------------------------------------------------------------------------------- collisions

def alternative_pairs(mods, problems):
    """The pairs of mods that are alternatives: two looks for one hero, used one at a time (two Lash skins). Each
    must name the other in listing.alternatives, and both must be for the same hero; then they may share pak numbers
    and paths, because a player picks one. A one-sided or cross-hero claim is refused, so no mod can wave its way
    past the collision check alone."""
    by_id = {m["id"]: m for m in mods}
    pairs = set()
    for m in mods:
        for other in m["listing"].get("alternatives", []):
            where = m["_rel"]
            if other == m["id"]:
                problems.add(where, "listing.alternatives names the mod itself")
            elif other not in by_id:
                problems.add(where, f"listing.alternatives names {other}, which is not in the store")
            elif m["id"] not in by_id[other]["listing"].get("alternatives", []):
                problems.add(where, f"listing.alternatives names {other}, which does not name {m['id']} back")
            elif by_id[other]["listing"]["hero_id"] != m["listing"]["hero_id"]:
                problems.add(where, f"listing.alternatives names {other}, a mod for another hero")
            else:
                pairs.add(frozenset((m["id"], other)))
    return pairs


def check_collisions(mods, infos, problems):
    """No two mods may claim one pak number or ship one path: a player who has both would lose one of them. Mods
    that name each other as alternatives (alternative_pairs) are the exception: a player has one of them."""
    pairs = alternative_pairs(mods, problems)

    def clash(who):
        owners = [w.split("/")[0] for w in who]
        ids = sorted(set(owners))
        if len(ids) != len(owners):
            return True  # one mod's two components on one pak number
        return any(frozenset((a, b)) not in pairs for i, a in enumerate(ids) for b in ids[i + 1:])

    slots, paths = {}, {}
    for m in released(mods):
        i = len(m["releases"]) - 1
        r = m["releases"][i]
        if choice_problem(r):
            continue
        # Versions a player picks between are never installed together, so they may share a pak number and paths.
        for slot, name in sorted({(c["slot"], r["choice"]["id"] if "choice" in r else c["id"]) for c in r["components"]}):
            slots.setdefault(slot, []).append(f"{m['id']}/{name}")
        claimed = {f"maps/ui/hero_prefabs/{s}.vpk" for s in r["scenes"]}
        for n, x in enumerate(parts(r)):
            info = infos.get(part_key(m, i, n, x))
            if info:
                claimed |= {p.lower() for c in x["components"] if c["pak"] in info["paks"]
                            for p, _, _ in info["paks"][c["pak"]]["listing"]}
        for p in claimed:
            paths.setdefault(p, set()).add(m["id"])
    for slot, who in sorted(slots.items()):
        if len(who) > 1 and clash(who):
            problems.add("store", f"pak{slot:02d} is claimed by {', '.join(who)}")
    shared = sorted(p for p, who in paths.items() if len(who) > 1 and clash(who))
    for p in shared[:20]:
        problems.add("store", f"{p} is shipped by {', '.join(sorted(paths[p]))}")
    if len(shared) > 20:
        problems.add("store", f"... and {len(shared) - 20} more shared paths")


# ---------------------------------------------------------------------------------------------------- privacy

def withheld_terms(privacy_file=None):
    """The names of unreleased work that may never appear in this repository. They are not in it: CI reads them
    from the PRIVACY_WALL secret, a maintainer's machine from a file. Without them the wall fails closed."""
    raw = os.environ.get("PRIVACY_WALL", "")
    if privacy_file:
        raw += "\n" + read_text(privacy_file)
    terms = sorted({fold(t) for t in re.split(r"[\n,]", raw) if fold(t)})
    return terms


def fold(t):
    t = unicodedata.normalize("NFKD", t.strip().lower())
    return "".join(ch for ch in t if ch.isalnum())


def leaks(text, terms):
    """True when the text holds a term, case and accents and separators aside ("Some_Name", "some name")."""
    if not terms:
        return False
    flat = fold(text)
    return any(t in flat for t in terms)


def scan_privacy(sources, terms, problems):
    """Each source is (where, text). Only where a term is is said, never which, so a log cannot leak it."""
    for where, text in sources:
        if not leaks(text, terms):
            continue
        lines = [n + 1 for n, line in enumerate(text.splitlines()) if leaks(line, terms)]
        at = f" (line {', '.join(map(str, lines[:5]))})" if lines else ""
        problems.add(where, f"holds a withheld name{at}")


def readable(data):
    """Text as text; a binary file (an image) as its runs of printable ASCII, one per line, so letters scattered
    through compressed bytes are never read as a word."""
    if b"\0" not in data:
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            pass
    return "\n".join(m.group().decode("ascii") for m in re.finditer(rb"[ -~]{4,}", data))


def repo_sources(root=ROOT):
    r = subprocess.run(["git", "-C", root, "ls-files", "-co", "--exclude-standard", "-z"], capture_output=True)
    if r.returncode:
        die("git ls-files failed: " + r.stderr.decode(errors="replace"))
    for rel in sorted(x for x in r.stdout.decode().split("\0") if x):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            yield rel, rel + "\n" + readable(read_bytes(p))


def tree_sources(out):
    for dirpath, _, files in os.walk(out):
        for f in sorted(files):
            p = os.path.join(dirpath, f)
            rel = os.path.relpath(p, out).replace(os.sep, "/")
            if f.endswith(".zip"):
                continue  # the zips are scanned as assets
            yield f"site/{rel}", rel + "\n" + readable(read_bytes(p))


def event_sources(event_path, root=ROOT):
    """A pull request's own words: title, body, branch, labels and commit messages."""
    if not event_path or not os.path.isfile(event_path):
        return
    ev = load_json(event_path)
    pr = ev.get("pull_request")
    if pr:
        yield "pull request title", pr.get("title") or ""
        yield "pull request body", pr.get("body") or ""
        yield "pull request branch", pr.get("head", {}).get("ref") or ""
        yield "pull request labels", " ".join(l["name"] for l in pr.get("labels", []))
        base, head = pr["base"]["sha"], pr["head"]["sha"]
        r = subprocess.run(["git", "-C", root, "log", "--format=%H%n%B", f"{base}..{head}"], capture_output=True)
        if r.returncode == 0:
            yield "commit messages", r.stdout.decode("utf-8", "replace")
        else:
            yield "commit messages", "(unreadable)"
    for c in ev.get("commits", []):
        yield f"commit {c.get('id', '')[:12]}", c.get("message") or ""


# ---------------------------------------------------------------------------------------------------- Magician

def platform_key():
    if sys.platform.startswith("linux") and platform.machine() in ("x86_64", "AMD64"):
        return "linux-x64"
    if sys.platform == "win32":
        return "windows-x64"
    die(f"no pinned Magician build for {sys.platform} {platform.machine()}; pass --magician DIR")


def pinned_magician():
    """The Magician release magician.lock.json pins, downloaded once, checked against its sha256 and unpacked under
    .cache. Never main, never a newer release: changing the pin is a reviewed change to magician.lock.json."""
    lock = load_json(os.path.join(ROOT, "magician.lock.json"))
    key = platform_key()
    a = lock["assets"][key]
    home = os.path.join(CACHE, "magician", f"{lock['version']}-{key}")
    stamp = os.path.join(home, ".sha256")
    if os.path.isfile(stamp) and read_text(stamp).strip() == a["sha256"]:
        return home
    url = f"https://github.com/{lock['repo']}/releases/download/{lock['tag']}/{a['name']}"
    with http(url, timeout=300) as r:
        data = r.read()
    got = hashlib.sha256(data).hexdigest()
    if got != a["sha256"]:
        die(f"{a['name']} from {url} has sha256 {got}, not the pinned {a['sha256']}")
    shutil.rmtree(home, ignore_errors=True)
    os.makedirs(home)
    if a["name"].endswith(".zip"):
        zipfile.ZipFile(io.BytesIO(data)).extractall(home)
    else:
        with tarfile.open(fileobj=io.BytesIO(data)) as t:
            t.extractall(home, filter="data")
    exe = os.path.join(home, "magician.exe" if key.startswith("windows") else "magician")
    if not key.startswith("windows"):
        os.chmod(exe, 0o755)
    with open(stamp, "w", encoding="utf-8", newline="\n") as f:
        f.write(a["sha256"] + "\n")
    return home


def magician_exe(home):
    """The binary in a release folder, or in a checkout's release build (--magician on a development checkout)."""
    name = "magician.exe" if sys.platform == "win32" else "magician"
    for p in (os.path.join(home, name), os.path.join(home, "target", "release", name)):
        if os.path.isfile(p):
            return p
    die(f"no {name} in {home}")


# ---------------------------------------------------------------------------------------------------- build

def status_line(m):
    r = m["releases"][-1]
    p = r["proven_on"]
    s = f"Proven in game on Deadlock build{'s' if len(p) > 1 else ''} {join_and(p)}."
    if r["pending_on"]:
        q = r["pending_on"]
        s += f" The check on build{'s' if len(q) > 1 else ''} {join_and(q)} is pending."
    return s


def join_and(xs):
    xs = [str(x) for x in xs]
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + " and " + xs[-1]


def derived_inputs(spec, mods, step, work, assets):
    """The inputs Magician's `source` tool reads, written from the manifests for one step of the replay: each mod at
    its step-th release (or its last), so the release history is built oldest first and comes out the same every
    time from nothing but the manifests and the zips. A mod that is coming is an `upcoming` entry at every step:
    a card, a listing DMM shows with nothing to install, and (from the Magician release after 0.4.0, which 0.4.0
    ignores) a page of its own at the address its release takes over."""
    entries = []
    for m in released(mods):
        i = min(step, len(m["releases"]) - 1)
        r = m["releases"][i]
        L = m["listing"]
        d = os.path.join(work, m["id"], r["version"])
        os.makedirs(os.path.join(d, "package"), exist_ok=True)
        bundle = {"name": L["name"], "slug": m["id"], "author": L["author"], "hero": L["hero"], "category": "Skins",
                  "description": L["description"], "version": r["build"], "release": r["version"], "date": r["date"],
                  "game_build": r["built_for"], "nsfw": L["nsfw"], "link": L["link"], "hero_id": L["hero_id"],
                  "content_type": L["content_type"], "tags": L["tags"],
                  "mods": [{"slug": c["id"], "name": c["name"], "order": c["order"],
                            "description": L.get("component_copy", {}).get(c["id"], c["description"]),
                            "optional": c["optional"], "pak": c["pak"], "sha256": c["sha256"], "size": c["size"]}
                           for c in r["components"]],
                  **({"choice": r["choice"]} if "choice" in r else {}),
                  "scenes": [{"hero": s} for s in r["scenes"]],
                  # With pictures of its own, the listing does not show the zip's previews, so they say nothing.
                  "previews": [{"out": p, "made": L["made"].get(p)} for p in r["previews"]]}
        zips = [assets[part_key(m, i, n, x)] for n, x in enumerate(parts(r))]
        if len(zips) > 1:
            for x in parts(r):
                next(c for c in bundle["mods"] if c["slug"] == x["components"][0]["id"])["zip"] = x["asset"]["name"]
        with open(os.path.join(d, "package", "bundle.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(dump_json(bundle))
        with open(os.path.join(d, "mod.toml"), "w", encoding="utf-8", newline="\n") as f:
            f.write(f'[mod]\nslug = "{m["id"]}"\n')
        with open(os.path.join(d, "proofs.tsv"), "w", encoding="utf-8", newline="\n") as f:
            f.write("build\tdate\tproof\towner\tfile\tcrc32\tsha256\tevidence\tevidence_sha256\n")
            for p in m["proofs"]:
                f.write(f"{p['build']}\t{p['date']}\t{p['proof']}\t{p['owner']}\t{p['file']}\t{p['crc32']}\t"
                        f"{p['sha256']}\t-\t{p['evidence_sha256']}"
                        + (f"\t{p['resources']}" if "resources" in p else "") + "\n")
        page = read_text(os.path.join(m["_dir"], L["page"]))
        blurb = L["blurb"]
        if m["status"] == "early":
            note = status_line(m)
            page = re.sub(r"(</h1>)", rf"\1\n\n<p><strong>Early release.</strong> {note}</p>", page, count=1)
            blurb = f"**Early release.** {note} {blurb}"
        with open(os.path.join(d, "page.html"), "w", encoding="utf-8", newline="\n") as f:
            f.write(page)
        e = {"bundle": os.path.join(d, "package", "bundle.json"), **({"zips": zips} if len(zips) > 1 else {"zip": zips[0]}), "id": m["id"],
             "page": os.path.join(d, "page.html"), "sections": L["sections"], "preselect": L["preselect"],
             "tagline": L["tagline"], "blurb": blurb, "links": L["links"], "mod_toml": os.path.join(d, "mod.toml")}
        if not L["tagline"]:
            del e["tagline"]
        if L.get("pictures"):
            # The listing's own pictures stand in for the zip's previews: a new picture is no new release.
            e["pictures"] = [{"image": os.path.join(m["_dir"], p), "made": L["made"][p]} for p in L["pictures"]]
        if m["status"] == "early":
            e["badge"] = "early"  # a pill beside the version, from the Magician release after 0.2.0 (0.2.0 ignores it)
        entries.append(e)
    upcoming = []
    for m in mods:
        if m["releases"]:
            continue
        L, t = m["listing"], m["listing"]["teaser"]
        u = {"title": L["name"], "id": m["id"], "hero": L["hero"], "hero_id": L["hero_id"], "author": L["author"],
             "nsfw": L["nsfw"], "content_type": L["content_type"], "tags": L["tags"], "note": L["blurb"],
             "links": L["links"], "page": os.path.join(m["_dir"], L["page"]), "image": os.path.join(m["_dir"], t["image"]),
             "made": L["made"][t["image"]], "date": t["date"], "in_manager": True}
        if L["tagline"]:
            u["tagline"] = L["tagline"]
        if t.get("when"):
            u["when"] = t["when"]
        upcoming.append(u)
    src = {k: spec[k] for k in ("source_id", "name", "base_url", "authors")}
    if "description" in spec:
        src["description"] = spec["description"]
    src["mods"] = entries
    if upcoming:
        src["upcoming"] = upcoming
    src["taxonomy"] = os.path.join(ROOT, spec["taxonomy"])
    src["icon"] = os.path.join(ROOT, spec["icon"])
    src["page"] = {k: (os.path.join(ROOT, v) if k in ("css", "head", "header", "footer") else v)
                   for k, v in spec["page"].items() if k != "front"}
    try:
        front = front_block(spec)
    except ValueError as e:
        die(f"store.json: {e}")
    if front is not None:
        src["page"]["front"] = os.path.join(work, "front.html")
        with open(src["page"]["front"], "w", encoding="utf-8", newline="\n") as f:
            f.write(front)
    path = os.path.join(work, f"source-{step}.json")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_json(src))
    return path


def teaser_media(m):
    """The lead URL comes from Magician. The other pictures keep their stems, under the same teaser namespace. A moving
    picture is served as .webp (its still beside it as .jpg), a still as .jpg."""
    base = f"media/{m['id']}/teaser"
    ext = lambda p: ".webp" if p.lower().endswith(".webp") else ".jpg"
    pics = shown_pictures(m)
    return [base + ext(pics[0]), *(f"{base}-{os.path.splitext(p)[0]}{ext(p)}" for p in pics[1:])]


def say_date(page, start, end, releases, long_date, where):
    """Say what a listing's date is, in the part of PAGE from START to END: the generator prints the newest release's
    date bare, and a player can't tell whether that is when the mod came out or when it last changed."""
    i = page.find(start)
    j = page.find(end, i)
    day = long_date(releases[-1]["date"])
    bare = f" &middot; {day}"
    if i < 0 or j < 0 or page.count(bare, i, j) != 1:
        die(f"{where}: the generator's date line has changed")
    word = "updated" if len(releases) > 1 else "released"
    return page[:i] + page[i:j].replace(bare, f" &middot; {word} {day}") + page[j:]


def finish_listings(spec, mods, out, home):
    """Apply storefront presentation to the pages and catalog produced by the pinned generator."""
    module = importlib.util.spec_from_file_location("store_magician_source", os.path.join(home, "tools", "source.py"))
    source = importlib.util.module_from_spec(module)
    module.loader.exec_module(source)
    site = Path(out)
    manifest = site / source.MANIFEST
    files = set(manifest.read_text(encoding="utf-8").splitlines())
    for rel, p in theme_media():
        (site / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, site / rel)
        files.add(rel)
    shown = spec.get("_standing")
    shown = shown and {k: shown[k] for k in ("rank", "tied", "adds", "sources", "checked")}
    (site / DISTINCTION_FILE).write_text(dump_json({"standing": shown}), encoding="utf-8", newline="\n")
    files.add(DISTINCTION_FILE)
    front_path = site / "index.html"
    front = front_path.read_text(encoding="utf-8")
    for m in released(mods):
        front = say_date(front, f'<article class="card" id="{m["id"]}">', "</article>", m["releases"], source.long_date,
                         f"the front page's {m['id']}")
    front_path.write_text(front, encoding="utf-8", newline="\n")
    for m in mods:
        mid = m["id"]
        prefix = "teaser-" if m["status"] == "upcoming" else ""
        for name in m["listing"].get("archived_pictures", []):
            stem = f"media/{mid}/{prefix}{Path(name).stem}"
            if stem + ".jpg" not in files:
                rels, _, _ = served_picture(site, stem, (Path(m["_dir"]) / name).read_bytes(), source)
                files.update(rels)
        page_path = site / mid / "index.html"
        page = page_path.read_text(encoding="utf-8")
        if m["status"] != "upcoming":
            manual_tip = "Without it, download the zip: its README has the steps, by hand or by import."
            install_tip = ("The ZIP’s README covers manual install and import. When copying files by hand, "
                           "check for a VPK with the same filename first, so you don't overwrite another mod.")
            if page.count(manual_tip) != 1:
                die(f"{mid}: the generator's manual-install instructions have changed")
            page = page.replace(manual_tip, install_tip, 1)
            # The tip above has just said it.
            page = page.replace("<p>Every download is a zip you can also install by hand; its README says how.</p>", "", 1)
            # A listing with one part has nothing optional to tell it from.
            if page.count(" (always installed). ") == 1 and len(m["releases"][-1]["components"]) == 1:
                page = page.replace(" (always installed). ", ". ", 1)
            release = m["releases"][-1]
            build, version = release["built_for"], release["version"]
            # Both facts are distinct when a release was tested on other builds.
            if release["proven_on"] == [build]:
                prior = f"Version {version}, built for Deadlock build {build}. Proven in game on build {build}."
                concise = f"Version {version}. Proven in game on Deadlock build {build}."
                detail_path = site / "mods" / f"{mid}.json"
                detail = load_json(detail_path)
                body, separator, tail = detail["description"].rpartition("\n\n")
                if not separator or not tail.startswith(prior):
                    die(f"{mid}: the generator's compatibility summary has changed")
                detail["description"] = body + separator + concise + tail[len(prior):]
                detail_path.write_text(dump_json(detail), encoding="utf-8", newline="\n")
                footer = f"<p>{prior}</p>"
                if footer in page:
                    page = page.replace(footer, "", 1)
                else:
                    # Keep additional information such as an external distribution link.
                    page = page.replace(f"<p>{prior} ", "<p>", 1)
            page = say_date(page, '<header class="top">', "</header>", m["releases"], source.long_date, mid)
            page = rate(page, m, mid)
            if m["listing"].get("dress"):
                page = put_on(page, m, site, files, source)
            page = add_feedback(page, m, spec, mid)
            page_path.write_text(page, encoding="utf-8", newline="\n")
            detail_path = site / "mods" / f"{mid}.json"
            detail = load_json(detail_path)
            detail["description"] = rate_words(detail["description"], m)
            detail_path.write_text(dump_json(detail), encoding="utf-8", newline="\n")
            continue
        manual = "<p>Every download is a zip you can also install by hand; its README says how.</p>"
        page_path.write_text(page.replace(manual, "", 1), encoding="utf-8", newline="\n")
        if len(shown_pictures(m)) == 1:
            continue
        mid, listing = m["id"], m["listing"]
        pictures = shown_pictures(m)
        paths = teaser_media(m)
        made = [(listing["made"][p], False) for p in pictures]
        lead = source.gallery_html(listing["name"], ["../" + paths[0]], made[:1])
        page_path = site / mid / "index.html"
        page = page_path.read_text(encoding="utf-8")
        ld = re.search(r'<script type="application/ld\+json">\n(.*?)\n</script>', page, re.S)
        if page.count(lead) != 1 or ld is None:
            die(f"{mid}: missing the expected Magician teaser gallery or structured data")
        metadata = json.loads(ld[1])
        image_objects = metadata["@graph"][0]["image"]
        for p, rel, label in zip(pictures[1:], paths[1:], made[1:]):
            stem = rel.rsplit(".", 1)[0]
            if any(r in files or (site / r).exists() for r in (stem + ".jpg", stem + ".webp")):
                die(f"{mid}: two teaser pictures would write {rel}")
            rels, _, (width, height) = served_picture(site, stem, (Path(m["_dir"]) / p).read_bytes(), source)
            files.update(rels)
            image_objects.append({"@type": "ImageObject", "contentUrl": spec["base_url"] + rel,
                                  "width": width, "height": height, "caption": source.made_label(label),
                                  "digitalSourceType": source.made_source_type(label)})
        page = page.replace(ld[0], source.ld_script(metadata), 1)
        gallery = source.gallery_html(listing["name"], ["../" + rel for rel in paths], made)
        page_path.write_text(page.replace(lead, gallery, 1), encoding="utf-8", newline="\n")

        rel = f"mods/{mid}.json"
        detail = load_json(site / rel)
        original_provenance = source.pictures_line(made[:1]) + "\n"
        if not detail["description"].endswith(original_provenance):
            die(f"{mid}: missing the expected Magician teaser provenance")
        limit = listing["teaser"].get("dmm_count", source.DMM_PICTURES)
        detail["images"] = [source.rel_url(rel, p) for p in paths[:limit]]
        detail["description"] = (detail["description"].removesuffix(original_provenance)
                                 + source.pictures_line(made[:limit]) + "\n")
        (site / rel).write_text(dump_json(detail), encoding="utf-8", newline="\n")

    catalog_path = site / "catalog.json"
    catalog = load_json(catalog_path)
    items = catalog["items"]
    leave_site(spec, mods, site, files)
    listings = [load_json(site / "mods" / f"{item['id']}.json") for item in items]
    catalog["snapshotId"] = hashlib.sha256(json.dumps([items, listings], sort_keys=True).encode()).hexdigest()[:16]
    catalog_path.write_text(dump_json(catalog), encoding="utf-8", newline="\n")
    manifest.write_text("".join(rel + "\n" for rel in sorted(files)), encoding="utf-8", newline="\n")


def build_site(spec, mods, assets, out, home):
    """The whole served tree from the manifests, through the pinned Magician's `source` tool, replayed one release
    at a time so every earlier release is in the history and its zip can still be downloaded."""
    if os.path.exists(out):
        shutil.rmtree(out)
    os.makedirs(out)
    os.makedirs(CACHE, exist_ok=True)
    work = tempfile.mkdtemp(prefix="store-build-", dir=CACHE)
    env = dict(os.environ, MAGICIAN_PYTHON=sys.executable, MAGICIAN_HOME=home, PYTHONUTF8="1")
    steps = max((len(m["releases"]) for m in mods), default=1)
    try:
        for step in range(steps):
            spec_path = derived_inputs(spec, mods, step, work, assets)
            r = subprocess.run([magician_exe(home), "source", spec_path, "--out", out], env=env,
                               capture_output=True, text=True, encoding="utf-8")
            if r.returncode:
                die(f"magician source (step {step + 1} of {steps}) failed:\n{r.stdout}{r.stderr}")
            if step == steps - 1:
                say(r.stdout.rstrip())
        finish_listings(spec, mods, out, home)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check_coming_site(m, out, files, front, problems):
    """An upcoming mod has its ordered pictures on the website and in DMM, and offers nothing to install."""
    rel = f"mods/{m['id']}.json"
    if rel not in files:
        problems.add("site", f"{rel} is not written: DMM would not show what is coming")
        return
    listing = load_json(os.path.join(out, *rel.split("/")))
    if listing.get("availability") != "unavailable" or "release" in listing or "releaseHistoryUrl" in listing:
        problems.add("site", f"{rel} must be unavailable, with nothing to install")
    pictures = teaser_media(m)
    limit = m["listing"]["teaser"].get("dmm_count", 4)
    if listing.get("images") != ["../" + p for p in pictures[:limit]]:
        problems.add("site", f"{rel} must list the first four teaser pictures in gallery order, or the shorter configured selection")
    for p in pictures:
        if p not in files or not (Path(out) / p).is_file():
            problems.add("site", f"{p} is not served")
    page_rel = f"{m['id']}/index.html"
    if page_rel not in files or not (Path(out) / page_rel).is_file():
        problems.add("site", f"{page_rel} is not served")
    else:
        page = (Path(out) / page_rel).read_text(encoding="utf-8")
        positions = [page.find(f'href="../{p}"') for p in pictures]
        if -1 in positions or positions != sorted(positions):
            problems.add("site", f"{page_rel} does not link its teaser pictures in gallery order")
    bad = sorted(claims(listing.get("description", "")))
    if bad:
        problems.add("site", f"the {m['id']} description claims build(s) {bad}, and it has nothing out to prove")
    if html.escape(m["listing"]["name"], quote=False) not in front:
        problems.add("site", f"the front page does not show {m['id']}")


def check_site(spec, mods, out, problems, previous=None):
    """The built tree must serve what the manifests say, and everything the live store served before."""
    files = set(read_text(os.path.join(out, ".dmm-source-files")).split())
    front = read_text(os.path.join(out, "index.html"))
    for rel, p in theme_media():
        if rel not in files or not os.path.isfile(os.path.join(out, *rel.split("/"))) \
                or sha256_file(os.path.join(out, *rel.split("/"))) != sha256_file(p):
            problems.add("site", f"{rel} is not served with the bytes of {THEME_MEDIA}/{os.path.basename(p)}")
    for rel in sorted(set(re.findall(r'\bsrc="(media/theme/[^"]+)"', front))):
        if rel not in files:
            problems.add("site", f"the front page shows {rel}, which is not served")
    c = spec.get("commissions")
    if c is not None:
        header = front[front.find('<header class="top">'):front.find("</header>")]
        if f'data-status="{c["status"]}"' not in header or html.escape(c["strip"][c["status"]]) not in header:
            problems.add("site", f"the front page does not say commissions are {c['status']} under the add-source button")
    moved = off_site(spec, mods)
    lost = sorted(n for n in moved if n not in read_text(os.path.join(out, "404.html")))
    if lost:
        problems.add("site", f"404.html does not send {', '.join(lost)} on to GitHub")
    for m in mods:
        if not m["releases"]:
            check_coming_site(m, out, files, front, problems)
            continue
        page = read_text(os.path.join(out, m["id"], "index.html"))
        for r in (x for release in m["releases"] for x in parts(release)):
            name = r["asset"]["name"]
            p = os.path.join(out, "files", name)
            if name in moved:
                if os.path.exists(p) or f"files/{name}" in files:
                    problems.add("site", f"files/{name} is on the site, which has no room for it")
                if f'href="{html.escape(moved[name])}"' not in page:
                    problems.add("site", f"{m['id']}/index.html does not link {name} at its GitHub release")
            elif not os.path.isfile(p) or sha256_file(p) != r["asset"]["sha256"]:
                problems.add("site", f"files/{name} is not served with the manifest's bytes")
        for rel in dress.files(dressed(m)) if dressed(m) else []:
            p = os.path.join(out, m["id"], *rel.split("/"))
            if f"{m['id']}/{rel}" not in files or not os.path.isfile(p) \
                    or sha256_file(p) != sha256_file(os.path.join(dressed(m), *rel.split("/"))):
                problems.add("site", f"{m['id']}/{rel} is not served with the bytes of its page's folder")
        listing = load_json(os.path.join(out, "mods", f"{m['id']}.json"))
        if listing["release"]["version"] != m["releases"][-1]["version"]:
            problems.add("site", f"mods/{m['id']}.json offers {listing['release']['version']}, not the newest release")
        history = load_json(os.path.join(out, "mods", m["id"], "releases.json"))["items"]
        if sorted(h["version"] for h in history) != sorted(r["version"] for r in m["releases"]):
            problems.add("site", f"mods/{m['id']}/releases.json does not hold every release")
        r = m["listing"].get("rating")
        if r is not None and (rating.plate(r) not in page or rating.line(r) not in listing["description"]):
            problems.add("site", f"{m['id']}: its page or what DMM shows doesn't have its rating")
        cur = m["releases"][-1]
        bad = sorted(claims(listing["description"]) - set(cur["proven_on"]))
        if bad:
            problems.add("site", f"the {m['id']} description claims build(s) {bad} that {cur['version']} has no proof on")
        proven = {r["version"]: set(r["proven_on"]) for r in m["releases"]}
        for h in history:
            bad = sorted(claims(h.get("changelog") or "") - proven.get(h["version"], set()))
            if bad:
                problems.add("site", f"{m['id']} {h['version']}'s release notes claim build(s) {bad} without a proof")
    if previous:
        try:
            with http(previous.rstrip("/") + "/.dmm-source-files") as r:
                before = set(r.read().decode().split())
        except (urllib.error.URLError, OSError) as e:
            problems.add("site", f"could not read what the live store serves ({e})")
            return
        # Teaser pictures go when their mod comes out: the release's pictures take their place. An earlier release's zip
        # goes when the site has no room for it, and its address forwards to GitHub. What a mod's own page brings
        # changes with that page.
        out_now = {m["id"] for m in released(mods)}
        gone = lambda rel: rel.removeprefix("files/") in moved or (re.fullmatch(r"media/[a-z0-9-]+/teaser(?:-[a-z0-9][a-z0-9._-]*)?\.(?:jpg|webp)", rel)
                            and rel.split("/")[1] in out_now) \
            or (rel.partition("/")[0] in out_now and not rel.endswith("/index.html"))
        for rel in sorted(before - files):
            if not gone(rel):
                problems.add("site", f"{rel} is served now and would disappear")


# ---------------------------------------------------------------------------------------------------- commands

def parse(args, flags, switches=()):
    out = {k: None for k in flags}
    out.update({k: False for k in switches})
    i = 0
    while i < len(args):
        a = args[i]
        if a in flags and i + 1 < len(args):
            out[a] = args[i + 1]
            i += 2
        elif a in switches:
            out[a] = True
            i += 1
        else:
            die(f"unknown or incomplete option {a!r}\n" + __doc__, 2)
    return out


def gather(spec, mods, o, problems, need_zips):
    """Each release's zip, read; GitHub's record of each asset checked when online."""
    token = None if o.get("--offline") else github_token()
    states, infos, assets = {}, {}, {}
    for m in mods:
        for i, release in enumerate(m["releases"]):
            where = f"{m['_rel']} releases[{i}] ({release['version']})"
            if choice_problem(release):
                continue  # check_conventions says so
            names = [x["asset"]["name"] for x in parts(release)]
            for n, r in enumerate(parts(release)):
                key = part_key(m, i, n, r)
                if not o.get("--offline"):
                    try:
                        state, rel = release_state(spec["repo"], r["asset"]["tag"], token, states)
                        check_asset_record(r, state, rel, problems, where, o.get("--allow-draft"), names)
                    except urllib.error.URLError as e:
                        problems.add(where, f"could not read the release from GitHub ({e})")
                if not need_zips and not os.path.isfile(cached_asset(r)):
                    continue
                try:
                    path, _ = fetch_asset(spec, r, False if o.get("--offline") else token, states, o.get("--assets"),
                                          o.get("--allow-draft"))
                except (RuntimeError, urllib.error.URLError, OSError) as e:
                    problems.add(where, str(e))
                    continue
                assets[key] = path
                try:
                    infos[key] = read_zip(path)
                except (ValueError, KeyError, zipfile.BadZipFile) as e:
                    problems.add(where, f"{r['asset']['name']}: {e}")
                    continue
                # Players read the words of the zip they get, and the store shows the default's: they are one release's.
                first = infos.get((m["id"], i))
                if n and first and (infos[key]["changelog"], infos[key]["text"].get("README.md")) != (first["changelog"], first["text"].get("README.md")):
                    problems.add(where, f"{r['asset']['name']}: its README or CHANGELOG differs from {names[0]}'s")
    return infos, assets


def cmd_check(args):
    o = parse(args, ["--site", "--assets", "--baseline", "--event", "--privacy-file", "--magician", "--previous"],
              ["--offline", "--allow-draft", "--no-build"])
    problems = Problems()
    spec = store_spec()
    if not o["--no-build"]:
        spec = dict(spec, _standing=directory_standing(spec, o.get("--offline")),
                    _history=additions_history(spec, o.get("--offline")))
    mods = load_manifests(problems)
    ids = [m["id"] for m in mods]
    say(f"manifests: {len(mods)} ({', '.join(ids)})")
    check_store(spec, mods, problems)
    for m in mods:
        check_conventions(spec, m, problems)
        check_proofs(m, problems)
    baseline = read_baseline(o["--baseline"]) if o["--baseline"] else None
    infos, assets = gather(spec, mods, o, problems, need_zips=True)
    for m in mods:
        for i, r in enumerate(m["releases"]):
            for n, x in enumerate([] if choice_problem(r) else parts(r)):
                if part_key(m, i, n, x) in infos:
                    check_release_zip(m, i, infos[part_key(m, i, n, x)], problems, baseline, x)
        check_claims(m, infos, problems)
        check_rating(m, infos, problems)
    check_collisions(mods, infos, problems)
    say(f"releases: {sum(len(m['releases']) for m in mods)}, zips read: {len(infos)}"
        + (f", checked against Valve's build {baseline[0]}" if baseline else ""))

    terms = withheld_terms(o["--privacy-file"])
    if not terms:
        problems.add("privacy wall", "no withheld names given (the PRIVACY_WALL secret or --privacy-file): "
                                     "the wall fails closed")
    sources = list(repo_sources()) + list(event_sources(o["--event"]))
    for info in infos.values():
        sources += [(f"asset {info['top']}.zip: {rel}", rel + "\n" + (text or ""))
                    for rel, text in info["text"].items()]
        sources.append((f"asset {info['top']}.zip: file names", info["top"] + "\n" + "\n".join(info["names"])))
    scan_privacy(sources, terms, problems)

    if not o["--no-build"] and not problems and len(assets) == sum(len(parts(r)) for m in mods for r in m["releases"]):
        out = os.path.abspath(o["--site"] or os.path.join(CACHE, "site"))
        home = o["--magician"] or pinned_magician()
        build_site(spec, mods, assets, out, home)
        check_site(spec, mods, out, problems, o["--previous"])
        scan_privacy(tree_sources(out), terms, problems)
        say(f"site: {out}")
    elif not o["--no-build"] and problems:
        say("site: not built (fix the problems first)")
    report(problems)


def report(problems):
    if problems:
        for p in problems.items:
            say("FAIL " + p)
        say(f"{len(problems.items)} problem(s)")
        sys.exit(1)
    say("ok")


def cmd_build(args):
    """The served tree, into --out. --base-url builds it for another address, such as a local server the mod manager
    can add as a source to try the store before it ships; every link and download then points there."""
    o = parse(args, ["--out", "--assets", "--magician", "--base-url"], ["--allow-draft", "--offline"])
    if not o["--out"]:
        die("build needs --out DIR", 2)
    problems = Problems()
    spec = store_spec()
    if o["--base-url"]:
        if not re.fullmatch(r"https?://[^\s?#]+/", o["--base-url"]):
            die("--base-url needs an http(s) address ending in /", 2)
        spec = dict(spec, base_url=o["--base-url"])
    # Asked for the store itself, whatever address this build is for.
    spec = dict(spec, _standing=directory_standing(store_spec(), o.get("--offline")),
                _history=additions_history(spec, o.get("--offline")))
    mods = load_manifests(problems)
    check_store(spec, mods, problems)
    infos, assets = gather(spec, mods, o, problems, need_zips=True)
    if problems:
        report(problems)
    build_site(spec, mods, assets, os.path.abspath(o["--out"]), o["--magician"] or pinned_magician())
    say("ok")


def git_show(rev, rel, root=ROOT):
    r = subprocess.run(["git", "-C", root, "show", f"{rev}:{rel}"], capture_output=True)
    return r.stdout.decode("utf-8") if r.returncode == 0 else None


def routine_diff(rel, before, after):
    """What a routine change may do to one manifest: add proof rows and restate what each release is proven on,
    pending on and checked against. Anything else is a reviewed change."""
    bad = []
    try:
        a, b = json.loads(before), json.loads(after)
    except ValueError as e:
        return [f"{rel}: does not parse ({e})"]
    for k in sorted(set(a) | set(b)):
        if k in ("proofs", "releases"):
            continue
        if a.get(k) != b.get(k):
            bad.append(f"{rel}: changes {k}")
    old_rows = {json.dumps(p, sort_keys=True) for p in a.get("proofs", [])}
    new_rows = {json.dumps(p, sort_keys=True) for p in b.get("proofs", [])}
    if old_rows - new_rows:
        bad.append(f"{rel}: removes or edits {len(old_rows - new_rows)} proof row(s)")
    ra, rb = a.get("releases", []), b.get("releases", [])
    if len(ra) != len(rb):
        bad.append(f"{rel}: adds or removes a release")
    for i, (x, y) in enumerate(zip(ra, rb)):
        fixed = lambda k, v: [{f: d[f] for f in d if f not in ROUTINE_RELEASE_FIELDS} for d in v] if k == "downloads" and v else v
        for k in sorted(set(x) | set(y)):
            if k not in ROUTINE_RELEASE_FIELDS and fixed(k, x.get(k)) != fixed(k, y.get(k)):
                bad.append(f"{rel}: releases[{i}] changes {k}")
    return bad


def pr_of(event_path):
    ev = load_json(event_path)
    pr = ev.get("pull_request")
    if not pr:
        die("this event has no pull request", 2)
    return ev, pr


def cmd_guard(args):
    """A pull request labelled `routine` may only add proofs and restate compatibility in existing manifests, and
    only the bot opens one. Runs from the base branch's copy of this file, never the pull request's."""
    o = parse(args, ["--base", "--head", "--event"])
    if not o["--event"] or not o["--base"]:
        die("guard needs --base REV and --event FILE", 2)
    _, pr = pr_of(o["--event"])
    labels = {l["name"] for l in pr.get("labels", [])}
    if "routine" not in labels:
        say("not a routine pull request: nothing to guard (the merge gate wants a review)")
        return
    problems = Problems()
    bot = os.environ.get("ROUTINE_BOT", "")
    author = pr.get("user", {}).get("login", "")
    if not bot:
        problems.add("routine", "the ROUTINE_BOT repository variable is not set, so no routine PR can be trusted")
    elif author != bot:
        problems.add("routine", f"opened by {author}, not the routine bot ({bot}): routine is the bot's label")
    head = o["--head"] or pr["head"]["sha"]
    r = subprocess.run(["git", "-C", ROOT, "diff", "--name-status", "--no-renames", f"{o['--base']}...{head}"],
                       capture_output=True, text=True)
    if r.returncode:
        die("git diff failed: " + r.stderr, 2)
    changed = [line.split("\t") for line in r.stdout.splitlines() if line]
    if not changed:
        problems.add("routine", "changes nothing")
    for status, rel in changed:
        if status != "M" or not re.fullmatch(r"skins/[a-z0-9-]+/manifest\.json", rel):
            problems.add(rel, f"a routine PR may only edit existing manifests ({status})")
            continue
        for b in routine_diff(rel, git_show(o["--base"], rel) or "", git_show(head, rel) or ""):
            problems.add("routine", b)
    say(f"routine pull request #{pr.get('number')} by {author}: {len(changed)} file(s)")
    report(problems)


def cmd_gate(args):
    """The merge gate: a routine PR from the bot needs no review (the guard and the check carry it); the
    maintainer's own PR is reviewed by the maintainer merging it; anything else needs the maintainer's approval
    of its newest commit."""
    o = parse(args, ["--event"])
    if not o["--event"]:
        die("gate needs --event FILE", 2)
    ev, pr = pr_of(o["--event"])
    bot, maintainer = os.environ.get("ROUTINE_BOT", ""), os.environ.get("MAINTAINER", "")
    if not maintainer:
        die("the MAINTAINER repository variable is not set")
    author = pr["user"]["login"]
    labels = {l["name"] for l in pr.get("labels", [])}
    if "routine" in labels and bot and author == bot:
        say(f"routine PR by {bot}: no review needed (routine-guard and check must pass)")
        return
    if author == maintainer:
        say(f"opened by the maintainer ({maintainer}): merging it is the review")
        return
    repo, n, head = ev["repository"]["full_name"], pr["number"], pr["head"]["sha"]
    token = github_token()
    reviews = api(f"repos/{repo}/pulls/{n}/reviews?per_page=100", token)
    latest = {}
    for rv in reviews:
        if rv["user"]["login"] == maintainer and rv["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest = rv
    if latest.get("state") == "APPROVED" and latest.get("commit_id") == head:
        say(f"approved by {maintainer} at {head[:12]}")
        return
    die(f"needs {maintainer}'s approval of {head[:12]} (a routine PR is only the bot's, and only proofs)")


def read_verify_zips(path):
    """Read newline-delimited zip filenames to verify by full SHA-256."""
    if not path:
        return set()
    try:
        return {line.strip() for line in read_text(path).splitlines() if line.strip()}
    except OSError as e:
        die(f"could not read --verify-zips {path}: {e}", 2)


def cmd_smoke(args):
    """After a deploy: every path the store serves answers 200 without a redirect. Existing zips are checked by HEAD
    size; --full hashes every served zip, and --verify-zips hashes the named ones. Pages can take a minute to switch
    over, so it tries again."""
    import time
    o = parse(args, ["--base-url", "--tries", "--verify-zips"], switches=("--full",))
    verify_names = read_verify_zips(o["--verify-zips"])
    spec = store_spec()
    base = (o["--base-url"] or spec["base_url"]).rstrip("/") + "/"
    problems = Problems()
    mods = load_manifests(problems)
    tries = int(o["--tries"] or 1)
    want = {x["asset"]["name"]: x["asset"] for m in mods for r in m["releases"] for x in parts(r)}
    for attempt in range(tries):
        problems = Problems()
        try:
            with http(base + ".dmm-source-files") as r:
                paths = r.read().decode().split()
        except (urllib.error.URLError, OSError) as e:
            problems.add(base, f"no .dmm-source-files ({e})")
            paths = []
        for rel in paths:
            url = base + urllib.parse.quote(rel)
            try:
                if rel.startswith("files/") and rel.endswith(".zip"):
                    name = urllib.parse.unquote(rel[len("files/"):])
                    if o["--full"] or name in verify_names:
                        with http(url, timeout=300, follow=False) as r:
                            h = hashlib.sha256()
                            size = 0
                            for b in iter(lambda: r.read(1 << 20), b""):
                                h.update(b)
                                size += len(b)
                            if name in want and (size != want[name]["size"] or h.hexdigest() != want[name]["sha256"]):
                                problems.add(url, "is not the manifest's bytes")
                            say(f"200 {rel} sha256 {h.hexdigest()[:16]}")
                    else:
                        with http(url, timeout=60, follow=False, method="HEAD") as r:
                            raw_len = r.headers.get("Content-Length")
                            try:
                                got_len = int(raw_len) if raw_len is not None else None
                            except ValueError:
                                got_len = None
                            if name in want and got_len != want[name]["size"]:
                                problems.add(url, f"size {raw_len!r} does not match manifest {want[name]['size']}")
                            say(f"200 {rel} head {raw_len or '?'}")
                else:
                    with http(url, timeout=300, follow=False) as r:
                        r.read()
                        say(f"200 {rel}")
            except urllib.error.HTTPError as e:
                problems.add(url, f"answers {e.code}")
            except (urllib.error.URLError, OSError) as e:
                problems.add(url, str(e))
        missing = sorted(on_site(mods) - {urllib.parse.unquote(p[len("files/"):]) for p in paths if p.startswith("files/")})
        for name in missing:
            problems.add(base, f"files/{name} is not served")
        if not problems or attempt == tries - 1:
            break
        say(f"{len(problems.items)} problem(s); trying again in 30 s")
        time.sleep(30)
    report(problems)


def find_manifest(mod_id):
    p = os.path.join(ROOT, "skins", mod_id, "manifest.json")
    return p if os.path.isfile(p) else None


def with_download(spec, mod, r, zip_path, info, baseline):
    """A release entry with what the store says of its zip: where it is, and the Valve check of its paks."""
    build, files = baseline
    r["asset"] = {"tag": f"{mod}-{r['version']}", "name": os.path.basename(zip_path), "url": "",
                  "size": os.path.getsize(zip_path), "sha256": sha256_file(zip_path)}
    r["asset"]["url"] = asset_url(spec, None, r)
    r["served"] = served_url(spec, r)
    r["valve_check"] = {"baseline_build": build, "files": len(listing_lines(r, info)),
                        "listing_sha256": listing_sha256(r, info), "identical": len(valve_identical(r, info, files))}
    return r


def release_of_several(spec, mod, facts, folder, baseline):
    """The release entry for a mod whose player picks one of several versions, each in a zip of its own beside the
    facts: the default's zip is the release's `asset`, as in any release, and the others are its `downloads`."""
    choice, zips = facts["choice"], {z["component"]: z for z in facts["zips"]}
    each = {}
    for c in facts["components"]:
        path = os.path.join(folder, zips[c["id"]]["name"])
        if not os.path.isfile(path) or sha256_file(path) != zips[c["id"]]["sha256"]:
            raise ValueError(f"{path} is missing, or is another zip than the facts describe: rebuild them with bundle.py --zip")
        info = read_zip(path)
        each[c["id"]] = with_download(spec, mod, release_from_facts(dict(facts, components=[c]), info), path, info, baseline)
    r = dict(each[choice["default"]], choice=choice, components=[x for c in choice["of"] for x in each[c]["components"]])
    r["downloads"] = [{"component": c, **{k: each[c][k] for k in ("asset", "served", "valve_check")}}
                      for c in choice["of"] if c != choice["default"]]
    return r


R2_ALLOWLIST = os.path.join(ROOT, "cloudflare", "files", "src", "allowed-files.json")


def write_r2_allowlist(root=None, path=None):
    """Refresh cloudflare/files/src/allowed-files.json when present so releases stay in sync with the Worker."""
    root = ROOT if root is None else root
    path = os.path.join(root, "cloudflare", "files", "src", "allowed-files.json") if path is None else path
    if not os.path.isfile(path):
        return False
    problems = Problems()
    mods = load_manifests(problems, root=root)
    if problems.items:
        return False
    allowed = {}
    for m in mods:
        for rel in m["releases"]:
            for part in parts(rel):
                a = part["asset"]
                name = a["name"]
                if any(c in name for c in ('"', "\\", "/", "\r", "\n", "\0")) or not name.endswith(".zip"):
                    raise ValueError(f"unsafe release zip filename: {name!r}")
                allowed[name] = {"key": f"files/{name}", "size": a["size"], "sha256": a["sha256"]}
    text = json.dumps(dict(sorted(allowed.items())), indent=2) + "\n"
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return True


def cmd_record(args):
    """A release entry for a zip, from the zip itself plus the valve check against a Magician baseline of the build
    (run where the baseline is). Prints it; --write appends it to the mod's manifest (or updates the entry of the
    same version). The asset is then uploaded to the release the entry names. A release of several zips (its player
    picks a version) is recorded from its facts alone, --release, with the zips beside them."""
    o = parse(args, ["--mod", "--zip", "--baseline", "--release"], ["--write"])
    if not (o["--mod"] and (o["--zip"] or o["--release"]) and o["--baseline"]):
        die("record needs --mod ID --baseline FILE and --zip FILE, or --release FILE for a release of several zips", 2)
    spec = store_spec()
    baseline = read_baseline(o["--baseline"])
    facts = load_json(o["--release"]) if o["--release"] and os.path.isfile(o["--release"]) else None
    if facts and facts.get("zips"):
        try:
            r = release_of_several(spec, o["--mod"], facts, os.path.dirname(os.path.abspath(o["--release"])), baseline)
        except (ValueError, KeyError, TypeError) as e:
            die(f"{o['--release']}: {e}")
    elif not o["--zip"]:
        die(f"{o['--release']} is not the facts of a release of several zips: give its --zip")
    else:
        info = read_zip(o["--zip"])
        if info["legacy"]:
            r = release_from_zip(info)
        else:
            side = o["--release"] or re.sub(r"\.zip$", "", o["--zip"]) + ".release.json"
            if not os.path.isfile(side):
                die(f"no release facts at {side}: Magician's bundle.py --zip writes them beside the zip (or give --release)")
            facts = load_json(side)
            if (facts.get("zip") or {}).get("sha256") != sha256_file(o["--zip"]):
                die(f"{side} describes another zip than {o['--zip']}: rebuild both with bundle.py --zip")
            try:
                r = release_from_facts(facts, info)
            except (ValueError, KeyError, TypeError) as e:
                die(f"{o['--zip']}: {e}")
        r = with_download(spec, o["--mod"], r, o["--zip"], info, baseline)
    path = find_manifest(o["--mod"])
    m = load_json(path) if path else None
    r["proven_on"] = release_proven(m["proofs"], r) if m else []
    r["pending_on"] = []
    order = ["version", "date", "build", "built_for", "components", "choice", "scenes", "previews", "asset", "served",
             "valve_check", "downloads", "proven_on", "pending_on"]
    r = {k: r[k] for k in order if k in r}
    same = sum(x["valve_check"]["identical"] for x in parts(r))
    if same:
        say(f"warning: {same} file(s) are byte-identical to Valve's on build {baseline[0]}")
    if o["--write"]:
        if not m:
            die(f"no skins/{o['--mod']}/manifest.json to write into: start it from docs/manifest.md's example")
        old = {x["version"]: n for n, x in enumerate(m["releases"])}
        if r["version"] in old:
            keep = m["releases"][old[r["version"]]]
            r["pending_on"] = keep["pending_on"]
            m["releases"][old[r["version"]]] = r
        else:
            m["releases"].append(r)
        if m["status"] == "upcoming":
            # Its first release: the mod is out, and the release's pictures take the teaser's place.
            pictures = shown_pictures(m)
            m["status"] = "released"
            m["listing"].pop("teaser", None)
            for p in pictures:
                m["listing"]["made"].pop(p, None)
                pic = os.path.join(os.path.dirname(path), p)
                if os.path.isfile(pic):
                    os.remove(pic)
            say('it was coming and is released now ("early" is the other choice). Say in listing.made how each '
                "of the release's pictures was made.")
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(dump_json(m))
        say(f"wrote {r['version']} into skins/{o['--mod']}/manifest.json")
        if write_r2_allowlist():
            say("updated cloudflare/files/src/allowed-files.json")
    else:
        sys.stdout.write(dump_json(r))


def cmd_proofs(args):
    """The public rows of a source repository's proof ledger for the mod's paks, merged into the manifest, and each
    release's proven_on restated from them (and taken out of pending_on). This is the routine change."""
    o = parse(args, ["--mod", "--ledger"], ["--write"])
    if not (o["--mod"] and o["--ledger"]):
        die("proofs needs --mod ID --ledger proofs.tsv", 2)
    path = find_manifest(o["--mod"])
    if not path:
        die(f"no skins/{o['--mod']}/manifest.json")
    m = load_json(path)
    before = dump_json(m)
    ledger = read_ledger(o["--ledger"])
    m["proofs"] = public_proofs(m, ledger)
    shipped = {c["sha256"] for r in m["releases"] for c in r["components"]}
    listed = {(p["build"], p["sha256"]) for p in m["proofs"]}
    bare = without_a_fingerprint(ledger)
    for p in ledger:
        if (p["build"], p["proof"]) in bare and p["sha256"] in shipped and (p["build"], p["sha256"]) not in listed:
            say(f"{p['file']} ({p['crc32']}) on {p['build']}: its proof has no evidence fingerprint, so it isn't used. Give the pass its index.md and prove it again")
    for r in m["releases"]:
        r["proven_on"] = release_proven(m["proofs"], r)
        r["pending_on"] = [b for b in r["pending_on"] if b not in r["proven_on"]]
    after = dump_json(m)
    if after == before:
        say("no new proofs")
        return
    for r in m["releases"]:
        say(f"{r['version']}: proven on {r['proven_on'] or 'nothing yet'}" + (f", pending {r['pending_on']}" if r["pending_on"] else ""))
    if o["--write"]:
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(after)
        say(f"wrote skins/{o['--mod']}/manifest.json")


def cmd_magician(args):
    say(pinned_magician())


def stale_reason(shown, now):
    """Why the front page's distinction no longer reads true (None when it does): SHOWN is what the page was built from
    (distinction.json's standing, None when it was built without one), NOW a fresh directory_standing. The line coming,
    going or changing its rank rebuilds at once; a count alone waits until the shown one is REFRESH_HOURS old."""
    if now is None:
        return None  # the directory is down: the page keeps what it shows
    was, is_now = distinction_rank(shown), distinction_rank(now)
    if was != is_now:
        return f"the line says {was or 'nothing'} and should say {is_now or 'nothing'}"
    if not is_now or shown["adds"] == now["adds"]:
        return None
    age = datetime.datetime.fromisoformat(now["checked"]) - datetime.datetime.fromisoformat(shown["checked"])
    if age >= datetime.timedelta(hours=REFRESH_HOURS):
        return f"{shown['adds']} additions shown, {now['adds']} now, counted {age.total_seconds() / 3600:.0f} h ago"
    return None


def cmd_watch(args):
    """Between builds, every half hour: does the front page's distinction still read true? Prints why not, and says
    stale=true or stale=false to GitHub's step output when it runs there, so the pipe rebuilds only when it must.
    --standing keeps what the directory said, for tools/additions.py; a directory that is down leaves no file."""
    o = parse(args, ["--base-url", "--standing"])
    spec = store_spec()
    now = directory_standing(spec)
    if o["--standing"] and now:
        Path(o["--standing"]).write_text(dump_json(now), encoding="utf-8", newline="\n")
    base = (o["--base-url"] or spec["base_url"]).rstrip("/") + "/"
    reason = None
    try:
        with http(base + DISTINCTION_FILE, timeout=20) as r:
            shown = json.load(r)["standing"]
        reason = stale_reason(shown, now)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            reason = f"the store does not serve {DISTINCTION_FILE} yet"
        else:
            say(f"could not look ({e}): a rebuild would not help")
    except (ValueError, KeyError, TypeError) as e:
        reason = f"the served {DISTINCTION_FILE} does not read ({e})"
    except OSError as e:
        say(f"could not look ({e}): a rebuild would not help")
    say(f"stale: {reason}" if reason else "fresh: the front page still reads true")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write(f"stale={'true' if reason else 'false'}\n")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    cmds = {"check": cmd_check, "build": cmd_build, "guard": cmd_guard, "gate": cmd_gate, "smoke": cmd_smoke,
            "record": cmd_record, "proofs": cmd_proofs, "magician": cmd_magician, "watch": cmd_watch}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        die(__doc__, 2)
    cmds[sys.argv[1]](sys.argv[2:])


if __name__ == "__main__":
    main()
