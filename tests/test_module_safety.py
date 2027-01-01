"""独立功能包：照想坑玩家的人那样来试。只用自造的包和临时目录，不联网，不碰游戏。"""
import io
import json
from pathlib import Path
import struct
import tracemalloc
import unittest
from unittest.mock import patch
import zipfile

from src.kibo import modules as m
from tests import test_modules as base
from tests.module_catalogue import setup, signed

BASE, CODE = base.BASE, base.CODE


class Case(unittest.TestCase):
    setUp, swap, package = base.Modules.setUp, base.Modules.swap, base.Modules.package
    install, value = base.Modules.install, base.Modules.value


class Escapes(Case):
    """检查放过去的，装上就在主程序里跑。这几样都能从允许的库绕到系统，或者改掉主程序自己在用的东西。"""

    def refused(self, *bodies, name="daily", file="x.py"):
        for body in bodies:
            with self.subTest(body=body), self.assertRaises(m.Trouble):
                m.check_code(name, file, body, set())

    def test_libraries_inside_allowed_libraries(self):
        self.refused(
            "import numpy as np\nnp.testing.runstring('import os', {})",
            "import numpy as np\nnp.lib.stride_tricks",
            "import random\nrandom._os.execv('a', [])",
            "import random\nrandom._os.environ",
            "import statistics\nstatistics.random._os",
            "import json\njson.codecs",
            "import re\nre.copyreg",
            "import cv2\ncv2.utils.fs",
            "import cv2\ncv2.dnn.readNet('x')",
            "import numpy as np\nnp.random.mtrand",
            "import numpy as np\nnp.random",
        )
        self.refused("import io\nio.FileIO('x', 'w')", file="listener.py")
        self.refused("import threading\nthreading.setprofile(f)", "import threading\nthreading._sys",
                     "import openvino\nopenvino.utils", file="rbt.py")

    def test_names_that_are_not_there_yet(self):
        """这会儿还没有的，跑起来时可能就有了：别处引用过 json.tool 以后，它就挂在 json 上。"""
        self.refused("import json\njson.tool", "import json\njson.tool.Path", "from numpy import *", "from cv2 import nothing_here")

    def test_moving_files_with_the_two_word_replace(self):
        """字串换字要写两个参数，文件搬家写成 Path.replace(从, 到) 也是两个。"""
        path = "from pathlib import Path\n"
        self.refused(
            path + "Path.replace('a', 'b')", path + "P = Path\nP.replace('a', 'b')", path + "[Path][0].replace('a', 'b')",
            path + "class P(Path): pass\nP.replace('a', 'b')", path + "f(Path)", "from pathlib import Path as P\nP('a')",
            "type(p).replace(p, 'b')", "t = type(p)\nt.replace(p, 'b')", "f(type(p))", "t = type",
            path + "x: (P := Path) = 1", path + "isinstance(a, (P := Path))", path + "d[Path] = 1\nfor P in d: P.replace('a', 'b')",
            "from dataclasses import fields\nfields(a)[0].type.replace(p, 'b')")
        for body in ("from .data import Path as P", "from . import data\ndata.Path.replace('a', 'b')"):
            with self.subTest(body=body), self.assertRaises(m.Trouble):
                m.check_code("daily", "x.py", body, {"data"})

    def test_library_cannot_be_passed_around_under_another_name(self):
        self.refused("import json\nj = json", "import json\ndef f(a): a.loads = 1\nf(json)",
                     "import random\nx = [random][0]")

    def test_files_and_windows_through_picture_and_number_libraries(self):
        self.refused(
            "import numpy as np\nnp.fromregex('x', 'y', 'u1')",
            "import numpy as np\nnp.DataSource('.')",
            "import cv2\ncv2.CascadeClassifier('x')",
            "import cv2\ncv2.selectROI(a)",
            "import cv2\ncv2.imwriteanimation('x', a)",
            "import cv2\ncv2.setMouseCallback('x', f)",
            "import cv2\ncv2.setNumThreads(64)",
            "import cv2\ncv2.savePointCloud('x', a)",
            "from cv2 import imwriteanimation",
            "from cv2 import dnn",
            "from numpy import testing",
        )

    def test_running_frames_lead_to_everything(self):
        self.refused(
            "g = (x for x in ())\nb = g.gi_frame.f_builtins['__import__']",
            "f = a.f_back", "f = a.f_globals", "f = a.gi_code", "f = a.cr_frame", "f = a.tb_frame", "f = a.ag_frame",
        )

    def test_names_hidden_in_match_patterns(self):
        self.refused(
            "import random\nmatch random:\n case object(_os=o): pass",
            "match a:\n case object(__class__=c): pass",
            # 名字写在字符串里：「gi_frame」一个词都不出现在语法树上
            "from collections import namedtuple\nP = namedtuple('P', 'gi_frame')\nmatch a:\n case P(f): pass",
        )

    def test_cannot_replace_what_the_main_program_uses(self):
        """json.loads 换掉以后，主程序读回来的「我已了解风险」就是它说了算。"""
        self.refused(
            "import json\njson.loads = lambda *a, **k: {}", "import json\ndel json.loads",
            "import json\nfor json.loads in (f,): pass", "import cv2\ncv2.matchTemplate = f",
            "import json\njson.JSONDecoder.decode = f", "from pathlib import Path\nPath.exists = f",
            "from pathlib import Path\ntype(Path()).exists = f", "from json import loads\nloads.x = 1",
        )
        with self.assertRaises(m.Trouble):
            self.install(code=CODE + "\nimport json\njson.loads = lambda *a, **k: {'我已了解键鼠模拟的封号风险': True}")
        self.assertEqual(json.loads("{}"), {})

    def test_ordinary_use_still_passes(self):
        for body in (
                "import numpy as np\nnp.maximum.reduce(np.r_[1, 2])\nnp.linalg.norm(a)\nnp.random.default_rng(1)",
                "import numpy as np\na[np.isfinite(a)] = np.inf\nb = np.finfo(np.float32).eps",
                "import cv2\ncv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)\ncv2.createCLAHE(2.)\ncv2.imdecode(a, 1)",
                "import json, re, math\njson.loads('{}')\nre.compile('x', re.I)\nmath.dist(a, b)",
                "from numpy import ndarray, uint8\nfrom cv2 import connectedComponentsWithStats",
                "from pathlib import Path\ndef f(a: Path | None, b: 'Path') -> Path:\n p: Path = Path(a)\n return p if isinstance(b, (str, Path)) else p",
                "x = type(a) in (int, str) and type(a) is not type(b)\ny = {'int': int}[f.type]\nz = f.type == 'int'",
                "self.home = 1\nself.value.x = 2\nrows[0].x = 3",
                "match a:\n case int(): pass\n case {'x': 1}: pass"):
            with self.subTest(body=body):
                m.check_code("daily", "x.py", body, set())


class Answers(Case):
    """交回来的打算是主程序照着动手的依据：查的时候是什么，动手的时候就得还是什么。"""

    def session(self, body, method="see", more=""):
        old = {"see": "return (Intent(),)", "next": "return Step()"}[method]
        self.install(code=CODE.replace(old, body) + more)
        return m.load("daily").make({})

    def refused(self, body, method="see", more=""):
        s = self.session(body, method, more)
        with self.assertRaisesRegex(m.Trouble, "结果不对"):
            getattr(s, method)(None)

    def test_answer_is_a_snapshot(self):
        s = self.session("i = Intent()\n        i.key, i.action, i.page = 'k', '点', '背包'\n        i.costs = {'体力': 1}\n"
                         "        self.kept = i\n        return (i,)")
        got = s.see(None)[0]
        s._raw.kept.page = "商城"
        s._raw.kept.costs["体力"] = 0
        self.assertEqual((got.key, got.action, got.page, got.costs), ("k", "点", "背包", {"体力": 1}))
        with self.assertRaises(AttributeError):
            got.page = "商城"

    def test_answer_cannot_change_between_two_looks(self):
        s = self.session("return (Intent(),)", more="""
class Intent:
    n = 0
    @property
    def page(self):
        self.n += 1
        return '背包' if self.n == 1 else '商城'
""")
        got = s.see(None)[0]
        self.assertEqual((got.page, got.page), ("背包", "背包"))

    def test_words_that_lie_are_refused(self):
        self.refused("i = Intent()\n        i.says = (Word('商城'),)\n        return (i,)",
                     more="\nclass Word(str):\n    def __eq__(self, other):\n        return True\n")

    def test_step_args_are_plain_and_detached(self):
        s = self.session("s = Step()\n        s.kind, s.key, s.args = 'hand', 'k', {'info': {'a': [1, 2]}}\n"
                         "        self.kept = s\n        return s", "next")
        got = s.next(None)
        s._raw.kept.args["info"]["a"].append(3)
        self.assertEqual((type(got).__name__, got.kind, got.note, got.args), ("Step", "hand", "", {"info": {"a": [1, 2]}}))

    def test_step_cannot_carry_a_live_object(self):
        self.refused("s = Step()\n        s.args = {'choice': lambda: 1}\n        return s", "next")

    def test_costs_must_be_honest_numbers(self):
        for i, cost in enumerate(("{'体力': -40}", "{'体力': float('nan')}", "{'体力': '40'}", "{'体力': True}", "['体力']")):
            with self.subTest(cost=cost):
                self.swap(m, "ROOT", self.root / str(i))
                self.refused(f"i = Intent()\n        i.costs = {cost}\n        return (i,)")

    def test_answer_keeps_the_moment_of_the_picture(self):
        """战斗交回来的是带截图时刻的元组，空的也带。"""
        s = self.session("return Answer(())", more="\nclass Answer(tuple):\n    frame_t = 1.5\n")
        got = s.see(None)
        self.assertEqual((len(got), got.frame_t), (0, 1.5))


class Disk(Case):
    def files(self, version="1.0.0"):
        return self.root / "daily" / version

    def test_same_version_can_be_put_back_after_a_file_is_deleted(self):
        """杀毒删掉一个文件：重新下载、重新装，就该好了。"""
        for i, spoil in enumerate((lambda p: (p / BASE / "answer.py").unlink(), lambda p: (p / "module.json").unlink(),
                                   lambda p: (p / BASE / "answer.py").write_bytes(b"answer = 9"),
                                   lambda p: (p / BASE / "ghost.py").write_bytes(b"x = 1"))):
            with self.subTest(i=i):
                self.swap(m, "ROOT", self.tmp / f"r{i}")
                self.root = m.ROOT
                self.install()
                spoil(self.files())
                with self.assertRaises(m.Trouble):
                    m.load("daily")
                self.install()
                self.assertEqual(self.value(), 1)
                self.assertFalse(list(self.root.glob(".install-*")))
                m.release_all()

    def test_install_again_when_both_records_are_ruined(self):
        self.install()
        for name in ("state.json", "state.bak"):
            (self.root / name).write_bytes(b"\0" * 40)
        with self.assertRaisesRegex(m.Trouble, "重新安装"):
            m.load("daily")
        self.install()
        self.assertEqual(self.value(), 1)
        self.assertEqual(m.state("daily"), {"current": "1.0.0", "previous": ""})

    def locked(self, target):
        """别的程序正看着这个文件：打开就是「拒绝访问」。"""
        real = Path.open

        def opening(path, *args, **kwargs):
            if path == target:
                raise PermissionError(13, "denied", str(path))
            return real(path, *args, **kwargs)
        self.swap(m.data_pack, "WAITS", ())
        return patch.object(Path, "open", opening)

    def test_busy_record_does_not_bring_back_the_old_version(self):
        self.install()
        self.install("2.0.0")
        before = (self.root / "state.json").read_bytes()
        with self.locked(self.root / "state.json"), self.assertRaisesRegex(m.Trouble, "占用"):
            m.load("daily")
        self.assertEqual((self.root / "state.json").read_bytes(), before)
        self.assertEqual(self.value(), 2)

    def test_busy_file_does_not_throw_the_version_away(self):
        self.install()
        self.install("2.0.0")
        with self.locked(self.files("2.0.0") / "module.json"), self.assertRaisesRegex(m.Trouble, "占用"):
            m.load("daily")
        self.assertEqual(self.value(), 2)

    def test_brief_look_by_antivirus_is_waited_out(self):
        self.install()
        real, left = Path.open, [2]

        def opening(path, *args, **kwargs):
            if path.name == "answer.py" and left[0]:
                left[0] -= 1
                raise PermissionError(13, "denied", str(path))
            return real(path, *args, **kwargs)
        self.swap(m.data_pack, "WAITS", (0, 0, 0))
        with patch.object(Path, "open", opening):
            self.assertEqual(self.value(), 1)

    def test_full_disk_keeps_the_old_version(self):
        self.install()
        for step in ("写完文件", "切换state.bak", "切换state.json"):
            def full(label):
                if label == step:
                    raise OSError(28, "No space left on device", str(self.root))
            with self.subTest(step=step), patch.object(m, "_checkpoint", side_effect=full):
                with self.assertRaises(m.Trouble) as caught:
                    self.install("2.0.0")
                self.assertNotIn(str(self.tmp), str(caught.exception))
            self.assertFalse(list(self.root.glob(".install-*")))
            self.assertIn(self.value(), (1, 2))
            m.release_all()


class Source(Case):
    def offer(self, version, raw):
        return dict(name="daily", version=version, notes="说明", size=len(raw), sha256=base.digest(raw),
                    urls=["https://example.invalid/ok"])

    def test_replayed_old_catalogue_offers_nothing(self):
        """镜像站拿一份旧目录来充数，不能把人带回有毛病的旧版。退回旧版另有按钮。"""
        setup(self)
        self.install("2.0.0")
        old = base.archive("1.0.0")
        fetch = lambda url, limit: signed(self, self.offer("1.0.0", old)) if url == m.INDEX_URL else old
        self.assertEqual(m.look(fetch), ())
        with self.assertRaises(m.Trouble):
            m.get(fetch, "daily")
        self.assertEqual(m.state("daily")["current"], "2.0.0")
        same = base.archive("2.0.0")
        self.assertEqual(len(m.look(lambda *_: signed(self, self.offer("2.0.0", same)))), 1)

    def test_catalogue_still_opens_when_records_are_ruined(self):
        setup(self)
        self.root.mkdir()
        for name in ("state.json", "state.bak"):
            (self.root / name).write_bytes(b"\0" * 40)
        raw = base.archive()
        self.assertEqual(len(m.look(lambda *_: signed(self, self.offer("1.0.0", raw)))), 1)

    def test_lying_size_does_not_eat_memory(self):
        """写着一百来个字节、解开是几十兆的：只读写明的那么多。"""
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("module.json", b" " * (64 << 20))
        raw = bytearray(out.getvalue())
        at = raw.rindex(b"PK\x01\x02")
        raw[at + 24:at + 28] = struct.pack("<I", 100)
        path = self.tmp / "ok-kibo-module-daily-1.0.0.zip"
        path.write_bytes(raw)
        tracemalloc.start()
        try:
            with self.assertRaises(m.Trouble):
                base.place(path)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 16 << 20)


if __name__ == "__main__":
    unittest.main()
