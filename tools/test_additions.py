"""The additions record: python -m unittest discover -s tools -p "test_*.py"."""
import datetime
import json
import os
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import additions


def row(time, n, rank="1", sources="11"):
    return {"time": time, "additions": str(n), "rank": rank, "sources": sources}


class Additions(unittest.TestCase):
    ROWS = [row("2026-12-20T18:00:00Z", 80), row("2026-12-21T18:00:00Z", 90), row("2026-12-22T18:00:00Z", 95),
            row("2026-12-23T04:59:00Z", 101), row("2026-12-23T05:01:00Z", 102)]

    def test_a_row_is_kept_when_something_moved_or_the_day_turned(self):
        last = self.ROWS[-1]
        same = lambda time, **kw: dict(last, time=time, **kw)
        self.assertTrue(additions.worth_keeping([], last))
        self.assertFalse(additions.worth_keeping(self.ROWS, same("2026-12-23T20:00:00Z")))
        for moved in ({"additions": "103"}, {"rank": "1="}, {"sources": "12"}):
            self.assertTrue(additions.worth_keeping(self.ROWS, same("2026-12-23T20:00:00Z", **moved)))
        # 04:59 and 05:01 UTC are either side of midnight for the store.
        self.assertFalse(additions.worth_keeping(self.ROWS, same("2026-12-24T04:59:00Z")))
        self.assertTrue(additions.worth_keeping(self.ROWS, same("2026-12-24T05:01:00Z")))
        self.assertFalse(additions.worth_keeping(self.ROWS, same("2026-12-22T00:00:00Z", additions="500")))

    def test_a_day_counts_only_between_two_closes_that_were_seen(self):
        d = lambda n: datetime.date(2026, 12, n)
        self.assertEqual(additions.gains(self.ROWS), {d(21): 10, d(22): 11, d(23): 1})
        self.assertEqual(additions.gains([self.ROWS[0], self.ROWS[2]]), {})

    def test_the_pace_is_per_day_over_the_time_it_covers(self):
        rows = [row(f"2026-12-{d:02}T00:00:00Z", d * 10) for d in range(1, 21)]
        self.assertEqual(additions.pace(rows), (10.0, 7.0))
        self.assertEqual(additions.pace(rows[:3]), (10.0, 2.0))
        self.assertEqual(additions.pace(rows[:1]), (0.0, 0.0))
        # Off the edge by half a day: what the week began with is the row before it.
        self.assertAlmostEqual(additions.pace(rows + [row("2026-12-20T12:00:00Z", 205)])[0], (205 - 130) / 7)
        # Nobody was watching for a while: the pace does not reach back over that.
        gap = [row("2026-12-01T00:00:00Z", 0), row("2026-12-15T00:00:00Z", 78), row("2026-12-20T00:00:00Z", 108)]
        self.assertEqual(additions.pace(gap), (6.0, 5.0))

    def test_recording_twice_keeps_one_row_and_draws_it(self):
        with tempfile.TemporaryDirectory() as d:
            standing = os.path.join(d, "standing.json")
            run = lambda: additions.main(["record", "--standing", standing, "--into", d, "--mods", os.path.join(d, "none")])
            run()  # the directory was down: no file, nothing kept
            self.assertFalse(os.path.exists(os.path.join(d, "additions.csv")))
            with open(standing, "w", encoding="utf-8") as f:
                json.dump({"rank": 2, "tied": True, "adds": 7, "sources": 9, "checked": "2026-12-24T05:01:02+00:00"}, f)
            run()
            run()
            with open(os.path.join(d, "additions.csv"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "time,additions,rank,sources\n2026-12-24T05:01:02Z,7,2=,9\n")
            ET.parse(os.path.join(d, "additions.svg"))
            with open(os.path.join(d, "README.md"), encoding="utf-8") as f:
                self.assertIn("| 24 Dec 2026 | 7 |  | #2 (tied) of 9 |", f.read())


if __name__ == "__main__":
    unittest.main()
