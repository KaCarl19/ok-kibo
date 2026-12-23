"""调整界面：只用按钮、只用键盘都能把每一块挪到想放的地方；收起来的找得回来；撤销一步步退；恢复默认只清该清的；
关了再开还是那个样子，存坏了也打得开。全在真的外壳上点，不直接改数据。"""
import json
import os
import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, QPoint, QRect, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from tests import _floating_env as env
from tests.test_panel_host import Small
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
WAYS = ["往上", "往下", "往左", "往右", "宽一点", "窄一点", "收起来"]
FRONT = [["start"], ["today", "last", "watch"]]


class Edit(Small):
    def setUp(self):
        super().setUp()
        self.card, self.strip, self.steps = self.shell.edit.card, self.host.strip, self.host.history.steps

    def unlock(self):
        self.tap(self.host.lock_button)
        self.assertTrue(self.host.unlocked and self.strip.isVisible())

    def rows(self):
        """小卡上现在有哪几行：{字: 按钮}。"""
        self.assertTrue(self.card.isVisible())
        return {button.text(): button for button in self.card.buttons}

    def nudge(self, key, *words):
        """点开「挪动」，一个一个点过去，中间不重新打开。在下面看不见的，先滚过去。"""
        self.bench.show_me(self.bench.shells[key].move_button)
        self.tap(self.bench.shells[key].move_button)
        for word in words:
            self.tap(self.rows()[word])

    def shapes(self):
        return [list(keys) for keys in self.bench.shape]

    def key(self, widget, key):
        for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            QApplication.sendEvent(widget, QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier))
        env.pump()


class Nudging(Edit):
    """「挪动」：给不会拖的人。"""

    def test_locked_until_asked(self):
        shells = self.bench.shells.values()
        self.assertFalse(any(shell.veil.isVisible() or shell.move_button.isVisible() for shell in shells))
        self.unlock()
        self.assertTrue(all(shell.veil.isVisible() and shell.move_button.isVisible() for shell in shells))
        self.assertEqual("调好了", self.host.lock_button.text())
        self.tap(self.host.lock_button)
        self.assertFalse(self.strip.isVisible() or any(shell.veil.isVisible() for shell in shells))

    def test_every_direction_one_place_at_a_time(self):
        self.unlock()
        self.tap(self.bench.shells["last"].move_button)
        self.assertEqual(WAYS, list(self.rows()))
        for word, want in (("往上", [["start"], ["last", "today", "watch"]]), ("往下", FRONT), ("往左", [["start", "last"], ["today", "watch"]]), ("往右", FRONT)):
            self.tap(self.rows()[word])
            self.assertEqual(want, self.shapes(), word)
        self.assertTrue(self.card.isVisible(), "点了不收，能接着点")

    def test_a_new_column_at_either_end(self):
        """1280 宽放得下三栏：一直往左、一直往右，都能到最边上单独一栏。"""
        self.unlock()
        self.nudge("last", "往左", "往左")
        self.assertEqual([["last"], ["start"], ["today", "watch"]], self.shapes())
        self.assertEqual((False, ""), (self.rows()["往左"].isEnabled(), self.rows()["往左"].toolTip()), "已经在最边上，没什么可说的")
        for _ in range(3):
            self.tap(self.rows()["往右"])
        self.assertEqual([["start"], ["today", "watch"], ["last"]], self.shapes())
        self.assertFalse(self.rows()["往右"].isEnabled())

    def test_too_narrow_for_another_column_says_so(self):
        """放不下还给点的话，松手看着像没反应，或者把别的块挤到下面去。"""
        self.size(1100, 800)
        self.unlock()
        self.nudge("last", "往左")
        self.assertEqual([["start", "last"], ["today", "watch"]], self.shapes())
        left = self.rows()["往左"]
        self.assertEqual((False, "窗口不够宽，放不下"), (left.isEnabled(), left.toolTip()))
        self.tap(self.rows()["往右"])
        self.assertEqual("窗口不够宽，放不下", self.rows()["往右"].toolTip())

    def test_buttons_reach_every_place(self):
        """拿走这一块以后剩下的每一栏、每一个位置，只用四个方向都到得了。"""
        self.size(1700, 1000)
        self.unlock()
        first = self.shapes()
        for key in ("today", "watch", "start"):
            rest = [left for keys in first if (left := [one for one in keys if one != key])]
            for c, keys in enumerate(rest):
                for i in range(len(keys) + 1):
                    self.shell.reset()
                    env.pump()
                    want = [[*one[:i], key, *one[i:]] if at == c else one for at, one in enumerate(rest)]
                    if self.shapes() != want:
                        self.nudge(key)
                    for _ in range(9):
                        column, at = self.bench.where(key)
                        beside = [one for one in self.shapes()[column] if one != key]
                        here = rest.index(beside) if beside else column - .5            # 单独一栏，夹在两栏中间
                        if (here, at) == (c, i):
                            break
                        self.tap(self.rows()["往右" if here < c else "往左" if here > c else "往下" if at < i else "往上"])
                    self.assertEqual(want, self.shapes(), (key, c, i))
                    self.card.close_popover()

    def test_wider_and_narrower(self):
        self.unlock()
        wide = lambda: self.bench.columns[0].rect.width()
        first = wide()
        self.nudge("start", "宽一点")
        self.assertGreater(wide(), first + 5)
        self.tap(self.rows()["窄一点"])
        self.tap(self.rows()["窄一点"])
        self.assertLess(wide(), first - 5)
        for _ in range(30):                                       # 存档只认 0.5 到 20，再大下次打开就变回去了
            self.bench.widen("start", True)
        self.assertLessEqual(max(column[0] for column in self.bench.board().pages["home"]), 19)

    def test_the_card_does_not_cover_its_button(self):
        self.window.activateWindow()
        for size in ((1280, 800), (620, 460)):
            self.size(*size)
            self.unlock()
            for key in self.bench.shells:
                button = self.bench.shells[key].move_button
                if not self.bench.rect().contains(QRect(button.mapTo(self.bench, QPoint(0, 0)), button.size())):
                    continue
                self.tap(button)
                spot = QRect(button.mapTo(self.window, QPoint(0, 0)), button.size())
                self.assertFalse(self.card.geometry().intersects(spot), (size, key))
                self.assertTrue(self.window.rect().contains(self.card.geometry()), (size, key))
                button.setFocus()                                  # 真鼠标按下时，焦点先到这个按钮上
                self.tap(button)
                self.assertFalse(self.card.isVisible(), "再点一次就收")
            self.tap(self.host.lock_button)

    def test_only_the_keyboard(self):
        """Tab 走到「挪动」，回车打开，上下键选，回车挪，Esc 收起来，焦点回到「挪动」。按不动的跳过去。"""
        self.unlock()
        button = self.bench.shells["today"].move_button
        self.assertNotEqual(Qt.FocusPolicy.NoFocus, button.focusPolicy() & Qt.FocusPolicy.TabFocus)
        self.window.activateWindow()
        button.setFocus()
        self.key(button, Qt.Key.Key_Return)
        now = lambda: self.window.focusWidget()
        self.assertEqual("往下", now().text(), "「往上」是灰的，从能按的第一个开始")
        self.key(now(), Qt.Key.Key_Down)
        self.assertEqual("往左", now().text())
        self.key(now(), Qt.Key.Key_Return)
        self.assertEqual([["today", "start"], ["last", "watch"]], self.shapes())
        self.key(now(), Qt.Key.Key_Up)
        self.assertEqual("往下", now().text())
        self.key(now(), Qt.Key.Key_Escape)
        self.assertFalse(self.card.isVisible())
        self.assertIs(self.bench.shells["today"].move_button, now())

    def test_holding_on_at_the_end_does_not_turn_around(self):
        """一直按「往上」，到顶以后不能变成按「往下」：按钮一变灰，Qt 会把焦点交给下一个。"""
        self.unlock()
        self.window.activateWindow()
        self.nudge("watch")
        up = self.rows()["往上"]
        up.setFocus()
        for _ in range(5):
            self.key(self.window.focusWidget(), Qt.Key.Key_Return)
        self.assertEqual([["start"], ["watch", "today", "last"]], self.shapes())

    def test_the_map_on_the_front_page_can_be_moved_too(self):
        """大地图是整页搬来的，平时没有标题。和别的块摆在一起、正在调整时，它也要有「挪动」「拿出去」。"""
        self.size(2200, 1300)
        shell = self.bench.shells["map"]
        self.assertFalse(shell.head.isVisible())
        tall = shell.height()
        self.unlock()
        self.assertTrue(shell.head.isVisible() and shell.veil.isVisible())
        self.assertAlmostEqual(tall, shell.height(), delta=100, msg="只多上面一条和一行标题，不能缩成一条标题")
        self.assertGreater(shell.veil.height(), tall - 150)
        self.nudge("map", "往左")
        self.assertIn("map", self.shapes()[0])
        self.shell.go("map")
        self.assertFalse(self.bench.shells["map"].head.isVisible(), "一整页就是它，没有别的地方可挪")

    def test_as_wide_as_it_gets_says_so(self):
        """旁边那栏已经最窄了，再点也不会变宽：变灰，说为什么。只要还亮着，点了就要变。"""
        self.size(840, 800)
        self.unlock()
        self.nudge("today")
        wide = lambda: self.bench.columns[1].rect.width()
        for word, why in (("宽一点", "旁边那栏已经最窄了"), ("窄一点", "这一栏已经最窄了")):
            for _ in range(15):
                before = wide()
                if not self.rows()[word].isEnabled():
                    break
                self.tap(self.rows()[word])
                self.assertNotEqual(before, wide(), f"「{word}」亮着，点了没反应")
            self.assertEqual((False, why), (self.rows()[word].isEnabled(), self.rows()[word].toolTip()))

    def test_turning_the_page_puts_the_card_away(self):
        """只用键盘的人开着小卡也能走到左栏翻页。它说的是刚才那一页的，留着点了没反应，还会把主窗口一直留在最前面。"""
        self.unlock()
        self.nudge("watch")
        self.shell.go("found")
        self.assertFalse(self.card.isVisible())
        self.assertFalse(self.bench.can("watch", "up") or self.bench.can("watch", "wider"), "这一页上没有它")
        self.shell.go("home")
        self.nudge("watch", "收起来")
        self.tap(self.strip.hidden_button)
        self.assertTrue(self.card.isVisible())
        self.shell.go("found")
        self.assertFalse(self.card.isVisible(), "加回来会加到别的页上去")

    def test_walking_away_from_the_card_closes_it(self):
        """开着小卡按 Tab 走开就收。留着它，主窗口会一直提在按着图钉的小窗上面：接着拿一块出去，只露一下就被盖住，看着像没拿出来。"""
        self.unlock()
        self.window.activateWindow()
        self.nudge("watch", "往上")
        out = self.bench.shells["today"].out_button
        out.setFocus()
        self.assertFalse(self.card.isVisible())
        self.assertIs(out, self.window.focusWidget(), "焦点不能又被拉回「挪动」上")
        with patch("src.ui.native.topmost") as topmost:
            self.key(out, Qt.Key.Key_Return)
            self.shell.beat()
            env.pump()
        self.assertEqual(["panel:today"], self.names())
        self.assertNotIn(int(self.window.winId()), [call.args[0] for call in topmost.call_args_list])

    def test_next_door_only_where_it_fits(self):
        """挪到旁边那栏，那栏跟着变宽，放不下就会把整页并成一长条，再也挪不回来。按钮灰着，写明窗口不够宽。"""
        self.size(2200, 1300)
        self.unlock()
        self.nudge("today", "往下")                                    # 这样存下来的摆法里有大地图
        self.card.close_popover()
        self.size(1000, 800)
        self.assertEqual(1, len(self.bench.shape))
        self.nudge("today", "往右")
        self.card.close_popover()
        self.assertEqual(2, len(self.bench.shape))
        self.nudge("map")
        right = self.rows()["往右"]
        self.assertEqual((False, "窗口不够宽，放不下"), (right.isEnabled(), right.toolTip()))
        for key in list(self.bench.shells):                            # 亮着的，点了都不会因为放不下被并成一长条
            for way in ("left", "right"):
                shape, (c, _i) = self.shapes(), self.bench.where(key)
                if self.bench.can(key, way):
                    self.assertTrue(self.bench.nudge(key, way))
                    fresh = c == (0 if way == "left" else len(shape) - 1)
                    self.assertEqual(len(shape) + (1 if fresh else -(len(shape[c]) == 1)), len(self.bench.shape), (key, way))
                    self.host.history.undo()
                    self.assertEqual(shape, self.shapes())

    def test_a_page_that_is_not_in_this_mode(self):
        """简易里被带到进阶才有的页（AI 页、「自动跑图」）：整页都摆着，要找的那一块在。只能看，挪了也不算：全灰着、写明怎么才行，
        不能亮着点了没反应，也不能说「只剩这一块了」。"""
        for key, others in (("nods", {"myai", "gateway"}), ("routeset", {"start", "habits", "calib"})):
            with self.subTest(key):
                self.assertIsNotNone(self.shell._lead(key))
                env.pump()
                self.assertTrue(others | {key} <= set(self.bench.shells), "两种模式都有的那一块在，别的也得在")
                self.unlock()
                for one in (key, min(others)):
                    self.nudge(one)
                    self.assertEqual({(False, "换成「进阶」才能改这一页")}, {(button.isEnabled(), button.toolTip()) for button in self.card.buttons})
                    self.card.close_popover()
                self.assertFalse(self.bench.nudge(min(others), "down") or self.bench.set_shown(min(others), False))
                self.tap(self.host.lock_button)
        self.assertEqual("simple", self.window._kibo_mode.current, "不替人换模式")

    def test_running_start_panel_is_not_covered(self):
        self.unlock()
        self.assertTrue(self.bench.shells["start"].veil.isVisible())
        self.now(**self.RUN)                                      # 跑起来就自己锁上了
        self.unlock()
        self.assertFalse(self.bench.shells["start"].veil.isVisible(), "正在跑，停止随时能点")
        self.assertTrue(self.bench.shells["today"].veil.isVisible())
        self.now()
        self.assertTrue(self.bench.shells["start"].veil.isVisible())


    def test_help_is_needed_in_the_middle_of_it(self):
        """边跑边调整的时候跑图停了，要人帮忙：自己锁上，三步和大按钮点得动。又点开了的，点「去处理」也先锁上。盖着薄纱看得见、点哪个都没反应。"""
        veil = self.bench.shells["start"].veil
        self.now(**self.RUN)
        self.unlock()
        self.now(**self.HELP)
        self.assertEqual((False, False), (self.host.unlocked, veil.isVisible()))
        self.unlock()
        self.assertTrue(veil.isVisible())
        self.tap(self.shell.strip.help)
        self.assertEqual((False, False), (self.host.unlocked, veil.isVisible()))

    def test_as_narrow_as_it_says(self):
        """「窄一点」变灰时写着「这一栏已经最窄了」，那就得真的窄到底了。每一页的第一栏都试到头。"""
        self.window._kibo_mode.choose("advanced")
        self.size(2200, 1300)
        tried = set()
        for page in self.bench.pages:
            self.shell.go(page)
            if len(self.bench.shape) < 2:
                continue
            keys = self.bench.shape[0]
            while self.bench.widen(keys[0], False):
                pass
            self.assertLessEqual(self.bench.columns[0].rect.width(), max(self.bench.panels[key].min_w for key in keys) + 1, page)
            tried.add(page)
        self.assertTrue({"home", "found", "help", "setting"} <= tried, tried)


class PutAway(Edit):
    """收起来，再加回来。"""

    def test_back_from_the_list(self):
        self.unlock()
        self.assertFalse(self.strip.hidden_button.isVisible())
        self.nudge("watch", "收起来")
        self.assertFalse(self.card.isVisible())
        self.assertEqual([["start"], ["today", "last"]], self.shapes())
        self.assertEqual((True, "收起来的 1"), (self.strip.hidden_button.isVisible(), self.strip.hidden_button.text()), "收了马上就看得到，不等下一次重画")
        self.assertEqual("「帮我盯着」收起来了。", self.strip.text.full)
        self.assertEqual([], self.says(), "正在调整时写在调整条上，不弹出来盖住按钮")
        self.tap(self.strip.hidden_button)
        self.assertEqual(["帮我盯着"], list(self.rows()))
        self.tap(self.rows()["帮我盯着"])
        self.assertEqual(FRONT, self.shapes())
        self.assertFalse(self.strip.hidden_button.isVisible())

    def test_the_last_one_stays(self):
        self.unlock()
        for key in ("today", "last", "watch"):
            self.nudge(key, "收起来")
        self.nudge("start", "收起来")
        self.assertEqual([["start"]], self.shapes())
        self.assertEqual("这一页只剩这一块了，留着吧。", self.strip.text.full)
        self.assertEqual(3, len(self.steps))

    def test_only_what_would_be_there_counts(self):
        """1280 宽时首页本来就不摆大地图，不能算成是他收起来的。放宽了，默认有、他那份没有，才算。"""
        self.unlock()
        self.nudge("last", "往上")
        self.assertFalse(self.strip.hidden_button.isVisible())
        self.size(2200, 1300)
        self.host.tick()
        self.assertEqual("收起来的 1", self.strip.hidden_button.text())
        self.tap(self.strip.hidden_button)
        self.assertEqual(["地图"], list(self.rows()))

    def test_pages_of_their_own(self):
        """首页收起了「今天的发现」，发现页不受影响；进阶是另一份，也不受影响。"""
        self.unlock()
        self.nudge("today", "收起来")
        self.window._kibo_mode.choose("advanced")
        self.assertIn("today", self.bench.shells)
        self.assertEqual([], self.steps, "换了模式，那边做的在这边不能退")
        self.window._kibo_mode.choose("simple")
        self.assertNotIn("today", self.bench.shells)

    def test_a_narrow_window_does_not_flatten_what_he_arranged(self):
        """窗口窄的时候并成一栏，那只是这一刻的样子。这时收起一块、换个先后，放宽以后他原来分的几栏还在。"""
        self.unlock()
        self.nudge("last", "往左", "往左")
        self.assertEqual([["last"], ["start"], ["today", "watch"]], self.shapes())
        self.tap(self.host.lock_button)
        self.size(640, 800)
        self.assertEqual([["last", "start", "today", "watch"]], self.shapes())
        self.assertTrue(self.bench.nudge("start", "up"))
        self.assertTrue(self.bench.set_shown("watch", False))
        self.assertEqual([["start", "last", "today"]], self.shapes())
        self.size(1280, 800)
        self.assertEqual([["start"], ["last"], ["today"]], self.shapes())

    def test_first_touched_in_a_narrow_window(self):
        """头一回动这一页时窗口正窄着、几栏并成了一栏：记下的还是分开的几栏，放宽了不会从此只剩一长条。"""
        self.size(640, 800)
        self.assertEqual([[key for keys in FRONT for key in keys]], self.shapes())
        self.assertTrue(self.bench.set_shown("watch", False))
        self.size(1280, 800)
        self.assertEqual([["start"], ["today", "last"]], self.shapes())

    def test_put_away_where_it_would_not_be_by_itself(self):
        """大窗口里调过，首页带着大地图。窗口缩小以后把它收起来：「收起来的」里要有，加得回来，关了再开也还在。没动过时小窗口里本来就没有它，只看那个就漏了。"""
        self.size(2200, 1300)
        self.unlock()
        self.nudge("today", "往下")
        self.card.close_popover()
        self.size(1280, 800)
        self.assertEqual([], self.bench.hidden())
        self.nudge("map", "收起来")
        self.assertNotIn("map", self.bench.shells)
        self.assertEqual("收起来的 1", self.strip.hidden_button.text())
        self.host.save()
        self.assertEqual({"home": ["map"]}, json.loads(env.LAYOUT.read_text("utf-8"))["simple"]["hid"])
        self.tap(self.strip.undo_button)
        self.assertEqual(([], {}), (self.bench.hidden(), self.bench.board().hid), "撤销一起退")
        self.nudge("map", "收起来")
        self.tap(self.strip.hidden_button)
        self.tap(self.rows()["地图"])
        self.assertIn("map", self.bench.shells)
        self.assertEqual(([], {}), (self.bench.hidden(), self.bench.board().hid))

    def test_nothing_he_kept_can_be_shown(self):
        """他只留了一块，那一块这会儿没有：画的是默认那几块，每一块都照样挪得动、收得起来。他留的那块不丢。"""
        self.bench.board().pages["home"] = [[4, ["还没有的一块"]]]
        self.bench.lay()
        self.assertEqual(FRONT, self.shapes())
        self.assertTrue(self.bench.nudge("last", "up"))
        self.assertEqual([["start"], ["last", "today", "watch"]], self.shapes())
        self.assertTrue(self.bench.widen("start", True))
        self.assertTrue(self.bench.set_shown("watch", False))
        self.assertIn("还没有的一块", [key for _w, keys in self.bench.board().pages["home"] for key in keys])

    def test_asked_for_help_it_comes_back(self):
        """把「开始跑图」收起来以后要人帮忙：提醒条照说，点「去处理」把它加回来，不能翻过去什么都没有。"""
        self.bench.set_shown("start", False)
        self.now(**self.HELP)
        self.assertEqual(["help"], [row.alert.kind for row in self.shell.stack.rows])
        self.shell.strip.help.clicked.emit()
        env.pump()
        self.assertEqual("home", self.bench.current, "不能为了找它，把简易里的人带到进阶才有的页上去")
        self.assertIn("start", self.bench.shells)
        self.assertTrue(self.bench.shells["start"].isVisible())
        self.assertIn("「开始跑图」是收起来的，先加回这一页。", self.says())
        self.assertEqual([], [row.alert.kind for row in self.shell.stack.rows])

    def test_brought_back_where_it_can_be_seen(self):
        """窗口小，加回来的那一块在最后一栏最下面，要滚才看得到：替他滚过去、闪一下，三步和大按钮就在眼前。"""
        self.size(1000, 660)
        self.bench.set_shown("start", False)
        self.now(**self.HELP)
        self.shell.strip.help.clicked.emit()
        env.pump()
        shell, column = self.bench.shells["start"], self.bench.columns[self.bench.where("start")[0]]
        self.assertGreater(column.over, 0)
        self.assertGreater((shell.geometry() & column.rect).height(), 400)
        self.assertTrue(self.host.hint.flashing())

    def test_start_panel_is_whole_even_where_the_column_scrolls(self):
        """三块摞在一栏、又窄到头：滚动条让出 12 以后，「开始跑图」还是完整的样子，不能换成拿出去缩小时才有的小条。"""
        self.unlock()
        for key in ("today", "last", "watch"):
            self.bench.nudge(key, "left")
            self.bench.nudge(key, "down")
        for _ in range(12):
            self.bench.widen("start", False)
        self.size(640, 700)
        start = self.block("home/start")
        self.assertGreater(self.bench.columns[self.bench.where("start")[0]].over, 0)
        self.assertFalse(start.tiny)
        self.size(1280, 720)
        self.assertFalse(start.tiny, start.size())

    def test_led_further_down_inside_the_small_window(self):
        """整页在外面，小窗矮、滚到了下面：点「去处理」，里面滚回「开始跑图」，闪那一块。只闪小窗的边，看着像没反应。"""
        frame = self.whole()
        frame.put(QRect(1400, 60, 460, 600))
        env.pump()
        page = frame.page
        page.roll(0, page.columns[0].over)
        start = page.shells["start"]
        self.assertLess(start.y(), 0)
        self.now(**self.HELP)
        self.tap(frame.stop_strip.help_button)
        self.assertGreaterEqual(start.y(), 0)
        self.assertTrue(frame.outline.flashing())
        self.assertLess(frame.outline.height(), frame.height() - 60, "闪的是那一块")

    def test_asked_for_help_while_the_whole_page_is_out(self):
        """首页整页在外面，里面又把「开始跑图」收起来了：亮那个小窗也看不到三步，要放回来再加上。"""
        self.block("home/start")
        self.bench.set_shown("start", False)
        self.whole()
        self.now(**self.HELP)
        self.shell.strip.help.clicked.emit()
        env.pump(.08)
        self.assertEqual([], self.names())
        self.assertTrue(self.bench.shells["start"].isVisible() and self.block("home/start").isVisible())
        self.host.history.undo()

    def test_last_run_is_where_it_was_put_away(self):
        """「每趟结果」收起来以后点「看详细」：加回来，不能只翻过去什么都没有。"""
        self.window._kibo_mode.choose("advanced")
        self.shell.go("found")
        self.bench.set_shown("runs", False)
        self.shell.go("home")
        self.shell._do_see_last(None)
        env.pump()
        self.assertEqual("found", self.bench.current)
        self.assertTrue(self.bench.shells["runs"].isVisible())

    def test_the_map_is_never_squeezed_flat(self):
        """大地图和别的块挤进一栏、窗口又变小：放不下就让这一栏滚，不能压成 0 高，看不见也滚不到。"""
        self.size(2200, 1300)
        while self.bench.where("map")[0]:
            self.assertTrue(self.bench.nudge("map", "left"))
        self.assertIn("start", self.shapes()[0])
        for size in ((1280, 800), (640, 620)):
            self.size(*size)
            self.assertGreaterEqual(self.bench.shells["map"].height(), 300, size)
            self.assertGreater(self.bench.columns[self.bench.where("map")[0]].over, 0)
        page, shell = self.page("MapTab"), self.bench.shells["map"]
        self.bench.roll(0, 10 ** 6 if self.bench.where("start")[1] > self.bench.where("map")[1] else 0)
        self.window.switch_to(page)
        column = self.bench.columns[self.bench.where("map")[0]]
        self.assertGreater((shell.geometry() & column.rect).height(), 250, "点「在地图上看」，要滚到看得见它")
        self.bench.roll(0, 10 ** 6 if self.bench.where("start")[1] > self.bench.where("map")[1] else 0)
        self.assertFalse(shell.mask().isEmpty())
        self.shell.go("map")
        self.assertTrue(shell.mask().isEmpty(), "在首页上滚到栏外裁掉的，到了地图页要还回来，不然整页空白")
        self.assertEqual(self.bench.size(), shell.size())


class Undo(Edit):
    def test_every_step_in_turn(self):
        """挪一下、拿出去、收起来、全部放回去，一步一步退回去；没有可退的就是灰的。"""
        self.unlock()
        self.assertFalse(self.strip.undo_button.isEnabled())
        seen = []
        look = lambda: (self.shapes(), self.names())
        for act in (lambda: self.nudge("last", "往上"), lambda: self.bench.shells["today"].out_button.clicked.emit(), lambda: self.nudge("watch", "收起来"),
                    lambda: self.strip.out_button.clicked.emit(), lambda: self.strip.all_button.clicked.emit()):
            seen.append(look())
            act()
            env.pump()
            self.card.close_popover()
            self.assertNotEqual(seen[-1], look())
        self.assertEqual(5, len(self.steps))
        while seen:
            self.tap(self.strip.undo_button)
            self.assertEqual(seen.pop(), look())
        self.assertFalse(self.strip.undo_button.isEnabled())
        self.assertFalse(self.host.history.undo())

    def test_can_be_undone_right_away(self):
        """刚挪完「撤销」就亮，不等下一拍。"""
        self.unlock()
        self.bench.nudge("last", "up")
        self.assertTrue(self.strip.undo_button.isEnabled())
        self.host.history.undo()
        self.assertFalse(self.strip.undo_button.isEnabled())

    def test_twenty_steps(self):
        for turn in range(25):
            self.assertTrue(self.bench.nudge("today", "down" if turn % 2 == 0 else "up"))
        self.assertEqual(20, len(self.steps))
        while self.host.history.undo():
            pass
        self.assertEqual([["start"], ["last", "today", "watch"]], self.shapes(), "退了 20 步，停在第 5 步做完的样子")

    def test_nothing_changed_is_not_a_step(self):
        for _ in range(12):
            self.bench.widen("start", True)
        count = len(self.steps)
        self.assertLess(count, 12, "到头以后的那几下不算")
        frame = self.out(self.block("home/today"), user=True)
        frame.setGeometry(100, 100, 500, 500)
        self.host.detach(self.block("home/today"), user=True)     # 已经在外面，只是亮出来
        self.assertEqual(count + 1, len(self.steps))

    def test_windows_do_not_jump_back(self):
        """拿出去以后又挪过小窗，再退别的一步：小窗留在他挪到的地方。"""
        frame = self.out(self.block("home/today"), user=True)
        self.bench.nudge("watch", "up")
        frame.setGeometry(1500, 700, 480, 420)
        env.pump()
        self.host.history.undo()
        self.assertEqual(QRect(1500, 700, 480, 420), frame.geometry())

    def test_undo_stops_at_a_connected_desktop(self):
        """后台桌面拿出去以后连上了，放不回来：撤销停在这一步，写着为什么，不能悄悄把更早的也退了。断开以后照样退得了。"""
        child = self.child_page()
        self.window.add_page(child, "monitor", "子会话", "run")
        self.window._kibo_mode.choose("advanced")
        self.bench.nudge("last", "up")
        shape = self.shapes()
        frame = self.out(child, user=True)
        child.view.is_connected = True
        for _ in range(2):
            self.assertFalse(self.host.history.undo())
        self.assertEqual((shape, 2, True), (self.shapes(), len(self.steps), self.host.is_out(child)))
        self.assertIn("连着的时候先不能放回去", self.says(frame))
        child.view.is_connected = False
        self.assertTrue(self.host.history.undo())
        self.assertEqual((shape, 1, False), (self.shapes(), len(self.steps), self.host.is_out(child)))
        self.assertTrue(self.host.history.undo())
        self.assertNotEqual(shape, self.shapes())

    def test_undo_on_another_page_takes_him_there(self):
        self.bench.nudge("last", "up")
        self.shell.go("found")
        self.host.history.undo()
        self.assertEqual(("home", FRONT), (self.bench.current, self.shapes()), "不带他去看，像没反应")

    def test_all_back_at_once_is_one_step(self):
        frames = [self.out(self.block(f"home/{key}"), user=True) for key in ("today", "last", "watch")]
        for i, frame in enumerate(frames):
            frame.setGeometry(1400, 60 + 400 * i, 420, 380)
            frame.set_pinned(i == 1)
        env.pump()
        self.shell.refresh()                                      # 图标菜单上能不能点，每一拍才换
        self.shell.tray.dock.trigger()
        env.pump()
        self.assertEqual([], self.names())
        self.assertIn("3 个小窗都放回去了。", self.says())
        from ok.ui.qt.kit.feedback import toast_host
        next(toast for toast in toast_host(self.window).toasts if "3 个" in toast.message_label.text()).action_buttons[0].clicked.emit()
        env.pump()
        self.assertEqual(["panel:last", "panel:today", "panel:watch"], self.names())
        self.assertEqual([QRect(1400, 60 + 400 * i, 420, 380) for i in range(3)], [frame.geometry() for frame in frames])
        self.assertEqual([False, True, False], [frame.pinned for frame in frames])

    def test_the_word_popping_up_goes_away_when_it_is_no_longer_the_last_step(self):
        """弹着「撤销」的时候又做了别的：它退的会是后来那一步，说的却是先前那一件，所以收掉。"""
        self.bench.nudge("last", "up")
        self.shell.tray.reset.trigger()
        env.pump()
        self.assertTrue(any("恢复好了" in text for text in self.says()))
        self.out(self.block("home/today"), user=True)
        env.pump()
        self.assertEqual([], self.says())

    def test_tidied_by_the_software_is_not_a_step(self):
        """在小窗里的那块这一页不该有了（「今天该刷」点了「从首页拿掉」），小窗跟着收。不是他调的，不占一步，不然「撤销」第一下没反应。"""
        self.out(self.block("home/today"), user=True)
        steps = list(self.steps)
        with patch.object(self.host, "_fits", return_value=False):
            self.assertEqual(1, self.host.put_away())
        self.assertEqual(steps, self.steps)
        self.assertEqual([], self.names())

    def test_a_step_with_nothing_left_to_see(self):
        """自己拿出去的那块后来被软件收了：退「拿出去」看不出变化，接着退更早的那一步，不让他白点一下。"""
        self.unlock()
        self.nudge("last", "往上")
        self.card.close_popover()
        self.out(self.block("home/today"), user=True)
        real = self.shell.allowed
        with patch.object(self.shell, "allowed", lambda key: key != "today" and real(key)):        # 「今天该刷」从首页拿掉以后就是这样
            self.host.put_away()
            self.tap(self.strip.undo_button)
            self.assertEqual((FRONT, [], []), (self.shapes(), self.names(), self.steps))
        self.host.restore()
        self.assertEqual([], self.names(), "他已经撤销了「拿出去」，以后放回首页也不能自己冒出来")

    def test_pressing_it_once_too_often(self):
        """只用键盘一直按回车往回退，退到头「撤销」变灰：再按没反应，不能按到旁边的「小窗全部放回去」「恢复默认样子」上。"""
        self.out(self.block("home/last"))                         # 软件自己摆出来的，不算一步
        self.unlock()
        self.bench.nudge("watch", "up")
        self.bench.nudge("watch", "up")
        self.window.activateWindow()
        self.strip.undo_button.setFocus()
        for _ in range(6):
            self.key(self.window.focusWidget(), Qt.Key.Key_Return)
        self.assertEqual((FRONT, ["panel:last"], False), (self.shapes(), self.names(), self.card.isVisible()))

    def test_says_so_when_nothing_is_out(self):
        self.unlock()
        self.tap(self.strip.all_button)
        self.assertEqual("外面没有小窗。", self.strip.text.full)
        self.assertEqual([], self.steps)


class Reset(Edit):
    def test_asks_which_first(self):
        self.unlock()
        self.nudge("last", "往上")
        self.tap(self.strip.reset_button)
        self.assertEqual(["只恢复这一页", "全部恢复"], list(self.rows()))
        words = [label.text() for label in self.card.findChildren(type(self.card.box.itemAt(0).widget()))]
        self.assertIn("恢复哪些？", words)
        self.assertIn("只动界面的摆法。跑图设置、发现记录、同意过的事都不动。", words)
        self.card.close_popover()
        self.assertNotEqual(FRONT, self.shapes(), "点别处就是不恢复")

    def test_everything_and_back_again(self):
        self.task.config["整图地图"] = "弗利斯城邦"
        self.unlock()
        self.nudge("last", "往上")
        frame = self.out(self.block("home/today"), user=True)
        frame.setGeometry(1500, 300, 480, 420)
        env.pump()
        moved = self.shapes()
        self.tap(self.strip.reset_button)
        self.tap(self.rows()["全部恢复"])
        self.assertEqual((FRONT, [], {}), (self.shapes(), self.names(), self.saved()))
        self.assertTrue(self.strip.text.full.startswith("恢复好了"))
        self.assertTrue(self.host.unlocked, "恢复完人还在调，不锁上")
        self.assertEqual("弗利斯城邦", self.task.config["整图地图"])
        self.tap(self.strip.undo_button)
        self.assertEqual((moved, ["panel:today"], QRect(1500, 300, 480, 420)), (self.shapes(), self.names(), frame.geometry()))

    def test_only_this_page(self):
        self.shell.go("found")
        self.bench.nudge("one", "left")
        found = self.shapes()
        self.shell.go("home")
        self.bench.nudge("last", "up")
        self.out(self.block("home/watch"), user=True)
        self.unlock()
        self.tap(self.strip.reset_button)
        self.tap(self.rows()["只恢复这一页"])
        self.assertEqual((FRONT, ["panel:watch"]), (self.shapes(), self.names()), "小窗不动")
        self.shell.go("found")
        self.assertEqual(found, self.shapes())

    def test_nothing_to_restore(self):
        """本来就是默认的样子：照实说，不带「撤销」。不然点下去退的是别的一步，或者没反应。"""
        self.shell.tray.reset.trigger()
        env.pump()
        self.assertTrue(any(text.startswith("恢复好了") for text in self.says()), "从图标上点的把窗口也挪回了正中")
        self.shell.close_edited()
        self.unlock()
        self.nudge("last", "往上")
        moved = self.shapes()
        self.shell.go("found")
        self.tap(self.strip.reset_button)
        self.tap(self.rows()["只恢复这一页"])
        self.assertEqual("本来就是默认的样子。", self.strip.text.full)
        self.host.set_unlocked(False)
        self.shell.reset(page="found")
        from ok.ui.qt.kit.feedback import toast_host
        toast, = [toast for toast in toast_host(self.window).toasts if toast.message_label.text() == "本来就是默认的样子。"]
        self.assertEqual([], toast.action_buttons)
        self.shell.go("home")
        self.assertEqual(moved, self.shapes())

    def test_the_other_mode_is_left_alone(self):
        """简易里恢复，进阶那份摆法、进阶才有的小窗都还在。"""
        mode = self.window._kibo_mode
        mode.choose("advanced")
        self.bench.nudge("last", "up")
        advanced = self.shapes()
        self.out(self.block("auto/calib"), user=True).setGeometry(1400, 500, 420, 300)
        env.pump()
        mode.choose("simple")
        self.bench.nudge("watch", "up")
        self.shell.reset()
        self.assertEqual(FRONT, self.shapes())
        mode.choose("advanced")
        env.pump()
        self.assertEqual((advanced, ["panel:calib"]), (self.shapes(), self.names()))
        self.assertEqual(QRect(1400, 500, 420, 300), self.host.frame_of(self.block("auto/calib")).geometry())

    def test_from_the_settings_page(self):
        self.bench.nudge("last", "up")
        self.shell.go("setting")
        env.pump()
        self.block("setting/about").reset.clicked.emit()
        self.assertEqual(["全部恢复"], list(self.rows()), "在设置页上，没有哪一页可说")
        self.tap(self.rows()["全部恢复"])
        self.shell.go("home")
        self.assertEqual(FRONT, self.shapes())

    def test_from_the_corner_icon_it_does_not_ask(self):
        """窗口都找不着的时候用的，问了也看不见。撤销照样退得回来。"""
        self.bench.nudge("last", "up")
        moved = self.shapes()
        self.window.setGeometry(9000, 9000, 700, 500)
        self.shell.tray.reset.trigger()
        env.pump()
        self.assertTrue(QApplication.primaryScreen().availableGeometry().contains(self.window.geometry()))
        self.assertEqual(FRONT, self.shapes())
        self.host.history.undo()
        self.assertEqual(moved, self.shapes())


class TopStrip(Edit):
    """解锁以后页面上面那一条。"""

    def test_nothing_is_cut_at_any_width(self):
        for mode in ("simple", "advanced"):
            self.window._kibo_mode.choose(mode)
            for width in (600, 760, 960, 1280, 1920):
                self.size(width, 760)
                self.unlock()
                self.bench.set_shown("watch", False)
                self.out(self.block("home/last"), user=True)
                self.window.activateWindow()
                env.pump()
                strip = self.strip
                buttons = [strip.hidden_button, strip.out_button, strip.undo_button, strip.all_button, strip.reset_button]
                with self.subTest(mode=mode, width=width):
                    for button in buttons:
                        self.assertTrue(button.isVisible())
                        self.assertGreaterEqual(button.width(), button.sizeHint().width(), button.text())
                        self.assertTrue(strip.rect().contains(QRect(button.pos(), button.size())), button.text())
                self.shell.reset()
                self.tap(self.host.lock_button)
                self.host.history.forget()

    def test_words(self):
        self.unlock()
        self.assertEqual("按住一块就能挪。拖到窗口外面，它就变成小窗。", self.strip.text.full)
        self.assertEqual(("整页拿出去", "整页拿出去：首页"), (self.strip.out_button.text(), self.strip.out_button.accessibleName()))
        self.tap(self.strip.out_button)
        self.assertEqual(("放回去", "「首页」在外面的小窗里"), (self.strip.out_button.text(), self.strip.text.full))
        self.assertEqual("小窗全部放回去", self.strip.all_button.text())
        self.tap(self.strip.out_button)
        self.assertEqual(FRONT, self.shapes())
        self.shell.go("map")
        self.assertEqual("这一页就是一整块。点「整页拿出去」，它就变成小窗。", self.strip.text.full, "这一页没有「挪动」，不能叫人去找")

    def test_a_long_word_where_there_is_no_room_pops_up(self):
        """窗口窄，调整条上写不下，就弹出来，带着「撤销」。不压住调整条上的按钮。"""
        from ok.ui.qt.kit.feedback import toast_host
        self.size(640, 760)
        self.unlock()
        self.nudge("watch", "收起来")
        self.assertIn("「帮我盯着」收起来了。", self.says())
        toast = toast_host(self.window).toasts[-1]
        self.assertFalse(toast.geometry().intersects(QRect(self.strip.mapTo(self.window, QPoint(0, 0)), self.strip.size())))
        toast.action_buttons[0].clicked.emit()
        env.pump()
        self.assertEqual({"start", "today", "last", "watch"}, set(self.bench.shells))

    def test_what_was_said_goes_away(self):
        self.unlock()
        self.nudge("watch", "收起来")
        self.strip.hush.timeout.emit()
        self.assertEqual("按住一块就能挪。拖到窗口外面，它就变成小窗。", self.strip.text.full)

    def test_what_was_said_goes_with_undo(self):
        """刚说完「收起来了」就撤销、从单子里加回来：那句话跟着没了，不能写着和眼前相反的。"""
        self.unlock()
        for back in (lambda: self.tap(self.strip.undo_button), lambda: (self.tap(self.strip.hidden_button), self.tap(self.rows()["帮我盯着"]))):
            self.nudge("watch", "收起来")
            self.assertEqual("「帮我盯着」收起来了。", self.strip.text.full)
            back()
            self.assertIn("watch", self.bench.shells)
            self.assertEqual("按住一块就能挪。拖到窗口外面，它就变成小窗。", self.strip.text.full)

    def test_says_why_it_cannot_go_out(self):
        """后台桌面连着时「整页拿出去」是灰的。左边那句直接说为什么，不叫人去点它。"""
        child = self.child_page()
        self.window.add_page(child, "monitor", "子会话", "run")
        self.window._kibo_mode.choose("advanced")
        self.shell.switch_to(child)
        self.unlock()
        self.assertEqual("这一页就是一整块。点「整页拿出去」，它就变成小窗。", self.strip.text.full)
        child.view.is_connected = True
        self.host.tick()
        self.assertEqual((False, "连着的时候先不能拿出去"), (self.strip.out_button.isEnabled(), self.strip.text.full))

    def test_locked_by_itself_while_the_keyboard_is_on_a_button(self):
        """两分钟没动自己锁上：「挪动」、小卡、上面那一条都没了，焦点停到「调整界面」上。掉到「拿出去」、哪张图上的话，再按一下回车就按错了。"""
        self.window.activateWindow()
        shells = self.bench.shells
        for words, put in (("小卡", lambda: self.nudge("today")), ("「开始跑图」的小卡", lambda: self.nudge("start")),
                           ("「挪动」", lambda: shells["last"].move_button.setFocus()), ("上面那一条", lambda: self.strip.reset_button.setFocus())):
            with self.subTest(words):
                self.host.set_unlocked(True)
                env.pump()
                put()
                self.shell._lock()
                env.pump()
                self.assertIs(self.host.lock_button, self.window.focusWidget())
                self.key(self.window.focusWidget(), Qt.Key.Key_Return)
                self.assertEqual(([], True), (self.names(), self.host.unlocked))
        item = self.shell.nav.item("found")
        item.setFocus()
        self.shell._lock()
        self.assertIs(item, self.window.focusWidget(), "不在那几样上的，不动")

    def test_focus_stays_where_it_was_put(self):
        """外面没有小窗时，键盘停在「小窗全部放回去」上不会自己跳走；最后一块加回来、「收起来的」没了，接着按回车也不能按到「整页拿出去」。"""
        self.unlock()
        self.window.activateWindow()
        self.strip.all_button.setFocus()
        self.host.tick()
        self.assertIs(self.strip.all_button, self.window.focusWidget())
        self.nudge("watch", "收起来")
        self.strip.hidden_button.setFocus()
        for _ in range(4):
            self.key(self.window.focusWidget(), Qt.Key.Key_Return)
        self.assertEqual((FRONT, []), (self.shapes(), self.names()))

    def test_says_it_while_the_whole_page_is_out_too(self):
        """整页在外面时那一条写着它在哪。有话要说就先说，过一会儿再写回去。"""
        self.unlock()
        self.whole()
        self.assertTrue(self.strip.tell("说一句"))
        self.assertEqual("说一句", self.strip.text.full)
        self.strip.hush.timeout.emit()
        self.assertEqual("「首页」在外面的小窗里", self.strip.text.full)

    def test_everything_has_a_name(self):
        from src.ui.texts import SIMPLE
        self.size(800, 700)
        self.assertEqual(("", "调整界面"), (self.host.lock_button.text(), self.host.lock_button.accessibleName()), "窄了只剩图标，名字还要在")
        self.size(1280, 800)
        self.unlock()
        self.nudge("today")
        for button in (*self.strip.findChildren(type(self.strip.undo_button)), *self.card.buttons, *(shell.move_button for shell in self.bench.shells.values())):
            if button.isVisible():
                self.assertTrue(button.accessibleName(), button.text())
        self.assertEqual("挪动：今天的发现", self.bench.shells["today"].move_button.accessibleName())
        said = [text for key, text in SIMPLE.items() if key.startswith(("edit.", "win."))]
        self.assertEqual([], [word for word in JARGON for text in said if word in text])

    def test_still_busy_keeps_it_unlocked(self):
        """一直按键盘挪的人，鼠标和焦点都没动，也算在调，不能两分钟就锁上。"""
        from src.ui.panels import shell as module
        clock = [1000.]
        with patch.object(module.time, "monotonic", lambda: clock[0]):
            self.host.set_unlocked(True)
            self.shell.beat()
            for way in ("up", "down", "up"):
                clock[0] += 100
                self.bench.nudge("last", way)
                self.shell.beat()
            self.assertTrue(self.host.unlocked)
            clock[0] += 130
            self.shell.beat()
        self.assertFalse(self.host.unlocked)


class Kept(Edit):
    """存下来，再打开。"""
    auto_start = 10 ** 8

    def reopen(self):
        self.host.save()
        self.window._kibo_mode.prefs.opened()                    # 这次是好好打开的；连着两次没打开好，第三次就换旧界面了
        env.reopened()
        self.task.config, self.task.default_config = {}, {}      # 框架的任务页造表单时不认普通字典里的设置
        self.rebuild()
        self.shell = self.window._kibo_shell
        self.host, self.bench = self.shell.host, self.shell.bench
        self.size(1280, 800)
        self.shell.arrange()
        env.pump(.05)

    def test_the_same_again_and_locked(self):
        self.bench.nudge("last", "up")
        self.bench.widen("start", True)
        self.host.set_unlocked(True)
        shape, wide = self.shapes(), self.bench.columns[0].rect.width()
        self.reopen()
        self.assertEqual((shape, wide, False), (self.shapes(), self.bench.columns[0].rect.width(), self.host.unlocked))
        said = [row.alert.title for row in self.shell.stack.rows]
        self.assertIn("照你上次摆的样子打开了", said)
        self.reopen()
        self.assertNotIn("照你上次摆的样子打开了", [row.alert.title for row in self.shell.stack.rows], "说过一次就够了")

    def test_written_down_by_itself(self):
        """挪完不用做别的，停手一会儿自己存。软件崩了、断电了，再打开还是调好的样子。"""
        saved = lambda: json.loads(env.LAYOUT.read_text("utf-8"))["simple"]["pages"].get("home") if env.LAYOUT.is_file() else None
        for act, want in ((lambda: self.bench.nudge("last", "up"), ["last", "today", "watch"]), (lambda: self.bench.set_shown("watch", False), ["last", "today"]),
                          (lambda: self.host.history.undo(), ["last", "today", "watch"])):
            act()
            self.assertTrue(self.host._save.isActive())
            self.host._save.stop()
            self.host._save.timeout.emit()
            self.assertEqual(want, saved()[1][1])

    def test_put_right_from_that_line(self):
        self.bench.nudge("last", "up")
        self.reopen()
        row = next(row for row in self.shell.stack.rows if row.alert.title == "照你上次摆的样子打开了")
        next(button for button in row.buttons if button.text() == "恢复默认样子").clicked.emit()
        env.pump()
        self.assertEqual(FRONT, self.shapes())

    def test_untouched_pages_are_not_written_down(self):
        self.bench.nudge("last", "up")
        self.host.save()
        data = json.loads(env.LAYOUT.read_text("utf-8"))
        self.assertEqual((["home"], {}, "1.0.0"), (list(data["simple"]["pages"]), data["advanced"]["sets"]["默认"]["pages"], data["app"]))

    def test_nowhere_to_write(self):
        """盘满了、没权限：照样能拿出去、换模式、翻页、调整，说一声记不住，只说一次。"""
        for error in (PermissionError("没权限"), OSError(28, "盘满了")):
            with self.subTest(str(error)), patch.object(os, "replace", side_effect=error), patch("src.ui.layout_store.logger"):
                self.out(self.block("home/today"), user=True)
                self.bench.nudge("last", "up")
                for _ in range(2):
                    self.assertFalse(self.host.save())
                self.assertEqual(1, sum(alert.title == "这次调的样子，关掉以后记不住" for alert in self.shell.alerts))
                self.window._kibo_mode.choose("advanced")
                self.shell.go("ai")
                self.host.set_unlocked(True)
                self.assertEqual(["panel:today"], self.names())
                self.window._kibo_mode.choose("simple")
                self.host.dock_all()


class Broken(Small):
    """存档写坏了，主窗口都要打得开，首页要有东西。"""
    mode = "simple"

    def open_with(self, text, backup=None):
        """当作软件关着的时候文件变成了这样，再打开。backup：旁边那份更早的。"""
        self.host.quitting = True                                 # 关掉旧窗口时别把好的写回去
        self.window._kibo_mode.prefs.opened()
        env.reopened()
        for old in env.LAYOUT.parent.glob("kibo_layout.*"):
            old.unlink()
        env.LAYOUT.write_text(text if isinstance(text, str) else json.dumps(text), "utf-8")
        if backup is not None:
            env.LAYOUT.with_name(env.LAYOUT.name + ".bak").write_text(json.dumps(backup), "utf-8")
        self.task.config, self.task.default_config = {}, {}
        self.rebuild()
        self.shell = self.window._kibo_shell
        self.assertIsNotNone(self.shell, "不能整个退回旧界面")
        self.host, self.bench = self.shell.host, self.shell.bench
        self.size(1280, 800)
        self.shell.arrange()
        env.pump()
        return [row.alert.title for row in self.shell.stack.rows]

    def test_cannot_be_read(self):
        with patch("src.ui.layout_store.logger"):
            for text in ("", "乱写的 {", "7", "[1, 2]", '{"version": "2"}'):
                with self.subTest(text):
                    self.assertIn("上次的界面摆法读不出来", self.open_with(text))
                    self.assertEqual(FRONT, self.bench.shape)

    def test_the_one_before_it_is_used(self):
        """坏的那份旁边有更早的一份：照它摆，也照实说是更早的一份，不能说「换回默认样子」。"""
        line = lambda: next(row.alert.line for row in self.shell.stack.rows if row.alert.title == "上次的界面摆法读不出来")
        with patch("src.ui.layout_store.logger"):
            self.open_with("乱写的 {", {"version": 2, "simple": {"pages": {"home": [[4, ["today", "last", "watch"]], [4, ["start"]]]}}})
            self.assertEqual([["today", "last", "watch"], ["start"]], self.bench.shape)
            self.assertEqual("已经换成更早的一份，坏的那份留着没删。你的记录和设置都没事。", line())
            self.open_with("乱写的 {")
            self.assertEqual("已经换回默认样子，坏的那份留着没删。你的记录和设置都没事。", line())

    def test_wrong_kinds_inside(self):
        for data in ({"version": 2}, {"version": 2, "simple": 7, "advanced": "字", "windows": [1], "screens": "字"},
                     {"version": 2, "simple": {"pages": {"home": 3}}, "windows": {"panel:today": 7}, "advanced": {"sets": []}},
                     {"version": 2, "simple": {"pages": {"home": [[4, ["没有的块"]]], "没有的页": [[4, ["today"]]]}}},
                     {"version": 2, "windows": {"panel:today": {"open": True, "from": "没有的页", "rect": [0, 0, None, 10]}, "panel:没有的": {"open": True},
                                                "page:没有的": {"open": True}, "乱写": {"open": True}, "": {"open": True}}}):
            with self.subTest(str(data)[:60]):
                self.assertNotIn("上次的界面摆法读不出来", self.open_with(data))
                self.assertEqual(FRONT, self.bench.shape)
                self.assertTrue(self.block("home/start").isVisible())

    def test_what_is_good_is_used(self):
        data = {"version": 2, "simple": {"pages": {"home": [[4, ["没有的块", "today", "today"]], ["字", ["start"]], [3, []]]}}}
        self.open_with(data)
        self.assertEqual([["today"], ["start"]], self.bench.shape)
        self.bench.nudge("today", "right")
        self.host.save()
        kept = json.loads(env.LAYOUT.read_text("utf-8"))["simple"]["pages"]["home"]
        self.assertIn("没有的块", [key for _w, keys in kept for key in keys], "不认识的原样留着，可能是新版本写的")

    def test_far_away_windows_are_pulled_in(self):
        self.open_with({"version": 2, "windows": {"panel:today": {"open": True, "from": "home", "rect": [99999, -5000, 400, 300]}}})
        frame = self.host.frame_of(self.block("home/today"))
        self.assertTrue(any(area.contains(frame.geometry()) for area in self.host.areas()))

    def test_drawing_it_goes_wrong(self):
        """都查过了，照它画的时候还是出错：换回默认再画一次，说一声，不是一片空白，也不整个退回旧界面。"""
        from src.ui.panels import bench as module
        original = module.Workbench.lay

        def lay(bench):
            if bench.board().pages:
                raise RuntimeError("故意的")
            original(bench)
        with patch.object(module.Workbench, "lay", lay), patch("src.ui.panels.shell.logger"):
            said = self.open_with({"version": 2, "simple": {"pages": {"home": [[4, ["today"]], [4, ["start"]]]}}})
        self.assertIn("上次的界面摆法读不出来", said)
        self.assertEqual(FRONT, self.bench.shape)


if __name__ == "__main__":
    unittest.main()
