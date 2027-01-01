"""新手清单四件做没做到、轮到哪一件；每一页那一小条说什么。只算话，不开窗口。"""
from datetime import datetime
from pathlib import Path
import re
import unittest

from src.kibo.records import BEIJING
from src.kibo.run_index import Run
from src.kibo.watch import Watching
from src.ui import newbie, texts
from src.ui.ui_state import Facts, blind, view

NOW = datetime(2026, 12, 24, 14, 20, tzinfo=BEIJING)
DONE = Run("1", ended="done", found=0)


def facts(**more) -> Facts:
    return Facts(**(dict(now=NOW, where="desk", setup=frozenset({"where", "game", "risk"}), risk=True) | more))


class ListTests(unittest.TestCase):
    def test_old_users_are_left_alone(self):
        """以前跑过图的什么都不自己出；定过一次就不再变，新用户跑过图了还是新用户。"""
        self.assertEqual({"tips": False, "list": False, "begun": False, "got": []}, newbie.first(True))
        new = newbie.first(False)
        self.assertEqual({"tips": True, "list": True, "begun": False, "got": []}, new)
        self.assertEqual(new, newbie.read({"newbie": new}, ran_before=True))

    def test_broken_file_counts_as_not_written_yet(self):
        for bad in (3, "x", [], None):
            with self.subTest(bad):
                self.assertEqual(newbie.first(False), newbie.read({"newbie": bad}, ran_before=False))
        kept = newbie.read({"newbie": {"tips": "yes", "list": True, "got": ["run", 5, "以后才有的"]}}, ran_before=False)
        self.assertEqual({"tips": False, "list": True, "begun": False, "got": ["run", "以后才有的"]}, kept)
        self.assertEqual({"run"}, newbie.done(kept))

    def learn(self, got=(), runs=(), finds=(), page="home", active=True, seen=False, **more):
        return newbie.learned(facts(**more), frozenset(got), runs, finds, page, active, seen)

    def test_first_run_counts_when_it_really_got_somewhere(self):
        self.assertEqual({"run"}, self.learn(runs=(DONE,)))
        self.assertEqual({"run"}, self.learn(runs=(Run("1", ended="stopped", why="found", found=1),)))
        for run in (Run("1", ended="stopped"), Run("1", ended="help", why="lost"), Run("1", ended="done", whole=False), Run("1", ended="done", whole=False, route="eggs")):
            with self.subTest(run):
                self.assertEqual(frozenset(), self.learn(runs=(run,)))

    def test_watching_counts_once_it_saw_one(self):
        self.assertEqual(frozenset(), self.learn(watch=Watching(True, NOW)))
        self.assertEqual({"run"}, self.learn(watch=Watching(True, NOW), finds=("",)))
        self.assertEqual(frozenset(), self.learn(finds=("",)), "没开着盯着，以前记过的不算")

    def test_looking_needs_something_to_look_at(self):
        self.assertEqual({"run"}, self.learn({"run"}, page="found"), "空页不算看过")
        self.assertEqual({"run"}, self.learn({"run"}, page="found", finds=("",), active=False), "窗口在后面，人没在看")
        self.assertEqual({"run"}, self.learn({"run"}, finds=("",)))
        self.assertEqual({"run", "look"}, self.learn({"run"}, page="found", finds=("",)))
        self.assertEqual(frozenset(), self.learn(page="found", finds=("",)), "头一趟还没跑完")

    def test_marking_counts_however_it_was_marked(self):
        for how, counts in (("caught", True), ("away", True), ("gone", False), ("left", False), ("", False)):
            with self.subTest(how):
                self.assertEqual(counts, "mark" in self.learn({"run", "look"}, finds=("", how)))

    def test_seeing_the_table(self):
        self.assertIn("more", self.learn({"run"}, seen=True))
        self.assertNotIn("more", self.learn({"run"}, seen=True, active=False))

    def now(self, got=(), finds=(), **more):
        rows = newbie.items(facts(**more), frozenset(got), finds)
        self.assertEqual(list(newbie.IDS), [row.id for row in rows])
        self.assertLessEqual(sum(row.now for row in rows), 1, "最多一件是现在要做的")
        self.assertEqual(set(got), {row.id for row in rows if row.done})
        return next((row for row in rows if row.now), None)

    def test_one_after_another(self):
        row = self.now()
        self.assertEqual(("run", None, False), (row.id, row.go, row.busy))
        self.assertIn("大按钮", row.note)
        self.assertEqual("look", self.now({"run"}, ("",)).id)
        self.assertEqual("mark", self.now({"run", "look"}, ("",)).id)
        self.assertEqual("more", self.now({"run", "look", "mark"}, ("caught",)).id)
        self.assertIsNone(self.now(newbie.IDS))
        for got, finds in ((("run",), ("",)), (("run", "look"), ("",)), (("run", "look", "mark"), ())):
            self.assertEqual("guide_go", self.now(got, finds).go.do)

    def test_nothing_found_goes_straight_to_the_table_and_comes_back(self):
        """一只都没有，不带他去看空页。以后找到了，再轮到。"""
        self.assertEqual("more", self.now({"run"}).id)
        self.assertIsNone(self.now({"run", "more"}))
        self.assertEqual("look", self.now({"run", "more"}, ("",)).id)
        self.assertEqual("more", self.now({"run", "look"}, ("old", "caught", "gone")).id, "没有一只还能标的，先轮到下一件")

    def test_left_for_him_is_one_to_mark(self):
        """软件没抓成、点过名不抓、投了没看清的，都还在，正等着他去。"""
        for how in ("", "left", "spared", "unsure"):
            with self.subTest(how):
                self.assertEqual("mark", self.now({"run", "look", "more"}, ("caught", how)).id)
        for how in ("old", "caught", "gone", "away"):
            with self.subTest(how):
                self.assertIsNone(self.now({"run", "look", "more"}, (how,)))

    def test_never_contradicts_the_block_on_the_left(self):
        """头一趟没跑完、停着等他动手的时候，不说「现在什么都不用点」。叫他点大按钮的，那颗也不能是「停止」。"""
        run_note = texts.t("guide.run_note")
        for more, note in ((dict(phase="run", live="covered"), ""), (dict(phase="run", live="card"), ""), (dict(phase="stopping"), ""), (dict(phase="stopping", live="keys"), run_note),
                           (dict(phase="boot", asks="请登录游戏。"), run_note), (dict(phase="run", asks="请看完剧情。"), run_note), (dict(phase="pause"), run_note),
                           (dict(phase="run", owner="mcp:1"), ""), (dict(ending="help:hungry"), run_note), (dict(phase="run", flown="hunt"), "")):
            for watch in (Watching(), Watching(True, NOW)):
                with self.subTest(more, watch=watch.on):
                    row, main = self.now(watch=watch, **more), view(facts(watch=watch, **more)).main
                    self.assertEqual((note, False, texts.t("guide.run")), (row.note, row.busy, row.name))
                    if row.note:
                        self.assertNotIn(main.do, ("", "stop_all"))

    def test_big_button_that_leads_elsewhere(self):
        """刚去过一个地方，大按钮写的是再去一次：点它跑不完头一趟，不叫他点。"""
        self.assertEqual("", self.now(ending="stopped", flown="goto").note)
        self.assertFalse(any(newbie._first_run(facts(phase="run", flown=kind))[2] for kind in ("hunt", "goto", "chest")), "这几样跑完了不会打勾，不能说「跑完自己打勾」")

    def test_watching_but_cannot_see(self):
        """开着「帮我盯着」却看不到游戏、认不出在哪：和左边说同一句。"""
        for why, link in (("blind", "none"), ("blind", "on"), ("lost", "on")):
            with self.subTest(why, link=link):
                more = dict(watch=Watching(True, NOW, why), link=link)
                row = self.now(**more)
                self.assertEqual((texts.t("guide.watch"), blind(facts(**more)), False), (row.name, row.note, row.busy))
                self.assertTrue(row.note)

    def test_while_it_is_flying(self):
        for more, busy in ((dict(phase="run"), True), (dict(phase="boot"), True), (dict(phase="run", testing=True), False), (dict(phase="run", flown="eggs", picking="新芽山谷"), False),
                           (dict(phase="run", flown="hunt"), False)):
            with self.subTest(more):
                self.assertEqual(busy, self.now(**more).busy)
        self.assertEqual(texts.t("guide.run_on"), self.now(phase="run").note)

    def test_who_only_watches(self):
        row = self.now(watch=Watching(True, NOW))
        self.assertEqual((texts.t("guide.watch"), texts.t("guide.watch_note"), True, None), (row.name, row.note, row.busy, row.go))
        self.assertEqual(texts.t("guide.run"), self.now(watch=Watching(True, NOW), phase="run").name)

    def test_when_it_first_comes_out(self):
        """走完三步、头一次点了开始，或者开了「帮我盯着」。"""
        self.assertFalse(newbie.begins(facts(setup=frozenset({"where", "game"}))))
        self.assertTrue(newbie.begins(facts()))
        self.assertTrue(newbie.begins(facts(setup=frozenset(), watch=Watching(True, NOW))))
        self.assertTrue(newbie.begins(facts(setup=frozenset(), ran_before=True)))


class TipTests(unittest.TestCase):
    def test_each_page(self):
        from src.ui.panels import registry
        want = dict(map="tap", chain="move", found="look", daily="move", tools="tap", auto="move", hunt="move", box="tap", ai="send", stats="look", mods="look") | {"raise": "tap"}
        got = {page: tip for page in registry.PAGES if (tip := newbie.tip(page, facts())) is not None}
        self.assertEqual(want, {page: tip.label for page, tip in got.items()})
        self.assertEqual({"map", "hunt"}, {page for page, tip in got.items() if tip.first}, "自己出的只有两页")

    def test_farming_on_my_own_desktop(self):
        self.assertEqual(texts.t("tip.hunt_desk"), newbie.tip("hunt", facts(where="desk")).words)
        self.assertEqual(texts.t("tip.hunt"), newbie.tip("hunt", facts(where="back")).words)
        for words in ("别碰鼠标键盘", "3 分钟", "不是出错"):
            self.assertIn(words, texts.t("tip.hunt_desk"))

    def test_no_empty_words_and_no_promises(self):
        mine = [key for key in texts.TEXTS if key.startswith(("guide.", "tip.", "trouble.", "more.", "help.send_"))]
        self.assertGreater(len(mine), 100)
        for key in mine:
            for word in ("安全", "不会封", "官方"):
                self.assertNotIn(word, texts.TEXTS[key], key)
            if "捡宝箱" in texts.TEXTS[key]:                      # 每天换的那种 2026-12-24 起开通了，页面上标着「试验」，引导里也照实说
                self.assertIn("还在试", texts.TEXTS[key], key)

    # 这几个名字是游戏的、Windows 的、框架那一页的，或者是一次开关里的一项，不在我们的文字里
    ELSEWHERE = {"控制", "其他", "空中骑乘快捷操作", "长按跳跃", "连续跳跃", "开启", "关闭", "低", "柔和镜头", "退出启动器", "启动", "停止", "设置", "已保存的密码", "Remote Desktop Services",
                 "禁用", "手动", "优化", "精简", "无密码", "外观", "颜色", "去游戏里看一遍", "出了问题怎么说", "原图"}

    def test_every_button_it_names_is_really_there(self):
        """引导里写在「」里的名字，界面上真有一个同名的。"""
        ours = {text.rstrip("。") for text in texts.TEXTS.values()} | {"控制"}
        written = "\n".join(path.read_text("utf-8") for path in Path(newbie.__file__).parents[1].rglob("*.py") if path.name != "texts.py")
        for key, text in texts.TEXTS.items():
            if not key.startswith(("guide.", "tip.", "trouble.", "more.", "help.send_")) or key.endswith(("send_1", "send_words")):
                continue
            for name in re.findall("「([^」{]+)」", text):
                with self.subTest(key=key, name=name):
                    self.assertTrue(name in ours or name in self.ELSEWHERE or f"\"{name}\"" in written, "界面上没有叫这个名字的")


if __name__ == "__main__":
    unittest.main()
