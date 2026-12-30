"""Tests for tools/store.py: python -m unittest discover -s tools -p "test_*.py" -v (no network, no game, no Magician)."""
import copy
import datetime
import hashlib
import http.server
import io
import json
import os
import struct
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dress  # noqa: E402
import feedback  # noqa: E402
import rating  # noqa: E402
import store  # noqa: E402

SPEC = {"repo": "someone/deadlock-skins", "base_url": "https://example.dev/skins/"}


def vpk(files):
    """A single-file VPK v2 whose files are all preload bytes: {path: bytes}."""
    by_ext = {}
    for path, data in files.items():
        folder, _, name = path.rpartition("/")
        stem, _, ext = name.rpartition(".")
        by_ext.setdefault(ext, {}).setdefault(folder or " ", []).append((stem, data))
    tree = b""
    for ext, folders in sorted(by_ext.items()):
        tree += ext.encode() + b"\0"
        for folder, names in sorted(folders.items()):
            tree += folder.encode() + b"\0"
            for stem, data in sorted(names):
                crc = __import__("zlib").crc32(data)
                tree += stem.encode() + b"\0" + struct.pack("<IHHIIH", crc, len(data), 0x7FFF, 0, 0, 0xFFFF) + data
            tree += b"\0"
        tree += b"\0"
    tree += b"\0"
    return struct.pack("<IIIIIII", 0x55AA1234, 2, len(tree), 0, 0, 0, 0) + tree


def bundle_zip(path, mod="demo", version="1.0.0", files=None, slot=10, changelog=None):
    pak = vpk(files or {"models/demo/demo.vmdl_c": b"ours", "materials/demo/a.vmat_c": b"also ours"})
    top = f"Demo_{version}"
    rel = f"files/0000-{mod}/pak{slot:02d}_dir.vpk"
    inter = {"createdAt": "2026-11-20T12:00:00Z", "mods": [{
        "name": "Demo", "order": 0, "description": "A demo skin.",
        "files": [{"name": f"pak{slot:02d}_dir.vpk", "path": rel, "sha256": hashlib.sha256(pak).hexdigest(),
                   "size": len(pak)}],
        "extensions": {"magician": {"version": "b1", "release": version, "game_build": 6868, "scenes": []}}}]}
    config = {"screenshots": ["previews/cover.jpg"], "layers": [{"name": mod, "required": True}]}
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{top}/{rel}", pak)
        z.writestr(f"{top}/mod-interchange.json", json.dumps(inter))
        z.writestr(f"{top}/mod.config.json", json.dumps(config))
        z.writestr(f"{top}/CHANGELOG.md", changelog or f"# Changelog\n\n## {version} (2026-11-20)\n\n- Tested on Deadlock build 6868.\n")
        z.writestr(f"{top}/previews/cover.jpg", b"\xff\xd8 not really a jpeg")
    return pak


def manifest_for(zip_path, mod="demo", proofs=()):
    info = store.read_zip(zip_path)
    r = store.release_from_zip(info)
    r["asset"] = {"tag": f"{mod}-{r['version']}", "name": os.path.basename(zip_path), "url": "",
                  "size": os.path.getsize(zip_path), "sha256": store.sha256_file(zip_path)}
    r["asset"]["url"] = store.asset_url(SPEC, None, r)
    r["served"] = store.served_url(SPEC, r)
    r["valve_check"] = {"baseline_build": 6871, "files": len(store.listing_lines(r, info)),
                        "listing_sha256": store.listing_sha256(r, info), "identical": 0}
    r["proven_on"] = store.proven_builds(list(proofs), [c["sha256"] for c in r["components"]])
    r["pending_on"] = []
    m = {"schema": store.SCHEMA_ID, "id": mod, "status": "released", "rights": "cleared",
         "source": {"repo": f"someone/deadlock-{mod}", "mod_toml": "mod.toml"},
         "listing": {"name": "Demo", "author": "someone", "hero": "Lash", "hero_id": "lash", "content_type": "skins",
                     "nsfw": False, "description": "A demo.", "tags": ["demo"], "link": "https://example.dev/skins/",
                     "tagline": "", "blurb": "A demo skin.", "links": [], "page": "page.html", "sections": [],
                     "preselect": [], "made": {p: "game" for p in r["previews"]},
                     "rating": {"says": "It changes Lash.", "hero": {"is": "new", "how": "A demo."}, "ai": {"is": "none"}}},
         "releases": [r], "proofs": list(proofs), "_rel": f"skins/{mod}/manifest.json"}
    return m, info


def proof_rows(build, sha, owner="demo"):
    pid = store.proof_id(build, [(owner, sha)])
    return [{"build": build, "date": "2026-11-21", "proof": pid, "owner": owner, "file": "pak10_dir.vpk",
             "crc32": "00000000", "sha256": sha, "evidence_sha256": "0" * 64}]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.zip = os.path.join(self.dir, "Demo_1.0.0.zip")
        self.pak = bundle_zip(self.zip)
        self.sha = hashlib.sha256(self.pak).hexdigest()

    def tearDown(self):
        self.tmp.cleanup()


class TheZip(Fixture):
    def test_vpk_listing_reads_paths_crcs_and_sizes(self):
        listing, _ = store.vpk_listing(io.BytesIO(vpk({"a/b/c.txt": b"xyz", "root.vmat_c": b"1234"})))
        self.assertEqual(sorted((p, s) for p, _, s in listing), [("a/b/c.txt", 3), ("root.vmat_c", 4)])

    def test_a_consistent_release_has_no_problems(self):
        m, info = manifest_for(self.zip, proofs=proof_rows(6868, self.sha))
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        store.check_proofs(m, p)
        self.assertEqual(p.items, [])
        self.assertEqual(m["releases"][0]["proven_on"], [6868])

    def test_a_pak_that_is_not_the_manifests_is_caught(self):
        m, info = manifest_for(self.zip)
        m["releases"][0]["components"][0]["sha256"] = "1" * 64
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertTrue(any("sha256" in x for x in p.items), p.items)

    def test_a_valve_check_recorded_for_other_bytes_is_caught(self):
        m, info = manifest_for(self.zip)
        m["releases"][0]["valve_check"]["listing_sha256"] = "2" * 64
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertTrue(any("valve_check was recorded for other paks" in x for x in p.items), p.items)

    def test_a_file_identical_to_valves_fails_against_the_baseline(self):
        m, info = manifest_for(self.zip)
        crc = __import__("zlib").crc32(b"ours")
        baseline = (6871, {("models/demo/demo.vmdl_c", crc, 4)})
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, baseline)
        self.assertTrue(any("byte-identical to Valve's on build 6871" in x for x in p.items), p.items)
        m["releases"][0]["valve_check"]["identical"] = 1
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertTrue(any("cannot ship" in x for x in p.items), p.items)

    def test_the_baseline_format_is_magicians(self):
        b = os.path.join(self.dir, "baseline.tsv")
        open(b, "w").write("# magician baseline build=6871 files=1\nmodels/x.vmdl_c\t0000beef\t12\n")
        self.assertEqual(store.read_baseline(b), (6871, {("models/x.vmdl_c", 0xBEEF, 12)}))


class TheSchema(Fixture):
    def setUp(self):
        super().setUp()
        self.schema = json.load(open(os.path.join(store.ROOT, "schema", "mod.schema.json"), encoding="utf-8"))
        m, _ = manifest_for(self.zip)
        del m["_rel"]
        self.m = m

    def test_a_manifest_from_a_zip_is_valid(self):
        self.assertEqual(store.validate(self.m, self.schema, self.schema), [])

    def test_unknown_fields_and_a_wrong_schema_are_refused(self):
        m = copy.deepcopy(self.m)
        m["schema"] = "deadlock-skins.mod/2"
        m["listing"]["colour"] = "red"
        errors = store.validate(m, self.schema, self.schema)
        self.assertTrue(any("schema" in e for e in errors) and any("unknown field colour" in e for e in errors), errors)

    def test_the_repos_own_manifests_are_valid(self):
        p = store.Problems()
        mods = store.load_manifests(p)
        self.assertEqual(p.items, [])
        self.assertTrue(mods)

    def test_the_validator_refuses_keywords_it_does_not_check(self):
        with self.assertRaises(ValueError):
            store.validate(1, {"type": "integer", "multipleOf": 2}, {})

    def test_conventions_tie_tag_url_and_served_together(self):
        m = copy.deepcopy(self.m)
        m["_rel"], m["_dir"] = "skins/demo/manifest.json", self.dir
        open(os.path.join(self.dir, "page.html"), "w").write("<h1>Demo</h1>")
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        self.assertEqual(p.items, [])
        m["releases"][0]["asset"]["tag"] = "demo-v1"
        m["releases"][0]["served"] = "https://elsewhere.dev/x.zip"
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        self.assertEqual(len(p.items), 3, p.items)

    def test_every_picture_says_how_it_was_made_from_a_closed_list(self):
        m = copy.deepcopy(self.m)
        m["releases"][0]["previews"] = ["cover.jpg", "shot.png"]
        m["listing"]["made"] = {"cover.jpg": "blender", "shot.png": "game"}
        self.assertEqual(store.validate(m, self.schema, self.schema), [])
        m["listing"]["made"]["shot.png"] = "photoshop"
        self.assertTrue(any("made.shot.png" in e for e in store.validate(m, self.schema, self.schema)))
        m["_rel"], m["_dir"] = "skins/demo/manifest.json", self.dir
        open(os.path.join(self.dir, "page.html"), "w").write("<h1>Demo</h1>")
        m["listing"]["made"] = {"cover.jpg": "blender", "old.png": "game"}
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        said = " ".join(map(str, p.items))
        self.assertIn("does not say how shot.png was made", said)
        self.assertIn("names old.png, which the store does not show", said)

    def test_the_site_gets_how_each_picture_was_made(self):
        m = copy.deepcopy(self.m)
        m["_dir"], m["releases"][0]["previews"] = self.dir, ["cover.jpg"]
        m["listing"]["made"] = {"cover.jpg": "blender"}
        open(os.path.join(self.dir, "page.html"), "w").write("<h1>Demo</h1>")
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png", page={})
        work = os.path.join(self.dir, "work")
        path = store.derived_inputs(spec, [m], 0, work, {("demo", 0): self.zip})
        src = json.load(open(path, encoding="utf-8"))
        bundle = json.load(open(src["mods"][0]["bundle"], encoding="utf-8"))
        self.assertEqual(bundle["previews"], [{"out": "cover.jpg", "made": "blender"}])


def plain_zip(path, version="1.0.0", slot=10, extra=None):
    """A release zip as Magician's bundle.py writes it now, and the release facts it writes beside it: the pak at the
    top, the readme, the changelog and a preview; nothing that says what the zip holds."""
    pak = vpk({"models/demo/demo.vmdl_c": b"ours", "materials/demo/a.vmat_c": b"also ours"})
    top = f"Demo_{version}"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{top}/pak{slot:02d}_dir.vpk", pak)
        z.writestr(f"{top}/README.md", "# Demo\n\nCopy pak10_dir.vpk into addons.\n")
        z.writestr(f"{top}/CHANGELOG.md", f"# Changelog\n\n## {version} (build 6909)\n\n- First.\n")
        z.writestr(f"{top}/previews/cover.jpg", b"\xff\xd8 not really a jpeg")
        for rel, data in (extra or {}).items():
            z.writestr(f"{top}/{rel}", data)
    facts = {"format": "magician-release", "version": 1, "release": version, "build": "6909.1", "date": "2026-12-11",
             "game_build": 6909, "previews": ["cover.jpg"],
             "components": [{"id": "demo", "name": "Demo", "description": "A demo skin.", "order": 0, "optional": False,
                             "pak": f"pak{slot:02d}_dir.vpk", "sha256": hashlib.sha256(pak).hexdigest(), "size": len(pak)}],
             "zip": {"name": os.path.basename(path), "sha256": store.sha256_file(path), "size": os.path.getsize(path)}}
    return pak, facts


class ThePlainZip(unittest.TestCase):
    """One zip per release, the same for the store, DMM and Divine Skins: it says nothing of itself, so the manifest,
    recorded from the facts bundle.py writes beside it, is what it is checked against."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        self.zip = os.path.join(self.dir, "Demo_1.0.0.zip")
        self.pak, self.facts = plain_zip(self.zip)

    def tearDown(self):
        self.tmp.cleanup()

    def manifest(self):
        """A manifest whose one release is recorded from the plain zip and its facts, as `store.py record` does."""
        info = store.read_zip(self.zip)
        r = store.release_from_facts(self.facts, info)
        r["asset"] = {"tag": f"demo-{r['version']}", "name": os.path.basename(self.zip), "url": "",
                      "size": os.path.getsize(self.zip), "sha256": store.sha256_file(self.zip)}
        r["asset"]["url"] = store.asset_url(SPEC, None, r)
        r["served"] = store.served_url(SPEC, r)
        r["valve_check"] = {"baseline_build": 6909, "files": len(store.listing_lines(r, info)),
                            "listing_sha256": store.listing_sha256(r, info), "identical": 0}
        r["proven_on"], r["pending_on"] = [], []
        legacy = os.path.join(self.dir, "legacy.zip")
        bundle_zip(legacy)
        m, _ = manifest_for(legacy)
        m["releases"] = [r]
        m["listing"]["made"] = {"cover.jpg": "game"}
        return m, info

    def test_it_records_from_the_facts_beside_it_and_checks_clean(self):
        m, info = self.manifest()
        self.assertFalse(info["legacy"])
        r = m["releases"][0]
        self.assertEqual((r["version"], r["build"], r["built_for"], r["scenes"]), ("1.0.0", "6909.1", 6909, []))
        self.assertEqual([(c["pak"], c["slot"]) for c in r["components"]], [("pak10_dir.vpk", 10)])
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertEqual(p.items, [])
        with open(os.path.join(store.ROOT, "schema", "mod.schema.json"), encoding="utf-8") as f:
            schema = json.load(f)
        m2 = copy.deepcopy(m)
        del m2["_rel"]
        self.assertEqual(store.validate(m2, schema, schema), [])
        m["_dir"] = self.dir
        with open(os.path.join(self.dir, "page.html"), "w") as f:
            f.write("<h1>Demo</h1>")
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        self.assertEqual(p.items, [], "a pak at the top of the zip is the plain layout")

    def test_anything_divine_or_a_mod_manager_would_refuse_fails(self):
        m, _ = self.manifest()
        for rel in ("mod.config.json", "SHA256SUMS.txt", "install-scene.cmd", "scene/lash/scene-patch.txt", "tools/magician.exe"):
            _, facts = plain_zip(self.zip, extra={rel: b"x"})
            info = store.read_zip(self.zip)
            self.assertFalse(info["legacy"], rel)
            with self.assertRaises(ValueError, msg=rel):
                store.release_from_facts(facts, info)
            p = store.Problems()
            store.check_release_zip(m, 0, info, p, None)
            self.assertTrue(any(rel in x and "paks, README, CHANGELOG and previews only" in x for x in p.items), (rel, p.items))

    def test_a_full_scenes_data_rides_as_a_vpk_the_facts_and_manifest_name(self):
        data = vpk({"scene/maps/ui/hero_prefabs/lash/entities/default_ents.vents_c": b"lights",
                    "scene/maps/ui/hero_prefabs/lash/showcase/m.vmdl_c": b"model"})
        _, facts = plain_zip(self.zip, extra={"hero-page-scene.vpk": data})
        facts["scenes"] = [{"hero": "lash", "sha256": "4" * 64}]
        facts["scene_data"] = "hero-page-scene.vpk"
        self.facts = facts
        m, info = self.manifest()
        self.assertEqual((info["scenes"], m["releases"][0]["scenes"]), (["lash"], ["lash"]))
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertEqual(p.items, [])
        self.assertEqual(m["releases"][0]["proven_on"], [])
        no = copy.deepcopy(facts)
        no["scenes"] = []
        with self.assertRaises(ValueError, msg="data for a scene the facts do not name"):
            store.release_from_facts(no, info)
        m["releases"][0]["scenes"] = ["bebop"]
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertTrue(any("hero-page-scene.vpk holds ['lash']" in x for x in p.items), p.items)
        stray = vpk({"scene/maps/ui/hero_prefabs/lash/a.vmdl_c": b"a", "models/demo/x.vmdl_c": b"x"})
        plain_zip(self.zip, extra={"hero-page-scene.vpk": stray})
        info = store.read_zip(self.zip)
        m["releases"][0]["scenes"] = ["lash"]
        p = store.Problems()
        store.check_release_zip(m, 0, info, p, None)
        self.assertTrue(any("models/demo/x.vmdl_c" in x for x in p.items), p.items)

    def test_facts_for_other_paks_are_refused(self):
        info = store.read_zip(self.zip)
        bad = copy.deepcopy(self.facts)
        bad["components"][0]["sha256"] = "1" * 64
        with self.assertRaises(ValueError):
            store.release_from_facts(bad, info)
        bad = copy.deepcopy(self.facts)
        bad["components"][0]["pak"] = "files/0000-demo/pak10_dir.vpk"
        with self.assertRaises(ValueError):
            store.release_from_facts(bad, info)
        with self.assertRaises(ValueError):
            store.release_from_facts({"mods": []}, info)

    def test_the_source_tool_gets_each_components_pak(self):
        m, _ = self.manifest()
        m["_dir"] = self.dir
        with open(os.path.join(self.dir, "page.html"), "w") as f:
            f.write("<h1>Demo</h1>")
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png", page={})
        path = store.derived_inputs(spec, [m], 0, os.path.join(self.dir, "work"), {("demo", 0): self.zip})
        with open(path, encoding="utf-8") as f:
            src = json.load(f)
        with open(src["mods"][0]["bundle"], encoding="utf-8") as f:
            bundle = json.load(f)
        c = m["releases"][0]["components"][0]
        self.assertEqual({k: bundle["mods"][0][k] for k in ("pak", "sha256", "size")},
                         {"pak": "pak10_dir.vpk", "sha256": c["sha256"], "size": c["size"]})


class SeveralZips(unittest.TestCase):
    """A mod whose player picks one of several versions is one listing: its release holds a zip for each, the default's
    where any release has its zip, and each is held to all that a release's one zip is."""
    COLOURS = ("red", "green", "blue")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = self.tmp.name
        components, zips = [], []
        for n, colour in enumerate(self.COLOURS):
            path = os.path.join(self.dir, f"Demo_1.0.0_{colour}.zip")
            pak = self.zip(path, colour)
            components.append({"id": colour, "name": colour.title(), "description": f"In {colour}.", "order": n, "optional": False,
                               "pak": "pak10_dir.vpk", "sha256": hashlib.sha256(pak).hexdigest(), "size": len(pak)})
            zips.append({"component": colour, "name": os.path.basename(path), "sha256": store.sha256_file(path),
                         "size": os.path.getsize(path)})
        self.facts = {"format": "magician-release", "version": 1, "release": "1.0.0", "build": "6965.1", "date": "2026-12-29",
                      "game_build": 6965, "previews": ["cover.jpg"], "components": components, "zips": zips,
                      "choice": {"id": "colour", "label": "Colour", "of": list(self.COLOURS), "default": "green"}}
        legacy = os.path.join(self.dir, "legacy.zip")
        bundle_zip(legacy)
        self.m, _ = manifest_for(legacy)
        r = store.release_of_several(SPEC, "demo", self.facts, self.dir, (6965, set()))
        r["proven_on"], r["pending_on"] = [], []
        self.m.update(releases=[r], _dir=self.dir)
        self.m["listing"]["made"] = {"cover.jpg": "game"}
        with open(os.path.join(self.dir, "page.html"), "w") as f:
            f.write("<h1>Demo</h1>")

    def tearDown(self):
        self.tmp.cleanup()

    def zip(self, path, colour, changelog="- First."):
        pak = vpk({"models/demo/demo.vmdl_c": b"ours", "materials/demo/a.vmat_c": colour.encode()})
        top = os.path.basename(path)[:-4]
        with zipfile.ZipFile(path, "w") as z:
            for rel, data in (("pak10_dir.vpk", pak), ("README.md", "# Demo\n"), ("previews/cover.jpg", b"\xff\xd8"),
                              ("CHANGELOG.md", f"# Changelog\n\n## 1.0.0 (build 6965)\n\n{changelog}\n")):
                z.writestr(f"{top}/{rel}", data)
        return pak

    def check(self, m=None):
        """What check finds wrong with the manifest and the three zips, as cmd_check asks it."""
        m, p = m or self.m, store.Problems()
        store.check_conventions(SPEC, m, p)
        store.check_proofs(m, p)
        with unittest.mock.patch.object(store, "CACHE", tempfile.mkdtemp(dir=self.dir)):
            infos, assets = store.gather(SPEC, [m], {"--offline": True, "--assets": self.dir}, p, True)
        for i, r in enumerate(m["releases"]):
            for n, x in enumerate([] if store.choice_problem(r) else store.parts(r)):
                if store.part_key(m, i, n, x) in infos:
                    store.check_release_zip(m, i, infos[store.part_key(m, i, n, x)], p, None, x)
        store.check_collisions([m], infos, p)
        return p.items, assets

    def test_it_records_from_the_facts_and_checks_clean(self):
        r = self.m["releases"][0]
        self.assertEqual(r["asset"]["name"], "Demo_1.0.0_green.zip", "a reader that knows one zip gets the default")
        self.assertEqual([(d["component"], d["asset"]["name"]) for d in r["downloads"]],
                         [("red", "Demo_1.0.0_red.zip"), ("blue", "Demo_1.0.0_blue.zip")])
        self.assertEqual({x["asset"]["tag"] for x in store.parts(r)}, {"demo-1.0.0"}, "one GitHub release holds them all")
        problems, assets = self.check()
        self.assertEqual(problems, [])
        self.assertEqual(len(assets), 3)
        with open(os.path.join(store.ROOT, "schema", "mod.schema.json"), encoding="utf-8") as f:
            schema = json.load(f)
        self.assertEqual(store.validate({k: v for k, v in self.m.items() if k[0] != "_"}, schema, schema), [])

    def test_a_choice_that_does_not_add_up_is_refused(self):
        def said(change):
            m = copy.deepcopy(self.m)
            change(m["releases"][0])
            return " ".join(self.check(m)[0])
        self.assertIn("come together", said(lambda r: r.pop("downloads")))
        self.assertIn("come together", said(lambda r: r.pop("choice")))
        self.assertIn("choice.default", said(lambda r: r["choice"].update(default="pink")))
        self.assertIn("choice.of", said(lambda r: r["choice"].update(of=["red", "green"])))
        self.assertIn("each version but the default", said(lambda r: r["downloads"].pop()))
        self.assertIn("is not optional", said(lambda r: r["components"][0].update(optional=True)))
        self.assertIn("served must be", said(lambda r: r["downloads"][0].update(served="https://example.dev/other.zip")))

    def test_every_zip_is_read_not_only_the_default(self):
        m = copy.deepcopy(self.m)
        m["releases"][0]["components"][2]["sha256"] = "7" * 64
        self.assertTrue(any("is not the sha256 and size" in x for x in self.check(m)[0]))
        path = os.path.join(self.dir, "Demo_1.0.0_blue.zip")
        self.zip(path, "blue", changelog="- Something else.")
        self.assertTrue(any("does not have the manifest's size and sha256" in x for x in self.check()[0]))
        d = self.m["releases"][0]["downloads"][1]["asset"]
        d.update(size=os.path.getsize(path), sha256=store.sha256_file(path))
        self.assertTrue(any("README or CHANGELOG differs" in x for x in self.check()[0]))

    def test_it_is_proven_where_every_version_is(self):
        shas = [c["sha256"] for c in self.m["releases"][0]["components"]]
        rows = [row for sha in shas for row in proof_rows(6965, sha)] + proof_rows(6964, shas[1])
        self.assertEqual(store.release_proven(rows, self.m["releases"][0]), [6965])
        self.assertEqual(store.release_proven(rows[1:], self.m["releases"][0]), [])

    def test_the_source_tool_gets_the_choice_and_every_zip(self):
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png", page={})
        path = store.derived_inputs(spec, [self.m], 0, os.path.join(self.dir, "work"), self.check()[1])
        src = read_json(path)["mods"][0]
        self.assertNotIn("zip", src)
        self.assertEqual([os.path.basename(z) for z in src["zips"]], ["Demo_1.0.0_green.zip", "Demo_1.0.0_red.zip", "Demo_1.0.0_blue.zip"])
        bundle = read_json(src["bundle"])
        self.assertEqual(bundle["choice"], self.facts["choice"])
        self.assertEqual([x["zip"] for x in bundle["mods"]], [f"Demo_1.0.0_{c}.zip" for c in self.COLOURS])

    def test_another_mod_on_its_pak_number_still_collides(self):
        other = copy.deepcopy(self.m)
        other["id"] = "other"
        p = store.Problems()
        store.check_collisions([self.m, other], {}, p)
        self.assertEqual(p.items, ["store: pak10 is claimed by demo/colour, other/colour"])

    def test_a_versions_valve_check_is_routine_and_its_bytes_are_not(self):
        def diff(change):
            m = copy.deepcopy(self.m)
            change(m["releases"][0]["downloads"][0])
            return store.routine_diff("x", json.dumps(self.m), json.dumps(m))
        self.assertEqual(diff(lambda d: d["valve_check"].update(baseline_build=6970)), [])
        self.assertTrue(diff(lambda d: d["asset"].update(sha256="6" * 64)))


def coming(folder, mod="next"):
    """A mod that is coming: a teaser picture and its copy in its folder, no releases."""
    with open(os.path.join(folder, "teaser.jpg"), "wb") as f:
        f.write(b"\xff\xd8\xff\xe0 a teaser")
    with open(os.path.join(folder, "page.html"), "w", encoding="utf-8") as f:
        f.write("<h1>Next</h1>\n<p>Soon.</p>\n")
    return {"schema": store.SCHEMA_ID, "id": mod, "status": "upcoming", "rights": "cleared",
            "source": {"repo": f"someone/deadlock-{mod}", "mod_toml": "mod.toml"},
            "listing": {"name": "Next", "author": "someone", "hero": "Abrams", "hero_id": "abrams",
                        "content_type": "skins", "nsfw": False, "description": "The next one.", "tags": ["abrams"],
                        "link": "https://example.dev/skins/", "tagline": "Wait for it.", "blurb": "Something is coming.",
                        "links": [], "page": "page.html", "sections": [], "preselect": [],
                        "made": {"teaser.jpg": "blender"},
                        "teaser": {"image": "teaser.jpg", "date": "2026-12-05", "when": "Soon"}},
            "releases": [], "proofs": [], "_rel": f"skins/{mod}/manifest.json", "_dir": folder}


class Coming(Fixture):
    def setUp(self):
        super().setUp()
        self.schema = json.load(open(os.path.join(store.ROOT, "schema", "mod.schema.json"), encoding="utf-8"))
        self.next = coming(self.dir)

    def problems(self, m):
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        store.check_proofs(m, p)
        store.check_claims(m, {}, p)
        return [str(x) for x in p.items]

    def test_a_mod_that_is_coming_is_valid_with_no_releases(self):
        m = {k: v for k, v in self.next.items() if not k.startswith("_")}
        self.assertEqual(store.validate(m, self.schema, self.schema), [])
        self.assertEqual(self.problems(self.next), [])

    def test_it_needs_its_teaser_with_provenance_and_nothing_to_install(self):
        m = copy.deepcopy(self.next)
        del m["listing"]["teaser"]
        self.assertTrue(any("needs listing.teaser" in x for x in self.problems(m)))
        m = copy.deepcopy(self.next)
        m["listing"]["made"]["cover.jpg"] = "game"
        self.assertTrue(any("cover.jpg, which the store does not show" in x for x in self.problems(m)))
        m = copy.deepcopy(self.next)
        m["listing"]["preselect"] = ["voice"]
        self.assertTrue(any("come with a release's zip" in x for x in self.problems(m)))
        with open(os.path.join(self.dir, "teaser.jpg"), "wb") as f:
            f.write(b"GIF89a not a jpeg")
        self.assertTrue(any("not a JPEG or PNG" in x for x in self.problems(self.next)))
        with open(os.path.join(self.dir, "teaser.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff" + b"0" * store.PICTURE_MAX)
        self.assertTrue(any("KiB" in x for x in self.problems(self.next)))

    def test_teaser_pictures_are_checked_and_follow_the_lead(self):
        m = copy.deepcopy(self.next)
        listing = m["listing"]
        listing["teaser"]["pictures"] = ["wide.jpg", "detail.png"]
        with open(os.path.join(self.dir, "wide.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff a picture")
        with open(os.path.join(self.dir, "detail.png"), "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n a picture")
        self.assertTrue(any("does not say how wide.jpg was made" in x for x in self.problems(m)))
        listing["made"].update({"wide.jpg": "blender", "detail.png": "render"})
        self.assertEqual(self.problems(m), [])
        public = {k: v for k, v in m.items() if not k.startswith("_")}
        self.assertEqual(store.validate(public, self.schema, self.schema), [])
        self.assertEqual(store.shown_pictures(m), ["teaser.jpg", "wide.jpg", "detail.png"])
        self.assertEqual(store.teaser_media(m), ["media/next/teaser.jpg", "media/next/teaser-wide.jpg",
                                                 "media/next/teaser-detail.jpg"])
        listing["teaser"]["pictures"] += ["wide.png", "teaser.jpg"]
        self.assertTrue(any("need distinct file stems" in x for x in self.problems(m)))
        self.assertTrue(any("wide.png is not in the folder" in x for x in self.problems(m)))

    def test_a_moving_picture_is_an_animated_webp_within_dmms_limit(self):
        from PIL import Image
        m = copy.deepcopy(self.next)
        listing = m["listing"]
        listing["teaser"]["pictures"] = ["loop.webp"]
        listing["made"]["loop.webp"] = "blender"
        frames = [Image.new("RGB", (64, 36), c) for c in ("red", "blue")]
        frames[0].save(os.path.join(self.dir, "loop.webp"), "WEBP", save_all=True, append_images=frames[1:],
                       duration=[500, 80], loop=0)
        self.assertEqual(self.problems(m), [])
        public = {k: v for k, v in m.items() if not k.startswith("_")}
        self.assertEqual(store.validate(public, self.schema, self.schema), [])
        self.assertEqual(store.teaser_media(m), ["media/next/teaser.jpg", "media/next/teaser-loop.webp"],
                         "a moving picture is served as itself")
        frames[0].save(os.path.join(self.dir, "loop.webp"), "WEBP")
        self.assertTrue(any("loop.webp is not an animated WebP" in x for x in self.problems(m)))
        with open(os.path.join(self.dir, "loop.webp"), "wb") as f:
            f.write(b"RIFF\0\0\0\0WEBPVP8X\0\0\0\0\x02" + b"0" * store.MOVING_MAX)
        self.assertTrue(any("DMM's limit per picture" in x for x in self.problems(m)))

    def test_site_shows_every_teaser_picture_and_caps_dmm_at_four(self):
        m = copy.deepcopy(self.next)
        m["listing"]["teaser"]["pictures"] = ["two.jpg", "three.jpg", "four.jpg", "five.jpg"]
        pictures = store.teaser_media(m)
        out = os.path.join(self.dir, "site")
        os.makedirs(os.path.join(out, "media", "next"))
        os.mkdir(os.path.join(out, "mods"))
        os.mkdir(os.path.join(out, "next"))
        for p in pictures:
            write_text(os.path.join(out, p), "image")
        files = set(pictures + ["mods/next.json", "next/index.html"])
        hrefs = ["../" + p for p in pictures]
        detail = {"availability": "unavailable", "images": hrefs[:4]}
        listing = os.path.join(out, "mods", "next.json")
        page = os.path.join(out, "next", "index.html")
        write_text(listing, json.dumps(detail))
        write_text(page, "".join(f'<a href="{p}">picture</a>' for p in hrefs))
        errors = store.Problems()
        store.check_coming_site(m, out, files, "Next", errors)
        self.assertEqual(errors.items, [])
        m["listing"]["teaser"]["dmm_count"] = 3
        write_text(listing, json.dumps(dict(detail, images=hrefs[:3])))
        store.check_coming_site(m, out, files, "Next", errors)
        self.assertEqual(errors.items, [])
        write_text(listing, json.dumps(dict(detail, images=hrefs)))
        write_text(page, "".join(f'<a href="{p}">picture</a>' for p in hrefs[:4]))
        store.check_coming_site(m, out, files - {pictures[-1]}, "Next", errors)
        self.assertTrue(any("first four teaser pictures" in x for x in errors.items))
        self.assertTrue(any("teaser-five.jpg is not served" in x for x in errors.items))
        self.assertTrue(any("does not link its teaser pictures" in x for x in errors.items))

    def test_it_claims_no_build(self):
        m = copy.deepcopy(self.next)
        m["listing"]["blurb"] = "Proven on build 6897."
        self.assertTrue(any("claims build(s) [6897]" in x for x in self.problems(m)))

    def test_a_released_mod_has_a_release_and_no_teaser(self):
        m = copy.deepcopy(self.next)
        m["status"] = "released"
        self.assertTrue(any("needs a release" in x for x in self.problems(m)))
        r, _ = manifest_for(self.zip)
        r["_dir"] = self.dir
        r["listing"]["teaser"] = {"image": "teaser.jpg", "date": "2026-12-05"}
        self.assertTrue(any("listing.teaser is for a mod that is coming" in x for x in self.problems(r)))

    def test_it_comes_after_what_is_out_and_collides_with_nothing(self):
        out, _ = manifest_for(self.zip)
        p = store.Problems()
        store.check_collisions([self.next, out], {}, p)
        self.assertEqual(p.items, [])
        self.assertEqual([m["id"] for m in store.released([self.next, out])], ["demo"])

    def test_the_site_gets_it_as_an_upcoming_listing_with_its_page(self):
        out, _ = manifest_for(self.zip)
        out["_dir"] = os.path.join(self.dir, "demo")
        os.makedirs(out["_dir"])
        open(os.path.join(out["_dir"], "page.html"), "w").write("<h1>Demo</h1>")
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png", page={})
        path = store.derived_inputs(spec, [out, self.next], 0, os.path.join(self.dir, "work"), {("demo", 0): self.zip})
        src = json.load(open(path, encoding="utf-8"))
        self.assertEqual([e["id"] for e in src["mods"]], ["demo"])
        u = src["upcoming"][0]
        self.assertEqual((u["id"], u["title"], u["hero_id"], u["made"], u["date"], u["when"], u["in_manager"]),
                         ("next", "Next", "abrams", "blender", "2026-12-05", "Soon", True))
        self.assertEqual((u["note"], u["tagline"]), ("Something is coming.", "Wait for it."))
        self.assertTrue(os.path.isfile(u["page"]) and os.path.isfile(u["image"]))

    def test_its_first_release_makes_it_released_and_retires_the_teaser(self):
        folder = os.path.join(store.ROOT, "skins", "zz-test-coming")
        os.makedirs(folder)
        try:
            m = coming(folder, "zz-test-coming")
            m["listing"]["teaser"]["pictures"] = ["detail.jpg"]
            m["listing"]["made"]["detail.jpg"] = "blender"
            with open(os.path.join(folder, "detail.jpg"), "wb") as f:
                f.write(b"\xff\xd8\xff a picture")
            with open(os.path.join(folder, "manifest.json"), "w", encoding="utf-8") as f:
                f.write(store.dump_json({k: v for k, v in m.items() if not k.startswith("_")}))
            baseline = os.path.join(self.dir, "baseline.tsv")
            with open(baseline, "w", encoding="utf-8") as f:
                f.write("# magician baseline build=6897\nvalve/other.vmdl_c\t0000abcd\t4\n")
            out = io.StringIO()
            with unittest.mock.patch("sys.stdout", out), \
                 unittest.mock.patch.object(store, "write_r2_allowlist", return_value=False):
                store.cmd_record(["--mod", "zz-test-coming", "--zip", self.zip, "--baseline", baseline, "--write"])
            got = json.load(open(os.path.join(folder, "manifest.json"), encoding="utf-8"))
            self.assertEqual((got["status"], len(got["releases"])), ("released", 1))
            self.assertNotIn("teaser", got["listing"])
            self.assertEqual(got["listing"]["made"], {})
            for p in ("teaser.jpg", "detail.jpg"):
                self.assertFalse(os.path.exists(os.path.join(folder, p)))
            self.assertIn("it was coming", out.getvalue())
        finally:
            import shutil
            shutil.rmtree(folder)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_text(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


class ListingPictures(Fixture):
    """A released mod's own pictures, held in its folder: the store shows them in place of the zip's previews."""

    def setUp(self):
        super().setUp()
        self.schema = read_json(os.path.join(store.ROOT, "schema", "mod.schema.json"))
        self.m, _ = manifest_for(self.zip)
        self.m["_dir"] = self.dir
        write_text(os.path.join(self.dir, "page.html"), "<h1>Demo</h1>")
        for name in ("hero.jpg", "detail.png"):
            with open(os.path.join(self.dir, name), "wb") as f:
                f.write(b"\xff\xd8\xff\xe0 a picture" if name.endswith(".jpg") else b"\x89PNG\r\n\x1a\n a picture")
        self.m["listing"]["pictures"] = ["hero.jpg", "detail.png"]
        self.m["listing"]["made"] = {"hero.jpg": "blender", "detail.png": "blender"}

    def problems(self, m):
        p = store.Problems()
        store.check_conventions(SPEC, m, p)
        return [str(x) for x in p.items]

    def test_they_stand_in_for_the_previews_and_made_says_how_each_was_made(self):
        m = {k: v for k, v in self.m.items() if not k.startswith("_")}
        self.assertEqual(store.validate(m, self.schema, self.schema), [])
        self.assertEqual(self.problems(self.m), [])
        self.assertEqual(store.shown_pictures(self.m), ["hero.jpg", "detail.png"])
        m = copy.deepcopy(self.m)
        m["listing"]["made"] = {p: "game" for p in self.m["releases"][0]["previews"]}
        got = self.problems(m)
        self.assertTrue(any("does not say how hero.jpg was made" in x for x in got), got)
        self.assertTrue(any("which the store does not show" in x for x in got), "the zip's previews are not shown now")

    def test_each_is_a_small_jpeg_or_png_in_the_folder(self):
        m = copy.deepcopy(self.m)
        m["listing"]["pictures"].append("gone.jpg")
        m["listing"]["made"]["gone.jpg"] = "blender"
        self.assertTrue(any("gone.jpg is not in the folder" in x for x in self.problems(m)))
        with open(os.path.join(self.dir, "hero.jpg"), "wb") as f:
            f.write(b"\xff\xd8\xff" + b"0" * store.PICTURE_MAX)
        self.assertTrue(any("KiB" in x for x in self.problems(self.m)))

    def test_a_mod_that_is_coming_shows_its_teaser_instead(self):
        n = coming(self.dir)
        n["listing"]["pictures"] = ["hero.jpg"]
        self.assertTrue(any("shows its teaser" in x for x in self.problems(n)))

    def test_magician_gets_the_source_description(self):
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png",
                    page={}, description="Cosmetic skins and weapon mods for Deadlock.")
        work = os.path.join(self.dir, "work")
        path = store.derived_inputs(spec, [self.m], 0, work, {("demo", 0): self.zip})
        self.assertEqual(read_json(path)["description"], spec["description"])

    def test_magician_gets_them_with_how_each_was_made(self):
        spec = dict(SPEC, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png", page={})
        path = store.derived_inputs(spec, [self.m], 0, os.path.join(self.dir, "work"), {("demo", 0): self.zip})
        e = read_json(path)["mods"][0]
        self.assertEqual([(os.path.basename(p["image"]), p["made"]) for p in e["pictures"]],
                         [("hero.jpg", "blender"), ("detail.png", "blender")])
        self.assertTrue(all(os.path.isfile(p["image"]) for p in e["pictures"]))


class TheRating(Fixture):
    def said(self, change=None, **tiles):
        m, info = manifest_for(self.zip)
        m["listing"]["rating"].update(tiles)
        if change:
            change(m, info)
        problems = store.Problems()
        store.check_rating(m, {("demo", 0): info}, problems)
        return "\n".join(problems.items)

    def test_one_that_agrees_with_the_files_passes(self):
        self.assertEqual(self.said(), "")

    def test_a_mod_that_is_out_needs_one(self):
        self.assertIn("listing.rating is missing", self.said(lambda m, _: m["listing"].pop("rating")))

    def test_it_is_held_to_the_files_both_ways(self):
        self.assertIn("says it changes voice, and no file", self.said(voice={"is": "new", "how": "Hers."}))
        add = lambda _, info: next(iter(info["paks"].values()))["listing"].append(("panorama/images/heroes/lash_psd.vtex_c", 0, 1))
        self.assertIn("it changes hud and the rating doesn't say so", self.said(add))
        self.assertEqual(self.said(add, hud={"is": "altered", "how": "A card."}), "")

    def test_generated_media_is_named_and_a_generated_picture_counts(self):
        self.assertIn("what was generated", self.said(ai={"is": "some"}))
        self.assertEqual(self.said(ai={"is": "some", "how": "voice"}), "")
        self.assertIn("has a picture made with it", self.said(lambda m, _: m["listing"]["made"].update({"cover.jpg": "ai"})))

    def test_what_kind_of_mod_it_is_follows_from_what_it_changes(self):
        new, altered = {"is": "new", "how": "x"}, {"is": "altered", "how": "x"}
        for r, k in (({"hero": new}, "Hero Skin"), ({"hero": new, "weapon": altered}, "Full Skin"), ({"weapon": altered, "hero": altered}, "Weapon Skin"),
                     ({"voice": new}, "Voice Pack"), ({"sounds": altered, "hud": new}, "Sound Pack")):
            self.assertEqual(" ".join(rating.kind(r)), k)
        self.assertRaises(ValueError, rating.kind, {"ai": {"is": "none"}})

    def test_the_page_and_the_mod_manager_say_the_same(self):
        r = {"says": "Hers.", "voice": {"is": "new", "how": "A <new> voice."}, "ai": {"is": "some", "how": "voice"}}
        plate = rating.plate(r)
        self.assertLess(plate.index("genAI: some"), plate.index("Hero: unchanged"))
        self.assertIn("A &lt;new&gt; voice.", plate)
        self.assertIn("Contains AI-generated media: voice.", plate)
        self.assertEqual(rating.line(r), "Voice pack. New: voice. Unchanged: hero, weapon, animation, effects, sounds, music, HUD. "
                                         "Contains AI-generated media: voice.")

    def test_it_goes_on_top_and_a_page_with_no_place_for_it_stops_the_build(self):
        m, _ = manifest_for(self.zip)
        page = store.rate('<style></style><body><header class="top"><h1>Demo</h1></header></body>', m, "demo")
        self.assertLess(page.index('class="rating"'), page.index("<h1>"))
        self.assertRaises(SystemExit, store.rate, "<header>", m, "demo")
        self.assertTrue(store.rate_words("#### *Tag*\n\nMore.", m).startswith("#### *Tag*\n\nHero skin."))
        self.assertTrue(store.rate_words("More.", m).startswith("Hero skin."))


class APageOfItsOwn(Fixture):
    USUAL = """<html><head><title>Demo</title><style>
p { margin: 1rem; }
.rating { color: red; }</style></head><body>
<main class="wrap">
<nav class="crumb" aria-label="Breadcrumb"><a href="../">Back</a></nav>
<header class="top">
<svg width="0" height="0"><symbol></symbol></svg><div class="rating"><ul><li><div class="tip">x</div></li></ul></div>
  <h1 class="page-title">Demo</h1>
  <p class="meta">Lash &middot; version 1.0.0</p>
</header>
<fieldset class="pick" hidden><label><input value="a" data-zip="../files/a.zip"></label></fieldset>
<p class="actions"><a href="../files/a.zip" download>Zip</a></p>
<p class="small">One click needs a mod manager (<strong>Settings</strong>).
The zip's README covers the rest.</p>
<div class="prose"><p>The usual words.</p></div>
<section class="sec" aria-labelledby="releases"><h2 id="releases">Releases</h2></section>
<section class="sec" aria-labelledby="file"><h2 id="file">The files</h2></section>
</main>
<footer class="foot wrap">Foot</footer></body></html>"""
    OWN = """<link rel="stylesheet" href="dress.css">
<main><!--store:crumb--><!--store:rating--><h1>Demo, <em>dressed</em></h1><!--store:meta--><!--store:pick--><!--store:actions-->
<!--store:one-click--><p>A line.</p><b>Bold:</b> <p>a second line.</p><img src="media/a.jpg" data-made="game" alt=""><img data-made="blender" src="media/a.jpg" alt="">
<!--store:releases--><!--store:files--><!--store:by-hand--><!--store:made--></main>
<script type="module" src="dress.js"></script>"""
    COPY = "<p>A line.</p><ul><li><strong>Bold:</strong> a second line.</li></ul>"
    KINDS = {"game": "screenshots from the game", "blender": "Blender renders"}

    def folder(self, page=None, **more):
        d = os.path.join(self.dir, "dress")
        os.makedirs(os.path.join(d, "media"), exist_ok=True)
        for name, text in {"page.html": page or self.OWN, "dress.css": "p { background: url(media/a.jpg); }", "dress.js": "import { b } from './b.js';",
                           "b.js": "export const b = 1;", "media/a.jpg": "x", **more}.items():
            with open(os.path.join(d, *name.split("/")), "w", encoding="utf-8") as f:
                f.write(text)
        return d

    def said(self, page=None, copy=None, picks=True, **more):
        return "\n".join(dress.problems(self.folder(page, **more), copy or self.COPY, picks, True, self.KINDS))

    def test_a_whole_one_passes_and_a_mod_without_versions_needs_no_picker(self):
        self.assertEqual(self.said(), "")
        self.assertIn("needs <!--store:pick--> once", self.said(self.OWN.replace("<!--store:pick-->", "")))
        self.assertEqual(self.said(self.OWN.replace("<!--store:pick-->", ""), picks=False), "")

    def test_every_fact_has_its_place_once(self):
        for slot in ("actions", "releases", "files", "meta", "rating", "one-click", "by-hand", "made"):
            self.assertIn(f"needs <!--store:{slot}--> once", self.said(self.OWN.replace(f"<!--store:{slot}-->", "")))
        self.assertIn("needs <!--store:files--> once", self.said(self.OWN.replace("<!--store:meta-->", "<!--store:meta--><!--store:files-->")))
        self.assertIn("the slot price", self.said(self.OWN.replace("<main>", "<main><!--store:price-->")))

    def test_the_copy_is_all_there_however_the_page_sets_it(self):
        self.assertIn("doesn't have this line of the mod's copy: 'Gone.'", self.said(copy=self.COPY + "<p>Gone.</p>"))
        self.assertIn("'A line.'", self.said(self.OWN.replace("<p>A line.</p>", "<!-- A line. -->")))

    def test_it_brings_its_own_files(self):
        self.assertIn("uses media/b.jpg, which is not in the folder", self.said(self.OWN.replace('src="media/a.jpg" data', 'src="media/b.jpg" data')))
        self.assertIn("dress.css loads https://fonts.example/a", self.said(**{"dress.css": "@import url('https://fonts.example/a');"}))
        self.assertIn("dress.js uses ./gone.js", self.said(**{"dress.js": "import { b } from './gone.js';"}))
        self.assertIn("is not a file it can bring", self.said(**{"dress.js": "", "notes.exe": "x"}))

    def test_every_picture_says_how_it_was_made(self):
        self.assertIn("says how it was made", self.said(self.OWN.replace(' data-made="game"', "")))
        self.assertIn("says how it was made", self.said(self.OWN.replace('"game"', '"magic"')))

    def test_the_facts_go_in_and_the_usual_middle_goes(self):
        page = dress.fit(self.USUAL, self.OWN, ".rating { color: red; }", self.KINDS)
        self.assertNotIn("<!--store:", page)
        self.assertNotIn("The usual words.", page)
        for x in ("<title>Demo</title>", '<div class="rating"><ul>', "version 1.0.0", 'data-zip="../files/a.zip"', 'href="../files/a.zip" download',
                  '<p class="small">One click needs a mod manager (<strong>Settings</strong>).</p>', '<p class="small">The zip\'s README covers the rest.</p>',
                  'id="releases"', 'id="file"', "<footer", "How the pictures were made: screenshots from the game and Blender renders."):
            self.assertEqual(page.count(x), 1, x)
        head = page[:page.index("</head>")]
        self.assertLess(head.index("@layer store {"), head.index("p { margin: 1rem; }"))
        self.assertLess(head.index("dress.css"), head.index(".rating { color: red; }"))
        self.assertNotIn(".rating", head[:head.index("</style>")])

    def test_a_page_the_generator_draws_differently_stops_the_build(self):
        for change in (("<main class=\"wrap\">", "<main>"), ('<p class="actions">', '<p class="buttons">'), (".rating { color: red; }", "")):
            self.assertRaises(ValueError, dress.fit, self.USUAL.replace(*change), self.OWN, ".rating { color: red; }", self.KINDS)

    def test_the_store_serves_it_whole(self):
        m, _ = manifest_for(self.zip)
        m["_dir"], m["listing"]["dress"] = self.dir, "dress"
        self.folder()
        site, files = store.Path(self.dir) / "site", set()
        source = unittest.mock.Mock(MADE={k: ("", "", v, "") for k, v in self.KINDS.items()})
        with unittest.mock.patch.object(store, "read_text", side_effect=lambda p: ".rating { color: red; }" if p.endswith("rating.css") else open(p, encoding="utf-8").read()):
            page = store.put_on(self.USUAL, m, site, files, source)
        self.assertIn("dressed", page)
        self.assertEqual(files, {"demo/dress.css", "demo/dress.js", "demo/b.js", "demo/media/a.jpg"})
        self.assertTrue((site / "demo" / "media" / "a.jpg").is_file())

    def test_only_a_released_mod_wears_one(self):
        m, _ = manifest_for(self.zip)
        m["_dir"], m["listing"]["dress"], m["status"] = self.dir, "dress", "early"
        with open(os.path.join(self.dir, "page.html"), "w", encoding="utf-8") as f:
            f.write(self.COPY)
        self.folder(self.OWN.replace("<!--store:pick-->", ""))
        p = store.Problems()
        store.check_dress(m, p)
        self.assertIn("is for a released mod", "\n".join(p.items))
        m["status"], p = "released", store.Problems()
        store.check_dress(m, p)
        self.assertEqual(p.items, [])


class TheSitesRoom(unittest.TestCase):
    """GitHub Pages publishes 1 GB, so the oldest zips are downloaded from their GitHub releases."""

    def mod(self, mid, *releases):
        return {"id": mid, "releases": [
            {"version": v, "date": date, "components": [], "asset": {"tag": f"{mid}-{v}", "name": f"{mid}_{v}.zip", "size": size}}
            for v, date, size in releases]}

    def test_the_newest_of_every_mod_stays_and_earlier_ones_while_they_fit(self):
        a = self.mod("a", ("1.0.0", "2026-11-01", 30), ("1.0.1", "2026-11-03", 30), ("1.0.2", "2026-11-05", 30))
        b = self.mod("b", ("1.0.0", "2026-11-02", 30), ("1.0.1", "2026-11-04", 30))
        coming = {"id": "c", "releases": []}
        everything = {"a_1.0.0.zip", "a_1.0.1.zip", "a_1.0.2.zip", "b_1.0.0.zip", "b_1.0.1.zip"}
        self.assertEqual(store.on_site([a, b, coming], 150), everything)
        self.assertEqual(store.on_site([a, b, coming], 149), everything - {"a_1.0.0.zip"})
        self.assertEqual(store.on_site([a, b, coming], 95), {"a_1.0.2.zip", "b_1.0.1.zip", "a_1.0.1.zip"})
        # the newest are what players install: they stay, room or not
        self.assertEqual(store.on_site([a, b, coming], 10), {"a_1.0.2.zip", "b_1.0.1.zip"})

    def test_a_zip_that_leaves_is_linked_and_forwarded_to_its_github_release(self):
        spec = dict(SPEC, page={"title": "Demo skins"})
        m = self.mod("demo", ("1.0.0", "2026-11-01", 900 * 10**6), ("1.0.1", "2026-11-02", 30))
        link = lambda v: f'<a class="meta" href="../files/demo_{v}.zip" download>demo_{v}.zip</a>'
        with tempfile.TemporaryDirectory() as d:
            site = store.Path(d)
            (site / "files").mkdir()
            (site / "demo").mkdir()
            for v in ("1.0.0", "1.0.1"):
                (site / "files" / f"demo_{v}.zip").write_bytes(b"zip")
            (site / "demo" / "index.html").write_text(link("1.0.1") + link("1.0.0"), encoding="utf-8")
            files = {"files/demo_1.0.0.zip", "files/demo_1.0.1.zip", "demo/index.html"}
            store.leave_site(spec, [m], site, files)
            self.assertEqual(files, {"files/demo_1.0.1.zip", "demo/index.html", "404.html"})
            self.assertEqual([p.name for p in (site / "files").iterdir()], ["demo_1.0.1.zip"])
            there = store.asset_url(spec, m, m["releases"][0])
            page = (site / "demo" / "index.html").read_text(encoding="utf-8")
            self.assertEqual(page, link("1.0.1") + f'<a class="meta" href="{there}">demo_1.0.0.zip</a>')
            missing = (site / "404.html").read_text(encoding="utf-8")
            self.assertIn(f'["demo_1.0.0.zip", "{there}"]', missing)
            self.assertNotIn("{moved}", missing)

    def test_a_link_the_generator_writes_another_way_stops_the_build(self):
        m = self.mod("demo", ("1.0.0", "2026-11-01", 900 * 10**6), ("1.0.1", "2026-11-02", 30))
        with tempfile.TemporaryDirectory() as d:
            site = store.Path(d)
            (site / "demo").mkdir()
            (site / "demo" / "index.html").write_text("<a>elsewhere</a>", encoding="utf-8")
            with self.assertRaises(SystemExit):
                store.leave_site(dict(SPEC, page={"title": "x"}), [m], site, set())


class Proofs(Fixture):
    def test_proof_ids_are_magicians(self):
        # a row of Maid Lash's ledger: build 6864, one file
        sha = "d67cb5d8ace272cad62c696783d3005836722b1223fad8604eb4979339ef5e47"
        self.assertEqual(store.proof_id(6864, [("maid_lash", sha)]), "a6f98cf84f567a6b")

    def test_mounted_proof_ids_are_magicians(self):
        # a row of XOXO, Witch's ledger: build 6899, one pak and its effective resource digest (a tenth column)
        sha = "2997b735de6ed7b4fb6030e0f35092a31a1f9e3f727b492df20fef6fc62f58fc"
        res = "520143ad4f1a4af7dbb331c680446d943263bc7d77f7ed9590c736612f20e627"
        self.assertEqual(store.mounted_proof_id(6899, [("pak09_dir.vpk", sha)], res), "b132180800046abe")
        # the pak's number is the player's choice and not part of the id
        self.assertEqual(store.mounted_proof_id(6899, [("pak14_dir.vpk", sha)], res), "b132180800046abe")

    def test_a_ten_column_ledger_row_proves_its_pak(self):
        res = "6" * 64
        pid = store.mounted_proof_id(6899, [("pak10_dir.vpk", self.sha)], res)
        ledger = os.path.join(self.dir, "proofs.tsv")
        open(ledger, "w").write(
            "# magician proofs/1\nbuild\tdate\tproof\towner\tfile\tcrc32\tsha256\tevidence\tevidence_sha256\n"
            f"6899\t2026-12-08\t{pid}\tdemo\tpak10_dir.vpk\tabcd0123\t{self.sha}\tD:\\private\t{'5' * 64}\t{res}\n")
        m, _ = manifest_for(self.zip)
        rows = store.public_proofs(m, store.read_ledger(ledger))
        self.assertEqual([(r["proof"], r["resources"]) for r in rows], [(pid, res)])
        self.assertEqual(store.proven_builds(rows, [self.sha]), [6899])
        rows[0]["resources"] = "7" * 64
        self.assertEqual(store.proven_builds(rows, [self.sha]), [], "a changed digest no longer adds up")

    def test_proven_on_must_be_what_the_proofs_say(self):
        m, _ = manifest_for(self.zip, proofs=proof_rows(6868, self.sha))
        m["releases"][0]["proven_on"] = [6868, 6871]
        p = store.Problems()
        store.check_proofs(m, p)
        self.assertTrue(any("proven_on says [6868, 6871]" in x for x in p.items), p.items)

    def test_a_proof_missing_a_row_counts_for_nothing(self):
        rows = proof_rows(6868, self.sha) + proof_rows(6868, "3" * 64, owner="scene")
        rows[1]["file"] = "maps/ui/hero_prefabs/lash.vpk"   # the hero-page scene, built on the player's machine
        pid = store.proof_id(6868, [("demo", self.sha), ("scene", "3" * 64)])
        for r in rows:
            r["proof"] = pid
        self.assertEqual(store.proven_builds(rows, [self.sha], ["lash"]), [6868])
        self.assertEqual(store.proven_builds(rows[:1], [self.sha], ["lash"]), [])

    def test_a_proof_holds_exactly_the_releases_paks_and_its_scenes(self):
        rows = proof_rows(6868, self.sha) + proof_rows(6868, "3" * 64, owner="scene")
        rows[1]["file"] = "maps/ui/hero_prefabs/lash.vpk"
        pid = store.proof_id(6868, [("demo", self.sha), ("scene", "3" * 64)])
        for r in rows:
            r["proof"] = pid
        self.assertEqual(store.proven_builds(rows, [self.sha]), [], "a scene the release does not declare")
        self.assertEqual(store.proven_builds(rows, [self.sha], ["bebop"]), [], "another hero's scene")
        rows[1]["file"] = "pak11_dir.vpk"
        self.assertEqual(store.proven_builds(rows, [self.sha], ["lash"]), [], "a proof of this pak beside another")

    def test_ledger_rows_become_public_rows_of_whole_proofs(self):
        ledger = os.path.join(self.dir, "proofs.tsv")
        pid = store.proof_id(6868, [("demo", self.sha)])
        other = store.proof_id(6868, [("elsewhere", "4" * 64)])
        open(ledger, "w").write(
            "# magician proofs/1\nbuild\tdate\tproof\towner\tfile\tcrc32\tsha256\tevidence\tevidence_sha256\n"
            f"6868\t2026-11-25\t{pid}\tdemo\tpak10_dir.vpk\tabcd0123\t{self.sha}\tD:\\private\\log.txt\t{'5' * 64}\n"
            f"6868\t2026-11-25\t{other}\telsewhere\tpak20_dir.vpk\tabcd0123\t{'4' * 64}\tD:\\x\t{'5' * 64}\n")
        m, _ = manifest_for(self.zip)
        rows = store.public_proofs(m, store.read_ledger(ledger))
        self.assertEqual([r["proof"] for r in rows], [pid])
        self.assertNotIn("evidence", rows[0])
        self.assertNotIn("private", json.dumps(rows))


    def test_a_proof_without_a_fingerprint_is_not_published(self):
        m, _ = manifest_for(self.zip)
        pid = store.proof_id(6868, [("demo", self.sha)])
        row = lambda evidence: {"build": 6868, "date": "2026-11-25", "proof": pid, "owner": "demo", "file": "pak10_dir.vpk",
                                "crc32": "abcd0123", "sha256": self.sha, "evidence_sha256": evidence}
        self.assertEqual(store.public_proofs(m, [row("-")]), [])
        # two copies of a ledger merged: the row that has one stands
        self.assertEqual(store.public_proofs(m, [row("-"), row("5" * 64)]), [row("5" * 64)])

    def test_a_proof_of_a_pak_a_rerecord_replaced_goes(self):
        old = proof_rows(6868, "7" * 64)
        m, _ = manifest_for(self.zip, proofs=old)
        ledger = os.path.join(self.dir, "proofs.tsv")
        pid = store.proof_id(6897, [("demo", self.sha)])
        open(ledger, "w").write(
            "# magician proofs/1\nbuild\tdate\tproof\towner\tfile\tcrc32\tsha256\tevidence\tevidence_sha256\n"
            f"6897\t2026-12-05\t{pid}\tdemo\tpak10_dir.vpk\tabcd0123\t{self.sha}\tD:\\x\t{'5' * 64}\n")
        rows = store.public_proofs(m, store.read_ledger(ledger))
        self.assertEqual([(r["build"], r["proof"]) for r in rows], [(6897, pid)])
        m["proofs"] = rows
        m["releases"][0]["proven_on"] = [6897]
        p = store.Problems()
        store.check_proofs(m, p)
        self.assertEqual(p.items, [])

class Claims(unittest.TestCase):
    def test_what_counts_as_a_claim(self):
        self.assertEqual(store.claims("Tested on Deadlock builds 6865 and 6866."), {6865, 6866})
        self.assertEqual(store.claims("Built for Deadlock build 6871 and proven in game on build 6868."), {6868})
        self.assertEqual(store.claims("Built for and proven in game on Deadlock builds 6868 and 6871"), {6868, 6871})
        self.assertEqual(store.claims("Built for Deadlock build 6871."), set())
        self.assertEqual(store.claims("Version 1.0.2, built for Deadlock build 6868. Proven in game on build 6868."), {6868})

    def test_an_unproven_claim_in_the_blurb_fails(self):
        m = {"_rel": "x", "id": "x", "listing": {"tagline": "", "blurb": "Works on build 6871."},
             "releases": [{"version": "1.0.0", "proven_on": [6868]}]}
        p = store.Problems()
        store.check_claims(m, {}, p)
        self.assertTrue(any("[6871]" in x for x in p.items), p.items)

    def test_the_early_line_says_proven_and_pending(self):
        m = {"releases": [{"proven_on": [6868], "pending_on": [6871]}]}
        self.assertEqual(store.status_line(m), "Proven in game on Deadlock build 6868. The check on build 6871 is pending.")
        self.assertEqual(store.claims(store.status_line(m)), {6868})


class Collisions(Fixture):
    def test_one_slot_or_one_path_for_two_mods_fails(self):
        a, ia = manifest_for(self.zip, mod="demo")
        z2 = os.path.join(self.dir, "Other_1.0.0.zip")
        bundle_zip(z2, mod="other", files={"models/demo/demo.vmdl_c": b"theirs"})
        b, ib = manifest_for(z2, mod="other")
        p = store.Problems()
        store.check_collisions([a, b], {("demo", 0): ia, ("other", 0): ib}, p)
        self.assertTrue(any("pak10 is claimed by demo/demo, other/other" in x for x in p.items), p.items)
        self.assertTrue(any("models/demo/demo.vmdl_c is shipped by demo, other" in x for x in p.items), p.items)

    def test_different_slots_and_paths_pass(self):
        a, ia = manifest_for(self.zip, mod="demo")
        z2 = os.path.join(self.dir, "Other_1.0.0.zip")
        bundle_zip(z2, mod="other", files={"models/other/other.vmdl_c": b"theirs"}, slot=20)
        b, ib = manifest_for(z2, mod="other")
        p = store.Problems()
        store.check_collisions([a, b], {("demo", 0): ia, ("other", 0): ib}, p)
        self.assertEqual(p.items, [])

    def two_skins(self, hero_b="lash"):
        a, ia = manifest_for(self.zip, mod="demo")
        z2 = os.path.join(self.dir, "Other_1.0.0.zip")
        bundle_zip(z2, mod="other", files={"models/demo/demo.vmdl_c": b"theirs"})
        b, ib = manifest_for(z2, mod="other")
        b["listing"]["hero_id"] = hero_b
        return a, b, {("demo", 0): ia, ("other", 0): ib}

    def test_alternatives_named_both_ways_may_share_a_slot_and_paths(self):
        a, b, infos = self.two_skins()
        a["listing"]["alternatives"], b["listing"]["alternatives"] = ["other"], ["demo"]
        p = store.Problems()
        store.check_collisions([a, b], infos, p)
        self.assertEqual(p.items, [])

    def test_a_one_sided_claim_waves_nothing_through(self):
        a, b, infos = self.two_skins()
        a["listing"]["alternatives"] = ["other"]
        p = store.Problems()
        store.check_collisions([a, b], infos, p)
        self.assertTrue(any("does not name demo back" in x for x in p.items), p.items)
        self.assertTrue(any("pak10 is claimed by" in x for x in p.items), p.items)
        self.assertTrue(any("is shipped by demo, other" in x for x in p.items), p.items)

    def test_alternatives_must_be_for_one_hero_and_in_the_store(self):
        a, b, infos = self.two_skins(hero_b="haze")
        a["listing"]["alternatives"], b["listing"]["alternatives"] = ["other", "ghost"], ["demo"]
        p = store.Problems()
        store.check_collisions([a, b], infos, p)
        self.assertTrue(any("a mod for another hero" in x for x in p.items), p.items)
        self.assertTrue(any("names ghost, which is not in the store" in x for x in p.items), p.items)
        self.assertTrue(any("pak10 is claimed by" in x for x in p.items), p.items)

    def test_a_third_mod_still_collides_with_a_pair_of_alternatives(self):
        a, b, infos = self.two_skins()
        a["listing"]["alternatives"], b["listing"]["alternatives"] = ["other"], ["demo"]
        z3 = os.path.join(self.dir, "Third_1.0.0.zip")
        bundle_zip(z3, mod="third", files={"models/third/third.vmdl_c": b"x"})
        c, ic = manifest_for(z3, mod="third")
        p = store.Problems()
        store.check_collisions([a, b, c], {**infos, ("third", 0): ic}, p)
        self.assertTrue(any("pak10 is claimed by demo/demo, other/other, third/third" in x for x in p.items), p.items)

    def test_the_schema_takes_alternatives(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        schema = store.load_json(os.path.join(root, "schema", "mod.schema.json"))
        a, _, _ = self.two_skins()
        m = {k: v for k, v in a.items() if not k.startswith("_")}
        m["listing"]["alternatives"] = ["other"]
        self.assertEqual(store.validate(m, schema, schema), [])
        m["listing"]["alternatives"] = ["Not An Id"]
        self.assertNotEqual(store.validate(m, schema, schema), [])


class PrivacyWall(unittest.TestCase):
    TERMS = ["secretname", "hushed"]

    def test_case_accents_and_separators_do_not_hide_a_name(self):
        for text in ("Secret_Name 1.0.0", "SECRET-NAME", "secret name", "Hüshed", "pak of hushed.vpk"):
            self.assertTrue(store.leaks(text, self.TERMS), text)
        self.assertFalse(store.leaks("Maid Lash: N7, Grand Service", self.TERMS))

    def test_the_report_names_the_place_not_the_name(self):
        p = store.Problems()
        store.scan_privacy([("README.md", "fine\nall fine\nthe secret name here\n")], self.TERMS, p)
        self.assertEqual(p.items, ["README.md: holds a withheld name (line 3)"])
        self.assertNotIn("secret", " ".join(p.items))

    def test_letters_scattered_through_binary_are_not_a_word(self):
        data = b"\x00h\x01u\x02s\x03h\x04e\x05d\x06" + b"\x00real hushed string\x00"
        text = store.readable(data)
        self.assertNotIn("h u", text)
        self.assertTrue(store.leaks(text, self.TERMS))
        self.assertFalse(store.leaks(store.readable(b"\x00h\x01u\x02s\x03h\x04e\x05d\x06"), self.TERMS))

    def test_no_terms_fails_closed(self):
        old = os.environ.pop("PRIVACY_WALL", None)
        try:
            self.assertEqual(store.withheld_terms(), [])
        finally:
            if old is not None:
                os.environ["PRIVACY_WALL"] = old


class RoutineGuard(Fixture):
    def setUp(self):
        super().setUp()
        m, _ = manifest_for(self.zip)
        del m["_rel"]
        self.before = json.dumps(m, indent=2)
        self.m = m

    def after(self, change):
        m = copy.deepcopy(self.m)
        change(m)
        return store.routine_diff("skins/demo/manifest.json", self.before, json.dumps(m, indent=2))

    def test_new_proofs_and_their_compatibility_are_routine(self):
        def change(m):
            m["proofs"] += proof_rows(6871, self.sha)
            m["releases"][0]["proven_on"] = [6871]
            m["releases"][0]["pending_on"] = []
            m["releases"][0]["valve_check"]["baseline_build"] = 6872
        self.assertEqual(self.after(change), [])

    def test_anything_else_is_not(self):
        self.assertEqual(self.after(lambda m: m["listing"].update(blurb="new words")), ["skins/demo/manifest.json: changes listing"])
        self.assertTrue(self.after(lambda m: m["releases"][0]["asset"].update(sha256="6" * 64)))
        self.assertTrue(self.after(lambda m: m["releases"].append(copy.deepcopy(m["releases"][0]))))
        self.assertTrue(self.after(lambda m: m.update(status="early")))

    def test_a_proof_row_may_be_added_never_edited_or_removed(self):
        m = copy.deepcopy(self.m)
        m["proofs"] = proof_rows(6868, self.sha)
        before = json.dumps(m)
        m["proofs"][0]["date"] = "2026-12-01"
        self.assertTrue(store.routine_diff("x", before, json.dumps(m)))


class Build(unittest.TestCase):
    def test_a_build_for_another_address_needs_a_whole_http_address(self):
        for bad in ("localhost:8377/x/", "http://localhost:8377/x", "ftp://host/x/"):
            with self.assertRaises(SystemExit) as c, unittest.mock.patch.object(store, "say"):
                store.cmd_build(["--out", "unused", "--base-url", bad])
            self.assertEqual(c.exception.code, 2, bad)


class Dates(unittest.TestCase):
    """A bare date could be when a mod came out or when it last changed: the pages say which."""
    CARD = '<article id="a"><span>Lash &middot; {} December</span></article><article id="b">Lash &middot; {} December</article>'

    def say(self, page, releases):
        return store.say_date(page, '<article id="b">', "</article>", [{"date": d} for d in releases],
                              lambda d: f"{int(d[-2:])} December", "b")

    def test_a_mod_with_an_update_says_updated_and_a_first_release_says_released(self):
        page = self.CARD.format(23, 23)
        self.assertEqual(self.say(page, ["2026-12-05", "2026-12-23"]), self.CARD.format(23, "updated 23"))
        self.assertEqual(self.say(page, ["2026-12-23"]), self.CARD.format(23, "released 23"))

    def test_a_page_the_generator_draws_differently_stops_the_build(self):
        for page in (self.CARD.format(23, 22), "<p>no cards</p>"):
            with self.assertRaises(SystemExit), unittest.mock.patch.object(store, "say"):
                self.say(page, ["2026-12-23"])


class Commissions(Fixture):
    """The front page's block under the add-source button, and store.json's one commissions setting."""
    BLOCK = '<details id="commissions" data-status="{commissions}"><summary>{commissions_strip}</summary></details>\n'
    STRIP = {"open": "Open for commissions", "waitlist": "Waitlist open for commissions",
             "closed": "Commissions closed for now"}

    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.dir, "theme"))
        self.write("theme/front.html", self.BLOCK)
        self.spec = dict(SPEC, page={"front": "theme/front.html"},
                         commissions={"status": "open", "strip": dict(self.STRIP)})

    def write(self, rel, data):
        p = os.path.join(self.dir, *rel.split("/"))
        if isinstance(data, bytes):
            with open(p, "wb") as f:
                f.write(data)
        else:
            with open(p, "w", encoding="utf-8") as f:
                f.write(data)

    def problems(self, spec=None, mods=()):
        p = store.Problems()
        store.check_store(spec or self.spec, list(mods), p, root=self.dir)
        return " ".join(map(str, p.items))

    def test_the_status_and_its_strip_line_are_filled_in(self):
        for status in store.COMMISSION_STATES:
            self.spec["commissions"]["status"] = status
            self.assertEqual(store.front_block(self.spec, self.dir),
                             f'<details id="commissions" data-status="{status}"><summary>{self.STRIP[status]}'
                             '</summary></details>\n')
        self.assertEqual(self.problems(), "")

    def test_a_status_or_strip_outside_the_three_states_fails(self):
        bad = copy.deepcopy(self.spec)
        bad["commissions"]["status"] = "busy"
        self.assertIn("commissions.status must be one of open, waitlist, closed", self.problems(bad))
        bad = copy.deepcopy(self.spec)
        del bad["commissions"]["strip"]["waitlist"]
        self.assertIn("commissions.strip needs plain words", self.problems(bad))
        bad = copy.deepcopy(self.spec)
        bad["commissions"]["strip"]["closed"] = "<b>Closed</b>"
        self.assertIn("commissions.strip needs plain words", self.problems(bad))
        bad = copy.deepcopy(self.spec)
        bad["commissions"]["colour"] = "green"
        self.assertIn("commissions needs exactly status and strip", self.problems(bad))

    def test_the_block_must_show_the_setting_once(self):
        self.write("theme/front.html", '<details id="commissions" data-status="open">Open for commissions</details>')
        self.assertIn('needs data-status="{commissions}" and {commissions_strip}, once each', self.problems())
        self.assertIn("commissions needs page.front", self.problems(dict(self.spec, page={})))
        self.write("theme/front.html", self.BLOCK)
        no_setting = {k: v for k, v in self.spec.items() if k != "commissions"}
        self.assertIn("store.json has no commissions", self.problems(no_setting))
        self.write("theme/front.html", "<p>Just a notice.</p>")
        self.assertEqual(store.front_block(no_setting, self.dir), "<p>Just a notice.</p>")
        self.assertIn("page.front theme/gone.html is not in the repository",
                      self.problems(dict(self.spec, page={"front": "theme/gone.html"})))

    def test_magician_gets_the_filled_in_block(self):
        spec = dict(self.spec, source_id="s", name="S", authors={}, taxonomy="taxonomy.json", icon="icon.png",
                    page={"front": "theme/front.html", "footer": "theme/footer.html"})
        spec["commissions"] = {"status": "waitlist", "strip": dict(self.STRIP)}
        m, _ = manifest_for(self.zip)
        m["_dir"] = self.dir
        open(os.path.join(self.dir, "page.html"), "w").write("<h1>Demo</h1>")
        with unittest.mock.patch.object(store, "ROOT", self.dir):
            path = store.derived_inputs(spec, [m], 0, os.path.join(self.dir, "work"), {("demo", 0): self.zip})
        page = read_json(path)["page"]
        self.assertEqual(page["footer"], os.path.join(self.dir, "theme/footer.html"))
        self.assertNotEqual(page["front"], os.path.join(self.dir, "theme", "front.html"), "a filled-in copy")
        with open(page["front"], encoding="utf-8") as f:
            self.assertIn('data-status="waitlist"><summary>Waitlist open for commissions<', f.read())

    def test_theme_media_is_small_pictures_and_scripts_and_no_mod_takes_their_folder(self):
        os.makedirs(os.path.join(self.dir, "theme", "media"))
        self.write("theme/media/shot.jpg", b"\xff\xd8\xff\xe0 a picture")
        self.write("theme/media/shot.png", b"\x89PNG\r\n\x1a\n a picture")
        self.write("theme/media/shot.webp", b"RIFF\x10\0\0\0WEBPVP8  a picture")
        self.write("theme/media/shot.js", b"// a script")
        self.assertEqual(store.theme_media(self.dir),
                         [(f"media/theme/shot.{e}", os.path.join(self.dir, "theme", "media", f"shot.{e}"))
                          for e in ("jpg", "js", "png", "webp")])
        self.assertEqual(self.problems(), "")
        self.write("theme/media/fake.png", b"\xff\xd8\xff\xe0 a JPEG called png")
        self.write("theme/media/fake.webp", b"RIFF\x10\0\0\0WAVE a sound")
        self.write("theme/media/fake.js", b"\0asm not a script")
        self.write("theme/media/shot.svg", b"<svg/>")
        self.write("theme/media/Big.jpg", b"\xff\xd8\xff" + b"0" * store.PICTURE_MAX)
        said = self.problems()
        for name in ("fake.png", "fake.webp", "fake.js", "shot.svg"):
            self.assertIn(f"theme/media/{name}: a theme picture is a .jpg JPEG, a .png PNG or a .webp WebP", said)
        self.assertIn("theme/media/Big.jpg: a theme picture is", said)
        self.assertIn("theme/media/Big.jpg: over 1024 KiB", said)
        self.assertIn("a mod called theme would share media/theme/", self.problems(mods=[{"id": "theme"}]))

    def test_the_repos_own_setting_holds(self):
        p = store.Problems()
        store.check_store(store.store_spec(), store.load_manifests(store.Problems()), p)
        self.assertEqual(p.items, [])
        self.assertIn(store.store_spec()["commissions"]["status"], store.COMMISSION_STATES)


class CatalogOrder(unittest.TestCase):
    def test_the_shop_window_leads_and_what_is_coming_stays_last(self):
        mods = store.load_manifests(store.Problems())
        ids = [m["id"] for m in mods]
        order = [i for i in store.catalog_order() if i in ids]
        named = [i for i in ids if i in order]
        out = [m["id"] for m in mods if m["releases"]]
        coming = [m["id"] for m in mods if not m["releases"]]
        self.assertEqual(ids, out + coming)
        self.assertEqual(named, [i for i in order if i in out] + [i for i in order if i in coming])

    def test_a_wrong_list_is_named(self):
        mods = [{"id": "a"}, {"id": "b"}]
        for order, said in ((["a", "nope"], "names 'nope'"), (["a", "a"], "names a mod twice"),
                            ("a", "is a list of mod ids")):
            p = store.Problems()
            store.check_store({"page": {}, "catalog_order": order}, mods, p)
            self.assertIn(said, " ".join(map(str, p.items)))
        p = store.Problems()
        store.check_store({"page": {}, "catalog_order": ["b", "a"]}, mods, p)
        self.assertEqual(p.items, [])


class Distinction(unittest.TestCase):
    SPEC = {"source_id": "woflo-skins", "base_url": "https://woflo.dev/deadlock-skins/"}
    FIRST = {"rank": 1, "tied": False, "adds": 86, "sources": 9, "checked": "2026-12-21T10:00:00+00:00"}

    def test_the_line_is_there_only_while_it_is_true(self):
        h = store.distinction_html(self.FIRST)
        self.assertIn('<span class="dist-rank">#1</span> <span class="dist-title">most-added independent DMM source', h)
        self.assertIn('data-say="86"></span> <span class="dist-title" data-say="adds so far">', h)
        self.assertEqual("".join(ET.fromstring(h).itertext()), "#1 most-added independent DMM source thanks to all of you",
                         "the count is only ever drawn")
        self.assertIn(">Joint #1<", store.distinction_html(dict(self.FIRST, tied=True)))
        for standing in (dict(self.FIRST, rank=2), dict(self.FIRST, rank=2, tied=True), None):
            self.assertEqual(store.distinction_html(standing), "")

    def test_the_count_climbs_from_its_own_history(self):
        at = lambda d: datetime.datetime(2026, 12, d, 10, tzinfo=datetime.timezone.utc)
        history = [(at(3), 0), (at(6), 1), (at(19), 78), (at(20), 85), (at(22), 100)]  # the last came after this build
        h = store.distinction_html(self.FIRST, history)
        ET.fromstring(h)
        self.assertIn('class="climb"', h)
        # No record, or one that shows no climb: the words and the heart alone.
        for flat in ([], [(at(20), 86)]):
            self.assertNotIn('class="climb"', store.distinction_html(self.FIRST, flat))
        # A count that came down is shown as it is.
        self.assertIn('data-say="86"', store.distinction_html(self.FIRST, [(at(3), 0), (at(20), 90)]))

    def test_the_record_is_read_or_done_without(self):
        body = b"time,additions,rank,sources\n2026-12-03T19:08:24Z,0,,\n2026-12-19T01:00:00Z,78,2,9\n"
        spec = dict(self.SPEC, repo="someone/skins")
        for answer, want in ((lambda url, **kw: io.BytesIO(body), [0, 78]),
                             (lambda url, **kw: io.BytesIO(b"time,additions\nsoon,1\n"), []),
                             (unittest.mock.Mock(side_effect=urllib.error.URLError("down")), [])):
            with unittest.mock.patch.object(store, "http", answer):
                self.assertEqual([n for _, n in store.additions_history(spec)], want)
        self.assertEqual(store.additions_history(spec, offline=True), [])

    def test_the_front_page_carries_the_line_or_nothing(self):
        spec = store.store_spec()
        self.assertIn('class="distinction"', store.front_block(dict(spec, _standing=self.FIRST)))
        for standing in (dict(self.FIRST, rank=3), None):
            block = store.front_block(dict(spec, _standing=standing))
            self.assertNotIn("distinction", block)
            self.assertNotIn("most-added", block)

    def test_the_standing_is_counted_like_sport(self):
        body = json.dumps({"entries": [
            {"sourceId": "a", "descriptorUrl": "https://a.example/dmm-source.json", "addCount": 90},
            {"sourceId": "woflo-skins", "descriptorUrl": self.SPEC["base_url"] + "dmm-source.json", "addCount": 86},
            {"sourceId": "b", "descriptorUrl": "https://b.example/dmm-source.json", "addCount": 86},
            {"sourceId": "woflo-skins", "descriptorUrl": "https://c.example/dmm-source.json", "addCount": 3}],
            "builders": []}).encode()
        real = store.http
        store.http = lambda url, **kw: io.BytesIO(body)
        try:
            s = store.directory_standing(self.SPEC)
        finally:
            store.http = real
        self.assertEqual((s["rank"], s["tied"], s["adds"], s["sources"]), (2, True, 86, 4))
        self.assertEqual((s["all_adds"], s["best_other"]), (265, 90))
        self.assertIsNone(store.directory_standing(self.SPEC, offline=True))

    def test_an_unreadable_directory_is_no_standing(self):
        def fail(url, **kw):
            raise urllib.error.URLError("down")
        real = store.http
        store.http = fail
        try:
            self.assertIsNone(store.directory_standing(self.SPEC))
        finally:
            store.http = real


    def test_watch_rebuilds_when_the_line_would_change(self):
        first = self.FIRST
        later = lambda h, **kw: dict(first, checked=f"2026-12-21T{10 + h}:00:00+00:00", **kw)
        second = later(1, rank=2)
        self.assertIn("should say nothing", store.stale_reason(first, second))
        self.assertIn("should say Joint #1", store.stale_reason(first, later(1, tied=True)))
        self.assertIn("says nothing and should say #1", store.stale_reason(second, later(2)))
        self.assertIn("says nothing and should say #1", store.stale_reason(None, first))
        self.assertIn("88 now", store.stale_reason(first, dict(later(6), adds=88)))
        # Nothing on the page would change: a new count too soon, a place further down, a directory that is down.
        self.assertIsNone(store.stale_reason(first, dict(later(2), adds=88)))
        self.assertIsNone(store.stale_reason(second, dict(later(9, rank=4), adds=99)))
        self.assertIsNone(store.stale_reason(None, second))
        self.assertIsNone(store.stale_reason(first, None))

    def test_watch_asks_for_a_rebuild_only_when_one_would_help(self):
        def answer(served):
            def get(url, **kw):
                if url.endswith(store.DISTINCTION_FILE):
                    if isinstance(served, Exception):
                        raise served
                    return io.BytesIO(served)
                raise urllib.error.URLError("the directory is down")
            return get
        gone = lambda code: urllib.error.HTTPError("u", code, "no", {}, None)
        for served, stale in ((gone(404), "true"), (gone(503), "false"), (urllib.error.URLError("down"), "false"),
                              (b"not json", "true"), (b'{"standing": null}', "false")):
            out = os.path.join(tempfile.mkdtemp(), "out")
            with unittest.mock.patch.object(store, "http", answer(served)), \
                    unittest.mock.patch.object(store, "store_spec", lambda: self.SPEC), \
                    unittest.mock.patch.dict(os.environ, {"GITHUB_OUTPUT": out}):
                store.cmd_watch([])
            with open(out, encoding="utf-8") as f:
                self.assertEqual(f.read(), f"stale={stale}\n", served)


class FeedbackTests(unittest.TestCase):
    def mod(self, with_choice=False):
        r = {"version": "1.0.0", "built_for": 6965}
        if with_choice:
            r["choice"] = {"id": "arrangement", "label": "Arrangement", "of": ["main", "crimson"], "default": "main"}
        return {"id": "demo-skin", "listing": {"name": "I Hate You.", "rating": {"says": "x", "ai": {"is": "none"}}}, "releases": [r]}

    def test_feedback_section_omits_identity_and_populates_metadata(self):
        html_out = feedback.section(self.mod(), "https://woflo.dev/deadlock-skins/")
        self.assertIn('action="https://formsubmit.co/841f620dfbfbfdae899508762dca523e"', html_out)
        self.assertIn('name="_subject" value="Mod Feedback: I Hate You."', html_out)
        self.assertIn('name="mod_id" value="demo-skin"', html_out)
        self.assertIn('name="mod_version" value="1.0.0"', html_out)
        self.assertIn('name="built_for" value="6965"', html_out)
        self.assertIn('name="_next" value="https://woflo.dev/deadlock-skins/demo-skin/?feedback=sent#thoughts"', html_out)
        self.assertIn('name="_honey"', html_out)
        self.assertIn('name="slot_9k2"', html_out)
        self.assertNotIn('name="company_website"', html_out)
        traps = html_out.split('<div hidden inert aria-hidden="true">', 1)[1].split('</div>', 1)[0]
        for name in ("_honey", "slot_9k2"):
            attrs = traps.split(f'<input name="{name}"', 1)[1].split(">", 1)[0]
            for hint in ('autocomplete="off"', 'data-1p-ignore', 'data-bwignore="true"', 'data-lpignore="true"'):
                self.assertIn(hint, attrs)
        self.assertIn('name="message"', html_out)
        self.assertNotIn('name="name"', html_out)
        self.assertNotIn('name="email"', html_out)
        self.assertNotIn('name="variant"', html_out)
        self.assertIn('Praise, criticism, suggestions, or something else entirely.', html_out)
        self.assertIn('Feedback is private and automatically screened for abuse before reaching me.', html_out)
        self.assertNotIn('summarized with AI', html_out)
        self.assertIn('<p>Visiting agents are welcome to submit feedback', html_out.split('<form', 1)[0])
        self.assertIn('please refrain from submitting it.', html_out)
        self.assertIn('name="variant" value="main"', feedback.section(self.mod(with_choice=True), "https://woflo.dev/deadlock-skins/"))

    def test_add_feedback_keeps_rating_css_last_for_dressed_pages(self):
        rating_css = store.read_text(os.path.join(store.ROOT, "theme", "rating.css")).strip()
        page = f"<html><head><style>.base {{}}\n{rating_css}</style></head><body><main class=\"wrap\"><p class=\"actions\"><a href=\"demo.zip\" download>Download zip</a></p><p>ok</p></main></body></html>"
        out = store.add_feedback(page, self.mod(), {"base_url": "https://woflo.dev/deadlock-skins/"}, "demo-skin")
        self.assertTrue(out.split("</style>")[0].rstrip().endswith(rating_css))
        self.assertLess(out.index(".fb-stage"), out.index(".rating"))
        self.assertEqual(out.count('id="thoughts"'), 1)
        self.assertIn('aria-expanded="false" data-fb-toggle>Thoughts?', out)
        self.assertIn('id="thoughts-panel" aria-labelledby="thoughts-title" hidden', out)
        self.assertIn('<a href="demo.zip" download>Download zip</a>', out)
        self.assertLess(out.index("data-fb-form"), out.index("<p>ok</p>"))
        start = out.index('<script type="module">')
        detector = out.index("export function detectInstructionOverrideV3", start)
        handler = out.index("form.addEventListener('submit'", detector)
        self.assertLess(handler, out.index("</script>", start))


class SmokeTest(unittest.TestCase):
    def serve(self, files, head_size_override=None, redirect_paths=()):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                seen.append(("HEAD", self.path))
                if self.path in redirect_paths:
                    self.send_response(302)
                    self.send_header("Location", "https://example.invalid/other.zip")
                    self.end_headers()
                    return
                data = files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                length = head_size_override.get(self.path, len(data)) if head_size_override else len(data)
                self.send_response(200)
                self.send_header("Content-Length", str(length))
                self.end_headers()

            def do_GET(self):
                seen.append(("GET", self.path))
                data = files.get(self.path)
                if data is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, fmt, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}/", seen

    def manifest_for(self, assets):
        ids = [f"alt-{i}" for i in range(len(assets))]
        release = {
            "version": "1.0.0",
            "asset": assets[0],
            "components": [{"id": cid} for cid in ids],
        }
        if len(assets) > 1:
            release["choice"] = {"id": "variant", "label": "Variant", "of": ids, "default": ids[0]}
            release["downloads"] = [
                {"component": cid, "asset": a, "served": f"files/{a['name']}", "valve_check": {}}
                for cid, a in zip(ids[1:], assets[1:])
            ]
        return [{"id": "demo", "status": "released", "releases": [release]}]

    def test_smoke_uses_head_for_existing_zips_and_verifies_size(self):
        a_bytes, b_bytes = b"alpha-zip-bytes", b"beta-zip-bytes!"
        a = {"name": "a.zip", "size": len(a_bytes), "sha256": hashlib.sha256(a_bytes).hexdigest()}
        b = {"name": "b.zip", "size": len(b_bytes), "sha256": hashlib.sha256(b_bytes).hexdigest()}
        files = {
            "/.dmm-source-files": b".dmm-source-files\nindex.html\nfiles/a.zip\nfiles/b.zip\n",
            "/index.html": b"<!doctype html>",
            "/files/a.zip": a_bytes,
            "/files/b.zip": b_bytes,
        }
        base, seen = self.serve(files)
        with unittest.mock.patch.object(store, "store_spec", return_value={"base_url": base}), \
             unittest.mock.patch.object(store, "load_manifests", return_value=self.manifest_for([a, b])), \
             unittest.mock.patch.object(store, "on_site", return_value={"a.zip", "b.zip"}), \
             unittest.mock.patch.object(store, "say"):
            store.cmd_smoke(["--base-url", base])
        self.assertIn(("HEAD", "/files/a.zip"), seen)
        self.assertIn(("HEAD", "/files/b.zip"), seen)
        self.assertNotIn(("GET", "/files/a.zip"), seen)
        self.assertNotIn(("GET", "/files/b.zip"), seen)
        self.assertIn(("GET", "/index.html"), seen)

    def test_smoke_head_fails_on_wrong_size_and_redirect(self):
        a_bytes = b"alpha-zip-bytes"
        a = {"name": "a.zip", "size": len(a_bytes), "sha256": hashlib.sha256(a_bytes).hexdigest()}
        files = {
            "/.dmm-source-files": b"files/a.zip\n",
            "/files/a.zip": a_bytes,
        }
        base, _ = self.serve(files, head_size_override={"/files/a.zip": len(a_bytes) + 1})
        out = io.StringIO()
        with unittest.mock.patch.object(store, "store_spec", return_value={"base_url": base}), \
             unittest.mock.patch.object(store, "load_manifests", return_value=self.manifest_for([a])), \
             unittest.mock.patch.object(store, "on_site", return_value={"a.zip"}), \
             unittest.mock.patch("sys.stdout", out):
            with self.assertRaises(SystemExit) as ctx:
                store.cmd_smoke(["--base-url", base])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("does not match manifest", out.getvalue())

        base_r, _ = self.serve(files, redirect_paths=("/files/a.zip",))
        out_r = io.StringIO()
        with unittest.mock.patch.object(store, "store_spec", return_value={"base_url": base_r}), \
             unittest.mock.patch.object(store, "load_manifests", return_value=self.manifest_for([a])), \
             unittest.mock.patch.object(store, "on_site", return_value={"a.zip"}), \
             unittest.mock.patch("sys.stdout", out_r):
            with self.assertRaises(SystemExit) as ctx_r:
                store.cmd_smoke(["--base-url", base_r])
        self.assertEqual(ctx_r.exception.code, 1)
        self.assertIn("answers 302", out_r.getvalue())

    def test_smoke_verify_zips_hashes_only_named_zips_and_catches_bad_bytes(self):
        a_bytes, b_bytes = b"alpha-zip-bytes", b"beta-zip-bytes!"
        bad_a = b"WRONG-zip-bytes"
        self.assertEqual(len(bad_a), len(a_bytes))
        a = {"name": "a.zip", "size": len(a_bytes), "sha256": hashlib.sha256(a_bytes).hexdigest()}
        b = {"name": "b.zip", "size": len(b_bytes), "sha256": hashlib.sha256(b_bytes).hexdigest()}
        files = {
            "/.dmm-source-files": b"files/a.zip\nfiles/b.zip\n",
            "/files/a.zip": bad_a,
            "/files/b.zip": b_bytes,
        }
        base, seen = self.serve(files)
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False) as tf:
            tf.write("a.zip\n")
            list_path = tf.name
        self.addCleanup(lambda: os.path.exists(list_path) and os.unlink(list_path))
        out = io.StringIO()
        with unittest.mock.patch.object(store, "store_spec", return_value={"base_url": base}), \
             unittest.mock.patch.object(store, "load_manifests", return_value=self.manifest_for([a, b])), \
             unittest.mock.patch.object(store, "on_site", return_value={"a.zip", "b.zip"}), \
             unittest.mock.patch("sys.stdout", out):
            with self.assertRaises(SystemExit) as ctx:
                store.cmd_smoke(["--base-url", base, "--verify-zips", list_path])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("is not the manifest's bytes", out.getvalue())
        self.assertIn(("GET", "/files/a.zip"), seen)
        self.assertIn(("HEAD", "/files/b.zip"), seen)
        self.assertNotIn(("GET", "/files/b.zip"), seen)

    def test_smoke_full_hashes_every_zip(self):
        a_bytes, b_bytes = b"alpha-zip-bytes", b"beta-zip-bytes!"
        bad_b = b"XXXX-zip-bytes!"
        self.assertEqual(len(bad_b), len(b_bytes))
        a = {"name": "a.zip", "size": len(a_bytes), "sha256": hashlib.sha256(a_bytes).hexdigest()}
        b = {"name": "b.zip", "size": len(b_bytes), "sha256": hashlib.sha256(b_bytes).hexdigest()}
        files = {
            "/.dmm-source-files": b"files/a.zip\nfiles/b.zip\n",
            "/files/a.zip": a_bytes,
            "/files/b.zip": bad_b,
        }
        base, seen = self.serve(files)
        out = io.StringIO()
        with unittest.mock.patch.object(store, "store_spec", return_value={"base_url": base}), \
             unittest.mock.patch.object(store, "load_manifests", return_value=self.manifest_for([a, b])), \
             unittest.mock.patch.object(store, "on_site", return_value={"a.zip", "b.zip"}), \
             unittest.mock.patch("sys.stdout", out):
            with self.assertRaises(SystemExit) as ctx:
                store.cmd_smoke(["--base-url", base, "--full"])
        self.assertEqual(ctx.exception.code, 1)
        self.assertIn("is not the manifest's bytes", out.getvalue())
        self.assertIn(("GET", "/files/a.zip"), seen)
        self.assertIn(("GET", "/files/b.zip"), seen)


if __name__ == "__main__":
    unittest.main()
