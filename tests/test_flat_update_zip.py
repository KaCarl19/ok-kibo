"""更新包的样子要和软件里带的更新程序对得上，不然便携包的用户升不了级。"""
import hashlib
import json
import logging
from pathlib import Path
import tempfile
import unittest
import zipfile

from pyappify import package_apply

from tools.flat_update_zip import flatten


class FlatUpdateZipTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.full, self.index = Path(folder.name, "full.zip"), Path(folder.name, "update.json")

    def build(self, files, listed=None):
        top = "ok-kibo/data/apps/ok-kibo/"
        with zipfile.ZipFile(self.full, "w") as out:
            out.writestr("ok-kibo/ok-kibo.cmd", "start")
            out.writestr(top + "app.json", "{}")
            for name in files:
                out.writestr(top + name, name)
            out.writestr(top + "pyappify-package.json", json.dumps(
                {"version": "v2.0.0", "files": {n: {"size": len(n), "sha256": hashlib.sha256(n.encode()).hexdigest()} for n in listed or files}}))
        self.index.write_text(json.dumps({"version": "v2.0.0", "full": {"file": "full.zip", "size": 1, "sha256": "x"}}), "utf-8")

    def test_the_bundled_updater_reads_it(self):
        self.build(["working/main.py", "python/python.exe"])
        with zipfile.ZipFile(self.full) as before, self.assertRaises(package_apply.ApplyError):
            package_apply.plan_changes(before, {"files": {}})            # 打包工具直接给的，带着的更新程序认不出
        flatten(self.index)
        with zipfile.ZipFile(self.full) as after:
            writes, deletes, _, package, partial = package_apply.plan_changes(after, {"files": {"working/old.py": {}}})
        self.assertEqual({"working/main.py", "python/python.exe", "pyappify-package.json"}, set(writes))
        self.assertEqual((["working/old.py"], "v2.0.0", False), (deletes, package["version"], partial))
        app = Path(self.index.parent, "app")                                 # 真的装一遍：换掉的、删掉的、用户自己的
        (app / "working/configs").mkdir(parents=True)
        for name in ("working/main.py", "working/old.py", "working/configs/mine.json", "app.json"):
            (app / name).write_text("老的", "utf-8")
        (app / "pyappify-package.json").write_text(json.dumps({"version": "v1.0.8", "files": {"working/main.py": {}, "working/old.py": {}}}), "utf-8")
        package_apply.apply_package(str(app), str(self.full), logging.getLogger("test"))
        self.assertEqual(["working/main.py", "老的", "老的"], [(app / n).read_text("utf-8") for n in ("working/main.py", "working/configs/mine.json", "app.json")])
        self.assertFalse((app / "working/old.py").exists())
        told = json.loads(self.index.read_text("utf-8"))["full"]
        self.assertEqual((self.full.stat().st_size, hashlib.sha256(self.full.read_bytes()).hexdigest()), (told["size"], told["sha256"]))

    def test_a_missing_file_stops_the_release(self):
        self.build(["working/main.py"], listed=["working/main.py", "working/gone.py"])
        self.assertRaises(ValueError, flatten, self.index)


if __name__ == "__main__":
    unittest.main()
