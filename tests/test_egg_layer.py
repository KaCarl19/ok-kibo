"""大地图上有蛋的蛋巢：有几处写几处，画在该画的地方；一处都不知道时不占地方。"""
import json
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from src.kibo import egg_sightings as eggs
from src.kibo import consent, data_pack, servers
from src.ui import egg_layer
from src.ui.egg_layer import EggGo, EggLayer, EggToggle


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=eggs.BEIJING)


class EggLayerTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(eggs, "FILE", self.folder / "eggs.json"))
        self.here = [eggs.Nest(1, "随机蛋巢", 100., 40., 0., eggs.HAS), eggs.Nest(2, "固定蛋点", 500., 40., 0., eggs.HAS)]
        self.todo = self.enterContext(patch.object(eggs, "seen", side_effect=lambda region, when=None: self.here if region == "xysg" else []))
        icon = QPixmap(32, 32)
        icon.fill("#ff0000")
        self.canvas = SimpleNamespace(region="xysg", zoom=1., update=lambda: None, width=lambda: 200, height=lambda: 80, _icon=lambda path: icon,
                                      _screen=lambda x, y: QPointF(x, y))
        self.layer = EggLayer(self.canvas)
        self.data = self.enterContext(patch.object(data_pack, "state", return_value=data_pack.State("fits", 1, 1, "")))

    def painted(self, bright=200):
        image = QImage(200, 80, QImage.Format_RGB32)
        image.fill("#000000")
        with QPainter(image) as painter:
            self.layer.paint(painter)
        return image.pixelColor(100, 40).red() > bright

    def test_only_the_eggs_on_screen_are_drawn_and_the_switch_hides_them(self):
        self.assertTrue(self.painted())
        self.layer.on = False
        self.assertFalse(self.painted())
        self.layer.on, self.canvas.region = True, "fls"
        self.assertFalse(self.painted())

    def test_the_file_is_read_again_only_when_it_changed(self):
        self.layer.nests(), self.layer.nests()
        self.assertEqual(1, self.todo.call_count)
        eggs.FILE.write_text("{}", encoding="utf-8")
        self.here = self.here[:1]
        self.assertEqual([1], [nest.id for nest in self.layer.nests()])

    def test_asked_again_once_the_data_is_put_right(self):
        """地形数据坏了时问到的是没有；重装好以后蛋的记录没变，也要再问。"""
        here, self.here = self.here, []
        self.assertEqual([], self.layer.nests())
        self.here = here
        with patch.object(data_pack, "changes", return_value=data_pack.changes() + 1):
            self.assertEqual(2, len(self.layer.nests()))
            self.layer.nests()
        self.assertEqual(2, self.todo.call_count)

    def test_the_map_never_waits_for_the_unpacking(self):
        """游戏数据正在后台展开：先照旧画，换了图就先不画，别把上一张图的蛋画过来；展开完了马上认。"""
        busy = self.enterContext(patch.object(data_pack, "busy", return_value=True))
        self.assertEqual(([], 0), (self.layer.nests(), self.todo.call_count))
        busy.return_value = False
        self.assertEqual(2, len(self.layer.nests()))
        busy.return_value = True
        eggs.FILE.write_text("{}", encoding="utf-8")
        self.assertEqual((2, 1), (len(self.layer.nests()), self.todo.call_count))
        self.canvas.region = "fls"
        self.assertEqual([], self.layer.nests())
        self.canvas.region, busy.return_value, self.here = "xysg", False, self.here[:1]
        self.assertEqual([1], [nest.id for nest in self.layer.nests()])

    def test_the_bar_says_how_many_and_is_gone_when_there_are_none(self):
        page = QWidget()
        toggle = EggToggle(self.layer)
        toggle.setParent(page)
        toggle.refresh()
        self.assertIn("2 处", toggle.text())
        self.assertFalse(toggle.isHidden())
        toggle.setChecked(False)
        self.assertFalse(self.layer.on)
        self.canvas.region = "fls"
        toggle.refresh()
        self.assertTrue(toggle.isHidden())

    def test_the_bar_says_when_they_change(self):
        toggle = EggToggle(self.layer)
        for now, said in (("2026-12-30 09:30", "18 小时后换"), ("2026-12-28 04:00", "3 天后换"), ("2026-12-28 20:00", "2 天 8 小时后换"), ("2026-12-31 03:59", "1 分钟后换")):
            with patch.object(eggs, "now", lambda: at(now)):
                self.canvas.region = "fls"                                      # 一处都没有的图不显示，这里只看字
                toggle.refresh()
                self.assertTrue(toggle.text().endswith(said), (now, toggle.text()))

    def test_not_looked_at_is_not_empty(self):
        """换了一批、还没飞过的时候，以前和「没有蛋」画得一模一样，还写着「灰色小点是空着的」：看着像三天都没蛋。"""
        def drawn(state):
            self.here[:] = [eggs.Nest(1, "随机蛋巢", 100., 40., 0., state, None if state == eggs.UNKNOWN else at("2026-12-31 04:30"))]
            self.layer._key = None
            return self.painted(40)
        self.assertEqual((False, True), (drawn(eggs.UNKNOWN), drawn(eggs.NONE)), "没看过的是空心圈")
        toggle = EggToggle(self.layer)
        with patch.object(eggs, "now", lambda: at("2026-12-31 05:00")):
            for state, said in ((eggs.UNKNOWN, "有蛋的 0 处，1 处没看过，2 天 23 小时后换"), (eggs.NONE, "有蛋的 0 处，2 天 23 小时后换")):
                drawn(state)
                toggle.refresh()
                self.assertEqual(said, toggle.text())

    def test_what_each_kind_of_spot_says(self):
        """固定的说还要等多久，会换的说几时换一批；软件去不了的说明白。"""
        now, fixed, loose = at("2026-12-30 09:30"), "固定蛋点", "随机蛋巢"
        nest = lambda name, state, seen=None, shut="": eggs.Nest(1, name, 0., 0., 0., state, seen and at(seen), shut)
        for one, said, short in (
                (nest(fixed, eggs.TAKEN, "2026-12-28 05:30"), "固定蛋点：12-28 05:30 捡走的，还要等 18 小时", "18 小时"),
                (nest(fixed, eggs.NONE, "2026-12-29 20:00"), "固定蛋点：12-29 20:00 看过没有蛋，最多再等 2 天 8 小时", "2 天 8 小时"),
                (nest(fixed, eggs.DUE, "2026-12-30 01:00"), "固定蛋点：空了满 70 小时，应该又有蛋了", "该有了"),
                (nest(fixed, eggs.HAS, "2026-12-29 20:00", "头顶有东西盖着"), "固定蛋点：有蛋，捡走以后过 70 小时再有，软件去不了（头顶有东西盖着），要自己去捡", "固定"),
                (nest(fixed, eggs.UNKNOWN), "固定蛋点：还没看过有没有蛋，捡走以后过 70 小时再有", "没看过"),
                (nest(loose, eggs.HAS, "2026-12-29 20:00"), "会换的蛋巢：有蛋。12 月 31 日凌晨 4 点换一批，还有 18 小时", ""),
                (nest(loose, eggs.TAKEN, "2026-12-29 20:00", "在禁飞区里"), "会换的蛋巢：这一批捡走了。12 月 31 日凌晨 4 点换一批，还有 18 小时", ""),
                (nest(loose, eggs.UNKNOWN), "会换的蛋巢：这一批还没看过。12 月 31 日凌晨 4 点换一批，还有 18 小时", "")):
            self.assertEqual(said, egg_layer.words(one, now))
            if one.fixed:
                self.assertEqual(short, self.layer._short(one, now))

    def test_empty_ones_are_small_and_only_up_close(self):
        self.here[:] = [eggs.Nest(1, "随机蛋巢", 50., 20., 0., eggs.TAKEN, at("2026-12-29 20:00")), eggs.Nest(2, "固定蛋点", 100., 20., 0., eggs.TAKEN, at("2026-12-29 20:00"))]
        self.assertEqual([], self.layer.nests(), "空着的不算有蛋")
        for zoom, spots in ((1., [1, 2]), (.1, [2])):
            self.canvas.zoom = zoom
            self.assertEqual(spots, [nest.id for x in (50, 100) if (nest := self.layer.at(QPointF(x, 20))) is not None], zoom)
            self.painted()
        self.assertIsNone(self.layer.at(QPointF(75, 20)))
        self.layer.on = False
        self.assertIsNone(self.layer.at(QPointF(100, 20)))

    def test_asked_again_when_a_fixed_one_is_due(self):
        eggs.FILE.write_text(json.dumps({"xysg": {"2": [eggs.TAKEN, at("2026-12-27 12:00").isoformat()]}}), encoding="utf-8")
        for now, asked in (("2026-12-30 09:58", 1), ("2026-12-30 09:59", 1), ("2026-12-30 10:00", 2), ("2026-12-30 12:00", 2), ("2026-12-31 04:00", 3)):
            with patch.object(eggs, "now", lambda: at(now)):
                self.layer.nests()
                self.assertEqual(asked, self.todo.call_count, now)

    def go(self, *, agreed, answer=True, refused="", regions=None):
        """点一下「去捡蛋」。返回 (问了什么, 说了什么, 开始了没有)。"""
        self.asked, self.told, started = [], [], []
        button = EggGo(self.layer)
        button.ask = lambda text: self.asked.append(text) or answer
        button.tell = lambda text, door="": self.told.append((text, door))
        given = [agreed]
        with patch.object(consent, "given", lambda *a: given[0]), patch.object(consent, "agree", lambda *a: given.__setitem__(0, True) or True), \
                patch.object(egg_layer.actions, "fetch_eggs", lambda name, window=None, ask=False: started.append(name) or refused):
            button.clicked.emit() if regions is None else button.start(regions)
        return self.asked, self.told, started

    def test_first_time_says_what_it_will_do_and_waits_for_a_yes(self):
        asked, _, started = self.go(agreed=False, answer=False)
        self.assertEqual((1, []), (len(asked), started))
        for word in ("新芽山谷", "2 处", "下坐骑", "背包"):
            self.assertIn(word, asked[0])
        self.assertEqual(["新芽山谷"], self.go(agreed=False)[2])

    def test_an_old_yes_still_goes_and_only_hears_of_the_new_thing(self):
        """以前点过「捡蛋」、没看过「打掉缠上来的」：不再问，直接去；按钮的提示里顺带一句。"""
        given = {egg_layer.actions.PICKING}
        with patch.object(consent, "given", lambda *who: who in given), patch.object(egg_layer.actions, "_task", lambda: SimpleNamespace(config={})), \
                patch.object(egg_layer.actions, "fetch_eggs", lambda *a, **more: ""):
            button = EggGo(self.layer)
            self.addCleanup(button.close)
            button.ask = lambda text: self.fail("不许再问")
            button.start(["xysg"])
            button.refresh()
            self.assertIn("被奇波缠上", button.toolTip())
            given.add(egg_layer.actions.CLEARING)
            button.refresh()
            self.assertNotIn("被奇波缠上", button.toolTip())

    def test_the_first_yes_covers_fighting_back(self):
        given = set()
        with patch.object(consent, "given", lambda *who: who in given), patch.object(consent, "agree", lambda *who: given.add(who) or True), \
                patch.object(egg_layer.actions, "fetch_eggs", lambda *a, **more: ""):
            button, asked = EggGo(self.layer), []
            button.ask = lambda text: asked.append(text) or True
            button.start(["xysg"])
        self.assertIn("先打掉它们再捡", asked[0])
        self.assertEqual({egg_layer.actions.PICKING, egg_layer.actions.CLEARING}, given)

    def test_later_it_just_goes(self):
        asked, told, started = self.go(agreed=True)
        self.assertEqual(([], ["新芽山谷"]), (asked, started))
        self.assertIn("开始", told[0][0])

    def test_says_why_it_could_not_start(self):
        for why, word, door in (("risk", "打勾", "risk"), ("busy", "正忙着", ""), ("update", "正在更新软件", ""), ("没见过的", "没准备好", "")):
            told = self.go(agreed=True, refused=why)[1]
            self.assertIn(word, told[0][0])
            self.assertEqual(door, told[0][1])

    def test_the_button_is_always_there_and_says_how_to_get_eggs(self):
        """主人 12-22 用全新安装找不到捡蛋在哪：一直摆着，哪里都没有蛋时点了说清楚怎么才有，不开始、不要他点头。"""
        page = QWidget()
        button = EggGo(self.layer)
        button.setParent(page)
        for region in ("xysg", "fls"):
            self.canvas.region = region
            button.refresh()
            self.assertFalse(button.isHidden())
        self.here = []
        asked, told, started = self.go(agreed=False)
        self.assertEqual(([], []), (asked, started))
        self.assertIn("先跑一趟图", told[0][0])

    def test_says_which_map_has_them_when_this_one_has_none(self):
        """12-23 查出来的：这张图捡完了、另一张还有，点了却说「现在还不知道哪里有蛋」，叫他再跑一趟。"""
        self.canvas.region = "fls"
        asked, told, started = self.go(agreed=False)
        self.assertEqual(([], [], ""), (asked, started, told[0][1]))
        for word in ("弗利斯城邦现在没有", "新芽山谷有 2 处", "把地图换过去"):
            self.assertIn(word, told[0][0])
        self.assertNotIn("先跑一趟图", told[0][0])

    def test_says_what_is_wrong_with_the_game_data(self):
        """没有资料的，再跑多少趟图也认不出蛋，照资料那边的原话说。和游戏不是同一版的照样能捡，要说真正的缘故。"""
        self.here = []
        self.data.return_value = data_pack.State("none", None, None, "这台电脑上没有游戏数据。")
        self.assertEqual(([], [("这台电脑上没有游戏数据。", "")], []), self.go(agreed=False))
        for kind in ("old", "ahead"):
            self.data.return_value = data_pack.State(kind, 1, 2, "照样能用。")
            asked, told, started = self.go(agreed=False)
            self.assertEqual(([], [], 1), (asked, started, len(told)))
            self.assertIn("先跑一趟图", told[0][0])

    def test_after_another_server_it_still_says_where_the_eggs_are(self):
        """上回玩的是日服：资料好好的，照样说为什么没去捡，再补一句日服现在捡不了。不能答非所问，只说地形没核对过。"""
        self.data.return_value = data_pack.State("abroad", 1, None, "你上回玩的是日服。地形数据是照国服做的……")
        with patch("src.kibo.game_version.server", return_value="ja"), patch.dict(servers.CAN["ja"], {"egg": servers.SHUT}):
            self.canvas.region = "fls"
            for words in (("弗利斯城邦现在没有", "新芽山谷有 2 处"), ("先跑一趟图",)):
                asked, told, started = self.go(agreed=False)
                self.assertEqual(([], []), (asked, started))
                for word in (*words, "日服", "还不能捡蛋"):
                    self.assertIn(word, told[0][0])
                self.assertNotIn("照国服做的", told[0][0])
                self.here = []

    def test_on_a_server_where_it_is_not_ready_nothing_starts(self):
        """图上还画着国服那时候认出来的蛋：在外服点了，说为什么，不开始，也不要他点头。"""
        with patch("src.kibo.game_version.server", return_value="ja"), patch.dict(servers.CAN["ja"], {"egg": servers.SHUT}):
            asked, told, started = self.go(agreed=True)
        self.assertEqual(([], []), (asked, started))
        self.assertIn("日服", told[0][0])
        self.assertIn("还不能捡蛋", told[0][0])

    def test_the_first_one_to_try_it_is_asked_first(self):
        """做好了、还没人试过的服：先说清楚会按什么、只做一个、怎么停。没点头不开始。"""
        given, actions = {egg_layer.actions.PICKING}, egg_layer.actions
        with patch("src.kibo.game_version.server", return_value="zh-TW"), patch.dict(servers.CAN["zh-TW"], {"egg": servers.TRY}), \
                patch.object(consent, "given", lambda *who: who in given), patch.object(consent, "agree", lambda *who: given.add(who) or True), \
                patch.object(actions, "_start") as start, patch.object(actions, "_unsettled", return_value=False):
            self.assertEqual("first", actions.fetch_eggs("新芽山谷"), "别处来的也过不去")
            button, asked, answer = EggGo(self.layer), [], False
            button.ask, button.tell = lambda text: asked.append(text) or answer, lambda *a: None
            button.start(["xysg"])
            self.assertEqual((1, 0), (len(asked), start.call_count))
            for word in ("繁中服捡蛋还没有人试过", "只捡 1 个", "W、", "F", "Ctrl", "停止"):
                self.assertIn(word, asked[0])
            answer, start.return_value = True, ""
            button.start(["xysg"])
            self.assertEqual((2, 1), (len(asked), start.call_count))
            self.assertIn(("new_server", "zh-TW:egg"), given)
            button.start(["xysg"])
            self.assertEqual((2, 2), (len(asked), start.call_count), "点过头的不再问")

    def test_after_the_first_egg_it_asks_whether_it_was_right(self):
        """先试的那一个蛋捡过了：先问做对了没有。没答不去，说没做对就关着，说做对了接着去。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import server_trial
        actions = egg_layer.actions
        with TemporaryDirectory() as folder, patch.object(server_trial, "STORE", Path(folder) / "trial.json"), patch("src.kibo.game_version.server", return_value="zh-TW"), \
                patch.object(consent, "given", return_value=True), patch.object(actions, "_start", return_value="") as start, patch.object(actions, "_unsettled", return_value=False):
            button, told = EggGo(self.layer), []
            self.addCleanup(button.close)
            button.tell = lambda text, *more: told.append(text)
            for says, went, left in ((None, 0, 0), (False, 0, 0), (True, 1, None)):
                server_trial._write("zh-TW:egg", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
                self.assertEqual("first", actions.fetch_eggs("新芽山谷"), "别处来的先不开始")
                button.judge = lambda text: self.assertIn("先试的 1 个蛋做完了", text) or says
                button.start(["xysg"])
                self.assertEqual((went, left), (start.call_count, server_trial.left("zh-TW", "egg")), says)
            self.assertIn("没做对", told[0])

    def test_the_answer_goes_to_the_server_it_was_asked_about(self):
        """框还开着，软件认出换了服：答的还是问的那个。没做对的说的也是那个服。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from src.kibo import server_trial
        actions = egg_layer.actions
        with TemporaryDirectory() as folder, patch.object(server_trial, "STORE", Path(folder) / "trial.json"), patch("src.kibo.game_version.server") as now, \
                patch.object(consent, "given", return_value=True), patch.object(actions, "_start", return_value=""), patch.object(actions, "_unsettled", return_value=False):
            for says, left in ((True, None), (False, 0)):
                now.return_value = "ja"
                server_trial._write("ja:egg", {"at": "", "version": None, "app": server_trial._app(), "tries": 1, "ok": None})
                button, told = EggGo(self.layer), []
                self.addCleanup(button.close)
                button.tell = lambda text, *more: told.append(text)
                button.judge = lambda text: setattr(now, "return_value", "zh-TW") or says
                button.start(["xysg"])
                self.assertEqual((left, 1), (server_trial.left("ja", "egg"), server_trial.left("zh-TW", "egg")))
            self.assertIn("日服上回没做对", told[0])

    def test_what_it_says_on_another_server_agrees_with_itself(self):
        """两段话接着问：前面说只捡 1 个、按哪些键，后面不能又说全捡一遍、会打掉缠上来的。还手那一条也不能一起记成同意。"""
        given, actions = set(), egg_layer.actions
        with patch("src.kibo.game_version.server", return_value="ja"), patch.dict(servers.CAN["ja"], {"egg": servers.TRY}), \
                patch.object(consent, "given", lambda *who: who in given), patch.object(consent, "agree", lambda *who: given.add(who) or True), \
                patch.object(actions, "fetch_eggs", lambda *a, **more: ""), patch.object(actions, "_task", lambda: SimpleNamespace(config={})):
            button, asked = EggGo(self.layer), []
            self.addCleanup(button.close)
            button.ask = lambda text: asked.append(text) or True
            button.start(["xysg"])
            button.refresh()
        self.assertEqual({("new_server", "ja:egg"), actions.PICKING}, given)
        self.assertEqual(2, len(asked))
        for text in asked:
            self.assertIn("不还手", text)
            self.assertNotRegex(text, "打掉|全捡一遍|鼠标左键|大约")
        self.assertNotIn("打掉", button.toolTip(), "做不了的不要去劝")

    def test_asks_to_wait_while_the_data_is_being_unpacked(self):
        """正在展开的时候什么都不去问：问了窗口要停十来秒。首页点的也一样。"""
        with patch.object(data_pack, "busy", return_value=True):
            for regions in (None, ["xysg", "fls"]):
                asked, told, started = self.go(agreed=True, regions=regions)
                self.assertEqual(([], []), (asked, started))
                self.assertIn("游戏资料正在准备", told[0][0])
        self.assertEqual((0, 0), (self.todo.call_count, self.data.call_count))

    def test_eggs_out_of_reach_stay_on_the_map_but_are_not_fetched(self):
        """软件去不了的照样画（淡一点），他可以自己去；「去捡蛋」不数它，只剩它们的不开始。"""
        self.here[0] = eggs.Nest(1, "随机蛋巢", 100., 40., 0., eggs.HAS, None, "在禁飞区里")
        image = QImage(200, 80, QImage.Format_RGB32)
        image.fill("#000000")
        with QPainter(image) as painter:
            self.layer.paint(painter)
        self.assertTrue(60 < image.pixelColor(100, 40).red() < 200)
        asked, _, started = self.go(agreed=False)
        self.assertEqual(["新芽山谷"], started)
        self.assertIn("1 处", asked[0])
        self.here[1] = eggs.Nest(2, "固定蛋点", 500., 40., 0., eggs.HAS, None, "在首领的领地里")
        eggs.FILE.write_text("{}", encoding="utf-8")
        _, told, started = self.go(agreed=True)
        self.assertEqual([], started)
        self.assertIn("要自己去捡", told[0][0])

    def test_from_the_home_page_it_fetches_both_maps(self):
        with patch.object(egg_layer.egg_sightings, "todo", lambda region, when=None: self.here[:1] if region == "fls" else self.here):
            for regions, name, count in ((["xysg", "fls"], "两图都跑", "3 处"), (["fls"], "弗利斯城邦", "1 处")):
                asked, _, started = self.go(agreed=False, regions=regions)
                self.assertEqual([name], started)
                self.assertIn(count, asked[0])
        self.assertIn("弗利斯城邦有", asked[0])


if __name__ == "__main__":
    unittest.main()
