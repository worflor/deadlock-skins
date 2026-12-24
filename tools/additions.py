"""How the store grows in Deadlock Mod Manager: keeps every count the watcher sees, and draws it.

    python tools/additions.py record --standing FILE --into DIR [--mods DIR]
    python tools/additions.py draw --into DIR [--mods DIR]

DIR is a checkout of the `stats` branch, which nothing deploys: additions.csv (the record), additions.svg and README.md
(drawn from it). `record` takes the standing `store.py watch` just read, so it asks DMM nothing of its own, and adds a
row when the count, the rank or the number of sources moved, or when it is the first look of the day. Between two rows
nothing moved. Times are UTC in the record; days are the store's own (ZONE) on the chart.

Python 3.11 or later, standard library only.
"""
import csv
import datetime
import glob
import json
import os
import sys
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Toronto")
FIELDS = ["time", "additions", "rank", "sources"]
RECENT = 28  # days shown as columns
WEEK = 7
UNSEEN = datetime.timedelta(hours=36)  # a longer gap than this was not watched, and is drawn dashed
ROUND = (100, 250, 500, 1000, 2500, 5000, 10000)


def read(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def when(row):
    return datetime.datetime.fromisoformat(row["time"])


def day(row):
    return when(row).astimezone(ZONE).date()


def observed(standing):
    t = datetime.datetime.fromisoformat(standing["checked"]).astimezone(datetime.timezone.utc)
    rank = f"{standing['rank']}{'=' if standing['tied'] else ''}"  # 2= is a shared second place
    return {"time": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "additions": str(standing["adds"]), "rank": rank,
            "sources": str(standing["sources"])}


def worth_keeping(rows, new):
    """Anything moved since the last row, or a day's first look: that one tells a quiet day from a day not watched."""
    if not rows:
        return True
    last = rows[-1]
    if when(new) <= when(last):
        return False
    return any(new[k] != last[k] for k in FIELDS[1:]) or day(new) != day(last)


def gains(rows):
    """{day: additions gained}, for each day whose own close and the day before's were both seen."""
    close = {day(r): int(r["additions"]) for r in rows}
    return {d: n - close[d - datetime.timedelta(days=1)] for d, n in close.items()
            if d - datetime.timedelta(days=1) in close}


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
    got = gains(rows)
    close = {day(r): r for r in rows}
    lines = ["# Store additions", "",
             "How many times the store has been added in Deadlock Mod Manager. It keeps itself, from the check that already "
             "runs every half hour. The record is [additions.csv](additions.csv). The dashed stretch is before anything "
             "was counting.", "",
             "![The count since the first day, and what each day added](additions.svg)", "",
             "| Day | Total | New | Place | Out that day |", "|---|---:|---:|---|---|"]
    for d in sorted(set(close) | {x for x in out_by_day if day(rows[0]) <= x <= day(rows[-1])}, reverse=True):
        r = close.get(d)
        place = f"#{r['rank'].replace('=', ' (tied)')} of {r['sources']}" if r and r["rank"] else ""
        lines.append(f"| {short(d)} {d.year} | {r['additions'] if r else ''} | {format(got[d], '+') if d in got else ''} "
                     f"| {place} | {', '.join(out_by_day.get(d, []))} |")
    reached = [(n, next((r for r in rows if int(r["additions"]) >= n), None)) for n in ROUND]
    reached = [f"{n:,} on {short(day(r))} {day(r).year}" for n, r in reached if r]
    if reached:
        lines += ["", "Round numbers: " + ", ".join(reached) + "."]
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
    # No file: the directory could not be read this time, and a gap says so better than a guess.
    if not os.path.exists(opt["--standing"]):
        print("nothing to record")
        return
    with open(opt["--standing"], encoding="utf-8") as f:
        new = observed(json.load(f))
    path = os.path.join(folder, "additions.csv")
    rows = read(path)
    if not worth_keeping(rows, new):
        print(f"still {new['additions']}")
        return
    rows.append(new)
    write(path, "\n".join([",".join(FIELDS), *(",".join(r[k] for k in FIELDS) for r in rows)]) + "\n")
    draw(folder, mods)
    print(f"recorded {new['additions']}")


if __name__ == "__main__":
    main(sys.argv[1:])
