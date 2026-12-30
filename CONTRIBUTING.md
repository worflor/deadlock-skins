# How the store works

This repository is woflo's Deadlock skin store: the pages at https://woflo.dev/deadlock-skins/ and the mod source
Deadlock Mod Manager (DMM) players add. It holds finished, released mods, and the ones announced as coming. Every pipe is below; nothing is done
by hand twice.

## The pipes

```
skins/<id>/manifest.json + page.html          one folder per mod: the only list of mods
GitHub release <id>-<version>                 the release zip, one asset (the repository holds no zips)
        |
        v
tools/store.py check   (CI on every PR and on main; Understudy before it pushes)
  schema, names, release assets and their sha256, the zips' contents, pak slots and paths, the Valve check record,
  proofs and every compatibility claim, the privacy wall, then the site and catalog built with the pinned Magician
        |
        v  main only, and only when check passed
deploy: the tree check built goes to GitHub Pages, after publish-r2 verifies R2 serves every manifest zip
        |
        v
smoke: every served path answers, new zips match their sha256, existing zips match size by HEAD (weekly audit hashes all)
```

- **The manifest** is the contract: [docs/manifest.md](docs/manifest.md). Its schema is
  [schema/mod.schema.json](schema/mod.schema.json).
- **The generator** is Magician's `source` tool, from the release pinned in [magician.lock.json](magician.lock.json)
  (version and sha256 of each platform's archive). Never `main`, never "latest". Changing the pin is a reviewed pull
  request.
- **The store's look** is `theme/`, its name and address `store.json`, DMM's taxonomy `taxonomy.json`.
- **The distinction** under the add-source button keeps itself: every build reads DMM's source directory, and the
  front page says "#1 most-added independent DMM source" only while that is true (`{distinction}` in
  `theme/commissions.html`). Off the top, or when the directory cannot be read, there is no line. The directory cannot
  be asked from a browser, so `.github/workflows/distinction.yml` compares it with the served `distinction.json` every
  half hour (`store.py watch`) and starts the store's pipe only when the line would change. Every few
  seconds a sheen swaps the place for DMM's own count, as it was at the build, and the next one swaps it back. The
  arrow under it is the count's own climb, drawn at each build from the additions record, and left out without it.
- **The additions record** is the `stats` branch: every count that watch reads, and a chart drawn from it
  (`tools/additions.py`). Nothing on it is deployed and a push to it starts no pipe.
- **The catalog's order** is store.json `catalog_order`, a list of mod ids: the front page, the catalog and DMM's
  listing show them in that order, everything out before anything coming. A mod it leaves out follows the ones it
  names, oldest first.
- **The commissions panel** under the add-source button is `theme/commissions.html` (store.json `page.front`).
  Whether commissions are open is one setting, store.json `commissions.status`: `open`, `waitlist` or `closed`. The
  panel's dot follows it, and its strip says the matching line from `commissions.strip`. Pictures and
  scripts the theme uses are in `theme/media/` and served at `media/theme/`. `portrait.webp` keeps the layers
  `portrait.js` lights in a chunk of its own, so don't re-encode or optimise it: the picture would stay and the light
  would go.
- **GitHub settings** the pipes rely on: [docs/github-settings.md](docs/github-settings.md).

## Kinds of pull request

| Kind | Who opens it | What it may touch | How it merges |
|---|---|---|---|
| **Routine** (label `routine`) | Understudy's bot only | proof rows (add only) and each release's `proven_on`, `pending_on`, `valve_check` in existing manifests | auto-merge (squash, branch deleted) when `check`, `routine-guard` and `merge-gate` pass; no reviewer |
| **Normal** | anyone with access | anything: a new release, a new mod, copy, CI, tooling | the maintainer reviews and merges |

`routine-guard` runs the base branch's copy of `tools/store.py` against the pull request, so a pull request cannot
loosen the rule it is judged by. If a routine pull request touches anything else, the guard fails, switches
auto-merge off, removes the label and asks the maintainer for review.

`merge-gate` passes a routine pull request from the bot, passes the maintainer's own pull request (merging it is the
review), and otherwise waits for the maintainer's approval of the newest commit.

## Adding a release

1. Build the zip with Magician: `magician bundle <bundle.json> --zip` (it refuses files identical to Valve's). The
   zip holds the paks, README, CHANGELOG and previews and nothing else (and, for a skin with a full hero-page scene,
   `hero-page-scene.vpk`: the scene's data, which the README's pasted block builds from), so the same file is the
   store's, DMM's and Divine Skins' upload; Magician writes `<zip>.release.json` beside it with what the zip no longer says of itself.
2. Where a Magician baseline of the current build is (`magician baseline`), record the release from the zip:

   ```
   python tools/store.py record --mod <id> --zip <the zip> --baseline <reference>/<build>/baseline.tsv --write
   python tools/store.py proofs --mod <id> --ledger <source repo>/<mod>/proofs.tsv --write
   ```

   `record` fills in every field of the release from the zip and the release facts beside it (`--release FILE`
   names them elsewhere), checking each pak in the facts against the zip byte for byte, and the Valve check from the
   baseline. It also refreshes `cloudflare/files/src/allowed-files.json` automatically (`tools/test_sync_r2.py` fails
   CI on drift). On `main`, `store.yml`'s `publish-r2` job runs before Pages deploys `catalog.json`: with
   `CLOUDFLARE_API_TOKEN` configured, it uploads any new zips to R2 (from cache or GitHub Releases, SHA-256 verified)
   and deploys the Worker automatically; without that secret, it verifies live R2 already serves every manifest zip
   and fails before Pages can advertise a missing download. From then on the manifest is the record: `check` fails a zip that holds anything but paks, README,
   CHANGELOG, previews and, for the scenes the release names, `hero-page-scene.vpk`. Zips from before (paks under `files/`, a `mod-interchange.json`) are still read as they
   were.

   A mod whose player picks one of several versions has a zip for each, all in one release and one facts file. Record it
   from the facts, with the zips beside them: `--release <the facts>` in place of `--zip`.
3. Create the GitHub release `<id>-<version>` with the zip as its only asset (or with all of its zips). Draft is fine while the pull request is
   reviewed; `check` passes only once it is published, so nothing is offered before its bytes are downloadable.
4. Open a normal pull request with the manifest change. Publish the release, let `check` go green, merge.

A new mod is the same with a new `skins/<id>/` folder: copy a manifest, set the listing, put the page copy in
`page.html`, and `record` its first release.

## Running the checks

```
python -m unittest discover -s tools -p "test_*.py"
python tools/store.py check --privacy-file <file of withheld names> --site <out dir>
```

`check` downloads the release zips into `.cache/` (once; each is verified by sha256) and the pinned Magician, and
needs Pillow (`pip install --require-hashes -r tools/requirements.txt`). `--offline --assets <dir>` checks zips from a
folder instead of GitHub; `--allow-draft` accepts a draft release when your token can see it (CI never passes it).

## The privacy wall

Only released mods, and mods woflo has announced as coming (`"upcoming"`, docs/manifest.md), ever appear here: in
files, zips, the built site, pull request titles and bodies, branch names and commit messages. `check` fails on any
name of unannounced work. Announcing a mod takes its names off the wall first. The names are not in this repository; CI reads them
from the `PRIVACY_WALL` secret, a maintainer's machine from a file (`--privacy-file`). The check says where a name is,
never which name.

## Commits

Plain messages saying what changed, one change per pull request, squash-merged.

To try the store in the mod manager before it ships, build it for a local address, serve the folder above it, and add
the source there:

```
python tools/store.py build --out <root>/deadlock-skins --base-url http://localhost:8377/deadlock-skins/
python -m http.server 8377 --bind 127.0.0.1 --directory <root>
```
