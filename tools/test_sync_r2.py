"""Tests for tools/sync_r2.py (no network, no R2)."""
import hashlib
import io
import os
import pathlib
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import store  # noqa: E402
import sync_r2  # noqa: E402


class SyncR2Test(unittest.TestCase):
    def test_allowlist_matches_repo_manifests(self):
        expected = sync_r2.render_allowlist(sync_r2.manifest_allowlist(sync_r2.ROOT))
        actual = sync_r2.ALLOWLIST.read_text(encoding="utf-8")
        self.assertEqual(actual, expected)

    def test_verify_local_file_checks_size_and_sha256(self):
        data = b"sample-zip-payload"
        sha = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            p = pathlib.Path(tmp) / "a.zip"
            p.write_bytes(data)
            sync_r2.verify_local_file(p, len(data), sha)
            with self.assertRaises(ValueError):
                sync_r2.verify_local_file(p, len(data) + 1, sha)
            with self.assertRaises(ValueError):
                sync_r2.verify_local_file(p, len(data), "0" * 64)

    def test_upload_one_skips_when_remote_matches_size(self):
        entry = {"key": "files/a.zip", "size": 123, "sha256": "0" * 64, "url": "https://example.invalid/a.zip"}
        with unittest.mock.patch.object(sync_r2, "remote_has_size", return_value=True), \
             unittest.mock.patch.object(sync_r2.subprocess, "run") as run_mock:
            res = sync_r2.upload_one("npx", "deadlock-skins", pathlib.Path("."), "a.zip", entry, "https://example.dev/files")
        self.assertEqual(res, ("a.zip", "exists", 0))
        run_mock.assert_not_called()

    def test_upload_one_downloads_from_github_url_when_uncached(self):
        data = b"github-release-zip"
        sha = hashlib.sha256(data).hexdigest()
        entry = {"key": "files/a.zip", "size": len(data), "sha256": sha, "url": "https://example.invalid/a.zip"}
        fake_resp = unittest.mock.MagicMock()
        fake_resp.__enter__.return_value = io.BytesIO(data)
        fake_resp.__exit__.return_value = False
        ok_proc = unittest.mock.Mock(returncode=0, stdout="", stderr="")
        with tempfile.TemporaryDirectory() as tmp, \
             unittest.mock.patch.object(sync_r2, "remote_has_size", return_value=False), \
             unittest.mock.patch.object(sync_r2.urllib.request, "urlopen", return_value=fake_resp), \
             unittest.mock.patch.object(sync_r2.subprocess, "run", return_value=ok_proc) as run_mock:
            res = sync_r2.upload_one("npx", "deadlock-skins", pathlib.Path(tmp), "a.zip", entry, "https://example.dev/files")
        self.assertEqual(res, ("a.zip", "uploaded", len(data)))
        run_mock.assert_called_once()

    def test_verify_live_reports_missing_zips(self):
        assets = {
            "a.zip": {"key": "files/a.zip", "size": 10, "sha256": "0" * 64, "url": "https://example.invalid/a.zip"},
            "b.zip": {"key": "files/b.zip", "size": 20, "sha256": "1" * 64, "url": "https://example.invalid/b.zip"},
        }
        with unittest.mock.patch.object(sync_r2, "remote_has_size", side_effect=lambda u, n, s: n == "a.zip"):
            missing = sync_r2.verify_live("https://example.dev/files", assets, tries=1)
        self.assertEqual(missing, ["b.zip"])

    def test_check_allowlist_fails_on_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = pathlib.Path(tmp) / "allowed-files.json"
            stale.write_text("{}\n", encoding="utf-8")
            rc = sync_r2.main(["--allowlist", str(stale), "--check-allowlist"])
        self.assertEqual(rc, 1)

    def test_store_write_r2_allowlist_matches_sync_r2(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = pathlib.Path(tmp) / "allowed-files.json"
            target.write_text("{}\n", encoding="utf-8")
            self.assertTrue(store.write_r2_allowlist(root=str(sync_r2.ROOT), path=str(target)))
            self.assertEqual(target.read_text(encoding="utf-8"), sync_r2.ALLOWLIST.read_text(encoding="utf-8"))
            missing = pathlib.Path(tmp) / "absent.json"
            self.assertFalse(store.write_r2_allowlist(root=str(sync_r2.ROOT), path=str(missing)))


if __name__ == "__main__":
    unittest.main()
