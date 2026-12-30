"""Keep cloudflare/files/src/allowed-files.json and R2 bucket `deadlock-skins` aligned with skins/*/manifest.json.

    python tools/sync_r2.py --write-allowlist
    python tools/sync_r2.py --check-allowlist
    python tools/sync_r2.py --upload [--assets DIR] [--check-url URL] [--jobs N]
    python tools/sync_r2.py --verify-live URL [--tries N]

Python 3.11+, standard library only (`--upload` calls `npx --yes wrangler@4.177.0 r2 object put --remote`).
"""
import argparse
import concurrent.futures
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
ALLOWLIST = ROOT / "cloudflare" / "files" / "src" / "allowed-files.json"
DEFAULT_BUCKET = "deadlock-skins"
CACHE_CONTROL = "public, max-age=31536000, immutable"
WRANGLER_PKG = "wrangler@4.177.0"
UA = "deadlock-skins-sync-r2"

sys.path.insert(0, str(ROOT / "tools"))
import store  # noqa: E402


def manifest_assets(root=ROOT):
    """Build {zip_name: {key, size, sha256, url}} from every released asset in skins/*/manifest.json."""
    problems = store.Problems()
    mods = store.load_manifests(problems, root=str(root))
    if problems.items:
        raise ValueError("manifest problems:\n" + "\n".join(problems.items))
    assets = {}
    for m in mods:
        for r in m["releases"]:
            for p in store.parts(r):
                a = p["asset"]
                name = a["name"]
                if any(c in name for c in ('"', "\\", "/", "\r", "\n", "\0")) or not name.endswith(".zip"):
                    raise ValueError(f"unsafe release zip filename: {name!r}")
                entry = {"key": f"files/{name}", "size": a["size"], "sha256": a["sha256"], "url": a["url"]}
                if name in assets and assets[name] != entry:
                    raise ValueError(f"conflicting manifest entries for {name}")
                assets[name] = entry
    return dict(sorted(assets.items()))


def manifest_allowlist(root=ROOT):
    return {
        name: {"key": info["key"], "size": info["size"], "sha256": info["sha256"]}
        for name, info in manifest_assets(root).items()
    }


def render_allowlist(allowed):
    return json.dumps(allowed, indent=2) + "\n"


def verify_local_file(path, expected_size, expected_sha256):
    if not path.is_file() or path.stat().st_size != expected_size:
        raise ValueError(f"{path}: missing or size does not match manifest ({expected_size})")
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != expected_sha256:
        raise ValueError(f"{path}: sha256 does not match manifest ({expected_sha256})")


def download_and_verify(url, dest, expected_size, expected_sha256):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=300) as resp, dest.open("wb") as out:
        for chunk in iter(lambda: resp.read(1 << 20), b""):
            out.write(chunk)
            h.update(chunk)
            size += len(chunk)
    if size != expected_size or h.hexdigest() != expected_sha256:
        raise ValueError(f"{url}: downloaded bytes do not match manifest (size={size}, sha256={h.hexdigest()})")


def remote_has_size(check_url, name, expected_size):
    url = check_url.rstrip("/") + "/" + urllib.parse.quote(name)
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            if resp.status != 200:
                return False
            raw = resp.headers.get("Content-Length")
            return raw is not None and int(raw) == expected_size
    except (urllib.error.HTTPError, urllib.error.URLError, ValueError, OSError):
        return False


def verify_live(check_url, assets, tries=1):
    missing = []
    for attempt in range(max(1, tries)):
        missing = [
            name for name, info in assets.items()
            if not remote_has_size(check_url, name, info["size"])
        ]
        if not missing or attempt == max(1, tries) - 1:
            break
        print(f"{len(missing)} zip(s) not yet matching on {check_url}; retrying in 15 s", flush=True)
        time.sleep(15)
    return missing


def find_local_zip(assets_dir, name, sha256):
    nested = assets_dir / sha256 / name
    if nested.is_file():
        return nested
    flat = assets_dir / name
    if flat.is_file():
        return flat
    return None


def upload_one(npx_cmd, bucket, assets_dir, name, entry, check_url):
    if check_url and remote_has_size(check_url, name, entry["size"]):
        return name, "exists", 0
    local = find_local_zip(assets_dir, name, entry["sha256"])
    tmp_dir = None
    try:
        if local is not None:
            verify_local_file(local, entry["size"], entry["sha256"])
        else:
            tmp_dir = tempfile.TemporaryDirectory(prefix="sync-r2-")
            local = pathlib.Path(tmp_dir.name) / name
            download_and_verify(entry["url"], local, entry["size"], entry["sha256"])
        env = dict(os.environ, WRANGLER_HIDE_BANNER="true")
        cmd = [
            npx_cmd, "--yes", WRANGLER_PKG, "r2", "object", "put",
            f"{bucket}/{entry['key']}",
            "--remote",
            "--file", str(local),
            "--content-type", "application/zip",
            "--content-disposition", f'attachment; filename="{name}"',
            "--cache-control", CACHE_CONTROL,
        ]
        for attempt in range(3):
            res = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace")
            if res.returncode == 0:
                return name, "uploaded", entry["size"]
            if attempt == 2:
                raise RuntimeError(f"{name} upload failed ({res.returncode}):\n{res.stdout}\n{res.stderr}")
            time.sleep(2 * (attempt + 1))
    finally:
        if tmp_dir is not None:
            tmp_dir.cleanup()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Sync Worker allowlist and R2 objects with manifests.")
    parser.add_argument("--allowlist", type=pathlib.Path, default=ALLOWLIST)
    parser.add_argument("--write-allowlist", action="store_true")
    parser.add_argument("--check-allowlist", action="store_true")
    parser.add_argument("--upload", action="store_true")
    parser.add_argument("--verify-live", default="")
    parser.add_argument("--tries", type=int, default=1)
    parser.add_argument("--bucket", default=DEFAULT_BUCKET)
    parser.add_argument("--assets", type=pathlib.Path, default=ROOT / ".cache" / "assets")
    parser.add_argument("--check-url", default="")
    parser.add_argument("--jobs", type=int, default=3)
    args = parser.parse_args(argv)

    if not (args.write_allowlist or args.check_allowlist or args.upload or args.verify_live):
        parser.error("choose at least one of --write-allowlist, --check-allowlist, --upload, --verify-live")

    assets = manifest_assets(ROOT)
    expected = {
        name: {"key": info["key"], "size": info["size"], "sha256": info["sha256"]}
        for name, info in assets.items()
    }
    expected_text = render_allowlist(expected)

    if args.write_allowlist:
        args.allowlist.parent.mkdir(parents=True, exist_ok=True)
        args.allowlist.write_text(expected_text, encoding="utf-8", newline="\n")
        print(f"wrote {len(expected)} entries to {args.allowlist}")

    if args.check_allowlist:
        actual_text = args.allowlist.read_text(encoding="utf-8") if args.allowlist.is_file() else ""
        if actual_text != expected_text:
            print(f"{args.allowlist} is out of date with skins/*/manifest.json; run python tools/sync_r2.py --write-allowlist",
                  file=sys.stderr)
            return 1
        print(f"ok: {len(expected)} entries match skins/*/manifest.json")

    if args.upload:
        npx_cmd = shutil.which("npx.cmd") or shutil.which("npx")
        if not npx_cmd:
            raise RuntimeError("npx not found on PATH")
        uploaded = skipped = total = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, args.jobs)) as ex:
            futs = [
                ex.submit(upload_one, npx_cmd, args.bucket, args.assets, name, entry, args.check_url)
                for name, entry in assets.items()
            ]
            for fut in concurrent.futures.as_completed(futs):
                name, status, sz = fut.result()
                if status == "uploaded":
                    uploaded += 1
                    total += sz
                else:
                    skipped += 1
                print(f"{status}: {name}" + (f" ({sz:,} B)" if sz else ""), flush=True)
        print(f"done: {uploaded} uploaded ({total:,} B), {skipped} already present")

    if args.verify_live:
        missing = verify_live(args.verify_live, assets, tries=args.tries)
        if missing:
            print("missing or mismatched on live R2 Worker:\n" + "\n".join(f"  - {n}" for n in missing), file=sys.stderr)
            return 1
        print(f"ok: {len(assets)}/{len(assets)} manifest zip(s) answered 200 with exact size at {args.verify_live}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
