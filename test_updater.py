import unittest
from unittest.mock import patch

import server
import updater

ASSETS = [
    {"name": "EPUBGenerator-Setup.exe", "browser_download_url": "https://github.com/o/r/releases/download/v2/EPUBGenerator-Setup.exe"},
    {"name": "EPUBGenerator-mac-apple-silicon.dmg", "browser_download_url": "https://github.com/o/r/releases/download/v2/a.dmg"},
    {"name": "EPUBGenerator-mac-intel.dmg", "browser_download_url": "https://github.com/o/r/releases/download/v2/i.dmg"},
]


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        updater._cache.update(at=0.0, value=None)

    def test_version_comparison(self):
        self.assertTrue(updater.is_newer("v1.10.0", "1.9.9"))
        self.assertTrue(updater.is_newer("1.0.1", "1.0.0"))
        self.assertFalse(updater.is_newer("v1.0.0", "1.0.0"))
        self.assertFalse(updater.is_newer("0.9", "1.0.0"))
        self.assertFalse(updater.is_newer("nightly", "1.0.0"))

    def test_picks_the_installer_for_this_computer(self):
        self.assertEqual(updater.pick_asset(ASSETS, "win32")["name"], "EPUBGenerator-Setup.exe")
        self.assertEqual(updater.pick_asset(ASSETS, "darwin", "arm64")["name"], "EPUBGenerator-mac-apple-silicon.dmg")
        self.assertEqual(updater.pick_asset(ASSETS, "darwin", "x86_64")["name"], "EPUBGenerator-mac-intel.dmg")
        self.assertIsNone(updater.pick_asset(ASSETS, "linux"))

    def test_reports_a_newer_release(self):
        release = {"tag_name": "v2.0.0", "body": "Novedades", "html_url": "https://github.com/o/r/releases/v2", "assets": ASSETS}
        with patch.object(updater, "GITHUB_REPO", "o/r"), patch.object(updater, "_fetch_latest", return_value=release):
            found = updater.check()
        self.assertTrue(found["available"])
        self.assertEqual(found["version"], "2.0.0")

    def test_no_news_when_current_offline_or_unconfigured(self):
        with patch.object(updater, "GITHUB_REPO", "o/r"), patch.object(updater, "_fetch_latest", return_value={"tag_name": "v1.0.0", "assets": []}):
            self.assertFalse(updater.check()["available"])
        updater._cache.update(at=0.0, value=None)
        with patch.object(updater, "GITHUB_REPO", "o/r"), patch.object(updater, "_fetch_latest", side_effect=OSError):
            self.assertFalse(updater.check()["available"])
        with patch.object(updater, "GITHUB_REPO", ""):
            self.assertFalse(updater.check(force=True)["available"])

    def test_refuses_downloads_from_other_places(self):
        with patch.object(updater, "GITHUB_REPO", "o/r"):
            for url in ("http://github.com/o/r/x.exe", "https://evil.example/o/r/x.exe", "https://github.com/other/repo/x.exe", ""):
                with self.assertRaises(updater.UpdateError, msg=url):
                    updater.install({"asset_url": url})

    def test_only_the_desktop_app_checks(self):
        client = server.app.test_client()
        with patch.object(updater, "check", return_value={"available": True}):
            self.assertFalse(client.get("/api/update", headers={"Host": "127.0.0.1"}).get_json()["available"])


if __name__ == "__main__":
    unittest.main()
