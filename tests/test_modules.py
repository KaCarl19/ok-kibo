"""独立功能包。只生成临时假仓库、临时包和临时安装目录。"""
import hashlib
import io
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from src.kibo import modules as m
from tools import build_module as builder


BASE = "ok_kibo_daily/"
CODE = """from dataclasses import dataclass
from .answer import answer
API = 1

@dataclass
class Setup:
    value: int = 0

@dataclass
class View:
    frame: object
    t: float
    words: tuple = ()

@dataclass
class State:
    where: str

class Intent:
    pass

class Step:
    pass

class Job:
    def __init__(self, setup):
        self.value = setup.value

    def next(self, state):
        return Step()

    def see(self, view):
        return (Intent(),)

    def lost(self, why):
        pass

    def pressed(self, *args):
        pass

    def report(self):
        return dict(rows=[], total={'value': answer + self.value})
"""
CHECK = """import unittest
class Privacy(unittest.TestCase):
    def test_clean(self):
        self.assertTrue(True)
"""


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


@m._public
def place(path):
    """只测原来拆包和切换的用例，直接交给底层。公开安装入口另用带签名的清单测。"""
    return m._place(path, m._read(path, m.MAX_ARCHIVE))


def archive(version="1.0.0", code=CODE, *, extra=None, amend=None):
    files = {BASE + "__init__.py": code.encode(), BASE + "answer.py": f"answer = {int(version[0])}".encode(),
             "models/test.bin": b"abc"}
    files.update(extra or {})
    card = {"name": "daily", "version": version, "API": 1, "min_app": "1.2.0",
            "needs_game_data": False, "game_version": "",
            "files": {p: {"size": len(raw), "sha256": digest(raw)} for p, raw in files.items()}}
    if amend:
        amend(card, files)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("module.json", json.dumps(card))
        for name, raw in files.items():
            z.writestr(name, raw)
    return out.getvalue()


class Cut(BaseException):
    pass


class Modules(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name)
        self.root = self.tmp / "modules"
        self.swap(m, "ROOT", self.root)
        self.swap(m, "APP_VERSION", "1.10.0")
        self.swap(m, "GAME_VERSION", "game")
        self.swap(m, "READY", True)
        self.swap(m, "SWITCHES", {k: True for k in m.NAMES})
        self.swap(m.logger, "disabled", True)
        self.addCleanup(m.release_all)

    def swap(self, obj, key, value):
        change = patch.object(obj, key, value)
        change.start()
        self.addCleanup(change.stop)

    def package(self, version="1.0.0", *args, **kwargs):
        path = self.tmp / f"ok-kibo-module-daily-{version}.zip"
        path.write_bytes(archive(version, *args, **kwargs))
        return path

    def install(self, *args, **kw):
        return place(self.package(*args, **kw))

    def value(self):
        return m.load("daily").make({}).report()["total"]["value"]

    def test_install_and_switches(self):
        self.install()
        self.assertEqual(self.value(), 1)
        h = m.load("daily")
        self.assertEqual((h.name, h.version, h.api), ("daily", "1.0.0", 1))
        self.assertEqual(h.info()["name"], "daily")
        self.assertEqual(h.make({"value": 4}).report()["total"]["value"], 5)
        session = h.make({})
        self.assertEqual(len(session.see(None)), 1)
        self.assertEqual(type(session.next(None)).__name__, "Step")
        self.assertIsNone(session.pressed("k", 0, True))
        self.assertIsNone(session.lost("暂停"))
        self.assertFalse(list(self.root.rglob("*.pyc")))
        for flag in ("master", "single"):
            m.READY = flag == "single"
            m.SWITCHES["daily"] = flag == "master"
            with self.assertRaises(m.Trouble):
                m.load("daily")
            with self.assertRaises(m.Trouble):
                session.report()

    def test_info_uses_installed_files_and_beijing_time(self):
        package = self.package()
        # 包文件可能很早就下载了，不能拿它的日期冒充安装时间。
        old = datetime(2001, 1, 1, tzinfo=timezone.utc).timestamp()
        os.utime(package, (old, old))
        start = datetime.now(timezone.utc) - timedelta(seconds=2)
        place(package)
        end = datetime.now(timezone.utc) + timedelta(seconds=2)
        where = self.root / "daily/1.0.0"
        size = sum(p.stat().st_size for p in where.rglob("*") if p.is_file())
        handle = m.load("daily")
        info = handle.info()
        self.assertNotIn("files", info)
        self.assertIs(type(info["size"]), int)
        self.assertEqual(info["size"], size)
        self.assertNotEqual(size, package.stat().st_size)
        when = datetime.fromisoformat(info["installed_at"])
        self.assertEqual(when.utcoffset(), timedelta(hours=8))
        self.assertLessEqual(start, when)
        self.assertLessEqual(when, end)
        info["size"] = 0
        self.assertEqual(handle.info()["size"], size)

    def test_info_stays_with_version_after_restart_and_rollback(self):
        self.install()
        first = m.load("daily").info()
        self.install("2.0.0", extra={"models/other.bin": b"longer"})
        second = m.load("daily").info()
        self.assertGreater(second["size"], first["size"])
        m.release_all()
        m.rollback("daily")
        self.assertEqual(m.load("daily").info(), first)
        m.release_all()
        self.install()
        self.assertEqual(m.load("daily").info(), first)
        m.rollback("daily")
        self.assertEqual(m.load("daily").info(), second)

    def test_zip_names_and_types(self):
        for name in ("../up.py", "/bad", "D:/x", "a\\b", BASE+"../x.py", BASE+"a:b",
                     BASE+"trailing. ", BASE+"con.py", BASE+"tests/a.py", BASE+"local/x.py",
                     BASE+"answer.PY", BASE+"x.pyd", "ok_kibo_events/x.py", "local/x.bin",
                     "packs/p.json", "out/u.json", "tests/test_x.py", "combos/nul.json"):
            with self.subTest(name=name), self.assertRaises(m.Trouble):
                self.install(extra={name: b"x"})
        self.assertFalse((self.tmp / "up.py").exists())
        def link(c, files):
            info = zipfile.ZipInfo("models/test.bin")
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            files[info] = files.pop("models/test.bin")
        with self.assertRaises(m.Trouble):
            self.install(amend=link)
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            path = self.package()
            with zipfile.ZipFile(path, "a") as z:
                z.writestr(BASE+"answer.py", "answer=2")
        with self.assertRaises(m.Trouble):
            place(path)

    def test_integrity_and_compatibility(self):
        self.install()
        for alteration in (
                lambda c, f: c.update(API=True), lambda c, f: c.update(API=2),
                lambda c, f: c.update(min_app="1.11.0"), lambda c, f: c.update(min_app="vX"),
                lambda c, f: c.update(version="../bad"), lambda c, f: c.update(name="events"),
                lambda c, f: c.update(needs_game_data=True, game_version="other"),
                lambda c, f: c.update(needs_game_data=True),
                lambda c, f: c.update(files=[]), lambda c, f: c.pop("min_app"),
                lambda c, f: c["files"]["models/test.bin"].update(size=-1),
                lambda c, f: c["files"]["models/test.bin"].update(size=True),
                lambda c, f: c["files"]["models/test.bin"].update(sha256="0"*64),
                lambda c, f: f.pop("models/test.bin"), lambda c, f: f.update({"models/extra.bin": b"x"}),
                lambda c, f: f.update({"models/test.bin": b"xyz"})):
            with self.subTest(alteration=alteration), self.assertRaises(m.Trouble):
                self.install("2.0.0", amend=alteration)
        with self.assertRaises(m.Trouble):
            self.install("2.0.0", extra={"models/test.bin": b"\0"*30})
        for attr in ("MAX_TOTAL", "MAX_ARCHIVE", "MAX_FILES", "MAX_MANIFEST"):
            with patch.object(m, attr, 1), self.assertRaises(m.Trouble):
                self.install("2.0.0")
        for raw in (b"no", b"\0"*200, archive()[:-15]):
            path = self.package()
            path.write_bytes(raw)
            with self.assertRaises(m.Trouble):
                place(path)
        wrong = self.tmp / "wrong.zip"
        wrong.write_bytes(archive())
        with self.assertRaises(m.Trouble):
            place(wrong)
        self.assertEqual(self.value(), 1)

    def test_shared_boundary(self):
        for bad in ("import os", "import socket as s", "from pathlib import os",
                    "from .unknown import f", "from .. import host", "from math import *",
                    "import onnxruntime", "import numpy.ctypeslib", "import subprocess",
                    "from cv2 import imwrite as emit", "open('x')", "eval('1')", "a=exec",
                    "p.write_text('x')", "p.replace(q)", "getattr(p, x)()", "p.__class__",
                    "a=vars", "m=__import__", "x=object.__getattribute__", "x=globals()",
                    "import re\nx=re.sys", "import numpy as np\nnp.save('x', a)",
                    "x='{0.__class__}'.format(p)", "f = getattr", "type(a).__mro__",
                    "import gzip\ngzip.open(p,'w')", "import cv2 as c\nc.VideoCapture(0)",
                    "from math import inf as __builtins__", "a=license", "p.move(q)", "p.send(a)", "help(a)", "if True", "API = 2"):
            with self.subTest(bad=bad), self.assertRaises(m.Trouble):
                self.install(code=CODE+"\n"+bad)
        self.assertFalse((self.root/"daily"/"1.0.0").exists())

    def test_recheck_disk_and_backup(self):
        self.install()
        self.install("2.0.0")
        p = self.root / "daily/2.0.0/answer.py"
        p = p.parent / "ok_kibo_daily" / p.name
        p.write_bytes(bytes(p.stat().st_size))
        with self.assertRaisesRegex(m.Trouble, "退回"):
            m.load("daily")
        self.assertEqual(self.value(), 1)
        m.release_all()
        self.install("3.0.0")
        state = self.root / "state.json"
        state.write_bytes(bytes(state.stat().st_size))
        self.assertIn(self.value(), (1, 3))
        self.assertNotEqual(state.read_bytes()[:1], b"\0")

    def test_version_pin_and_unlisted_code(self):
        self.install()
        self.install()
        with self.assertRaises(m.Trouble):
            self.install(code=CODE+"\nanswer=0")
        where = self.root / "daily/1.0.0"
        (where/"ok_kibo_daily/ghost.py").write_text("x=1")
        with self.assertRaises(m.Trouble):
            m.load("daily")

    def test_two_versions_and_manual_rollback(self):
        self.install()
        before = m.load("daily").make({})
        self.install("2.0.0")
        newer = m.load("daily").make({})
        for session, value in ((before, 1), (newer, 2)):
            self.assertEqual(session.report()["total"]["value"], value)
        self.assertIn("退回", m.rollback("daily"))
        self.assertEqual(self.value(), 1)
        before.close()
        with self.assertRaises(m.Trouble):
            before.report()

    def test_load_error_rolls_back(self):
        self.install()
        self.install("2.0.0", CODE+"\nraise ValueError('secret')")
        with self.assertRaisesRegex(m.Trouble, "退回") as ctx:
            m.load("daily")
        self.assertNotIn("secret", str(ctx.exception))
        (self.root/"state.json").write_bytes(b"\0"*50)
        self.assertEqual(self.value(), 1)

    def test_guard_and_first_run(self):
        self.install()
        for i, body in enumerate(("raise ValueError('hidden')", "return []", "return {'rows':[], 'total':0}",
                                  "return {'total':{}, 'rows':None}", "raise SystemExit()"), 2):
            self.install(f"{i}.0.0", CODE.replace("return dict(rows=", body+"\n        return dict(rows="))
            handle = m.load("daily")
            one, other = handle.make({}), handle.make({})
            with self.assertRaisesRegex(m.Trouble, "退回"):
                one.report()
            with self.assertRaises(m.Trouble):
                other.report()
            self.assertEqual(self.value(), 1)

    def test_guard_methods_and_bad_constructor(self):
        self.install()
        for i, (source, method, args) in enumerate((
                (CODE.replace("return Step()", "return 'ok'"), "next", (None,)),
                (CODE.replace("(Intent(),)", "(object(),)"), "see", (None,)),
                (CODE.replace("def lost(self, why):", "def lost(self, why):\n        return True"), "lost", ("暂停",)),
                (CODE.replace("self.value = setup.value", "raise RuntimeError"), "make", ({},))), 2):
            self.install(f"{i}.0.0", source)
            h = m.load("daily")
            obj = h if method == "make" else h.make({})
            with self.assertRaisesRegex(m.Trouble, "退回"):
                getattr(obj, method)(*args)
            self.assertEqual(m.stuck("daily"), 0.)
            self.assertEqual(self.value(), 1)

    def test_stuck_visible_while_make_and_sessions_hold_the_lock(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event

        code = CODE.replace("self.value = setup.value", "self.value = setup.value\n        self.value()")
        code = code.replace("answer + self.value", "answer + self.value()")
        self.install(code=code)
        handle = m.load("daily")
        entered, finish = Event(), Event()
        clock = [0.]

        def pause():
            entered.set()
            if not finish.wait(8):
                raise TimeoutError
            return 1

        def blocked(call):
            entered.clear()
            finish.clear()
            self.assertEqual(m.stuck("daily"), 0.)
            task = pool.submit(call)
            try:
                self.assertTrue(entered.wait(3))
                clock[0] += .125
                self.assertEqual(pool.submit(m.stuck, "daily").result(2), .125)
                self.assertEqual(pool.submit(m.stuck, "explore").result(2), 0.)
                clock[0] += .625
                self.assertEqual(pool.submit(m.stuck, "daily").result(2), .75)
            finally:
                finish.set()
            result = task.result(3)
            self.assertEqual(m.stuck("daily"), 0.)
            return result

        with patch.object(m, "_clock", lambda: clock[0]), ThreadPoolExecutor(max_workers=2) as pool:
            session = blocked(lambda: handle.make({"value": pause}))
            self.assertEqual(blocked(session.report)["total"]["value"], 2)
            session.close()
        self.assertEqual(m.stuck("daily"), 0.)

    def test_stuck_covers_import_and_clears_on_load_failure(self):
        self.install(code=CODE+"\nraise ValueError")
        execute = m._Sources.exec_module
        readings = []
        clock = [0.]

        def observe(loader, module):
            clock[0] += .25
            readings.append(m.stuck("daily"))
            execute(loader, module)

        with patch.object(m, "_clock", lambda: clock[0]), patch.object(m._Sources, "exec_module", observe):
            with self.assertRaises(m.Trouble):
                m.load("daily")
        self.assertEqual(readings, [.25, .5])
        self.assertEqual(m.stuck("daily"), 0.)

    def test_stuck_tracks_outer_call_and_clears_on_error(self):
        code = CODE.replace("answer + self.value", "answer + self.value()")
        self.install(code=code)
        handle = m.load("daily")
        clock = [3.]
        nested = handle.make({"value": lambda: 1})
        observed = []

        def callback():
            clock[0] += .25
            nested.report()
            observed.append(m.stuck("daily"))
            raise ValueError

        session = handle.make({"value": callback})
        with patch.object(m, "_clock", lambda: clock[0]), self.assertRaises(m.Trouble):
            session.report()
        self.assertEqual(observed, [.25])
        self.assertEqual(m.stuck("daily"), 0.)

    def test_slow_reset_and_off_for_run(self):
        self.install()
        self.install("2.0.0")
        h = m.load("daily")
        h.make({}).close()
        session = h.make({})
        ticks = [0, .6, 1, 1.6, 2, 2.01, 3, 3.6, 4, 4.6, 5, 5.6]
        with patch.object(m, "_clock", side_effect=ticks):
            for _ in range(5):
                session.report()
            with self.assertRaisesRegex(m.Trouble, "太慢"):
                session.report()
        self.assertEqual(m.stuck("daily"), 0.)
        with self.assertRaises(m.Trouble):
            m.load("daily")
        self.assertEqual(m.state("daily")["current"], "2.0.0")

    def test_power_cut_at_every_publication_step(self):
        normal = self.root
        steps = []
        self.install()
        with patch.object(m, "_checkpoint", side_effect=steps.append):
            self.install("2.0.0")
        self.assertGreaterEqual(len(steps), 8)
        for i, step in enumerate(steps):
            with self.subTest(step=step):
                m.ROOT = normal / str(i)
                self.install()
                remaining = i
                def interrupt(label):
                    nonlocal remaining
                    if not remaining:
                        raise Cut
                    remaining -= 1
                with patch.object(m, "_checkpoint", side_effect=interrupt), self.assertRaises(Cut):
                    self.install("2.0.0")
                self.assertIn(self.value(), (1, 2))
                self.install("2.0.0")
                self.assertEqual(self.value(), 2)
                m.release_all()
        m.ROOT = normal

    def test_updates_require_consent_and_match_what_was_shown(self):
        from tests.module_catalogue import setup, signed
        called = []
        def fetch(url, limit):
            called.append(url)
            if url == m.INDEX_URL:
                return signed(self, offer)
            self.assertEqual(limit, len(raw))
            return raw if url.endswith("ok") else b"broken"
        with self.assertRaisesRegex(m.Trouble, "暂时"):
            m.look(fetch)
        with self.assertRaises(m.Trouble):
            m.get(fetch, "daily")
        self.assertFalse(called)
        setup(self)
        raw = archive()
        offer = dict(name="daily", version="1.0.0", notes="修复卡住的问题。", size=len(raw),
                     sha256=digest(raw), urls=["https://example.invalid/bad", "https://example.invalid/ok"])
        with self.assertRaises(m.Trouble):
            m.get(fetch, "daily")
        self.assertEqual(m.look(fetch)[0]["notes"], offer["notes"])
        self.assertEqual(called, [m.INDEX_URL])
        path = m.get(fetch, "daily")
        self.assertEqual(len(called), 3)
        self.assertFalse((self.root/"state.json").exists())
        path.write_bytes(archive(code=CODE+"\nanswer=99"))
        with self.assertRaises(m.Trouble):
            m.install(path)
        path.write_bytes(raw)
        m.install(path)
        self.assertEqual(self.value(), 1)
        for field, invalid in (("size", True), ("urls", ["file:///bad"]), ("version", ".."),
                               ("name", "alien"), ("sha256", "bad")):
            with patch.dict(offer, {field: invalid}):
                self.assertEqual(m.look(fetch), ())
                with self.assertRaises(m.Trouble):
                    m.get(fetch, "daily")
        offer["sha256"] = "1"*64
        m.look(fetch)
        with self.assertRaises(m.Trouble):
            m.get(fetch, "daily")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        "-c", "commit.gpgsign=false", *args], cwd=self.repo, check=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))

    def test_real_build_process_on_fake_repo(self):
        self.repo = self.tmp/"repo"
        self.repo.mkdir()
        self.git("init")
        for name, raw in ((BASE+"__init__.py", CODE), (BASE+"answer.py", "answer = 1"),
                          ("models/test.bin", "model"), ("tests/test_no_game_data.py", CHECK),
                          (".gitignore", "out/\nlocal/\npacks/\n")):
            p = self.repo / name
            p.parent.mkdir(exist_ok=True)
            p.write_text(raw, encoding="utf8")
        for private in ("out", "local", "packs"):
            (self.repo/private).mkdir()
            (self.repo/private/"hidden.bin").write_bytes(b"private")
        self.git("add", ".")
        self.git("commit", "-m", "test")
        path = builder.build(self.repo, self.tmp/"build")
        first = path.read_bytes()
        self.assertEqual(first, builder.build(self.repo, self.tmp/"again").read_bytes())
        with zipfile.ZipFile(path) as z:
            self.assertEqual(set(z.namelist()), {"module.json", BASE+"__init__.py", BASE+"answer.py", "models/test.bin"})
        builder.check_session(self.repo, self.tmp)
        self.assertFalse(self.root.exists())
        place(path)
        self.assertEqual(self.value(), 1)
        (self.repo/"tests/test_no_game_data.py").write_text(CHECK.replace("True)", "False)"), encoding="utf8")
        with self.assertRaisesRegex(m.Trouble, "提交"):
            builder.build(self.repo, self.tmp/"bad")
        self.git("commit", "-am", "refuse")
        with self.assertRaisesRegex(m.Trouble, "资料"):
            builder.build(self.repo, self.tmp/"bad")
        self.assertFalse((self.tmp/"bad").exists())

    def test_small_read_exceptions_and_ordinary_exception_init(self):
        for name, path, source in (
                ("battle", "sim.py", "move = 1\nsend = move + 1"),
                ("events", "journey.py", "move = self.move\nself.move = None"),
                ("daily", "plan.py", "class Option:\n help: str"),
                ("battle", "sim.py", "class Fight:\n def press(self): pass\n def plan(self): self.press()"),
                ("daily", "model.py", "class Bad(ValueError):\n def __init__(self): super().__init__('错')"),
                ("daily", "listener.py", "import numpy as np\nimport io\nnp.load(io.BytesIO(payload), allow_pickle=False)"),
                ("daily", "rbt.py", "import openvino as ov\ncore=ov.Core()\ncore.read_model(model=graph)"),
                ("battle", "hud.py", "getattr(frame, 'ndim', 0)"),
                ("events", "board.py", "getattr(w, 'text', None)"),
                ("explore", "pack.py", "data = path.read_bytes()")):
            with self.subTest(name=name):
                m.check_code(name, path, source, set())
        for file, expression in (("listener.py", "np.load(data, allow_pickle=True)"),
                                 ("rbt.py", "core.read_model('bad')"),
                                 ("model.py", "super().__getattribute__('x')"),
                                 ("model.py", "p.replace(q)"),
                                 ("listener.py", "other.read_bytes()")):
            with self.subTest(expression=expression), self.assertRaises(m.Trouble):
                m.check_code("daily", file, expression, set())

    def test_battle_uses_shorter_timeout_and_fresh_guard_rolls_back(self):
        for version in ("1.0.0", "2.0.0"):
            def battle(card, files):
                card["name"] = "battle"
                for key in tuple(files):
                    if key.startswith(BASE):
                        new = key.replace(BASE, "ok_kibo_battle/")
                        files[new] = files.pop(key)
                        card["files"][new] = card["files"].pop(key)
            path = self.tmp/f"ok-kibo-module-battle-{version}.zip"
            path.write_bytes(archive(version, CODE.replace("class Job:", "class Session:"), amend=battle))
            place(path)
        h = m.load("battle")
        s = h.make({})
        prefix = type(s._raw).__module__
        with patch.object(m, "_clock", side_effect=[0, .16, 1, 1.16, 2, 2.16]):
            s.report()
            s.report()
            with self.assertRaisesRegex(m.Trouble, "退回"):
                s.report()
        self.assertEqual(m.state("battle")["current"], "1.0.0")
        self.assertFalse(any(k.startswith(prefix) for k in sys.modules))

    def test_modified_manifest_cannot_authorize_other_code(self):
        self.install()
        self.install("2.0.0")
        folder = self.root/"daily/2.0.0"
        card = json.loads((folder/"module.json").read_bytes())
        raw = b"answer = 7"
        key = BASE+"answer.py"
        (folder/key).write_bytes(raw)
        card["files"][key] = {"size": len(raw), "sha256": digest(raw)}
        (folder/"module.json").write_bytes(m.encode(card))
        with self.assertRaisesRegex(m.Trouble, "退回"):
            m.load("daily")
        self.assertEqual(self.value(), 1)

    def test_api_with_matching_game_version_and_recheck(self):
        self.install()
        self.install("2.0.0", amend=lambda c, f: c.update(needs_game_data=True, game_version="game"))
        m.GAME_VERSION = "other"
        # 包没坏，只是资料换了版：说清楚，不悄悄换掉，资料对上了接着用
        with self.assertRaisesRegex(m.Trouble, "游戏资料不是同一版"):
            m.load("daily")
        m.GAME_VERSION = "game"
        self.assertEqual(self.value(), 2)

    def test_stale_work_and_failed_manual_switch(self):
        self.install()
        self.install("2.0.0")
        (self.root/"state.json.part").write_bytes(b"junk")
        (self.root/".install-abandoned").mkdir()
        (self.root/"daily/1.0.0/module.json").write_bytes(b"\0"*32)
        with self.assertRaises(m.Trouble):
            m.rollback("daily")
        self.assertEqual(self.value(), 2)

    def test_bad_zip_metadata_and_duplicate_fields(self):
        for raw in (b"{}", b"{", b"\0"*99, b'{"API":1,"API":1}'):
            path = self.package()
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("module.json", raw)
            with self.assertRaises(m.Trouble):
                place(path)
        with self.assertRaises(m.Trouble):
            m._json(b'{"size": 0, "size": 1}')
        path = self.package()
        data = path.read_bytes()
        pos = data.index(b"answer = 1")
        path.write_bytes(data[:pos]+b"X"+data[pos+1:])
        with self.assertRaises(m.Trouble):
            place(path)

    def test_offers_cannot_be_edited_into_another_source(self):
        from tests.module_catalogue import setup, signed
        setup(self)
        raw = archive()
        offer = dict(name="daily", version="1.0.0", notes="测试", size=len(raw),
                     sha256=digest(raw), urls=["https://example.invalid/v1"])
        shown = m.look(lambda *_: signed(self, offer))[0]
        shown["urls"] = ("https://other.invalid/",)
        called = []
        m.get(lambda url, limit: called.append(url) or raw, "daily")
        self.assertEqual(called, offer["urls"])
        with self.assertRaises(m.Trouble):
            m.look(lambda *_: signed(self, offer, offer))
