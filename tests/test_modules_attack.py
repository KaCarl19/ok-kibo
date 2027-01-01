"""功能包：镜像、网络、旧清单都在别人手里时会怎样，外加断电、缺零件、包里的代码跑不跑得起来。只用临时目录和假地址。"""
import importlib
from importlib.util import module_from_spec, spec_from_file_location
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch

from src.kibo import module_net as net, module_sign as sign, modules as m
from tests import test_modules as base
from tests.module_catalogue import row, setup, signed

HERE = Path(__file__).resolve().parents[1]
BOOM = base.CODE + "\nraise RuntimeError('不得运行')"
_watch = None


def _hook(event, args):
    # 审计钩子装上就拆不掉，平时 _watch 是空的，什么也不记。
    if _watch is None:
        return
    if event == "exec":
        _watch.append(getattr(args[0], "co_filename", ""))
    elif event == "import":
        _watch.append(args[0])


class Case(unittest.TestCase):
    swap = base.Modules.swap

    def setUp(self):
        base.Modules.setUp(self)
        setup(self)

    def bundle(self, version="1.0.0", **kwargs):
        raw = base.archive(version, **kwargs)
        m.look(lambda *_: signed(self, row(raw, version)))
        return m.get(lambda *_: raw, "daily")

    def link(self, at, to):
        to.mkdir(parents=True, exist_ok=True)
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(at), str(to)], capture_output=True,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if done.returncode:
            self.skipTest("这台电脑建不了文件夹联接")
        self.addCleanup(lambda: at.is_junction() and at.rmdir())


class Missing(Case):
    """玩家那边少了核对签名的零件。不能打不开软件，更不能不核对就收。"""

    def copy(self, gone):
        spec = spec_from_file_location("_kibo_sign_copy", sign.__file__)
        one = module_from_spec(spec)
        drop = {k: None for k in sys.modules if k.partition(".")[0] == gone}
        with patch.dict(sys.modules, {**drop, gone: None}):
            spec.loader.exec_module(one)
        one.KEYS = sign.KEYS
        return one

    def test_library_gone_is_said_and_refuses(self):
        raw = signed(self, row(base.archive()))
        one = self.copy("cryptography")
        self.assertFalse(one.available())
        self.assertIn("重新安装", one.problem())
        with self.assertRaisesRegex(m.Trouble, "重新安装"):
            one.open_list(raw, 0, "")
        with self.assertRaises(m.Trouble):
            one.keep(raw)
        self.assertFalse(self.root.exists())
        self.assertEqual(sign.problem(), "")

    def test_half_a_library_does_not_take_the_software_down(self):
        """它的底层零件少了一块时，抛的不是普通异常。另开一个进程真试一次。"""
        code = ("import sys; sys.modules['_cffi_backend'] = None\n"
                "from src.kibo import module_sign as s\n"
                "s.KEYS['k1'] = 'ab'*32; s.m.INDEX_URL = 'https://example.invalid/list'\n"
                "assert s.available() == (not s.problem())\n")
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=HERE, capture_output=True, text=True,
                              encoding="utf8", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_look_says_so_without_asking_the_network(self):
        self.swap(sign, "Ed25519PublicKey", None)
        with self.assertRaisesRegex(m.Trouble, "重新安装"):
            m.look(lambda *_: self.fail("核对不了就不该联网"))
        self.assertEqual(m.catalogue(), {})

    def test_no_key_is_quiet(self):
        self.swap(sign, "KEYS", {"k1": "", "k2": ""})
        self.swap(sign, "Ed25519PublicKey", None)
        self.assertEqual(sign.problem(), "")


class Numbers(Case):
    """编号记坏了：重新查一次就好，但盘上那份签过的清单还在，就不许倒回去。"""

    def test_broken_number_recovers_and_still_refuses_older(self):
        ten = signed(self, serial=10)
        for spoil in (b"\0"*90, b"{}", b"[]", b'{"serial":-1,"sha256":""}'):
            with self.subTest(spoil=spoil):
                sign.keep(ten)
                (self.root/"serial.json").write_bytes(spoil)
                with self.assertRaises(sign.Bad):
                    sign.kept()
                with self.assertRaises(sign.Old):
                    sign.keep(signed(self, serial=9))
                sign.keep(ten)
                self.assertEqual(sign.kept()["serial"], 10)

    def test_both_broken_falls_to_the_floor(self):
        sign.keep(signed(self, serial=10))
        for name in ("serial.json", "list.json"):
            (self.root/name).write_bytes(b"\0"*90)
        with patch.object(sign, "FLOOR", 8), self.assertRaises(sign.Old):
            sign.keep(signed(self, serial=7))
        sign.keep(signed(self, serial=11))
        self.assertEqual(sign.kept()["serial"], 11)

    def test_number_gone_and_list_ruined(self):
        sign.keep(signed(self, serial=10))
        (self.root/"serial.json").unlink()
        (self.root/"list.json").write_bytes(b"\0"*90)
        sign.keep(signed(self, serial=11))
        self.assertEqual(sign.kept()["serial"], 11)

    def test_busy_number_is_not_taken_for_a_broken_one(self):
        sign.keep(signed(self, serial=10))
        with patch.object(m, "_read", side_effect=PermissionError(13, "占着")), self.assertRaises(PermissionError):
            sign.keep(signed(self, serial=9))
        self.assertEqual(sign.kept()["serial"], 10)


class Addresses(Case):
    def test_this_computer_and_the_home_network_are_refused(self):
        for host in ("127.0.0.1", "10.1.2.3", "[::1]", "[fe80::1%25eth0]", "localhost", "LOCALHOST", "localhost.",
                     "router", "2130706433", "0x7f.0.0.1", "127.1", "a.localhost", "nas.local", "nas.lan",
                     "box.home.arpa", "x.internal", "8.8.8.8", ".com", "a..com"):
            with self.subTest(host=host), self.assertRaises((m.Trouble, ValueError)):
                m._address(f"https://{host}/x")
        for host in ("github.com", "release-assets.githubusercontent.com", "a.b-c.example.invalid", "x.xn--fiqs8s",
                     "GitHub.com:443"):
            m._address(f"https://{host}/x?a=1")

    def test_redirect_to_the_router_stops_before_connecting(self):
        from tests.test_module_net import Reply
        with patch.object(net, "HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = Reply(status=302, location="https://192.168.1.1/reboot")
            with self.assertRaises(net.Bad):
                net.fetch("https://example.invalid/one", 9)
            self.assertEqual(conn.call_count, 1)

    def test_only_the_software_name_goes_out(self):
        from tests.test_module_net import Reply
        with patch.object(net, "HTTPSConnection") as conn:
            conn.return_value.getresponse.return_value = Reply(b"x")
            net.fetch("https://example.invalid/one", 9)
            conn.return_value.request.assert_called_once_with("GET", "/one", headers={"User-Agent": "ok-kibo"})


class Keeping(Case):
    """删东西只删自己写的。玩家放进去的、别处连进来的，一样都不能少。"""

    def test_reinstall_keeps_what_the_player_put_inside(self):
        path = self.bundle()
        for step in ("装坏了重装", "卸了再装", "清单也坏了"):
            with self.subTest(step=step):
                m.install(path)
                mine = self.root/"daily/1.0.0/models/我的.txt"
                mine.write_text(step, encoding="utf8")
                if step == "卸了再装":
                    m.uninstall("daily")
                    path = self.bundle()
                elif step == "清单也坏了":
                    (self.root/"daily/1.0.0/module.json").write_bytes(b"\0"*50)
                m.install(path)
                self.assertEqual(m.inspect("daily")["version"], "1.0.0")
                found = [p for p in (self.root/"daily").rglob("我的.txt") if p.read_text(encoding="utf8") == step]
                self.assertEqual(len(found), 1)
                # 旁边那份只剩玩家自己的，包的文件都收走了
                self.assertEqual([p.name for p in found[0].parents[1].rglob("*") if p.is_file()], ["我的.txt"])

    def test_reinstall_without_player_files_leaves_nothing_behind(self):
        path = self.bundle()
        m.install(path)
        (self.root/"daily/1.0.0/models/test.bin").write_bytes(b"BAD")
        m.install(path)
        self.assertEqual([p.name for p in (self.root/"daily").iterdir()], ["1.0.0"])

    def test_cut_while_swapping_a_damaged_version_loses_nothing(self):
        path = self.bundle()
        m.install(path)
        mine = self.root/"daily/1.0.0/mine.txt"
        mine.write_bytes(b"keep")
        real, calls = os.rename, []

        def rename(a, b):
            calls.append(a)
            if len(calls) == 2:
                raise base.Cut()
            return real(a, b)
        with patch.object(m.os, "rename", rename), self.assertRaises(base.Cut):
            m.install(path)
        self.assertEqual([p.read_bytes() for p in (self.root/"daily").rglob("mine.txt")], [b"keep"])
        m.install(path)
        self.assertEqual([p.read_bytes() for p in (self.root/"daily").rglob("mine.txt")], [b"keep"])
        self.assertEqual(m.inspect("daily")["version"], "1.0.0")

    def test_uninstall_also_clears_what_an_interrupted_swap_left(self):
        m.install(self.bundle())
        os.rename(self.root/"daily/1.0.0", self.root/"daily/1.0.0.old-0123abcd")
        (self.root/"daily/1.0.0.old-0123abcd/mine.txt").write_bytes(b"keep")
        m.uninstall("daily")
        self.assertEqual([p.name for p in (self.root/"daily").rglob("*") if p.is_file()], ["mine.txt"])

    def test_junctions_are_never_followed(self):
        outside = self.tmp/"别人的"
        path = self.bundle()
        m.install(path)
        (outside/"ok_kibo_daily").mkdir(parents=True)
        for name in ("module.json", "models/test.bin", "ok_kibo_daily/answer.py", "ok_kibo_daily/__init__.py"):
            (outside/name).parent.mkdir(exist_ok=True)
            (outside/name).write_bytes((self.root/"daily/1.0.0"/name).read_bytes())
        before = {p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}
        inner = self.root/"daily/1.0.0/models"
        (inner/"test.bin").unlink()
        inner.rmdir()
        self.link(inner, outside/"models")
        self.assertTrue(m.inspect("daily")["disabled"])
        m.install(path)                                     # 坏的挪开、换新，联接指着的地方不能动
        self.assertEqual({p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}, before)
        self.link(self.root/"daily/2.0.0", outside)
        try:
            m.uninstall("daily")
        except m.Trouble:
            pass
        self.assertEqual({p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}, before)
        self.assertFalse(m.state("daily")["current"])
        old = self.root/".install-x"
        self.link(old, outside)
        with patch.object(m, "STALE_S", -1):
            m._tidy()
        self.assertEqual({p: p.read_bytes() for p in outside.rglob("*") if p.is_file()}, before)

    def test_whole_folder_as_junction_is_refused(self):
        outside = self.tmp/"outside"
        path = self.bundle()
        for at in (self.root/"daily", ):
            self.link(at, outside)
            for call in (lambda: m.install(path), lambda: m.uninstall("daily")):
                with self.assertRaisesRegex(m.Trouble, "链接"):
                    call()
            self.assertEqual(list(outside.iterdir()), [])

    def test_leftovers_of_cut_downloads_are_collected(self):
        path = self.bundle()
        old = [self.root/("."+"a"*32+".part"), self.root/"_downloads"/("."+"b"*32+".part"),
               self.root/"_downloads"/"ok-kibo-module-battle-1.0.0.zip"]
        mine = [self.root/"my.part", self.root/"_downloads"/"photo.zip", self.root/"_downloads"/"ok-kibo-module-my-1.zip"]
        young = self.root/"_downloads"/("."+"c"*32+".part")
        for one in (*old, *mine, young):
            one.write_bytes(b"x")
            if one != young:
                os.utime(one, (1, 1))
        m.install(path)
        self.assertFalse([p for p in old if p.exists()])
        self.assertTrue(all(p.exists() for p in (*mine, young)))


class Power(Case):
    """每一步都断一次。再打开时要么是旧的，要么是新的，重做一次就好。"""

    def cuts(self, act):
        """先数一共动几次盘，再在每一次前后各断一次。"""
        names = ("rename", "replace", "unlink", "rmdir")
        real = {k: getattr(os, k) for k in names}

        def run(stop):
            count = [0]

            def make(k):
                def call(*args, **kwargs):
                    count[0] += 1
                    if count[0] == stop:
                        raise base.Cut()
                    return real[k](*args, **kwargs)
                return call
            with patch.multiple(os, **{k: make(k) for k in names}):
                try:
                    act()
                except base.Cut:
                    pass
            return count[0]
        total = run(0)
        self.assertGreater(total, 2)
        for i in range(1, total+1):
            yield i, lambda i=i: run(i)

    def fresh(self, name):
        m.release_all()
        self.root = m.ROOT = self.tmp/name
        self.serial = 0
        m.install(self.bundle("1.0.0", code=BOOM))
        m.install(self.bundle("2.0.0", code=BOOM))
        (self.root/"daily/2.0.0/mine.txt").write_bytes(b"keep")

    def test_uninstall(self):
        self.fresh("u")
        for i, cut in self.cuts(lambda: m.uninstall("daily")):
            with self.subTest(i=i):
                self.fresh(f"u{i}")
                cut()
                self.assertIn(m.state("daily")["current"], ("", "2.0.0"))
                m.inspect("daily")
                m.uninstall("daily")
                self.assertFalse(m.state("daily")["current"])
                self.assertEqual((self.root/"daily/2.0.0/mine.txt").read_bytes(), b"keep")
                m.install(self.bundle("2.0.0", code=BOOM))
                self.assertEqual(m.inspect("daily")["version"], "2.0.0")

    def test_rollback_and_automatic_return(self):
        for label, act in (("手动", lambda: m.rollback("daily")), ("自动", lambda: m.inspect("daily"))):
            self.fresh(label)
            if label == "手动":
                (self.root/"daily/2.0.0/mine.txt").unlink()
            for i, cut in self.cuts(act):
                with self.subTest(label=label, i=i):
                    self.fresh(label+str(i))            # 自动那一种：多出一个文件就算坏了
                    if label == "手动":
                        (self.root/"daily/2.0.0/mine.txt").unlink()
                    cut()
                    self.assertIn(m.state("daily")["current"], ("1.0.0", "2.0.0"))
                    self.assertNotIn("disabled", m.inspect("daily"))

    def test_catalogue(self):
        old, new = signed(self, serial=1), signed(self, serial=2)
        sign.keep(old)
        for i, cut in self.cuts(lambda: sign.keep(new)):
            with self.subTest(i=i):
                self.root = m.ROOT = self.tmp/f"c{i}"
                sign.keep(old)
                cut()
                try:
                    self.assertIn(sign.kept()["serial"], (1, 2))
                except sign.Bad:
                    pass                                # 编号先走了一步：宁可暂时不用，也不认旧的
                sign.keep(new)
                self.assertEqual(sign.kept()["serial"], 2)
                with self.assertRaises(sign.Old):
                    sign.keep(old)


class NeverRuns(Case):
    """这一版不管从哪走，装好的包一行都不跑。"""

    def test_no_code_of_an_installed_package_ever_executes(self):
        global _watch
        switches = json.loads(subprocess.run(
            [sys.executable, "-X", "utf8", "-c", "import json; from src.kibo import modules as m; print(json.dumps(m.SWITCHES))"],
            cwd=HERE, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout)
        self.assertEqual(switches, dict.fromkeys(m.NAMES, False))
        sys.addaudithook(_hook)
        ran = lambda: [x for x in _watch if x in ("answer.py", "__init__.py") or x.startswith(("_kibo_daily", "ok_kibo_"))]
        self.addCleanup(lambda: globals().update(_watch=None))
        path = self.bundle()
        m.install(path)
        _watch = []
        m.load("daily")
        self.assertTrue(ran(), "这双眼睛得先看得见")
        m.release_all()
        m.SWITCHES.update(switches)
        _watch = []
        before, finders = list(sys.path), list(sys.meta_path)
        m.install(self.bundle("2.0.0"))
        m.inspect("daily")
        m.rollback("daily")
        m.inspect("daily")
        with self.assertRaisesRegex(m.Trouble, "还没有打开"):
            m.load("daily")
        importlib.invalidate_caches()
        self.assertEqual(ran(), [])
        # 软件的文件夹本来就在 Python 找程序的地方，user_data 也在里面。版本号带着点，照名字也找不进去。
        with patch.object(sys, "path", [str(self.tmp), *before]):
            for name in ("ok_kibo_daily", "modules.daily.2.0.0.ok_kibo_daily", "modules.daily.ok_kibo_daily"):
                with self.assertRaises(ImportError):
                    importlib.import_module(name)
        for name in ("modules", "modules.daily"):
            sys.modules.pop(name, None)
        self.assertFalse([x for x in _watch if x in ("answer.py", "__init__.py")])
        self.assertEqual((sys.path, sys.meta_path), (before, finders))
        self.assertFalse([p for p in sys.path if "modules" in Path(p).parts and "user_data" in Path(p).parts])

    def test_nothing_else_in_the_software_reaches_the_loader(self):
        for path in [*(HERE/"src").rglob("*.py"), *HERE.glob("*.py")]:
            text = path.read_text(encoding="utf8")
            if path.name == "modules.py" or not re.search(r"import.*\bmodules\b|kibo\.modules", text):
                continue
            with self.subTest(path=path.name):
                self.assertIsNone(re.search(
                    r"\b(?:m|modules)\.(?:load|make|SWITCHES|_Sources|_enabled|_install_local|_place|Module)\b(?!\s*=)", text))

    def test_files_that_python_would_pick_up_are_refused(self):
        for name in ("ok_kibo_daily/x.pth", "x.pth", "sitecustomize.py", "ok_kibo_daily/entry_points.txt",
                     "ok_kibo_daily/x.pyc", "ok_kibo_daily/x.dll", "models/x.py", "combos/__init__.py",
                     "x.dist-info/entry_points.txt", "ok_kibo_daily/sub/x.py", "ok_kibo_daily/ANSWER.py",
                     "models/COM1.bin", "models/x..", "models/./x.bin", "models//x.bin", "//host/share/x.bin"):
            raw = base.archive(extra={name: b"x = 1"})
            m.look(lambda *_: signed(self, row(raw)))
            with self.subTest(name=name), self.assertRaises(m.Trouble):
                m.get(lambda *_: raw, "daily")
        self.assertFalse((self.root/"state.json").exists())


if __name__ == "__main__":
    unittest.main()
