"""How the store grows in Deadlock Mod Manager: keeps every count the watcher sees, and draws it.

    python tools/additions.py record --standing FILE --into DIR [--since TIME] [--mods DIR]
    python tools/additions.py draw --into DIR [--mods DIR]

DIR is a checkout of the `stats` branch, which nothing deploys: additions.csv (the record), additions.svg and README.md
(drawn from it). `record` takes the standing `store.py watch` just read, so it asks DMM nothing of its own, and adds a
row when anything about this store or the number of sources moved (MOVES), or when it is the first look of the day.
Between two rows every look read the same. The totals beside it are as they stood at that look; they add no rows of
their own. Times are UTC in the record; days are the store's own (ZONE) on the chart. Nothing in the record can be
asked for later: DMM keeps the present only. What can be worked out from it (pace, days, places) is not stored.

The front page draws its climb from the same record (`climb`, for store.py distinction_html).

Python 3.11 or later, standard library only.
"""
import csv
import datetime
import glob
import json
import math
import os
import sys
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Toronto")
# A column added later goes at the end, and older rows read as empty there.
FIELDS = ["time", "since", "additions", "rank", "tied", "sources", "all_additions", "best_other", "mods", "verified"]
MOVES = ["additions", "rank", "tied", "sources", "mods", "verified"]
COLUMNS = """\
| `time` | When the row was read, UTC. DMM's own answer can be five minutes old. |
| `since` | The look before it. The change happened between the two. |
| `additions` | Copies of DMM that have ever added the store. Each counts once, and removing the store does not take it back. |
| `rank`, `tied` | Place among the listed sources, and whether it is shared (1) or not (0). |
| `sources` | Sources listed. |
| `all_additions` | Additions of every listed source together, this one included. |
| `best_other` | The most additions any other source has. |
| `mods` | Mods DMM counts here. |
| `verified` | DMM's Verified badge: 1 or 0. |"""
RECENT = 28  # days shown as columns
WEEK = 7
UNSEEN = datetime.timedelta(hours=36)  # a longer gap than this was not watched, and is drawn dashed
SILENT = datetime.timedelta(hours=48)
ROUND = (100, 250, 500, 1000, 2500, 5000, 10000)


def parse(lines):
    return [{k: r.get(k) or "" for k in FIELDS} for r in csv.DictReader(lines)]


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return parse(f)


def when(row):
    return datetime.datetime.fromisoformat(row["time"])


def day(row):
    return when(row).astimezone(ZONE).date()


def stamp(text):
    return datetime.datetime.fromisoformat(text).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def observed(standing, rows=(), since=""):
    """STANDING as a row. SINCE is the look before this one; never earlier than the last row, which was a look too."""
    seen = max([stamp(t) for t in (since, *(r["time"] for r in rows[-1:])) if t], default="")
    cell = lambda v: "" if v is None else str(int(v))
    return {"time": stamp(standing["checked"]), "since": seen, "additions": cell(standing["adds"]),
            "rank": cell(standing["rank"]), "tied": cell(standing["tied"]), "sources": cell(standing["sources"]),
            "all_additions": cell(standing.get("all_adds")), "best_other": cell(standing.get("best_other")),
            "mods": cell(standing.get("mods")), "verified": cell(standing.get("verified"))}


def worth_keeping(rows, new):
    """Anything moved since the last row, or a day's first look: that one tells a quiet day from a day not watched."""
    if not rows:
        return True
    last = rows[-1]
    if when(new) <= when(last):
        return False
    return any(new[k] != last[k] for k in MOVES) or day(new) != day(last)


def climb(points, width=62, height=26, pad=3, steps=15):
    """The path of the count over POINTS, [(datetime, additions)] oldest first, as (line, arrowhead): from none at the
    bottom left to the last count at the top right. It is smoothed through STEPS evenly spaced readings and never
    overshoots one (a monotone cubic); a stretch nobody watched is a straight line. None when nothing has climbed."""
    t = [p[0].timestamp() for p in points]
    v = [p[1] for p in points]
    if len(points) < 2 or t[-1] <= t[0] or v[-1] <= v[0]:
        return None

    def at(q):
        for (a, b), (c, d) in zip(zip(t, t[1:]), zip(v, v[1:])):
            if a <= q < b:
                return c + (d - c) * (q - a) / (b - a)
        return v[-1]

    dx = (width - 2 * pad) / (steps - 1)
    xy = [(pad + dx * i, height - pad - (height - 2 * pad) * at(t[0] + (t[-1] - t[0]) * i / (steps - 1)) / max(v))
          for i in range(steps)]
    rise = [(b[1] - a[1]) / dx for a, b in zip(xy, xy[1:])]
    lean = [rise[0], *(0 if a * b <= 0 else 2 * a * b / (a + b) for a, b in zip(rise, rise[1:])), rise[-1]]
    line = f"M{xy[0][0]:.1f} {xy[0][1]:.1f}"
    for a, b, m, n in zip(xy, xy[1:], lean, lean[1:]):
        line += (f"C{a[0] + dx / 3:.1f} {a[1] + m * dx / 3:.1f} {b[0] - dx / 3:.1f} {b[1] - n * dx / 3:.1f} "
                 f"{b[0]:.1f} {b[1]:.1f}")
    x, y = xy[-1]
    way = math.atan(lean[-1])
    (ax, ay), (bx, by) = [(x - 5.2 * math.cos(way + k), y - 5.2 * math.sin(way + k)) for k in (0.62, -0.62)]
    return line, f"M{ax:.1f} {ay:.1f}L{x:.1f} {y:.1f}L{bx:.1f} {by:.1f}"


def gains(rows):
    """{day: additions gained}, for each day whose own close and the day before's were both seen."""
    return {d: n for d, (n, took) in gained(rows).items() if took == 1}


def gained(rows):
    """{day: (additions, days they took)}: what each day seen added since the close before it."""
    close = sorted({day(r): int(r["additions"]) for r in rows}.items())
    return {d: (n - was, (d - before).days) for (before, was), (d, n) in zip(close, close[1:])}


def pace(rows, days=WEEK):
    """(additions a day, days covered) over the last DAYS, or over less when there was nobody watching that far back."""
    end = when(rows[-1])
    edge = end - datetime.timedelta(days=days)
    inside = next(i for i, r in enumerate(rows) if when(r) > edge)
    start, since = rows[inside], when(rows[inside])
    if inside and since - when(rows[inside - 1]) <= UNSEEN:
        start, since = rows[inside - 1], edge  # nothing moved between that row and the edge
    span = (end - since).total_seconds() / 86400
    return (int(rows[-1]["additions"]) - int(start["additions"])) / span if span else 0.0, span


def releases(mods):
    """{day: ["Name 1.0.1", ...]} from the store's manifests."""
    out = {}
    for path in sorted(glob.glob(os.path.join(mods, "*", "manifest.json"))) if mods else []:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
        name = m["listing"].get("name") or m.get("name") or m["id"]
        for r in m.get("releases", []):
            out.setdefault(datetime.date.fromisoformat(r["date"]), []).append(f"{name} {r['version']}")
    return out


def short(d):
    return f"{d.day} {d:%b}"


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def steps(low, high, want=4):
    """Round gridline values covering LOW..HIGH."""
    span = max(high - low, 1)
    size = next(s * 10 ** e for e in range(9) for s in (1, 2, 5) if span / (s * 10 ** e) <= want)
    first = low // size * size
    last = -(-high // size) * size
    return list(range(int(first), int(last) + 1, int(size)))


STYLE = """
  svg { --paper:#ffffff; --ink:#191919; --soft:#666666; --grid:#e7e7e7; --base:#c2c2c2; --mark:#6a4ce2 }
  @media (prefers-color-scheme: dark) {
    svg { --paper:#191919; --ink:#efefef; --soft:#9c9c9c; --grid:#303030; --base:#474747; --mark:#9887ef }
  }
  text { font-family: system-ui, -apple-system, "Segoe UI", sans-serif; font-size: 13px; fill: var(--soft) }
  .big { font-size: 56px; font-weight: 600; fill: var(--ink) }
  .head { font-size: 15px; font-weight: 600; fill: var(--ink) }
  .stat { font-size: 22px; font-weight: 600; fill: var(--ink) }
  .val { fill: var(--ink); font-weight: 600 }
  .tick { font-variant-numeric: tabular-nums }
  .paper { fill: var(--paper) } .grid { stroke: var(--grid) } .base { stroke: var(--base) }
  .line { fill: none; stroke: var(--mark); stroke-width: 2; stroke-linejoin: round; stroke-linecap: round }
  .unseen { stroke-width: 1.5; stroke-dasharray: 2 5; opacity: .7 }
  .mark { fill: var(--mark) } .ring { fill: var(--mark); stroke: var(--paper); stroke-width: 2 }
"""


def chart(rows):
    wide, left, right = 760, 56, 716
    now, total, today = when(rows[-1]), int(rows[-1]["additions"]), day(rows[-1])
    got = gains(rows)
    out = []
    put = out.append
    text = lambda x, y, s, cls="", at="start": put(f'<text x="{x:.1f}" y="{y:.1f}" class="{cls}" '
                                                   f'text-anchor="{at}">{esc(s)}</text>')
    rule = lambda y, cls: put(f'<line x1="{left}" x2="{right}" y1="{y:.1f}" y2="{y:.1f}" class="{cls}"/>')

    text(left, 74, f"{total:,}", "big")
    text(left, 98, "times the store has been added")
    rate, over = pace(rows)
    over = f"{over:.0f} days" if over >= 1.5 else "day"
    best = max(got, key=lambda d: (got[d], d), default=None)
    for x, value, label in ((330, f"{got[today]:+}" if today in got else "?", "today"),
                            (440, f"{rate:.1f}", f"a day, last {over}"),
                            (610, f"{got[best]:+}" if best else "?", f"best day, {short(best)}" if best else "best day")):
        text(x, 74, value, "stat")
        text(x, 98, label)

    # The whole climb.
    top, foot = 160, 350
    text(left, 138, "All time", "head")
    marks = steps(0, total)
    start, span = when(rows[0]), max((now - when(rows[0])).total_seconds(), 1)
    x_at = lambda t: left + (right - left) * (t - start).total_seconds() / span
    y_at = lambda n: foot - (foot - top) * n / marks[-1]
    for n in marks:
        rule(y_at(n), "grid" if n else "base")
        text(left - 10, y_at(n) + 4, f"{n:,}", "tick", "end")
    points = [(x_at(when(r)), y_at(int(r["additions"]))) for r in rows]
    for a, b, (x1, y1), (x2, y2) in zip(rows, rows[1:], points, points[1:]):
        unseen = " unseen" if when(b) - when(a) > UNSEEN else ""
        put(f'<line class="line{unseen}" x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}"/>')
    put(f'<circle class="ring" cx="{points[-1][0]:.1f}" cy="{points[-1][1]:.1f}" r="5"/>')
    text(left, foot + 20, short(day(rows[0])))
    text(right, foot + 20, short(today), "", "end")

    # Each day on its own.
    top, foot = 430, 550
    text(left, 408, f"New each day, last {RECENT} days", "head")
    days = [today - datetime.timedelta(days=i) for i in range(RECENT - 1, -1, -1)]
    shown = {d: got[d] for d in days if d in got}
    marks = steps(0, max([1, *shown.values()]), 3)
    y_at = lambda n: foot - (foot - top) * n / marks[-1]
    for n in marks:
        rule(y_at(n), "grid" if n else "base")
        text(left - 10, y_at(n) + 4, f"{n:,}", "tick", "end")
    slot = (right - left) / RECENT
    bar = min(24, slot - 6)
    peak = max(shown, key=lambda d: (shown[d], d), default=None)
    for i, d in enumerate(days):
        mid = left + slot * (i + 0.5)
        n = shown.get(d)
        if n and n > 0:
            y, r = y_at(n), min(4, foot - y_at(n))
            put(f'<path class="mark" d="M{mid - bar / 2:.1f},{foot} V{y + r:.1f} q0,-{r:.1f} {r:.1f},-{r:.1f} '
                f'h{bar - 2 * r:.1f} q{r:.1f},0 {r:.1f},{r:.1f} V{foot} Z"><title>{short(d)}: {n:+}</title></path>')
            if d in (peak, today):
                text(mid, y - 7, str(n), "val", "middle")
        if (RECENT - 1 - i) % 7 == 0:
            text(mid, foot + 20, short(d), "", "middle")
    high = 590
    label = f"{total} additions so far, {rate:.1f} a day over the last {over}"
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {wide} {high}" width="{wide}" height="{high}" '
            f'role="img" aria-label="{label}">\n<style>{STYLE}</style>\n'
            f'<rect class="paper" width="{wide}" height="{high}" rx="12"/>\n' + "\n".join(out) + "\n</svg>\n")


def page(rows, out_by_day):
    got = gained(rows)
    close = {day(r): r for r in rows}
    lines = ["# Store additions", "",
             "How many times the store has been added in Deadlock Mod Manager. It keeps itself, from the check that already "
             "runs every half hour. The record is [additions.csv](additions.csv). The dashed stretch is before anything "
             "was counting.", "",
             "![The count since the first day, and what each day added](additions.svg)", "",
             "| Day | Total | New | Place | Out that day |", "|---|---:|---:|---|---|"]
    for d in sorted(set(close) | {x for x in out_by_day if day(rows[0]) <= x <= day(rows[-1])}, reverse=True):
        r = close.get(d)
        place = f"#{r['rank']}{' (tied)' if r['tied'] == '1' else ''} of {r['sources']}" if r and r["rank"] else ""
        n, took = got.get(d, (None, 0))
        new = "" if n is None else f"{n:+}" + (f" in {took} days" if took > 1 else "")
        lines.append(f"| {short(d)} {d.year} | {r['additions'] if r else ''} | {new} "
                     f"| {place} | {', '.join(out_by_day.get(d, []))} |")
    reached = [(n, next((r for r in rows if int(r["additions"]) >= n), None)) for n in ROUND]
    reached = [f"{n:,} on {short(day(r))} {day(r).year}" for n, r in reached if r]
    if reached:
        lines += ["", "Round numbers: " + ", ".join(reached) + "."]
    lines += ["", "## The record", "", "| Column | What it is |", "|---|---|", *COLUMNS.splitlines(), "",
              "A row is written when something moved, and once a day when nothing did, so a missing day is a day nobody "
              "looked. An empty cell was not kept at the time."]
    return "\n".join(lines) + "\n"


def write(path, body):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(body)


def draw(folder, mods):
    rows = read(os.path.join(folder, "additions.csv"))
    write(os.path.join(folder, "additions.svg"), chart(rows))
    write(os.path.join(folder, "README.md"), page(rows, releases(mods)))


def main(argv):
    if not argv or argv[0] not in ("record", "draw") or len(argv) % 2 == 0:
        sys.exit(__doc__)
    opt = dict(zip(argv[1::2], argv[2::2]))
    folder, mods = opt["--into"], opt.get("--mods", "skins")
    if argv[0] == "draw":
        return draw(folder, mods)
    path = os.path.join(folder, "additions.csv")
    rows = read(path)
    # No file: the directory could not be read this time, and a gap says so better than a guess. Two days of that is a
    # changed answer or a store no longer listed, not a bad moment: fail for that one hour, so GitHub writes once or
    # twice about it and not all day.
    if not os.path.exists(opt["--standing"]):
        print("nothing to record")
        quiet = datetime.datetime.now(datetime.timezone.utc) - when(rows[-1]) if rows else datetime.timedelta()
        if SILENT <= quiet < SILENT + datetime.timedelta(hours=1):
            sys.exit("the directory has not been readable, or has not listed this store, for two days")
        return
    with open(opt["--standing"], encoding="utf-8") as f:
        new = observed(json.load(f), rows, opt.get("--since", ""))
    if not worth_keeping(rows, new):
        print(f"still {new['additions']}")
        return
    rows.append(new)
    write(path, "\n".join([",".join(FIELDS), *(",".join(r[k] for k in FIELDS) for r in rows)]) + "\n")
    draw(folder, mods)
    print(f"recorded {new['additions']}")


if __name__ == "__main__":
    main(sys.argv[1:])
