"""界面摆法的存档：规格第七节「读」那张表每行一条。坏一项只丢那一项；整个坏了用上一份或默认，坏的留着；从第 1 版接着用。"""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.ui.layout_store import DEFAULT, KEYS, JsonFile, LayoutStore

GOOD = {
    "version": 2, "app": "1.5.0", "saved_at": "2026-12-22 10:31:07", "screens": [[0, 0, 2560, 1392]],
    "simple": {"pages": {"home": [[5, ["start"]], [4, ["today", "last"]]]}, "hid": {"home": ["watch"]}, "nav_small": False},
    "advanced": {"current": "默认", "nav_small": False, "sets": {
        "默认": {"order": ["home", "map", "my-1"], "names": {"my-1": "盯跑图"}, "away": ["egg"],
                 "pages": {"my-1": [[4, ["start", "last"]], [7, ["map"]]]}, "open": ["panel:today"], "hid": {}},
        "画路线": {"order": [], "names": {}, "away": [], "pages": {"route": [[9, ["map"]]]}, "open": []}}},
    "windows": {"panel:today": {"open": True, "from": "home", "rect": [1360, 40, 470, 430], "maximized": False, "pinned": True, "opacity": 1.0},
                "page:found": {"open": False, "from": "found", "rect": [900, 60, 1100, 700], "maximized": False, "pinned": False, "opacity": .8}}}


class Folder(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="kibo-layout-")
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.path, self.old = self.folder / "kibo_layout.json", self.folder / "window_layout.json"

    def files(self):
        return sorted(path.name for path in self.folder.iterdir())

    def write(self, data, path=None):
        (path or self.path).write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), "utf-8")

    def open(self, data=None) -> LayoutStore:
        if data is not None:
            self.write(data)
        with patch("src.ui.layout_store.logger"):
            return LayoutStore(self.path, self.old)

    def saved(self) -> dict:
        return json.loads(self.path.read_text("utf-8"))

    def changed(self, **more) -> dict:
        """一份好的存档，换掉其中几样。"""
        return {**json.loads(json.dumps(GOOD)), **more}


class RoundTrip(Folder):
    def test_first_time_everything_is_default(self):
        store = self.open()
        self.assertEqual(({}, {}, {}, ""), (store.spots, store.boards["simple"].pages, store.boards["advanced"].pages, store.file.problem))
        self.assertEqual([], self.files(), "只是打开看一眼，不留文件")

    def test_what_was_saved_comes_back(self):
        store = self.open(GOOD)
        self.assertEqual({"home": [[5, ["start"]], [4, ["today", "last"]]]}, store.boards["simple"].pages)
        self.assertEqual({"home": ["watch"]}, store.boards["simple"].hid)
        board = store.boards["advanced"]
        self.assertEqual((["home", "map", "my-1"], {"my-1": "盯跑图"}, ["egg"], {"my-1": [[4, ["start", "last"]], [7, ["map"]]]}, ["panel:today"]),
                         (board.order, board.names, board.away, board.pages, board.open))
        spot = store.spots["panel:today"]
        self.assertEqual((True, "home", [1360, 40, 470, 430], True, 1.0), (spot.open, spot.page, spot.rect, spot.pinned, spot.opacity))
        self.assertEqual((False, .8), (store.spots["page:found"].open, store.spots["page:found"].opacity))
        store.app = "9.9"
        with patch("src.ui.layout_store.now", return_value="2026-12-23 01:02:03"):
            self.assertTrue(store.save())
        self.assertEqual(self.changed(app="9.9", saved_at="2026-12-23 01:02:03"), self.saved(), "别的布局、没用到的项都原样留着")

    def test_the_layout_in_use_is_the_one_that_is_changed(self):
        data = self.changed()
        data["advanced"]["current"] = "画路线"
        store = self.open(data)
        self.assertEqual({"route": [[9, ["map"]]]}, store.boards["advanced"].pages)
        store.boards["advanced"].pages["home"] = [[4, ["start"]]]
        store.save()
        sets = self.saved()["advanced"]["sets"]
        self.assertEqual({"route": [[9, ["map"]]], "home": [[4, ["start"]]]}, sets["画路线"]["pages"])
        self.assertEqual(data["advanced"]["sets"]["默认"], sets["默认"])


class OneBadThing(Folder):
    """坏一项只丢那一项，别的照用。"""

    def windows(self, **spot):
        return self.changed(windows={"panel:today": {**GOOD["windows"]["panel:today"], **spot}, "page:found": GOOD["windows"]["page:found"]})

    def pages(self, columns, mode="simple"):
        data = self.changed()
        target = data["simple"] if mode == "simple" else data["advanced"]["sets"]["默认"]
        target["pages"] = {"home": columns, "found": [[4, ["history"]]]}
        store = self.open(data)
        self.assertEqual([[4, ["history"]]], store.boards[mode].pages["found"], "旁边那一页不受影响")
        return store.boards[mode].pages.get("home")

    def test_a_place_that_makes_no_sense(self):
        for rect in (["a", 1, 2, 3], [1, 2, 3], [0, 0, 0, 300], [0, 0, 300, -1], [0, 0, 1e9, 5], [200_000, 0, 300, 300], [1.5, 0, 300, 300], "屏幕中间", None, {}):
            with self.subTest(rect=rect):
                store = self.open(self.windows(rect=rect))
                self.assertIsNone(store.spots["panel:today"].geometry())
                self.assertTrue(store.spots["panel:today"].open, "位置坏了，还是要摆出来")
                self.assertEqual([900, 60, 1100, 700], store.spots["page:found"].rect)

    def test_opacity_out_of_range(self):
        for opacity in (0, .2, 1.4, "半透明", None, True, float("nan")):
            with self.subTest(opacity=opacity):
                self.assertEqual(1.0, self.open(self.windows(opacity=opacity)).spots["panel:today"].opacity)
        self.assertEqual(.35, self.open(self.windows(opacity=.35)).spots["panel:today"].opacity)

    def test_a_window_that_is_not_a_record(self):
        for bad in (5, "开着", None, [1, 2]):
            store = self.open(self.changed(windows={"panel:today": bad, "page:found": GOOD["windows"]["page:found"]}))
            self.assertEqual(["page:found"], list(store.spots))

    def test_unknown_panels_stay_in_the_file(self):
        """可能是新版本写的，或者那个功能暂时没数据。不显示由台面管，这里要原样留着。"""
        columns = [[4, ["start", "以后的面板"]], [3, ["也没见过"]]]
        self.assertEqual(columns, self.pages(columns))
        store = self.open(self.changed(windows={"panel:以后的": {"open": True, "rect": [1, 2, 500, 400]}}))
        store.save()
        self.assertTrue(self.saved()["windows"]["panel:以后的"]["open"])

    def test_the_same_panel_twice_on_a_page(self):
        self.assertEqual([[4, ["start", "today"]], [3, ["last"]]], self.pages([[4, ["start", "today", "start"]], [3, ["today", "last"]]]))

    def test_a_share_that_is_no_number(self):
        for share in ("宽", None, 0, .4, 21, -3, True, float("nan")):
            with self.subTest(share=share):
                self.assertEqual([[4, ["start"]], [7.5, ["today"]]], self.pages([[share, ["start"]], [7.5, ["today"]]]))
        for share in (.5, 20):
            self.assertEqual(share, self.pages([[share, ["start"]]])[0][0])

    def test_a_page_with_nothing_usable_counts_as_untouched(self):
        for columns in ([], [[4, []]], [[4, [5, None]]], "start", 7, None, {"a": 1}, [["start"]], ["start", "today"], [[4, "start"]]):
            with self.subTest(columns=columns):
                self.assertIsNone(self.pages(columns))
                self.assertIsNone(self.pages(columns, "advanced"))
        self.assertEqual([[4, ["today"]]], self.pages([["start"], [4, ["today"]], 9]), "坏的那一栏丢掉，好的留着")

    def test_a_layer_is_missing_or_the_wrong_kind(self):
        for key in ("simple", "advanced", "windows", "screens"):
            for bad in (None, 5, "坏了", [], [[1]], {}):
                with self.subTest(key=key, bad=bad):
                    store = self.open(self.changed(**{key: bad}))
                    self.assertFalse(store.file.problem)
                    if key != "windows":
                        self.assertIn("panel:today", store.spots)
                    if key != "simple":
                        self.assertIn("home", store.boards["simple"].pages)
                    if key != "advanced":
                        self.assertIn("my-1", store.boards["advanced"].pages)
                    self.assertTrue(store.save())
        for key, bad, good in (("order", "home", []), ("order", ["home", 5, "map"], ["home", "map"]), ("away", 3, []), ("names", ["a"], {}),
                               ("hid", ["home"], {}), ("hid", {"home": "watch", "map": ["today", 3]}, {"map": ["today"]}),
                               ("names", {"my-1": 5, "my-2": "好"}, {"my-2": "好"}), ("open", {}, []), ("pages", [], {})):
            with self.subTest(key=key, bad=bad):
                data = self.changed()
                data["advanced"]["sets"]["默认"][key] = bad
                self.assertEqual(good, getattr(self.open(data).boards["advanced"], key))

    def test_the_layout_it_remembers_is_gone(self):
        for current in ("没有这一套", 5, None):
            data = self.changed()
            data["advanced"]["current"] = current
            store = self.open(data)
            self.assertEqual((DEFAULT, ["home", "map", "my-1"]), (store.current, store.boards["advanced"].order))


class WholeFile(Folder):
    def test_not_json_or_not_a_record(self):
        for text in ("", "{", "[]", "null", '"字"', '{"simple": {}}', '{"version": "2"}', '{"version": true}'):
            with self.subTest(text=text):
                store = self.open(text)
                self.assertEqual({}, store.spots)
                self.assertTrue(store.file.problem)
                kept = [name for name in self.files() if ".broken-" in name]
                self.assertEqual(text, (self.folder / kept[-1]).read_text("utf-8"), "坏的那份留着")
                for path in self.folder.iterdir():
                    path.unlink()

    def test_the_last_good_copy_is_used(self):
        store = self.open()
        store.spot("panel:map").rect = [10, 20, 500, 400]
        self.assertTrue(store.save())
        again = self.open()                                      # 每次打开后第一次写之前，留一份读成功的
        again.spot("page:home").rect = [30, 40, 500, 400]
        again.save()
        self.write("{ 写到一半")
        store = self.open()
        self.assertEqual([10, 20, 500, 400], store.spots["panel:map"].rect)
        self.assertTrue(store.file.problem)

    def test_only_three_broken_copies_are_kept(self):
        for second in range(5):
            self.write(f"坏 {second}")
            with patch("src.ui.layout_store.now", side_effect=lambda form: f"20261222-10310{second}"), patch("src.ui.layout_store.logger"):
                LayoutStore(self.path, self.old)
        self.assertEqual([f"kibo_layout.broken-20261222-10310{s}.json" for s in (2, 3, 4)], self.files())

    def test_power_cut_while_writing_leaves_no_half_file(self):
        """先写旁边的临时文件，写全了才换过去。断在哪一步，读到的都是完整的一份。"""
        self.open(GOOD).save()
        before = self.path.read_bytes()
        store = self.open()
        store.spot("panel:map").open = True
        with patch("src.ui.layout_store.os.replace", side_effect=KeyboardInterrupt):
            self.assertRaises(KeyboardInterrupt, store.save)
        self.assertEqual(before, self.path.read_bytes())
        (self.folder / "kibo_layout.tmp").write_text('{"version": 2, "sim', "utf-8")
        self.assertFalse(self.open().file.problem)

    def test_nowhere_to_write(self):
        """盘满了、文件被占着：记日志，软件照用，下次再试。"""
        store = self.open(GOOD)
        with patch("src.ui.layout_store.os.replace", side_effect=PermissionError("占用")), patch("src.ui.layout_store.logger") as log:
            self.assertFalse(store.save())
        log.warning.assert_called_once()
        self.assertEqual("", store.file.problem, "读得出来、只是存不进去，不能说成读不出来")
        self.assertTrue(store.save())

    def test_a_file_that_cannot_be_opened_right_now_is_left_alone(self):
        self.write(GOOD)
        with patch.object(Path, "read_bytes", side_effect=PermissionError("占用")):
            store = self.open()
        self.assertEqual({}, store.spots)
        self.assertTrue(store.file.problem)
        self.assertEqual(["kibo_layout.json"], self.files())

    def test_written_by_a_newer_version(self):
        """换回旧版软件时，不能把新版存的摆法冲掉。自己的存在旁边，以后先看自己那份。"""
        newer = json.dumps({"version": 3, "windows": []})
        store = self.open(newer)
        self.assertEqual(({}, ""), (store.spots, store.file.problem))
        store.spot("panel:map").rect = [10, 20, 500, 400]
        store.save()
        self.assertEqual(newer, self.path.read_text("utf-8"))
        self.assertEqual(["kibo_layout.json", "kibo_layout.v2.json"], self.files())
        self.assertEqual([10, 20, 500, 400], self.open().spots["panel:map"].rect)


class FromTheFirstVersion(Folder):
    """以前存在 window_layout.json 里：键是旧页面的类名或主窗口上的属性名，新做的几块写成「哪一页/哪一块」。"""

    RECORD = {"version": 1, "screens": [[0, 0, 2560, 1440]], "pages": {
        "MapTab": {"open": True, "rect": [2700, 220, 900, 640], "maximized": False, "pinned": False, "opacity": .8},
        "HomeTab": {"open": False, "rect": [1, 2, 900, 640]}, "tasks_page": {"open": True, "rect": [5, 6, 700, 500], "maximized": True},
        "home/today": {"open": True, "rect": [9, 9, 400, 300]}, "auto/start": {"open": True, "rect": [7, 7, 480, 560]},
        "home/start": {"open": False, "rect": [8, 8, 480, 560]}, "LazyPage:模板": {"open": True, "rect": [1, 1, 500, 400]}, "没见过": {"open": True}}}

    def test_places_are_carried_over(self):
        self.write(self.RECORD, self.old)
        store = self.open()
        self.assertEqual([[0, 0, 2560, 1440]], store.screens)
        spot = store.spots["panel:map"]
        self.assertEqual((True, [2700, 220, 900, 640], False, .8), (spot.open, spot.rect, spot.pinned, spot.opacity))
        self.assertEqual([1, 2, 900, 640], store.spots["page:home"].rect)
        self.assertTrue(store.spots["panel:tasks"].maximized)
        self.assertEqual((True, "home"), (store.spots["panel:today"].open, store.spots["panel:today"].page))
        self.assertEqual(("auto", [7, 7, 480, 560]), (store.spots["panel:start"].page, store.spots["panel:start"].rect), "两页上各有一份的，留开着的那份")
        self.assertEqual({"panel:map", "page:home", "panel:tasks", "panel:today", "panel:start"}, set(store.spots), "对不上的丢掉")
        store.save()
        self.assertEqual(2, self.saved()["version"])
        self.assertEqual(self.RECORD, json.loads(self.old.read_text("utf-8")), "旧的不动：换回以前的版本还能用")

    def test_only_when_there_is_no_file_of_its_own(self):
        self.write(self.RECORD, self.old)
        self.assertEqual({"panel:today", "page:found"}, set(self.open(GOOD).spots))
        self.write("{坏了")
        self.assertEqual({}, self.open().spots, "自己的坏了是坏了，不拿更早的来顶")

    def test_a_broken_old_file_is_said_too(self):
        self.write("{坏了", self.old)
        store = self.open()
        self.assertEqual({}, store.spots)
        self.assertTrue(store.file.problem)

    def test_the_old_file_cannot_be_opened_right_now(self):
        """升级后头一次打开，旧的那份正被占着：这次用默认，也不写。写了就有了自己的文件，以后再也不看旧的，位置全丢了。"""
        self.write(self.RECORD, self.old)
        real, busy = Path.read_bytes, self.old

        def read(path):
            if path == busy:
                raise PermissionError("占用")
            return real(path)
        with patch.object(Path, "read_bytes", read), patch("src.ui.layout_store.logger"):
            store = self.open()
        self.assertEqual({}, store.spots)
        self.assertTrue(store.file.problem)
        self.assertFalse(store.save())
        self.assertIn("panel:map", self.open().spots, "下次打开接上了")

    def test_one_bad_record_in_the_old_file(self):
        self.write({"version": 1, "pages": {"MapTab": 5, "tasks_page": {"open": True, "rect": ["a", 1, 2, 3]}}}, self.old)
        store = self.open()
        self.assertEqual(["panel:tasks"], list(store.spots))
        self.assertIsNone(store.spots["panel:tasks"].geometry())
        self.write({"version": 1, "pages": []}, self.old)
        self.assertEqual({}, self.open().spots)

    def test_a_block_that_took_over_another_keeps_its_place(self):
        """「反复打奇波」顶替了「定点蹲守」。用户自己摆过、藏过、拿出去过的，都算在新的头上。名字是用户起的，不动。"""
        board = {"order": ["guard", "home", "hunt"], "names": {"guard": "guard"}, "away": ["guard"], "open": ["guard"],
                 "pages": {"guard": [[4, ["guard", "map"]]], "home": [[4, ["start", "guard"]]]}, "hid": {"auto": ["guard"]}}
        self.write({"version": 2, "screens": [], "advanced": {"current": "默认", "sets": {"默认": board}},
                    "windows": {"panel:guard": {"open": True, "rect": [10, 20, 700, 500], "from": "guard"}, "panel:map": {"open": True, "from": "guard"}}})
        store = self.open()
        got = store.boards["advanced"]
        self.assertEqual((["hunt", "home"], {"hunt": "guard"}, ["hunt"], ["hunt"]), (got.order, got.names, got.away, got.open))
        self.assertEqual(({"hunt": [[4, ["hunt", "map"]]], "home": [[4, ["start", "hunt"]]]}, {"auto": ["hunt"]}), (got.pages, got.hid))
        self.assertEqual({"panel:hunt", "panel:map"}, set(store.spots))
        self.assertEqual("hunt", store.spots["panel:map"].page)

    def test_names_agree_with_the_registry(self):
        """登记表改了，这里要跟着改，不然旧界面和新外壳各记各的。"""
        from src.ui.panels import registry
        for panel in registry.PANELS.values():
            if panel.old:
                self.assertEqual(f"panel:{panel.id}", KEYS[panel.old])
        for old in registry.RETIRED:
            kind, _, name = KEYS[old].partition(":")
            self.assertIn(name, registry.PAGES if kind == "page" else registry.PANELS)
        self.assertEqual(set(KEYS), {panel.old for panel in registry.PANELS.values() if panel.old} | set(registry.RETIRED))


class Shut(Folder):
    """文件好好的，只是这会儿打不开：杀毒软件正在看、网盘正在同步。"""

    def test_left_alone_this_time(self):
        self.write({"version": 1, "a": 1})
        before = self.path.read_bytes()
        file = JsonFile(self.path, 1)
        with patch.object(Path, "read_bytes", side_effect=PermissionError("占着")), patch("src.ui.layout_store.logger"):
            self.assertEqual({}, file.load())
        self.assertTrue(file.problem)
        self.assertFalse(file.save({"a": 2}), "不能用默认盖掉一份好的")
        self.assertEqual(before, self.path.read_bytes())
        self.assertEqual({"version": 1, "a": 1}, JsonFile(self.path, 1).load(), "下次打开还在")


class Upgrades(Folder):
    """以后格式再变：先留一份旧的，再一级一级往上改。"""

    def test_step_by_step_with_a_copy_kept(self):
        self.write({"version": 1, "a": 1})
        steps = {1: lambda data: {"a": data["a"] + 1}, 2: lambda data: {"a": data["a"] * 10}}
        self.assertEqual({"a": 20, "version": 3}, JsonFile(self.path, 3, steps).load())
        self.assertEqual({"version": 1, "a": 1}, json.loads((self.folder / "kibo_layout.v1.bak").read_text("utf-8")))

    def test_no_way_up_or_a_step_that_fails(self):
        for steps in ({}, {1: lambda data: data["没有"]}):
            self.write({"version": 1, "a": 1})
            with patch("src.ui.layout_store.logger"):
                file = JsonFile(self.path, 2, steps)
                self.assertEqual({}, file.load())
            self.assertTrue(file.problem)
            self.assertEqual({"version": 1, "a": 1}, json.loads(self.path.read_text("utf-8")))


if __name__ == "__main__":
    unittest.main()
