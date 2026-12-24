"""「从更好的地图导入」那个框（src/ui/line_import_panel.py）。假地图、临时目录、离屏窗口，旧软件的文件用它自己的代码现做。"""
import json
import threading
from unittest.mock import patch

from apmap.bsm import store as old
from src.kibo import line_import, line_route, line_store
from tests.test_line_import import DOWN, FAR, UP, digest
from tests.test_line_layer import LayerCase
from tests.test_line_route import P


class ImportPanel(LayerCase):
    def setUp(self):
        super().setUp()
        from src.ui import line_import_panel
        self.box = line_import_panel
        self.olds = []
        self.enterContext(patch.object(line_import, "find", lambda: self.olds))       # 不去翻这台电脑
        self.enterContext(patch.object(line_import.place_text, "beside", lambda *_: ""))
        self.home = self.folder.resolve() / "旧的" / "APbetterMap"
        self.panel = self.ui.LinePanel(self.layer)
        self.panel.setFixedSize(276, 560)
        self.page.layout().addWidget(self.panel)
        self.page.resize(1100, 700)
        self.app.processEvents()

    def install(self, saved=(), **drawings):
        kept = old.UserStore(self.home / "data" / "user.json")
        kept.data["drawings"] = drawings
        for region, name, strokes in saved:
            old.save_route_snapshot(kept.data, region, name, strokes)
        kept.save()
        return self.home

    def open(self):
        self.panel.bring.clicked.emit()
        self.dialog, = (d for d in self.page.findChildren(self.box.ImportDialog) if d.isVisible())
        self.quiet()
        return self.dialog

    def quiet(self):
        self.until(lambda: not any(thread.name == "draw-line-import" for thread in threading.enumerate()))
        self.rest(.05)

    def bring(self, folder=None):
        """选那个文件夹，等清单出来。"""
        dialog = self.open()
        with patch.object(self.box.QFileDialog, "getExistingDirectory", return_value=str(folder or self.home)):
            dialog.folder.clicked.emit()
        self.quiet()
        return dialog

    def rows(self):
        shown = self.dialog.rows
        return [shown.item(i).text() for i in range(shown.count())]

    def save(self):
        self.dialog.ok_button.clicked.emit()
        self.quiet()

    def gone(self):
        self.assertFalse([d for d in self.page.findChildren(self.box.ImportDialog) if d.isVisible()])

    def names(self, region="xysg"):
        return sorted(line.name for line in line_store.lines(self.lines, region)[0])


class SourceTests(ImportPanel):
    def test_a_found_one_only_asks(self):
        """找到了旧软件只问一句，说在哪、有几条。不点就什么都不导。"""
        self.olds = [self.install(xysg=[FAR, UP], fls=[DOWN])]
        dialog = self.open()
        words = "\n".join(label.text() for label in dialog.findChildren(self.ui.Label) if label.isVisibleTo(dialog))
        self.assertIn(f"在 {self.home} 找到旧地图，里面有 3 条线，要导进来吗？", words)
        self.assertFalse(dialog.ok_button.isVisible())
        self.assertEqual([], self.names())
        go, = (b for b in dialog.findChildren(self.ui.Button) if b.text() == "看清单")
        go.clicked.emit()
        self.quiet()
        self.assertEqual(3, len(self.rows()))
        self.assertEqual([], self.names())

    def test_a_broken_or_empty_one_says_why(self):
        """找到了但用不了的，说在哪、为什么；没有东西可点。"""
        broken = self.folder.resolve() / "坏的" / "APbetterMap"
        (broken / "data").mkdir(parents=True)
        (broken / "data" / "user.json").write_text("{坏", "utf-8")
        self.olds = [self.install(), broken]
        dialog = self.open()
        self.assertFalse([b for b in dialog.findChildren(self.ui.Button) if b.text() == "看清单"])
        self.assertEqual(f"在 {self.home} 找到旧地图，但用不了：这里面没有画过线\n在 {broken} 找到旧地图，但用不了：这个文件坏了，读不出来", dialog.said.text())
        self.assertTrue(dialog.said.isVisible())

    def test_nothing_found_says_what_to_do(self):
        dialog = self.open()
        self.assertTrue(dialog.said.isVisible())
        self.assertEqual("没自动找到旧地图。点「选旧地图的文件夹」自己选。", dialog.said.text())
        with patch.object(line_import, "find", side_effect=OSError("读不了")), self.assertLogs("src.ui.line_import_panel", "ERROR"):
            dialog._run(dialog._search, dialog._offer, "…")
            self.quiet()
        self.assertIn("自己选", dialog.said.text())

    def test_the_spare_save_is_mentioned(self):
        self.install(xysg=[FAR])
        self.install(xysg=[FAR, UP])
        (self.home / "data" / "user.json").write_text("null", "utf-8")
        self.assertIn("备份", self.bring().sum.text())
        self.install(xysg=[FAR])
        self.dialog.reject()
        self.assertNotIn("备份", self.bring().sum.text())

    def test_a_file_and_a_pasted_code(self):
        dialog = self.open()
        path = self.folder / "上山.apbroute.json"
        old.write_route_file(path, "xysg", [UP])
        with patch.object(self.box.QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            dialog.file.clicked.emit()
        self.quiet()
        self.assertTrue(self.rows()[0].startswith("上山\n新芽山谷，画了约 "))
        dialog.back.clicked.emit()
        self.assertTrue(dialog.code.isVisible())
        dialog.code.setText(old.encode_share_code("fls", [UP], name="去山顶"))
        dialog.code.returnPressed.emit()
        self.quiet()
        self.assertTrue(self.rows()[0].startswith("去山顶\n弗利斯城邦"))

    def test_what_is_wrong_is_said_and_he_can_try_again(self):
        dialog = self.open()
        with patch.object(self.box.QFileDialog, "getExistingDirectory", return_value=""):
            dialog.folder.clicked.emit()                            # 点了取消，原来说的话不变
        self.assertIn("没自动找到", dialog.said.text())
        for text, word in (("", "没有路线的分享码"), ("APBR1:abc", "没复制全")):
            dialog.code.setText(text)
            dialog.look.clicked.emit()
            self.quiet()
            self.assertIn(word, dialog.said.text())
            self.assertTrue(dialog.said.isVisible() and dialog.code.isVisible())
        with patch.object(line_import, "from_code", side_effect=RuntimeError("没想到的")), self.assertLogs("src.ui.line_import_panel", "ERROR"):
            dialog.look.clicked.emit()
            self.quiet()
        self.assertIn("没读出来", dialog.said.text())

    def test_closing_it_stops_the_work(self):
        self.install(xysg=[FAR, UP, DOWN])
        real, asked, gate = line_route.from_line, [], threading.Event()

        def slow(world, points, **more):
            asked.append(points)
            gate.wait(10)
            return real(world, points, **more)
        dialog = self.open()
        with patch.object(line_route, "from_line", slow), patch.object(self.box.QFileDialog, "getExistingDirectory", return_value=str(self.home)):
            dialog.folder.clicked.emit()
            self.until(lambda: asked)
            self.until(lambda: "第 1 条，共 3 条" in dialog.said.text())
            dialog.reject()
            gate.set()
            self.quiet()
        self.assertEqual(1, len(asked))
        self.assertEqual([], self.names())


class ListTests(ImportPanel):
    def test_every_line_says_what_it_is(self):
        """名字、哪张图、多长、几个点；要绕开的说清哪一段、为什么；用不了的不给勾。"""
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.install([("xysg", "穿过领地", [FAR])], fls=[UP], xysg=[old_stroke((5, 5), (5, 9))], xll=[DOWN])
        dialog = self.bring()
        rows = self.rows()
        self.assertEqual(4, len(rows))
        self.assertRegex(rows[0], r"^穿过领地\n新芽山谷，画了约 [\d.]+ 公里，\d+ 个点，起点在唤雷遗迹传送点东边 120 米\n能照着飞约 [\d.]+ (米|公里)。从传送点算起，飞一趟约 [\d.]+ 米\n"
                                  r"有 1 处和画的不一样：画线 \d+–\d+ 米处是首领「巨兽」的领地，绕开")
        self.assertNotIn("最远偏", rows[0])
        self.assertIn("用不了：", rows[1])
        self.assertRegex(rows[2], "弗利斯城邦")
        self.assertIn("用不了：夏露露村不能自动跑", rows[3])
        self.assertEqual("找到 4 条线，2 条能用。", dialog.sum.text())
        self.assertEqual("导进来 2 条", dialog.ok_button.text())
        for item in map(dialog.rows.item, (1, 3)):
            self.assertFalse(item.flags() & self.box.Qt.ItemIsUserCheckable)

    def test_a_line_that_cannot_be_flown_at_all(self):
        self.options = dict(zones=((20, 20, 1000, 1000),))
        self.install(xysg=[FAR])
        dialog = self.bring()
        self.assertIn("用不了：这张图上没有能用的传送点。要的话，在这里重画一条", self.rows()[0])
        self.assertNotIn("换一张", self.rows()[0], "「怎么改」是写给正在画线的人看的")
        self.assertFalse(dialog.ok_button.isEnabled())
        self.assertEqual("先勾几条", dialog.ok_button.text())

    def test_mostly_not_flown_is_said_and_not_ticked(self):
        """画了八百多米只有一小截能飞的：写明能飞多少，先不勾。他要也能勾上。"""
        self.options = dict(edge=(20, 20, 300, 1004))
        self.install(xysg=[FAR, old_stroke((150, 300), (260, 300))])
        dialog = self.bring()
        self.assertIn("大半不能照着飞，先没勾。能照着飞的只有约 ", self.rows()[0])
        self.assertNotIn("大半", self.rows()[1])
        self.assertEqual([self.box.Qt.Unchecked, self.box.Qt.Checked], [dialog.rows.item(k).checkState() for k in (0, 1)])
        self.assertEqual("找到 2 条线，2 条能用。有 1 条大半不能照着飞，先没勾。", dialog.sum.text())
        dialog.all.clicked.emit()
        self.assertEqual("导进来 2 条", dialog.ok_button.text())

    def test_the_same_number_as_the_page(self):
        """「有几处和画的不一样」，清单里和导进来以后右边那页写的一样。起点附近没有传送点也算一处。"""
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.install(xysg=[old_stroke((300, 512), (650, 512))])
        self.bring()
        self.assertIn("有 2 处和画的不一样：画线", self.rows()[0])
        self.assertIn("起点附近没有传送点", self.rows()[0])
        self.panel.chosen.connect(self.layer.show)
        self.save()
        self.until(lambda: self.layer.line is not None)
        self.assertEqual("不一样的 2 处", self.panel.which[0].text())

    def test_strokes_of_one_route_come_apart(self):
        self.install([("xysg", "上山", [FAR, UP])])
        self.assertIn("一笔算一条", self.bring().sum.text())
        self.dialog.reject()
        self.home = self.home.parent / "APbetterMap 2"
        self.install(xysg=[FAR, UP])
        self.assertNotIn("一笔算一条", self.bring().sum.text())

    def test_clicking_the_words_ticks_too(self):
        """点一整条哪里都行；点在小框上的不会来回切两次。"""
        from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
        from PySide6.QtGui import QMouseEvent

        def click(at):
            for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
                held = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
                self.app.sendEvent(rows.viewport(), QMouseEvent(kind, QPointF(at), QPointF(rows.viewport().mapToGlobal(at)), Qt.LeftButton, held, Qt.NoModifier))
        self.options = dict(zones=((700, 20, 1000, 1000),))
        self.install(xysg=[FAR, old_stroke((800, 300), (800, 600))])
        dialog = self.bring()
        rows, item = dialog.rows, dialog.rows.item(0)
        for where in (QPoint(200, 12), QPoint(11, item.sizeHint().height() // 2)):
            for want in (Qt.Unchecked, Qt.Checked):
                click(rows.visualItemRect(item).topLeft() + where)
                self.assertEqual(want, item.checkState(), where)
        dialog.none.clicked.emit()
        dialog.all.clicked.emit()                                   # 别的办法改过以后，点一下还是切一次
        click(rows.visualItemRect(item).topLeft() + QPoint(200, 12))
        self.assertEqual(Qt.Unchecked, item.checkState())
        click(rows.visualItemRect(item).topLeft() + QPoint(200, 12))
        self.assertEqual("导进来 1 条", dialog.ok_button.text())
        click(rows.visualItemRect(rows.item(1)).center())
        self.assertEqual("导进来 1 条", dialog.ok_button.text(), "用不了的点了也没用")

    def test_one_that_trips_does_not_take_the_others_along(self):
        self.install(xysg=[FAR, UP])
        real = line_route.from_line

        def trips(world, points, **more):
            if points == tuple(map(tuple, FAR["points"])):
                raise ZeroDivisionError
            return real(world, points, **more)
        with patch.object(line_route, "from_line", trips), self.assertLogs("src.ui.line_import_panel", "ERROR"):
            dialog = self.bring()
        self.assertIn("用不了：没算出来", self.rows()[0])
        self.assertEqual(1, len(dialog.picked()))

    def test_ticks(self):
        self.install(xysg=[FAR, UP])
        dialog = self.bring()
        dialog.none.clicked.emit()
        self.assertFalse(dialog.ok_button.isEnabled())
        dialog.rows.item(1).setCheckState(self.box.Qt.Checked)
        self.assertEqual("导进来 1 条", dialog.ok_button.text())
        self.save()
        self.assertEqual(["旧地图的线 2"], self.names())

    def test_the_height_you_chose(self):
        self.task.config["离地高度(米)"] = 40.
        self.install(xysg=[FAR])
        with patch.object(self.layer, "_height", return_value=40.):
            self.bring()
        self.assertEqual([40.], [line.route.clearance for line in self.dialog.picked()])

    def test_long_words_are_not_cut(self):
        self.options = dict(bosses=((300, 512, 40, "很长名字的巨兽一号"), (500, 512, 40, "很长名字的巨兽二号")))
        self.install([("xysg", "W" * 40, [FAR])])
        dialog = self.bring()
        self.assertEqual(0, dialog.rows.horizontalScrollBar().maximum())
        item = dialog.rows.item(0)
        self.assertGreater(item.sizeHint().height(), 4 * dialog.rows.fontMetrics().lineSpacing())
        self.assertLessEqual(dialog.panel.width(), 620)

    def test_nothing_sits_on_top_of_anything(self):
        """两页都量得准：清单、按钮谁也不压着谁，框也不出窗口。线多了、窗口矮了，清单自己滚。"""
        from PySide6.QtCore import QPoint, QRect

        def check():
            shown = [w for w in (dialog.sum, dialog.rows, dialog.all, dialog.folder, dialog.code, dialog.look, dialog.ok_button, dialog.cancel_button, dialog.message_label, dialog.title_label)
                     if w.isVisible()] + [b for b in dialog.ask.findChildren(self.ui.Button) if b.text() == "看清单" and b.isVisible()]
            boxes = [QRect(w.mapTo(dialog.panel, QPoint()), w.size()) for w in shown]
            for k, one in enumerate(boxes):
                self.assertTrue(dialog.panel.rect().contains(one), shown[k])
                self.assertGreaterEqual(one.height(), shown[k].minimumSizeHint().height())
                self.assertFalse([other for other in boxes[k + 1:] if one.intersects(other)])
            self.assertTrue(dialog.rect().contains(dialog.panel.geometry()))
            return dialog.panel.height()
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.olds = [self.install(xysg=[dict(FAR, id=str(k), points=[[x, y + 8 * k] for x, y in FAR["points"]]) for k in range(12)])]
        self.page.setFixedSize(1100, 700)
        dialog = self.open()
        self.assertGreater(check(), 250)
        dialog._pick(line_import.from_folder, self.home)
        self.quiet()
        self.assertGreater(check(), 500)
        self.assertGreater(dialog.rows.verticalScrollBar().maximum(), 0)
        self.page.setFixedSize(1100, 560)
        self.rest(.05)
        self.assertLess(check(), 560)

    def test_an_empty_tick_box_can_be_seen(self):
        """没勾的那个框，深色浅色底上都看得见。"""
        from ok.ui.qt.kit.theme import theme
        self.addCleanup(theme.set_theme, theme._mode)
        self.install(xysg=[FAR])
        dialog = self.bring()
        dialog.none.clicked.emit()
        for mode in ("dark", "light"):
            theme.set_theme(mode)
            self.rest(.05)
            image, at = dialog.rows.viewport().grab().toImage(), dialog.rows.visualItemRect(dialog.rows.item(0))
            paper = image.pixelColor(at.right() - 3, at.top() + 2).lightness()
            box = [image.pixelColor(x, y).lightness() for x in range(at.left(), at.left() + 22) for y in range(at.top(), at.bottom())]
            self.assertGreater(max(abs(one - paper) for one in box), 60, mode)

    def test_words_are_plain(self):
        self.options = dict(bosses=((400, 512, 40, "巨兽"),))
        self.install(xysg=[FAR], xll=[UP])
        dialog = self.bring()
        shown = "\n".join([dialog.sum.text(), *self.rows()])
        for word in ("扫", "登记点", "航点", "像素", "坐标", "红线", "json", "None", "APbetterMap"):
            self.assertNotIn(word, shown)


class BringTests(ImportPanel):
    def test_both_maps_become_ordinary_lines(self):
        """导进来的和自己画的一样：点没变，在「存下来的」里，能改名、能飞、能删。旧软件的文件一字节没动。"""
        self.install([("fls", "上山", [DOWN])], xysg=[FAR], fls=[UP])
        before = digest(self.home)
        self.bring()
        chosen = []
        self.panel.chosen.connect(chosen.append)
        self.panel.chosen.connect(self.layer.show)
        self.save()
        self.gone()
        self.assertEqual(before, digest(self.home))
        self.assertEqual((["旧地图的线"], ["上山", "旧地图的线"]), (self.names(), self.names("fls")))
        line, = line_store.lines(self.lines, "xysg")[0]
        self.assertEqual(tuple(map(tuple, FAR["points"])), line.drawn)
        self.assertEqual([line], chosen)
        self.assertEqual("导进来 3 条：新芽山谷 1 条，弗利斯城邦 2 条。点一条就能看、能飞。弗利斯城邦的，换到那张图才看得到。", self.panel.said.text())
        self.assertTrue(self.panel.saved.isVisible())
        self.until(lambda: self.layer.line is not None)
        self.layer.rename("改过名")
        self.assertEqual(["改过名"], self.names())
        self.until(lambda: self.layer.line is not None)
        self.layer.fly()
        self.until(lambda: self.fly.called)
        self.assertEqual(self.lines / "xysg" / "改过名.json", self.fly.call_args.args[0])
        self.layer.remove()
        self.assertEqual([], self.names())

    def test_the_second_time_it_knows(self):
        self.install(xysg=[FAR, UP])
        self.bring()
        self.dialog.rows.item(1).setCheckState(self.box.Qt.Unchecked)
        self.save()
        dialog = self.bring()
        self.assertIn("已经导过，现在叫「旧地图的线 1」", self.rows()[0])
        self.assertNotIn("导过", self.rows()[1])
        self.assertEqual("找到 2 条线，2 条能用。有 1 条已经导过，先没勾。", dialog.sum.text())
        self.assertEqual("导进来 1 条", dialog.ok_button.text())
        dialog.all.clicked.emit()                                   # 他非要再来一条也行，名字加编号
        self.save()
        self.assertEqual(["旧地图的线 1", "旧地图的线 1 2", "旧地图的线 2"], self.names())

    def test_a_full_disk(self):
        """存到一半满了：说清楚，一条都不留，原来的线还在，腾出地方接着点就行。"""
        self.drawn((150, 512), (650, 512))
        self.layer.save(self.layer.line, "我自己的")
        self.layer.flush()                                          # 草稿也在这个文件夹里，先让它写完
        before = digest(self.lines)
        self.install(xysg=[FAR, UP])
        dialog, real, calls = self.bring(), line_store.write, []

        def full(*what):
            calls.append(what)
            if len(calls) == 2:
                raise OSError(28, "No space left on device")
            return real(*what)
        with patch.object(line_store, "write", full):
            self.save()
        self.assertTrue(dialog.isVisible() and dialog.said.isVisible())
        self.assertEqual("没存下来：硬盘满了，先腾出一点地方。一条都没导，原来的线都还在。", dialog.said.text())
        self.assertEqual(before, digest(self.lines))
        self.assertTrue(dialog.ok_button.isEnabled())
        self.save()
        self.assertEqual(["我自己的", "旧地图的线 1", "旧地图的线 2"], self.names())

    def test_some_could_not_be_taken_back(self):
        """没存成，退回时又有删不掉的：照实说还留着几条，不说「一条都没导」。"""
        self.install(xysg=[FAR, UP])
        dialog, real = self.bring(), line_store.save_all

        def stuck(folder, lines):
            real(folder, lines[:1])
            raise line_store.Stuck(["旧地图的线 1"]) from PermissionError(13, "拒绝访问")
        with patch.object(line_store, "save_all", stuck), self.assertLogs("src.ui.line_import_panel", "ERROR"):
            self.save()
        self.assertRegex(dialog.said.text(), "^没存全：.+。有 1 条已经进来了，撤不掉，在「存下来的」里。")
        self.assertNotIn("一条都没导", dialog.said.text())
        self.assertEqual("存下来的 1 条", self.panel.which[1].text())

    def test_it_cannot_be_closed_half_way(self):
        self.install(xysg=[FAR])
        dialog, real, gate = self.bring(), line_store.save_all, threading.Event()

        def slow(*what):
            gate.wait(10)
            return real(*what)
        with patch.object(line_store, "save_all", slow):
            dialog.ok_button.clicked.emit()
            dialog.reject()
            dialog.ok_button.clicked.emit()
            self.assertTrue(dialog.isVisible())
            self.assertFalse(dialog.ok_button.isEnabled())
            gate.set()
            self.quiet()
        self.gone()
        self.assertEqual(["旧地图的线"], self.names())

    def test_all_on_the_other_map(self):
        self.install(fls=[UP])
        self.bring()
        self.save()
        self.assertIsNone(self.layer.saved)
        self.assertEqual("导进来 1 条：弗利斯城邦 1 条。换到那张图就能看、能飞。", self.panel.said.text())
        self.assertTrue(self.panel.door.isVisible())
        self.assertEqual("看弗利斯城邦的", self.panel.door.text())

        def turn(region):
            self.canvas.region = region
            self.layer.refresh()
        self.panel.turned.connect(turn)
        self.panel.chosen.connect(self.layer.show)
        self.panel.door.clicked.emit()                              # 点一下就换过去，头一条打开了
        self.assertEqual(("fls", "旧地图的线"), (self.canvas.region, self.layer.saved.name))
        self.assertEqual("导进来 1 条：弗利斯城邦 1 条。点一条就能看、能飞。", self.panel.said.text())
        self.assertFalse(self.panel.door.isVisible())
        self.assertTrue(self.panel.saved.isVisible())
        self.assertEqual(1, self.panel.saved.count())


def old_stroke(a, b):
    """很短的一笔。"""
    return dict(FAR, id="short", points=[list(P(*a)), list(P(*b))])


del LayerCase                                                       # 不把它自己再跑一遍

if __name__ == "__main__":
    import unittest
    unittest.main()
