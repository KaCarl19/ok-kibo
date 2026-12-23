import unittest
from unittest.mock import patch

from tools.check_preview import check


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.beta = "v1.0.9-beta.1"
        self.base = "v1.0.8"
        self.preview = dict(tagName=self.beta, isLatest=False, isDraft=True, isPrerelease=True, assets=[])
        self.latest = dict(tagName=self.base, isLatest=True, isDraft=False, isPrerelease=False, assets=[])
        self.indexes = {}
        self.preview["assets"] += [dict(name="ok-kibo-setup-1.0.9-beta.1.exe"), dict(name="ok-kibo-portable-1.0.9-beta.1.7z")]
        for p in ("China", "Global"):
            full = f"ok-kibo-win32-{p}-full-1.0.8.zip"
            self.latest["assets"].append(dict(name=full))
            self.indexes[p] = dict(version=self.base, full=dict(file=full))

    def verify(self):
        check(self.preview, self.latest, self.indexes, self.beta, self.base)

    def test_isolated(self):
        self.verify()

    def test_no_update_assets(self):
        self.preview["assets"].append(dict(name="index.json"))
        self.assertRaises(ValueError, self.verify)

    def test_both_files_required(self):
        both = self.preview["assets"]
        for left in both:
            self.preview["assets"] = [left]
            self.assertRaises(ValueError, self.verify)
        self.preview["assets"] = both[::-1]                 # 谁先传上去都行
        self.verify()
        self.preview["assets"] = [both[0], dict(name="ok-kibo-portable-1.0.9-beta.2.7z")]
        self.assertRaises(ValueError, self.verify)

    def test_latest_flags_required(self):
        self.latest.pop("isLatest")
        self.assertRaises(ValueError, self.verify)

    def test_wrong_latest_index(self):
        self.indexes["Global"]["version"] = self.beta
        self.assertRaises(ValueError, self.verify)

    def test_swapped_profiles(self):
        self.indexes["China"]["full"] = self.indexes["Global"]["full"]
        self.assertRaises(ValueError, self.verify)

    def test_missing_delta(self):
        self.indexes["China"]["deltas"] = [dict(file="unknown.zip")]
        self.assertRaises(ValueError, self.verify)

    def test_real_updater_offline(self):
        from pyappify import package_update as updater
        package = dict(version=self.base, repository="offline/test", index_name="index.json")
        releases = [dict(tag_name=self.beta, prerelease=True, assets=[dict(name="index.json")]),
                    dict(tag_name=self.base, assets=[dict(name="index.json")])]
        with patch.object(updater, "find_app_dir", return_value="."), \
                patch.object(updater, "read_package", return_value=package), \
                patch.object(updater, "_read_settings", return_value={}), \
                patch.object(updater, "_github_headers", return_value={}), \
                patch.object(updater, "get_logger"), patch.object(updater, "_get_json") as fetch:
            fetch.return_value = releases
            entries = updater.get_version_list(release_only=True)
            self.assertEqual([e["version"] for e in entries], [self.base])
            releases[0]["assets"] = self.preview["assets"]
            self.assertEqual(len(updater.get_version_list(release_only=False)), 1)
            package["version"] = self.beta
            entries = updater.get_version_list()
            self.assertEqual([e["version"] for e in entries], [self.beta, self.base])
            self.assertEqual(entries[0]["relation"], "current")
            # 1.0.24 对含 beta 的比较返回 other，不能把旧正式版当作升级。
            self.assertIn(entries[1]["relation"], ("older", "other"))
            package["version"] = self.base
            fetch.side_effect = [OSError(), self.indexes["China"]]
            self.assertEqual(updater.get_version_list()[0]["relation"], "current")
            fetch.side_effect = [OSError(), OSError()]
            self.assertRaises(updater.PackageUpdateError, updater.get_version_list)
