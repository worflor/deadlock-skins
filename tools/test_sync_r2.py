"""Tests for tools/sync_r2.py (no network, no R2)."""
import hashlib
import os
import pathlib
import sys
import tempfile
import unittest
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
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
        entry = {"key": "files/a.zip", "size": 123, "sha256": "0" * 64}
        with unittest.mock.patch.object(sync_r2, "remote_has_size", return_value=True), \
             unittest.mock.patch.object(sync_r2.subprocess, "run") as run_mock:
            res = sync_r2.upload_one("npx", "deadlock-skins", pathlib.Path("."), "a.zip", entry, "https://example.dev/files")
        self.assertEqual(res, ("a.zip", "exists", 0))
        run_mock.assert_not_called()

    def test_check_allowlist_fails_on_drift(self):
        with tempfile.TemporaryDirectory() as tmp:
            stale = pathlib.Path(tmp) / "allowed-files.json"
            stale.write_text("{}\n", encoding="utf-8")
            rc = sync_r2.main(["--allowlist", str(stale), "--check-allowlist"])
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
