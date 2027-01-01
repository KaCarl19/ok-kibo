"""停止、暂停两个键：哪些能选、不能选的为什么，存在哪、换回旧版本会怎样，怎么向 Windows 占。真的全局热键一个都不登记，全走假的 user32。"""
import ast
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.kibo import hotkeys as rules
from src.ui import hotkeys

ROOT = Path(__file__).resolve().parents[1]
MINE = {"前进键": "w", "切人键": "1,2,3"}
PRESSERS = {"send_key", "send_key_down", "send_key_up", "_tap", "tap", "key", "_key", "press", "hold", "call", "send", "touch", "do"}      # 代码里按键的那几个函数


def written() -> dict:
    """源码里直接写死要按的键：{键: 哪一行}。"""
    from src.kibo.camera_agent import vk_code
    found = {}
    for path in sorted([*(ROOT / "src/kibo").rglob("*.py"), *(ROOT / "src/tasks").rglob("*.py")]):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            args = [*(node.args[:1] if name in PRESSERS else ()), *(word.value for word in node.keywords if word.arg == "key" and name in PRESSERS)]
            for one in (each for arg in args for each in ast.walk(arg) if isinstance(each, ast.Constant) and isinstance(each.value, str)):
                try:
                    vk_code(one.value)
                except ValueError:
                    continue
                found.setdefault(one.value.lower(), f"{path.name}:{node.lineno}")
    return found


class RuleTests(unittest.TestCase):
    def why(self, key, taken=""):
        return rules.why_not(key, taken, MINE)

    def test_writes_every_key_one_way(self):
        for raw, tidy in (("ctrl + alt+k", "Ctrl+Alt+K"), ("Shift+Alt+Ctrl+f12", "Ctrl+Alt+Shift+F12"), ("F9", "F9"), ("pause", "Pause"), ("alt+page up", "Alt+Page Up"),
                          ("", ""), (None, ""), (5, ""), ("Ctrl", ""), ("Ctrl+Ctrl+F9", ""), ("F9+F10", ""), ("F25", ""), ("Hyper+K", "")):
            with self.subTest(raw=raw):
                self.assertEqual(tidy, rules.tidy(raw))

    def test_windows_wants_numbers(self):
        self.assertEqual((0, 0x78), rules.code("F9"))
        self.assertEqual((2 | 1 | 4, 0x4B), rules.code("Ctrl+Alt+Shift+K"))
        self.assertEqual((0, 0x13), rules.code("Pause"))
        self.assertEqual("K", rules.named(0x4B))
        self.assertEqual("", rules.named(0xA6), "键盘上多出来的浏览器键")

    def test_what_can_be_chosen(self):
        for key in ("F7", "F8", "F9", "F10", "F11", "F12", "F13", "F24", "Pause", "Scroll Lock", "Ctrl+F9", "Shift+F10", "Ctrl+Shift+F8", "Alt+F1", "Alt+K", "Ctrl+Alt+K", "Alt+0",
                    "Ctrl+Alt+Shift+J", "Alt+Home", "Ctrl+Alt+Insert"):
            with self.subTest(key=key):
                self.assertEqual("", self.why(key))

    def test_the_paid_ones_never(self):
        """F2 通行证、F3 抽卡、F6 商城，加上什么都不行。"""
        from src.kibo.channel.scenes import BANNED_KEYS
        self.assertEqual({"f2", "f3", "f6"}, set(BANNED_KEYS))
        for name in BANNED_KEYS:
            for more in ("", "Ctrl+", "Alt+", "Shift+", "Ctrl+Alt+", "Ctrl+Alt+Shift+"):
                self.assertEqual("paid", self.why(more + name.upper()), more + name)

    def test_nothing_the_software_presses_itself(self):
        """他按着 Alt 切窗口的那一刻，软件正好按了 1，就凑成 Alt+1。所以加上什么都不行。"""
        for key in ("W", "Alt+W", "Ctrl+Alt+1", "Alt+Shift+T", "Alt+M", "Ctrl+Alt+E", "Space", "Alt+G", "Ctrl+Alt+5"):
            with self.subTest(key=key):
                self.assertEqual("ours", self.why(key))

    def test_his_own_game_keys_count_too(self):
        """「我改过游戏按键」里填的，软件照着按。"""
        self.assertEqual("", self.why("Alt+K"))
        self.assertEqual("ours", rules.why_not("Alt+K", "", {"前进键": "k", "切人键": "7,8,9"}))
        self.assertEqual("ours", rules.why_not("Alt+8", "", {"前进键": "k", "切人键": "7, 8,9"}))
        self.assertEqual("", rules.why_not("Alt+8", "", {"前进键": None, "切人键": None}), "读不出来的当没改过")

    def test_the_list_comes_from_the_code(self):
        """软件会按的键从各处的键表里取。直接写死在代码里的也得在里头：以后谁又写了一个新的，这条就报错。"""
        ours, found = rules.ours(MINE), written()
        self.assertLess({"esc", "space", "ctrl", "m", "t", "g", "z", "w", "a", "s", "d", "h", "f"}, set(found), "扫源码的办法不灵了")
        found.pop("alt")                                        # 城里点左上角那一下会按着 Alt（camera_agent._alt_click）。一口气做完，中间不按别的键，凑不成他设的那一组
        self.assertEqual({}, {key: at for key, at in found.items() if key not in ours})
        self.assertLess({"shift", "q", "e", "r", "1", "2", "3", "4", "5", "`", "b", "c", "l", "p"}, ours)
        self.assertEqual(set(), {key for key in ours if key.startswith(("f1", "f7", "f8", "f9", "mouse")) or key == "alt"}, "软件从来不按 F 键；Alt 见上面")

    def test_windows_own(self):
        for key in ("Alt+Tab", "Alt+F4", "Alt+Esc", "Ctrl+Esc", "Ctrl+Shift+Esc", "Ctrl+Alt+Delete", "Alt+Enter", "Win+K", "Win+F9", "Ctrl+Alt+Tab", "Print Screen", "Alt+Print Screen"):
            with self.subTest(key=key):
                self.assertEqual("windows", self.why(key))

    def test_game_keys(self):
        """Ctrl、Shift 在游戏里是一直按着的：往下飞、闪避。"""
        for key in ("F1", "F4", "F5", "Shift+F1", "Ctrl+F5", "Ctrl+Shift+F4"):
            with self.subTest(key=key):
                self.assertEqual("game", self.why(key))

    def test_typing_and_everyday_ones(self):
        for key in ("K", "7", "Shift+K", "Home", "Left", "Insert", "Backspace", "Shift+Page Up", "Tab", "Enter"):
            with self.subTest(key=key):
                self.assertEqual("typing", self.why(key))
        for key in ("Ctrl+K", "Ctrl+V", "Ctrl+Shift+7", "Ctrl+Insert", "Ctrl+Left", "Alt+Left", "Ctrl+Alt+Right", "Alt+Backspace"):
            with self.subTest(key=key):
                self.assertEqual("daily", self.why(key))

    def test_copy_and_paste(self):
        for key in ("Ctrl+C", "Ctrl+V", "Ctrl+X", "Ctrl+Z", "Ctrl+A", "Ctrl+S"):
            self.assertTrue(self.why(key), key)

    def test_the_two_must_differ(self):
        """软件按着 Ctrl 的时候，单按 F9 和 Ctrl+F9 分不出来，所以看的是最后那个键。"""
        for key, taken in (("F9", "F9"), ("Ctrl+F9", "F9"), ("F9", "Ctrl+Alt+F9"), ("Alt+K", "Ctrl+Alt+K")):
            with self.subTest(key=key, taken=taken):
                self.assertEqual("same", self.why(key, taken))
        self.assertEqual("", self.why("F10", "F9"))

    def test_not_a_key(self):
        self.assertEqual("odd", self.why(""))
        self.assertEqual("odd", self.why("Ctrl"))


class BookTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "kibo_keys.json"
        self.basic = {"Start/Stop": "F9"}

    def open(self, **data):
        if data:
            self.path.write_text(json.dumps({"version": 1, **data}), "utf-8")
        return hotkeys.Book(self.path)

    def both(self, book=None):
        book = book or self.open()
        return book.stop(self.basic), book.pause(self.basic)

    def test_first_time(self):
        self.assertEqual(("F9", "F10"), self.both())
        self.assertFalse(self.path.exists(), "只是看看，不写文件")

    def test_old_users_keep_their_stop_key(self):
        """以前选过 F9 到 F12 的，升级以后还是它；暂停键不跟它撞上。"""
        for key, pause in (("F9", "F10"), ("F10", "F11"), ("F11", "F10"), ("F12", "F10"), ("None", "F10")):
            with self.subTest(key=key):
                self.basic["Start/Stop"] = key
                self.assertEqual((key.replace("None", ""), pause), self.both())

    def test_a_framework_key_stays_where_the_old_version_reads_it(self):
        book = self.open()
        self.assertTrue(book.put(self.basic, "stop", "F12"))
        self.assertEqual("F12", self.basic["Start/Stop"])
        self.assertNotIn("stop", json.loads(self.path.read_text("utf-8")))
        self.assertEqual(("F12", "F10"), self.both())

    def test_any_other_key_goes_into_our_own_file(self):
        """换回旧版本：Start/Stop 里还是上一次用的 F 键，不会读到不认识的键名，还以为停得了。"""
        self.open().put(self.basic, "stop", "Ctrl+Alt+K")
        self.assertEqual("F9", self.basic["Start/Stop"])
        self.assertEqual(("Ctrl+Alt+K", "F10"), self.both())
        self.basic["Start/Stop"] = "F11"                       # 在旧版本里又换了一个，再升上来
        self.assertEqual(("F11", "F10"), self.both())

    def test_changing_the_pause_key_keeps_the_stop_key(self):
        book = self.open()
        book.put(self.basic, "stop", "Ctrl+Alt+K")
        book.put(self.basic, "pause", "Alt+F8")
        self.assertEqual(("Ctrl+Alt+K", "Alt+F8"), self.both())
        book.put(self.basic, "stop", "F9")
        self.assertEqual(("F9", "Alt+F8"), self.both())

    def test_untouched_pause_key_stops_moving_once_anything_is_chosen(self):
        self.basic["Start/Stop"] = "F10"
        book = self.open()
        self.assertEqual("F11", book.pause(self.basic))
        book.put(self.basic, "stop", "F9")
        self.assertEqual(("F9", "F11"), self.both(), "没人去动暂停键，它不能自己跟着变")

    def test_cleared(self):
        book = self.open()
        book.put(self.basic, "pause", "")
        self.assertEqual(("F9", ""), self.both())
        book.put(self.basic, "stop", "")
        self.assertEqual("None", self.basic["Start/Stop"])
        self.assertEqual(("", ""), self.both())

    def test_back_to_the_start(self):
        book = self.open()
        book.put(self.basic, "stop", "Ctrl+Alt+K")
        book.put(self.basic, "pause", "")
        self.assertFalse(book.plain(self.basic))
        self.assertTrue(book.reset(self.basic))
        self.assertEqual(("F9", "F10"), self.both())
        self.assertTrue(book.plain(self.basic))

    def test_the_stop_key_wins(self):
        """旧版本里把停止键改成了和暂停键一样的。"""
        book = self.open(pause="F10")
        self.basic["Start/Stop"] = "F10"
        self.assertEqual(("F10", ""), self.both(book))

    def test_nonsense_in_the_file(self):
        for data in (dict(pause=7), dict(pause="K"), dict(pause="F3"), dict(pause="什么"), dict(stop="W", over="F9"), dict(stop=[], over="F9"), dict(stop="Ctrl+Alt+K")):
            with self.subTest(data=data):
                self.assertEqual(("F9", "" if "pause" in data and data["pause"] != 7 else "F10"), self.both(self.open(**data)))

    def test_what_another_version_wrote_is_kept(self):
        self.open(pause="F8", later={"a": 1}).put(self.basic, "pause", "F7")
        self.assertEqual({"a": 1}, json.loads(self.path.read_text("utf-8"))["later"])

    def test_says_when_it_was_not_saved(self):
        book = self.open()
        with patch.object(book.file, "save", return_value=False):
            self.assertFalse(book.put(self.basic, "pause", "F8"))
        self.assertEqual("F8", book.pause(self.basic), "没存上，这一次照样管用")


class Windows:
    """假的 user32：谁占着什么，按了哪个。"""

    def __init__(self):
        self.held, self.taken, self.queue, self.calls = {}, set(), [], []

    def RegisterHotKey(self, _window, number, mods, vk):
        self.calls.append((number, mods, vk))
        if (mods & 7, vk) in self.taken or number in self.held or (mods & 7, vk) in self.held.values():
            return 0
        self.held[number] = mods & 7, vk
        return 1

    def UnregisterHotKey(self, _window, number):
        return 1 if self.held.pop(number, None) else 0

    def PeekMessageW(self, message, *_):
        if not self.queue:
            return 0
        message._obj.message, message._obj.wParam = self.queue.pop(0)
        return 1

    def tap(self, key):
        """他按了一下。只有正好是这几个键的那一条响。"""
        for number, held in self.held.items():
            if held == rules.code(key):
                self.queue.append((0x0312, number))
                return True
        return False


class GrabTests(unittest.TestCase):
    def setUp(self):
        self.user, self.clock, self.basic = Windows(), 100., {"Start/Stop": "F9"}
        self.enterContext(patch.object(hotkeys, "user32", lambda: self.user))
        self.enterContext(patch.object(hotkeys, "_now", lambda: self.clock))
        self.book = hotkeys.Book(Path(self.enterContext(TemporaryDirectory())) / "kibo_keys.json")
        self.enterContext(patch.object(hotkeys, "_book", self.book))
        self.enterContext(patch.object(rules, "mine", frozenset()))
        self.enterContext(patch.object(hotkeys, "waiting", None))
        self.task, self.back = SimpleNamespace(enabled=False), False
        self.enterContext(patch("ok.og.executor", SimpleNamespace(onetime_tasks=[self.task]), create=True))
        self.enterContext(patch("ok.og.device_manager", SimpleNamespace(uses_child_session=lambda: self.back), create=True))
        module = SimpleNamespace(RunBar=type("RunBar", (), {}))
        hotkeys.install(module)
        self.bar, self.posted = module.RunBar(), []
        self.bar.basic_options = self.basic
        self.bar.handler = SimpleNamespace(post=lambda call, delay=0: self.posted.append((call, delay)), stop=Mock())
        self.bar.toggle_requested, self.bar._kibo_pause = SimpleNamespace(emit=Mock()), Mock()

    def look(self, seconds=.1):
        self.clock += seconds
        self.posted.clear()
        self.bar._check_hotkey()
        self.assertEqual([.1], [delay for _call, delay in self.posted], "下一眼只约一次")

    def ok(self):
        return self.bar._kibo_hotkey_ok, self.bar._kibo_pause_ok

    def test_takes_both(self):
        self.look()
        self.assertEqual([rules.code("F9"), rules.code("F10")], list(self.user.held.values()))
        self.assertEqual((True, True), self.ok())
        self.assertEqual(("F9", "F10"), (self.bar.hotkey(), self.bar.pause_key()))
        self.assertTrue(all(mods & 0x4000 for _id, mods, _vk in self.user.calls), "按住不放只算一下，不然松开以后好几秒里再按都不算新的")
        self.assertEqual({"f9", "f10"}, rules.mine, "接进来的 AI 不许按这两个")

    def test_each_goes_to_its_own_place(self):
        self.look()
        self.user.tap("F10")
        self.look()
        self.bar._kibo_pause.assert_called_once_with()
        self.bar.toggle_requested.emit.assert_not_called()
        self.user.tap("F9")
        self.look()
        self.bar.toggle_requested.emit.assert_called_once_with()
        self.bar._kibo_pause.assert_called_once_with()

    def test_nothing_is_left_for_the_next_look(self):
        """积着的一次取完：一拍取一下的话，连点几下要拖到一秒以后，看着像又按了一次。"""
        self.look()
        for _ in range(3):
            self.user.tap("F10")
        self.look()
        self.assertEqual((3, []), (self.bar._kibo_pause.call_count, self.user.queue))

    def test_a_new_key_takes_over_at_once(self):
        self.look()
        self.book.put(self.basic, "pause", "Ctrl+Alt+K")
        self.look()
        self.assertEqual({rules.code("F9"), rules.code("Ctrl+Alt+K")}, set(self.user.held.values()))
        self.assertEqual({"f9", "k"}, rules.mine)
        self.book.put(self.basic, "stop", "F10")               # 旧的暂停键给停止用
        self.look()
        self.assertEqual("F10", self.bar.hotkey())
        self.assertTrue(self.user.tap("F10"))
        self.look()
        self.bar.toggle_requested.emit.assert_called_once_with()

    def test_taken_then_free(self):
        self.user.taken = {rules.code("F9")}
        with self.assertLogs("src.ui.hotkeys", "WARNING") as logs:
            self.look()
        self.assertEqual((False, True), self.ok(), "占不到停止键，不耽误暂停键")
        count = len(self.user.calls)
        self.look()
        self.assertEqual(count, len(self.user.calls), "隔 5 秒才再试")
        self.look(5)
        self.assertEqual((False, True), self.ok())
        self.assertEqual(1, len(logs.output), "没占到的只记一次")
        self.user.taken = set()                                # 占它的软件关了
        self.look(5)
        self.assertEqual((True, True), self.ok())

    def test_no_key_chosen_is_not_a_failure(self):
        self.book.put(self.basic, "stop", "")
        self.book.put(self.basic, "pause", "")
        self.look()
        self.assertEqual(((True, True), {}), (self.ok(), self.user.held))
        self.assertEqual(("", ""), (self.bar.hotkey(), self.bar.pause_key()))

    def test_still_heard_while_the_software_holds_ctrl(self):
        """用自己的桌面往下飞，软件按着 Ctrl 好几秒：他单按 F9，Windows 认成 Ctrl+F9。这时候停不下来就糟了。"""
        self.look()
        self.assertFalse(self.user.tap("Ctrl+F9"), "没在跑的时候不多占别人的键")
        self.task.enabled = True
        self.look()
        for key in ("F9", "Ctrl+F9", "Shift+F9", "Ctrl+Shift+F9"):
            self.assertTrue(self.user.tap(key), key)
            self.look()
        self.assertEqual(4, self.bar.toggle_requested.emit.call_count)
        self.assertTrue(self.user.tap("Ctrl+F10"))
        self.look()
        self.bar._kibo_pause.assert_called_once_with()
        self.task.enabled = False
        self.look()
        self.assertEqual({rules.code("F9"), rules.code("F10")}, set(self.user.held.values()), "停下就还回去")

    def test_in_the_background_nothing_more_is_taken(self):
        self.back, self.task.enabled = True, True
        self.look()
        self.assertEqual(2, len(self.user.held))

    def test_the_spare_ones_may_fail(self):
        self.task.enabled, self.user.taken = True, {rules.code("Ctrl+F9")}
        self.look()
        self.assertEqual((True, True), self.ok())

    def test_the_spare_ones_never_take_the_place_of_a_chosen_one(self):
        self.book.put(self.basic, "stop", "Ctrl+Alt+K")
        self.book.put(self.basic, "pause", "Ctrl+Shift+F8")
        self.task.enabled = True
        self.look()
        self.assertEqual((True, True), self.ok())
        for key in ("Ctrl+Alt+K", "Ctrl+Alt+Shift+K"):
            self.assertTrue(self.user.tap(key), key)
        self.assertFalse(self.user.tap("Alt+K"), "他选的里头有 Ctrl，光按 Alt+K 不算")

    def test_the_loop_survives_an_error(self):
        self.look()
        self.user.PeekMessageW = Mock(side_effect=OSError("没了"))
        with self.assertLogs("src.ui.hotkeys", "ERROR"):
            self.look()
        del self.user.PeekMessageW
        self.user.tap("F9")
        self.look()
        self.bar.toggle_requested.emit.assert_called_once_with()

    def test_lets_go_on_the_way_out(self):
        self.look()
        self.bar._release_hotkey()
        self.assertEqual({}, self.user.held)
        self.bar.handler.stop.assert_called_once_with()

    def test_installed_once(self):
        module = SimpleNamespace(RunBar=type("RunBar", (), {}))
        hotkeys.install(module)
        first = module.RunBar._check_hotkey
        hotkeys.install(module)
        self.assertIs(first, module.RunBar._check_hotkey)

    def test_tries_before_changing(self):
        """先试占一下再换：跑到一半换成一个占不到的，就没有键能停了。"""
        self.user.taken = {rules.code("F8")}
        self.assertFalse(hotkeys.free("F8"))
        self.assertTrue(hotkeys.free("F7"))
        self.assertEqual({}, self.user.held, "试完就放手")

    def test_goes_to_the_box_that_is_waiting(self):
        self.assertFalse(hotkeys.offer("F10"))
        box = SimpleNamespace(take=Mock())
        hotkeys.waiting = box
        self.assertTrue(hotkeys.offer("F10"))
        box.take.assert_called_once_with("F10")


class AiTests(unittest.TestCase):
    def test_the_ai_does_not_press_them(self):
        """在自己的桌面上，它一按就把正在跑的停了。"""
        from src.kibo import ai_control
        box = SimpleNamespace(name="背包", x=1, y=1, width=5, height=5)
        with patch.object(rules, "mine", frozenset(("f9", "k"))):
            for op, key in (("key", "f9"), ("down", "k")):
                with self.assertRaisesRegex(ValueError, "停止键、暂停键"):
                    ai_control.guard(op, {"key": key}, [box], 100, known=True)
            ai_control.guard("key", {"key": "j"}, [box], 100, known=True)


if __name__ == "__main__":
    unittest.main()
