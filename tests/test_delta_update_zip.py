"""增量更新包：真的用软件里带的更新程序套一遍，要和装整包一模一样；对不上的要退回整包。"""
from fnmatch import fnmatchcase
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from pyappify import package_apply, package_update

from src.kibo import update_fit
from tools import delta_update_zip as tool

SAME = {f"python/lib/{k}.dll": bytes([k]) * 9000 for k in range(9)}
OLD = SAME | {"working/main.py": b"old main", "working/gone.py": b"gone", "working/old/deep.py": b"deep", "working/same.py": b"same"}
NEW = SAME | {"working/main.py": b"new main!", "working/fresh/新的.py": "加的".encode(), "working/same.py": b"same"}
INDEX = "ok-kibo-win32-China-update.json"
LOG = logging.getLogger("quiet")
LOG.addHandler(logging.NullHandler())
LOG.propagate = False


def manifest(version, files):
    return {"version": version, "app": "ok-kibo", "profile": "China", "index_name": INDEX, "update": {"sources": [{"type": "http", "url": "https://x.example/"}]},
            "files": {name: {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()} for name, data in files.items()}}


def full_zip(path, version, files, top=""):
    with zipfile.ZipFile(path, "w") as out:                     # 不压：看得出省了多少
        for name, data in files.items():
            out.writestr(top + name, data)
        out.writestr(top + tool.PACKAGE, json.dumps(manifest(version, files)))


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.index = self.release("v1.2.3", NEW)

    def release(self, version, files, top=""):
        """一次发布：整包和它的 update.json。"""
        where = self.root / version
        where.mkdir()
        full = where / f"ok-kibo-win32-China-full-{version}.zip"
        full_zip(full, version, files, top)
        (where / INDEX).write_text(json.dumps({"version": version, "notes": "说明", "full": {
            "file": full.name, "size": full.stat().st_size, "sha256": hashlib.sha256(full.read_bytes()).hexdigest()}}), "utf-8")
        return where / INDEX

    def installed(self, name="app", files=OLD):
        """装好的旧版，还有用户自己的东西。"""
        app = self.root / name
        for file, data in (files | {"working/user_data/mine.json": b"mine", "app.json": b"{}"}).items():
            (app / file).parent.mkdir(parents=True, exist_ok=True)
            (app / file).write_bytes(data)
        (app / tool.PACKAGE).write_text(json.dumps(manifest("v1.2.2", files)), "utf-8")
        return app

    def inside(self, app):
        return {p.relative_to(app).as_posix(): p.read_bytes() for p in app.rglob("*") if p.is_file() and ".update" not in p.parts}

    def full(self):
        return self.index.with_name(self.told()["full"]["file"])

    def told(self):
        return json.loads(self.index.read_text("utf-8"))


class DeltaTests(Case):
    def test_the_result_is_the_same_as_the_whole_package(self):
        delta = tool.make(self.index, manifest("v1.2.2", OLD))
        one, two = self.installed("one"), self.installed("two")
        package_apply.apply_package(str(one), str(delta), LOG)
        package_apply.apply_package(str(two), str(self.full()), LOG)
        self.assertEqual(self.inside(two), self.inside(one))
        self.assertEqual(NEW | {"working/user_data/mine.json": b"mine", "app.json": b"{}"}, {k: v for k, v in self.inside(one).items() if k != tool.PACKAGE})
        with zipfile.ZipFile(delta) as small:
            self.assertEqual({tool.CHANGES, tool.PACKAGE, "working/main.py", "working/fresh/新的.py"}, set(small.namelist()), "没改的不带")

    def test_the_index_says_what_is_really_there(self):
        tool.make(self.index, manifest("v1.2.1", OLD))
        tool.make(self.index, manifest("v1.2.2", OLD))
        tool.make(self.index, manifest("v1.2.2", OLD))              # 重跑一次，不能记成两份
        told = self.told()
        self.assertEqual((["v1.2.1", "v1.2.2"], "说明"), ([one["from"] for one in told["deltas"]], told["notes"]))
        self.assertEqual({p.name for p in self.index.parent.iterdir()}, {INDEX, told["full"]["file"], *(one["file"] for one in told["deltas"])}, "别的一个都不留")
        for one in told["deltas"]:
            data = self.index.with_name(one["file"]).read_bytes()
            self.assertEqual((one["size"], one["sha256"]), (len(data), hashlib.sha256(data).hexdigest()))
            self.assertRegex(one["file"], r"^ok-kibo-win32-China-update-v1\.2\.3-from-v1\.2\.\d\.zip$")

    def update(self, app):
        """真的更新程序，只把上网那两下换成读本机的文件。返回 (下了哪几个, 它备下的活)。"""
        took = []

        def download(url, target, sha256, timeout, exit_event, log):
            took.append(url.rpartition("/")[2])
            shutil.copyfile(self.index.with_name(took[-1]), target)
            self.assertEqual(sha256, hashlib.sha256(Path(target).read_bytes()).hexdigest())
        with patch.object(package_update, "find_app_dir", lambda: str(app)), patch.object(package_update, "_download", download), \
                patch.object(package_update, "_get_json", lambda url, timeout: self.told()):
            done = package_update.update_to_version("v1.2.3", start=False)
        return took, json.loads(Path(done["job_path"]).read_text("utf-8"))

    def test_the_updater_takes_the_small_one(self):
        delta = tool.make(self.index, manifest("v1.2.2", OLD))
        took, job = self.update(self.installed())
        self.assertEqual(([delta.name], "incremental"), (took, job["kind"]))
        self.assertTrue(job["full_fallback"]["url"].endswith(self.told()["full"]["file"]), "套到一半不对，还有整包可退")

    def test_a_changed_or_missing_file_means_the_whole_package(self):
        delta = tool.make(self.index, manifest("v1.2.2", OLD))
        for n, spoil in enumerate((lambda p: p.write_bytes(b"MY  main"), lambda p: p.unlink())):
            app = self.installed(f"app{n}")
            spoil(app / "working/main.py")
            with self.subTest(n), patch.object(package_update, "get_logger", lambda: LOG):
                took, job = self.update(app)
                self.assertEqual(([delta.name, self.told()["full"]["file"]], "full"), (took, job["kind"]))
                package_apply.apply_package(str(app), job["package_path"], LOG)
                self.assertEqual(NEW["working/main.py"], (app / "working/main.py").read_bytes())

    def test_a_file_the_update_does_not_touch_counts_too(self):
        """杀毒软件隔离了一个 dll、他改过说明书：更新程序自己要等软件关了才发现，再在黑窗口里下整包，看着像卡死。要在软件里就下好。"""
        delta, full = tool.make(self.index, manifest("v1.2.2", OLD)), self.told()["full"]["file"]
        self.enterContext(patch.object(package_update, "_fits_installed", package_update._fits_installed))
        update_fit.arm()
        update_fit.arm()                                            # 叫两次也只包一层
        for why, spoil in (("缺了", lambda p: p.unlink()), ("变大了", lambda p: p.write_bytes(b"mine" * 9)), ("成了文件夹", lambda p: (p.unlink(), p.mkdir()))):
            app = self.installed(why)
            spoil(app / "working/same.py")
            with self.subTest(why), patch.object(update_fit.logger, "warning") as said:
                took, job = self.update(app)
                self.assertEqual(([delta.name, full], "full"), (took, job["kind"]))
                said.assert_called_once()
                if why != "成了文件夹":
                    package_apply.apply_package(str(app), job["package_path"], LOG)
                    self.assertEqual(b"same", (app / "working/same.py").read_bytes(), "整包还能把它补好")
        app = self.installed("好的")
        (app / "working/gone.py").write_bytes(b"gone")
        self.assertEqual(([delta.name], "incremental"), (lambda took, job: (took, job["kind"]))(*self.update(app)), "都对得上的照旧只下小的")

    def test_only_what_the_updater_would_check_anyway(self):
        """他自己多放的文件、这次要删要改的，不归这里管；看不成就听更新程序的，不能因此更新不了。"""
        delta = tool.make(self.index, manifest("v1.2.2", OLD))
        app = self.installed()
        self.assertTrue(update_fit.fits(str(app), str(delta)))
        self.assertTrue(update_fit.fits(str(app), str(self.full())), "整包自己会补")
        with patch.object(update_fit.logger, "warning"):
            self.assertTrue(update_fit.fits(str(app), str(app / "没有.zip")))

    def test_not_worth_it(self):
        self.assertIsNone(tool.make(self.index, manifest("v1.0.0", {"working/main.py": b"x"})))
        self.assertNotIn("deltas", self.told())
        self.assertEqual(2, len(list(self.index.parent.iterdir())))


class FetchTests(Case):
    """从公开的发布里只取旧版的清单。"""

    def web(self, broken=()):
        asked = []

        def get(url, headers=None):
            asked.append((url, (headers or {}).get("Range")))
            if "/releases?" in url:
                rows = [("v1.2.3", 1, 0), ("v1.2.2", 0, 0), ("v1.3.0-beta.1", 0, 1), ("v1.1.2", 0, 0), ("v1.2.1", 0, 0), ("v1.0.8", 0, 0), ("v1.3.0", 0, 0)]
                return json.dumps([{"tag_name": tag, "draft": bool(draft), "prerelease": bool(early)} for tag, draft, early in rows]).encode()
            version, name = url.split("/")[-2:]
            if version in broken:
                raise OSError("404")
            data = (self.root / version / name).read_bytes()
            if not (headers or {}).get("Range"):
                return data
            start, end = headers["Range"].removeprefix("bytes=").split("-")
            return data[int(start):int(end) + 1]
        return get, asked

    def test_three_before_this_one(self):
        get, _ = self.web()
        self.assertEqual(["v1.2.2", "v1.2.1", "v1.1.2"], tool.released("v1.2.3", get))

    def test_only_the_list_is_downloaded(self):
        big = OLD | {"python/big.bin": bytes(5 << 20)}
        for version, top in (("v1.2.2", ""), ("v1.0.8", "ok-kibo/data/apps/ok-kibo/")):
            self.release(version, big, top)
            get, asked = self.web()
            with self.subTest(version):
                self.assertEqual(manifest(version, big), tool.old_manifest(version, INDEX, get))
                took = sum(int(b) - int(a) + 1 for a, b in (row[1].removeprefix("bytes=").split("-") for row in asked if row[1]))
                self.assertLess(took, 3 << 20)

    def test_a_server_that_sends_everything_is_refused(self):
        self.release("v1.2.2", OLD)
        get, _ = self.web()
        with self.assertRaises((OSError, zipfile.BadZipFile)):
            tool.old_manifest("v1.2.2", INDEX, lambda url, headers=None: get(url))

    def test_one_that_fails_never_stops_the_release(self):
        self.release("v1.2.2", OLD)
        self.release("v1.1.2", OLD)
        get, _ = self.web(broken=("v1.2.1",))
        with patch("builtins.print") as said:
            tool.main([self.index], get)
        self.assertEqual(["v1.2.2", "v1.1.2"], [one["from"] for one in self.told()["deltas"]])
        self.assertIn("从 v1.2.1 升的没做成", str(said.call_args_list))
        with patch("builtins.print"):
            tool.main([self.index], lambda url, headers=None: (_ for _ in ()).throw(OSError("断网")))


class WorkflowTests(unittest.TestCase):
    def test_wired_into_the_release(self):
        """排在改样子的后面、核对文件名的前面；名单照真做出来的算；Mirror酱 只拿整包，它自己会算增量。"""
        flows = Path(__file__).resolve().parents[1] / ".github/workflows"
        text = (flows / "build.yml").read_text("utf-8")
        places = [text.index(part) for part in ("python tools/flat_update_zip.py", "python tools/delta_update_zip.py", ".deltas.file", "$wanted = ")]
        self.assertEqual(sorted(places), places)
        after = text[places[1]:].splitlines()[1]
        self.assertNotIn("throw", after, "做不成不能拦住发布")
        patterns = re.findall(r"filename: '(\S+)'", (flows / "mirrorchyan_uploading.yml").read_text("utf-8"))
        self.assertEqual([], [p for p in patterns if fnmatchcase("ok-kibo-win32-China-update-v1.2.3-from-v1.2.2.zip", p)])


if __name__ == "__main__":
    unittest.main()
