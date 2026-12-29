# The mod manifest: `deadlock-skins.mod/1`

This is the contract between the store and everything that reads or writes it: people, CI, and Understudy (the
patch-day service that re-proves the mods on each new Deadlock build). The schema is
[`schema/mod.schema.json`](../schema/mod.schema.json); `tools/store.py check` enforces it and everything below.

## A mod is a folder

```
skins/<id>/manifest.json   the manifest
skins/<id>/page.html       the store page copy (simple HTML: headings, paragraphs, lists, quotes, rules)
skins/<id>/dress/          a page made for this mod, when it has one
```

Adding a folder adds a mod. Nothing else in the repository lists the mods: the store pages, the Deadlock Mod Manager
(DMM) catalog, the feed and the sitemap are all generated from the manifests on every deploy, and none of them is
in git. A reader that wants to know what the store offers scans `skins/*/manifest.json`.

The manifest says everything about a mod that is public: its listing, every release with its download and
checksums, the result of the Valve check, and the public part of its proof ledger. Its sources live elsewhere, in the
private repository `source.repo`.

## Versioning

`schema` is `deadlock-skins.mod/1`. Unknown fields are refused, so the schema and the files can never drift apart. A
change that a `/1` reader can ignore safely (a new optional field) is still `/1` and lands with the schema change in
the same pull request. A change that alters the meaning of an existing field is `/2`. A reader refuses a schema id it
does not know rather than guessing.

## The fields

| Field | What | Who changes it |
|---|---|---|
| `schema` | `"deadlock-skins.mod/1"` | a schema change |
| `id` | The listing id, the folder's name and DMM's id for the mod. Permanent. | never |
| `status` | `"released"`; `"early"`: the store and DMM say "Early release" with what it is proven on and what is pending; or `"upcoming"`: announced, not out yet (see below) | maintainer |
| `rights` | `"cleared"` (the author reviewed what ships and publishes it) or `"unreviewed"` (a warning, not a block) | maintainer |
| `source.repo`, `source.mod_toml` | The private source repository (`owner/name`) and the path of the mod's `mod.toml` in it; its `proofs.tsv` sits beside it | maintainer |
| `listing.*` | What the store and DMM show: `name`, `author`, `hero` (display), `hero_id` and `content_type` (DMM's taxonomy ids, checked against `taxonomy.json`), `nsfw`, `description` (one line), `tags`, `link`, `tagline`, `blurb` (the card), `links` (`kind` `"same"` for the mod on another site, `"video"` for a trailer), `page` (the copy file), `sections` (README sections of the zip to append), `preselect` (optional components ticked by default), `made` (how each picture was made, see below), `rating` (what it changes, see below; a mod that is out has one), and optionally `alternatives`, `pictures`, `dress` and `teaser` (see below) | maintainer |
| `releases[]` | Oldest first; the last one is what is offered. Empty while the mod is coming | maintainer, except the three fields below |
| `releases[].proven_on` | The builds a complete proof holds every pak of this release on. Must equal what `proofs` says. | **routine** |
| `releases[].pending_on` | Builds a re-prove is waiting on. Never also in `proven_on`. | **routine** |
| `releases[].valve_check` | The Valve check, re-run against a newer build's baseline | **routine** |
| `proofs[]` | Public proof rows. Rows are only ever added. | **routine** (add only) |

A pull request labelled `routine` may change only the fields marked routine, in manifests that already exist, and
only Understudy's bot may open one. Everything else is a reviewed change.

### A release

| Field | What | Checked against |
|---|---|---|
| `version` | Public semver, e.g. `1.0.2` | recorded from the release facts beside the zip (older zips: their `mod-interchange.json`) |
| `date` | `YYYY-MM-DD` | the zip |
| `build` | Magician's internal build label, e.g. `b45` | the zip |
| `built_for` | The Deadlock build it was made against. Not a proof. | the zip |
| `components[]` | One per pak, in load order: `id`, `name`, `description`, `order`, `optional`, `pak` (its path in the zip: `pakNN_dir.vpk` at the top; in older zips `files/NNNN-<id>/pakNN_dir.vpk`), `slot` (the NN), `sha256`, `size` | the zip, byte for byte |
| `scenes` | Heroes whose full hero-page scene the zip carries as data in `hero-page-scene.vpk` (built on the player's machine by the README's pasted block) | the release facts, checked against the zip |
| `previews` | Picture files in the zip's `previews/`, in the order the store shows them | the zip |
| `asset` | The release zip as a GitHub release asset: `tag` (`<id>-<version>`), `name`, `url`, `size`, `sha256` | GitHub's record of the asset, and the downloaded bytes |
| `served` | Where players download it: `https://woflo.dev/deadlock-skins/files/<name>` | the built site |
| `valve_check` | `baseline_build`, `files`, `listing_sha256`, `identical` (see below) | the paks in the zip |
| `choice` | Only for a mod whose player picks one of several versions, a colour say: `id`, `label` (the word over the options), `of` (the components, every one of them a version) and `default` | the release facts |
| `downloads[]` | With a `choice`, the zips of the versions other than the default: `component`, `asset`, `served`, `valve_check`. The release's own three are the default's | as for the release's own |
| `proven_on`, `pending_on` | See above | `proofs` |

With a `choice` the store has one listing, and a picker on its page: the pick decides which zip the download link and the
one-click install name. DMM asks for it too when it installs from its own browser, and downloads only that zip. A player
has one version at a time, so each is proven by itself, and `proven_on` is the builds that every one of them is proven on.

### The rating

The plate at the top of a mod's page: what kind of mod it is, then nine tiles that light up the further it goes. DMM shows
the same thing as a line of words. `listing.rating` has a sentence for the whole mod (`says`) and one entry for each thing it
changes:

```json
"rating": {
  "says": "It changes what Baba shoots with. She stays Valve's.",
  "weapon": {"is": "new", "how": "A rhinestone flip phone."},
  "sounds": {"is": "altered", "how": "Phone sounds, over her own."},
  "ai": {"is": "none"}
}
```

| Tile | What it covers |
|---|---|
| `hero`, `weapon` | The model and its materials |
| `animation`, `effects`, `sounds`, `music` | What it says. `sounds` is everything heard that is neither music nor speech |
| `voice` | `altered`: the hero's own lines, changed or with something added. `new`: another voice |
| `hud` | Portraits, icons, weapon cards and the hero's name |
| `ai` | AI-generated media in the mod or its pictures: `none`, `some` or `a lot`, with `how` naming it. Always given |

The others are `altered` (Valve's, changed) or `new`, and a tile that isn't named is unchanged (name it as
`unchanged` only when it has something to say). "Weapon skin", "Full skin"
and the rest follow from the tiles. `check` reads the newest zip and fails when the rating and the files disagree, either
way round.

### A proof row

`build`, `date`, `proof` (Magician's proof id), `owner`, `file`, `crc32`, `sha256`, `evidence_sha256`: a row of the
source repository's `proofs.tsv` (`magician proofs/1`) without its evidence path, which names a folder on a private
machine, plus `resources` where the ledger row has a tenth column (the effective resource digest of what the game
mounted). A proof's id is a hash of its build and its rows: Magician's first form hashes every (owner, sha256) pair,
the mounted form it writes now hashes every (file, sha256) in mount order, a pak named only as a pak, and then
`resources`. Either way a proof that lost or changed a row no longer adds up and counts for nothing. The manifest holds every row of every proof that contains one of its
releases' paks, including rows for files that do not ship (a hero-page scene built on the player's machine).

The source ledger stays the record; the manifest's rows are its public copy, there so a public CI can check every
claim without reading a private repository. `store.py proofs --mod <id> --ledger <proofs.tsv> --write` merges new
rows in and restates `proven_on`.

### Alternatives

Two skins for one hero replace the same model, so they share paths, and both may use the same pak number. That is
not a collision a player suffers: they pick one. `listing.alternatives` says so: a list of the ids of the store's
other mods this one is used instead of. The collision check lets a pair share slots and paths only when each names
the other and both have the same `hero_id`; a one-sided or cross-hero claim is refused, so no mod can wave itself past
the check alone, and a third mod still collides with both.

### A mod that is coming

A mod can be announced before it is out: `status` `"upcoming"`, no releases and no proofs, and `listing.teaser`: its
lead `image`, the `date` it was announced, optionally `when` ("Soon", "This winter"), and optional `pictures` in
the order they follow the lead. Use JPEG or PNG files in the mod's folder, at most 1 MiB each, or a moving picture
(below). `listing.made` says
how each picture was made, and `page.html` gives the copy before release. It has no zip yet, so `sections` and
`preselect` are empty, and it claims no build.

The lead appears under "Coming" on the front page. The mod's page at `/<id>/` shows the full gallery and the
button that adds the source. DMM shows up to four pictures in the same order, with its copy and nothing to install
(DMM's `unavailable`). `record --write` makes the first release, retires the teaser and its pictures, and gives
the same page address and DMM listing to the release.

### The listing's own pictures

A released mod shows its release's previews, the pictures in its zip, unless `listing.pictures` lists pictures of its
own: files in its folder (JPEG or PNG, at most 1 MiB each, since the repository holds them, or a moving picture), shown in that order on
its page, on its card and in DMM. The zip keeps its previews for its README. A picture belongs to the listing, not
the release, so new pictures need no new release, and DMM offers no update for them.

An optional `listing.component_copy` maps component IDs to the current installation description. The release record keeps the description from its ZIP.

### A page of its own

A released mod wears the store's page unless `listing.dress` names a folder in the mod's folder with a page made for
it: a `page.html` and the styles, scripts, pictures and films that page uses. The store serves the folder at the mod's
address, so the page reaches its files by their names (`dress.css`, `media/film.mp4`), and puts `page.html` (its
`<link>`s, one `<main>`, its scripts) in the place of the usual page's middle. The head, the foot, the gallery DMM shows
and the listing itself stay as they are for every mod.

What the store knows, it still says. The page has a slot for each fact, a comment the build fills in:

| Slot | What goes there |
|---|---|
| `<!--store:crumb-->` | the way back to the store (optional) |
| `<!--store:rating-->` | the rating |
| `<!--store:meta-->` | who it is for, by whom, the version, its date and the build |
| `<!--store:pick-->` | the versions to pick from, when the release has them: radio buttons that hold each one's links and size |
| `<!--store:actions-->` | the install and download buttons, for the version picked by default |
| `<!--store:one-click-->`, `<!--store:by-hand-->` | how to install it |
| `<!--store:releases-->`, `<!--store:files-->` | the release notes, every download, and their checksums |
| `<!--store:made-->` | how the page's pictures were made, from the `data-made` each of them has |

The page's own script follows a pick: it puts the picked button's `data-install`, `data-zip` and `data-size` on the
two buttons. The store's styles are in the cascade layer `store`, so a page's styles win over them wherever they say
something, and what the page doesn't style (the foot, the release notes) looks as it does everywhere else.

`page.html` beside the manifest stays the mod's copy, which DMM shows, and the page has to have every line of it. It
loads nothing from another site. A file may be 8 MiB and the folder 32 MiB, since the repository holds them.

### The lead picture

Every mod leads with a promo render, and the leads are one set: 1920x1080, no baked-in type (the store and DMM print
the name; a meme's own caption, where the caption is the joke, is the exception), the subject in the middle of the
frame, and the same fine film grain. The middle matters: DMM cuts the first picture to the middle on its store card
(192 px tall) and behind the title on the mod's page (about 4:1); only the gallery shows it whole.
`python tools/lead.py <render> <out.jpg> [--focus X]` frames it, grains it and keeps it under the size limit.

### A moving lead

A lead can move: an animated WebP, which DMM plays on the store card, behind the title and in its source directory,
and the store's pages play too. It sells the fantasy before anyone reads a word: a slow build into one gesture (the
call to action), a hold on it, then round again. Slow and small reads as a fragrance ad; busy reads cheap, and in DMM
every card plays at once. Things with weight in them (smoke, rain, cloth) loop as a cycle, never back and forth; a
boomerang suits a camera push or a light sweep.

The hold frame is the cover: the loop opens on it, and it is the still that stands in where a picture cannot move
(link previews, and people who asked their system for less motion), which Magician serves beside the loop. It still
obeys everything above: subject in the middle band, no baked-in type. A loop made from a campaign still takes
that picture's name and place, and the still leaves the gallery.

`python tools/lead.py --frames <dir> <out.webp> [--focus X] [--fps N] [--hold FRAME:MS] [--boomerang]` makes it from
rendered frames (Blender, Source 2 Viewer or in game; one numbered run like `frame_0001.png`, all one size,
ideally 1920x1080 and cleanly denoised; a contact sheet or anything else in the folder is left out), reading `timing.json` beside them if there is one (`{"fps": 24, "hold": {"frame": 1, "ms": 1200}}`). It adds
no grain (only the still wears it: lossy WebP turns it into blotches and charges up to 15% for them), shows the hold as one frame with a long duration (free), and finds the
size by search: the widest of 1920, 1600, 1280, 1120 and 960 px (never wider than the render: an upscale costs bytes
and shows nothing more) that keeps quality 70, then the best quality that fits under DMM's 2 MiB per picture. If no width
keeps it, faint changes (a level or two of light spilling over something still) are left alone and it tries again. If that is not enough, then while much of the picture is changing at once,
what will change again within half a second is sent with less, softer if it moves, the way a camera blurs it (a small
thing moving in a still picture stays sharp); only then may it be 864 px. It makes
the WebP itself rather than through libwebp's animation encoder: the first frame whole, finer the longer it stands
(whatever never moves keeps it all loop), then each frame as one soft-edged patch of the 16 px blocks that need it, or
the whole frame where that is as cheap, measured against the picture the decoder will really be showing, so misses
cannot pile up into seams or ghosts, and whatever stands still is paid for once. A region that moves at all is
refreshed as a whole every other frame, so slow fog and light move smoothly rather than in steps. Then it decodes the
loop and compares every frame with what went in, block by block and in 4 px squares (a stale patch of light in a
smooth place shows there even when its block's average passes), and writes nothing that strays further than sending
that frame whole would. Six seconds of a
figure moving against a still set fits at 1280 (quality 80), of a glass glove turning through lit fog at 1280; where
everything moves (drifting fog, moving heads) a second costs about 450 KiB at 1280, so about four and a half seconds
fit at 1280 and six at 960; a loop that will not fit is too long or too busy, or its frames are noisy (denoise the
render).

A moving picture is a `.webp` in the mod's folder, named like any picture in `listing.pictures` or a teaser's
pictures, with its `made` like any other. The repository holds it up to 2 MiB (a still stays under 1 MiB).

### How a picture was made

Every picture the store shows carries a small badge in the store saying how it was made, so a player can tell what
the skin looks like in their own game from a staged picture of it. `listing.made` maps each picture file to one of:
`game` (In game: a screenshot, a SourceTV or replay frame), `viewer` (Source 2 Viewer), `tools` (Valve's Workshop
Tools), `sfm` (Source Filmmaker), `blender` (Blender render), `render` (another 3D renderer), `drawn` (Digitally illustrated), `ai`
(AI-generated, or changed by an AI model). Every picture the store shows must have an entry and every entry a
picture; anything else is refused. The words and the badge are Magician's (`made` on a bundle preview).

## Downloads

Each release's zip is the single asset of the GitHub release `<id>-<version>` in this repository, or its zips are the
only assets when the player [picks one of several versions](#a-release). The repository
itself holds no zips. The deploy downloads each asset, checks its sha256, and serves it from the Pages site at
`served`, beside the catalog, so DMM downloads from the one origin the source declares (`https://woflo.dev`) and
never follows a redirect to GitHub's storage host. That keeps the source's identity fixed: a DMM player's source
breaks ("Source identity or network origins changed") if its declared origins ever change.

A Pages site may be 1 GB, so it holds the newest release of every mod and, from the newest back, as many earlier ones as
fit in 800 MB (`SITE_ZIPS`). An older zip is downloaded from its GitHub release: its mod's page links it there, and
`404.html` sends its `served` address there, so a link somebody already has keeps working in a browser. DMM installs only
a listing's newest release, so it never asks for one.

## What `tools/store.py check` checks

Everything here needs no game files:

- each manifest parses and matches the schema, its folder is its id, and its names agree (tag, URLs, pak paths);
- each release's asset exists on a published GitHub release, with GitHub's size and sha256 equal to the manifest's,
  and the downloaded bytes too; every pak, preview, scene, version and build field equals what the zip says;
- no two mods claim the same pak slot, and no two ship the same file path (scene targets included), unless they are
  alternatives (below);
- the Valve check (below) was recorded for exactly these paks and found nothing;
- every proof adds up to its id, every `proven_on` equals what the proofs say, and every "proven", "tested",
  "works" or "verified" on a build in the tagline, blurb, the description the store shows, or a release's notes
  names a build a complete proof holds those bytes on ("built for build N" is not such a claim);
- a mod's own page has every slot, every line of the mod's copy and every file it uses, and is served whole;
- no withheld name appears in the repository, the release zips, the built site, or the pull request's title, body,
  branch and commit messages;
- the site and catalog build from the manifests with the pinned Magician, every release's zip is in it, and nothing
  the live store serves today would disappear.

## The Valve check, honestly

A mod must not ship a file byte-identical to Valve's at the same path. Comparing needs Valve's files, and CI has
none. So the comparison runs where a baseline of the game is: `store.py record` (or `check --baseline FILE`) reads
Magician's baseline of a build (`magician baseline`: the path, crc32 and size of every file Valve ships) and compares
every file in the release's paks against it. The result is recorded as `valve_check`: the baseline's build, how many
files were compared, a sha256 of the sorted list of (component, path, crc32, size) that was compared, and how many
matched. CI cannot redo the comparison; it recomputes the listing from the zip and refuses the release if the
recorded check was made for other bytes, or if it found anything. A newer build can make an old file identical to
Valve's new one, so the check is worth re-running on patch day; that update is routine.

Magician's bundler runs a crc check of the paks and the scene patch against the installed game when it builds a zip
(`bundle.py`, unless `--no-valve-check`), and `magician grade` blocks a release on it; the scene patch's files live
inside a map that baselines do not list, so they are covered by the bundler's check, not by `valve_check`.

## For Understudy

- **Discovering mods:** scan `skins/*/manifest.json` at a pinned commit of `main` (or read the DMM catalog, which
  is generated from them and says the same). `source.repo` and `source.mod_toml` name the source; it defaults to
  `<owner>/deadlock-<id>`, which is what both current mods use.
- **Verifying release bytes:** `releases[-1].asset` (GitHub) and `served` (the store) are the same bytes,
  `components[].sha256` the paks inside.
- **After an accepted proof:** stage the ledger patch in the source repository as now, then in a fresh checkout of
  this repository: `python3 tools/store.py proofs --mod <id> --ledger <the updated proofs.tsv> --write` (it also takes
  the build out of `pending_on`), run `python3 tools/store.py check --site <dir>` (the DMM checker
  can then run on `<dir>`), commit on a new branch, push, open a pull request labelled `routine` with no reviewers,
  and enable auto-merge (squash, delete the branch). It merges when the checks pass; the deploy follows.
- **Starting a patch day:** add the new build to each affected release's `pending_on` in the same kind of routine
  pull request, so the store says the check is pending.
- **Anything else** (a rebuilt pak, a new release, copy, a new mod): a normal pull request that requests the
  maintainer's review. The merge gate keeps it from merging without their approval.

## Example

Trimmed from `skins/maid-lash/manifest.json` (one release shown, hashes shortened here only):

```json
{
  "schema": "deadlock-skins.mod/1",
  "id": "maid-lash",
  "status": "released",
  "rights": "cleared",
  "source": {"repo": "worflor/deadlock-maid-lash", "mod_toml": "model-replacements/maid-lash/mod.toml"},
  "listing": {
    "name": "Maid Lash: N°7, Grand Service", "author": "woflo", "hero": "Lash", "hero_id": "lash",
    "content_type": "skins", "nsfw": false, "description": "Lash in a maid's outfit, with matching kit. Cosmetic only.",
    "tags": ["lash", "skin", "maid"], "link": "https://woflo.dev/deadlock-skins/",
    "tagline": "Dinner is served.", "blurb": "Lash, dressed for service: ...",
    "links": [{"label": "Trailer", "url": "https://youtu.be/N_zcC4oYzOI", "kind": "video"}],
    "page": "page.html", "sections": [], "preselect": [],
    "made": {"cover.jpg": "game", "lash-front.png": "game", "lash-back.png": "game", "lash-side.png": "game",
             "lash-apron.png": "game"}
  },
  "releases": [
    {
      "version": "1.0.2", "date": "2026-11-25", "build": "b45", "built_for": 6868,
      "components": [{"id": "maid-lash", "name": "Maid Lash: N°7, Grand Service",
                      "description": "Lash skin: outfit, cloth, VFX, HUD art, sounds and animations. Cosmetic only.",
                      "order": 0, "optional": false, "pak": "files/0000-maid-lash/pak10_dir.vpk", "slot": 10,
                      "sha256": "c19e2aca...", "size": 111233608}],
      "scenes": ["lash"],
      "previews": ["cover.jpg", "lash-front.png", "lash-back.png", "lash-side.png", "lash-apron.png"],
      "asset": {"tag": "maid-lash-1.0.2", "name": "MaidLash_N7-Grand-Service_1.0.2.zip",
                "url": "https://github.com/worflor/deadlock-skins/releases/download/maid-lash-1.0.2/MaidLash_N7-Grand-Service_1.0.2.zip",
                "size": 46193649, "sha256": "01c46154..."},
      "served": "https://woflo.dev/deadlock-skins/files/MaidLash_N7-Grand-Service_1.0.2.zip",
      "valve_check": {"baseline_build": 6871, "files": 644, "listing_sha256": "95b50142...", "identical": 0},
      "proven_on": [6868],
      "pending_on": []
    }
  ],
  "proofs": [
    {"build": 6868, "date": "2026-11-25", "proof": "d55bacaa18141589", "owner": "lash_showcase",
     "file": "maps/ui/hero_prefabs/lash.vpk", "crc32": "d287ca64", "sha256": "81f9345a...", "evidence_sha256": "..."},
    {"build": 6868, "date": "2026-11-25", "proof": "d55bacaa18141589", "owner": "maid_lash", "file": "pak10_dir.vpk",
     "crc32": "edfd3beb", "sha256": "c19e2aca...", "evidence_sha256": "..."}
  ]
}
```

The first four gallery pictures are the default DMM selection. Upcoming listings can set `listing.teaser.dmm_count` (1?4) to keep later images exclusive to the website.
