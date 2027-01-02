# Store additions

How many times the store has been added in Deadlock Mod Manager. It keeps itself, from the check that already runs every half hour. The record is [additions.csv](additions.csv). The dashed stretch is before anything was counting.

![The count since the first day, and what each day added](additions.svg)

| Day | Total | New | Place | Out that day |
|---|---:|---:|---|---|
| 2 Jan 2027 | 136 | +2 | #1 of 25 |  |
| 1 Jan 2027 | 134 | +1 | #1 of 25 |  |
| 31 Dec 2026 | 133 | +1 | #1 of 23 |  |
| 30 Dec 2026 | 132 | +3 | #1 of 23 |  |
| 29 Dec 2026 | 129 | +8 | #1 of 19 | I Hate You. 1.0.0 |
| 28 Dec 2026 | 121 | +3 | #1 of 18 | Fazclair Official Light Stick 1.0.1, Lash's Ghost Gauntlet 1.0.3, Lash in nothing but grey sweatpants 1.0.7, Lööps Viscous 1.0.5, Maid Lash: N°7, Grand Service 1.0.8, Venator in nothing but grey sweatpants 1.0.2, XOXO, Witch💋 1.0.2 |
| 27 Dec 2026 | 118 | +3 | #1 of 17 |  |
| 26 Dec 2026 | 115 | +1 | #1 of 15 |  |
| 25 Dec 2026 | 114 | +2 | #1 of 14 |  |
| 24 Dec 2026 | 112 | +7 | #1 of 11 |  |
| 23 Dec 2026 | 105 | +4 | #1 of 11 | Lööps Viscous 1.0.4, Maid Lash: N°7, Grand Service 1.0.7, Venator in nothing but grey sweatpants 1.0.1 |
| 22 Dec 2026 | 101 | +11 | #1 of 10 | Fazclair Official Light Stick 1.0.0 |
| 21 Dec 2026 | 90 | +12 in 2 days | #1 of 10 |  |
| 19 Dec 2026 | 78 | +77 in 14 days | #2 of 7 |  |
| 18 Dec 2026 |  |  |  | Lash in nothing but grey sweatpants 1.0.6, Venator in nothing but grey sweatpants 1.0.0 |
| 17 Dec 2026 |  |  |  | Lash's Ghost Gauntlet 1.0.2, Lash in nothing but grey sweatpants 1.0.4, Lash in nothing but grey sweatpants 1.0.5, Maid Lash: N°7, Grand Service 1.0.6 |
| 11 Dec 2026 |  |  |  | Lash's Ghost Gauntlet 1.0.1, Lash in nothing but grey sweatpants 1.0.3, Lööps Viscous 1.0.2, Lööps Viscous 1.0.3, Maid Lash: N°7, Grand Service 1.0.4, Maid Lash: N°7, Grand Service 1.0.5, XOXO, Witch💋 1.0.1 |
| 8 Dec 2026 |  |  |  | XOXO, Witch💋 1.0.0 |
| 7 Dec 2026 |  |  |  | Lash in nothing but grey sweatpants 1.0.2 |
| 6 Dec 2026 |  |  |  | Lash in nothing but grey sweatpants 1.0.1 |
| 5 Dec 2026 | 1 | +1 in 2 days |  | Lash's Ghost Gauntlet 1.0.0, Lash in nothing but grey sweatpants 1.0.0, Lööps Viscous 1.0.1, Maid Lash: N°7, Grand Service 1.0.3 |
| 3 Dec 2026 | 0 |  |  |  |

Round numbers: 100 on 22 Dec 2026.

## The record

| Column | What it is |
|---|---|
| `time` | When the row was read, UTC. DMM's own answer can be five minutes old. |
| `since` | The look before it. The change happened between the two. |
| `additions` | Copies of DMM that have ever added the store. Each counts once, and removing the store does not take it back. |
| `rank`, `tied` | Place among the listed sources, and whether it is shared (1) or not (0). |
| `sources` | Sources listed. |
| `all_additions` | Additions of every listed source together, this one included. |
| `best_other` | The most additions any other source has. |
| `mods` | Mods DMM counts here. |
| `verified` | DMM's Verified badge: 1 or 0. |

A row is written when something moved, and once a day when nothing did, so a missing day is a day nobody looked. An empty cell was not kept at the time.
