"""外服动手：每按一下以前几样都要对得上，有一样不对，按键数就是 0；先试的那一个做完就停；看到要花钱的字松手停整趟，不替他按 Esc。

手是假的，记下每一下；画面是照官方文字摆的几块字，不是真画面。约定见 docs/spec/servers.md「动手」。
"""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import ai_control, boss_territory, chest_book, chest_look, consent, egg_pick, egg_sightings, game_version, nest_gauge, screen_marker, server_trial, servers, speed_gauge
from src.kibo.egg_sightings import HAS, Nest
from src.kibo.flight_motion import FIXED, HANG
from src.kibo.game_launcher import LaunchPaused
from src.kibo.game_locale import canonical
from src.kibo.run_summary import FOUND, BackfillEnd, RunSummary
from src.kibo.servers import CHEST, CN, EGG, HUNT, JA, KO, RUN, TW, Proof
from src.tasks import AIControlTask as ai, KiboRouteTask as module, chest_hands, clear_hands
from src.tasks.AIControlTask import RISK
from src.tasks.KiboRouteTask import KiboRouteTask, _EggHands
from src.ui import actions
from tests.test_exact_ground import make

# 大世界里本来就有的几块字；要捡的那一行；弹出来的「获得」；挡在前面的草；要花钱的
HUD = {TW: ("騎乘", "編隊", "召喚出奇波"), JA: ("騎乗", "編成", "キボを召喚")}
ROW = {(TW, EGG): "神秘的蛋？？", (TW, CHEST): "寶箱", (JA, EGG): "謎のタマゴ？？", (JA, CHEST): "宝箱"}
GOT, BUSH, BUY = {TW: "獲得！", JA: "獲得！"}, {TW: "灌木", JA: "低木"}, {TW: "購買", JA: "購入"}
SURE = lambda lang: Proof(lang, "试的", True)
ROW_AT, COLUMN = .525, .617


def box(text, lang, x, y, wide=.08):
    return NS(raw_name=text, name=canonical(text, lang), x=x * 1920, y=y * 1080 - 15, width=wide * 1920, height=30, confidence=.99)


class Hand:
    """假的输入助手：记下每一下。after(哪个键)：按完画面怎么变。"""

    def __init__(self):
        self.sent, self.after = [], lambda key: None

    def call(self, cmd, **args):
        if cmd not in ("ping", "release_all"):
            self.sent.append(args.get("key", cmd))
            self.after(args.get("key", cmd))
        return {"ok": True, "held_seconds": args.get("seconds")}


class HandsCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("STORE", "SERVER", "CHOICE"):
            self.enterContext(patch.object(game_version, name, self.root / f"{name}.json"))
        self.enterContext(patch.object(server_trial, "STORE", self.root / "server_trial.json"))
        self.agreed = {("first_r2", "捡蛋"), ("first_r2", "捡宝箱"), ("first_r2", "打掉缠上来的奇波"), *(("new_server", f"{lang}:{job}") for lang in (TW, JA) for job in (EGG, CHEST))}
        self.enterContext(patch.object(consent, "given", lambda kind, who="": (kind, who) in self.agreed))
        self.enterContext(patch.object(ai.time, "sleep", lambda seconds: None))
        self.addCleanup(ai.use_digits, None)

    def make(self, lang=TW, job=EGG, **more):
        """一个正在外服做这件事的任务，画面上是大世界加能按 F 的那一行。"""
        self.lang, self.job, self.hand = lang, job, Hand()
        self.screen = [*(box(text, lang, .8, .6 + .05 * i) for i, text in enumerate(HUD.get(lang, HUD[TW]))), box(ROW.get((lang, job), "神秘的蛋？？"), lang, COLUMN, ROW_AT)]
        task = KiboRouteTask.__new__(KiboRouteTask)
        task.config = {RISK: True, "前进键": "w", module.CLEAR: True}
        vars(task).update(dict(_child=self.hand, _enabled=True, _paused=False, _game_lang=lang, _screen_lang=lang, _server_votes={}, _server_proof=SURE(lang), _run_summary=RunSummary(), _took_over=False, _recorder=Mock(), held=set()) | more)
        task._executor = NS(method=NS(width=1920, height=1080), paused=False, blocked_by_pause=lambda: False, pause_start=0)
        for name in ("log_info", "info_set", "sleep", "_still", "validate_key"):
            setattr(task, name, Mock())
        task.exit_is_set = lambda: False
        task.shots = 0

        def frame(*_):
            task.shots += 1
            return np.full((1080, 1920, 3), task.shots % 250, np.uint8)
        task.next_frame = task._frame = task._new_frame = frame

        def ocr(*part, frame=None, **_):
            left, top, right, low = part or (0., 0., 1., 1.)
            shown = self.screen() if callable(self.screen) else self.screen
            return [one for one in shown if left <= one.x / 1920 <= right and top <= (one.y + 15) / 1080 <= low]
        task.ocr = ocr
        self.task = task
        self.eyes = _EggHands(task, Mock(), lambda: NS(located=True, region="xysg", x=0., y=0., mounted=False), "xysg") if job == EGG else self.chest()
        return self.eyes

    def chest(self):
        hands = chest_hands.ChestHands(self.task, Mock(), lambda: NS(located=True, region="xysg", x=0., y=0., mounted=False), "xysg", chest_look)
        return hands

    def world(self, *more):
        return self.screen[:3] + list(more)

    def press(self):
        """去捡：捡蛋的按 F，宝箱的也是。"""
        if self.job == EGG:
            return self.eyes.take()
        return self.eyes.press("f", lambda rows: chest_look.named(rows) == "box")


class OnePressTests(HandsCase):
    """什么都对得上，才按得出去。"""

    def test_every_open_try_can_press_once(self):
        for (lang, job) in ROW:
            with self.subTest(lang=lang, job=job):
                server_trial.STORE.unlink(missing_ok=True)
                self.make(lang, job)
                self.assertEqual(1, server_trial.left(lang, job))
                self.press()
                self.assertEqual(["f"], self.hand.sent)
                self.assertEqual((0, True), (server_trial.left(lang, job), server_trial.pending(lang, job)))

    def test_nothing_is_pressed_when_one_thing_is_wrong(self):
        """付费、空画面、陌生字、服对不上、点头收回、半路认出别的服、韩服：按键数都是 0。"""
        def no_yes(who):
            return lambda: self.agreed.discard(who)

        def show(*boxes):
            return lambda: setattr(self, "screen", list(boxes))

        def has(**facts):
            return lambda: vars(self.task).update(facts)
        chosen = lambda lang: lambda: self.enterContext(patch.object(game_version, "chosen", return_value=lang))
        for (lang, job), row in ROW.items():
            other = JA if lang == TW else TW
            first = lambda text, lang=lang: (lambda: setattr(self, "screen", self.world(box(text, lang, COLUMN, ROW_AT), box(row, lang, COLUMN, ROW_AT + .04))))
            wrongs = {
                "屏上有要花钱的字": lambda: self.screen.append(box(BUY[lang], lang, .1, .4)),
                "价钱": lambda: self.screen.append(box("NT$ 150", lang, .4, .4)),
                "画面上一个字都没有": show(),
                "只认得这一行": show(box(row, lang, COLUMN, ROW_AT)),
                "第一行没见过": first("ヌルポ" if lang == JA else "奇怪的東西"),
                "第一行只是带着这个字": first("神秘的蛋糕" if job == EGG else "副本寶箱"),
                "第一行是开门": first("打開" if lang == TW else "開く"),
                "文件说是别的服": has(_server_proof=SURE(other), _screen_lang=lang),
                "文件说不准": has(_server_proof=Proof(lang, "猜的", False)),
                "文件没看成": has(_server_proof=None),
                "画面上看着是别的服": has(_screen_lang=other),
                "画面上还没认出来": has(_screen_lang=None),
                "半路改按别的服读": has(_game_lang=other, _screen_lang=other),
                "其实是韩服": has(_game_lang=KO, _server_proof=Proof(KO, "试的", True)),
                "还没认出是哪个服": has(_game_lang=None, _screen_lang=None, _server_proof=None),
                "没人试过的那一条收回了": no_yes(("new_server", f"{lang}:{job}")),
                "这一样收回了": no_yes(("first_r2", {EGG: "捡蛋", CHEST: "捡宝箱"}[job])),
                "风险勾去掉了": lambda: self.task.config.update({RISK: False}),
                "点了停止": has(_enabled=False),
            }
            if lang == JA:                      # 确凿的日服，票数像繁体的就是日文：照做，见下一条用例
                del wrongs["画面上看着是别的服"], wrongs["半路改按别的服读"]
            elif job == EGG:                    # 文件确凿是日服的，这一屏就是上面那一种
                del wrongs["文件说是别的服"]
            for name, spoil in wrongs.items():
                with self.subTest(lang=lang, job=job, name=name):
                    server_trial.STORE.unlink(missing_ok=True)
                    self.make(lang, job)
                    spoil()
                    try:
                        self.press()
                    except BackfillEnd as end:
                        self.assertIn("花钱", str(end))
                    self.assertEqual([], self.hand.sent)
                    self.assertEqual(1, server_trial.left(lang, job), "没按的不算试过")
            with self.subTest(lang=lang, job=job, name="他选的是别的服"):
                self.make(lang, job)
                chosen(other)()
                self.press()
                self.assertEqual([], self.hand.sent)
                self.doCleanups()
                self.setUp()

    def test_a_proven_japanese_client_with_traditional_votes_is_japanese(self):
        """日文里的汉字（報酬、強化）、名字是汉字的玩家都算繁体票。文件确凿是日服的，票数像繁体也当日文：捡蛋、宝箱照做。文件说不准的不这么认，一下都不按。"""
        for job in (EGG, CHEST):
            for more in (dict(_screen_lang=TW), dict(_screen_lang=TW, _game_lang=TW)):
                for proof, sent in ((SURE(JA), ["f"]), (Proof(JA, "猜的", False), []), (None, [])):
                    with self.subTest(job=job, sure=proof and proof.sure, **more):
                        server_trial.STORE.unlink(missing_ok=True)
                        self.make(JA, job, _server_proof=proof, **more)
                        self.press()
                        self.assertEqual(sent, self.hand.sent)

    def test_what_is_shut_stays_shut(self):
        self.enterContext(patch.dict(servers.CAN[JA], {EGG: servers.SHUT}))
        self.make(JA, EGG)
        self.eyes.take()
        self.assertEqual([], self.hand.sent)
        self.assertIn("还不能捡蛋", self.task.log_info.call_args.args[0])

    def test_other_ai_only_watches(self):
        """外面的 AI、作业没有写明在做哪件事：什么都对得上，也一下都不许按。先试的那一个做对过也一样。"""
        for trial in (None, True):
            self.make(TW, EGG)
            if trial:
                server_trial.begin(self.task, TW, EGG)
                self.task._trial = None
                server_trial.answer(TW, EGG, True)
            for op, args in (("key", {"key": "f"}), ("key", {"key": "esc"}), ("click", {"x": .5, "y": .5}), ("mouse", {"dx": 5}), ("down", {"key": "w"}), ("scroll", {"x": .5, "y": .5, "count": 1}),
                             ("drag", {"x1": .1, "y1": .1, "x2": .5, "y2": .5}), ("move", {"x": .5, "y": .5})):
                with self.subTest(op=op, trial=trial), self.task._lent_hands(), self.assertRaisesRegex(ValueError, "这一样软件还不会做"):
                    self.task._execute(op, dict(args), None)
        self.assertEqual([], self.hand.sent)

    def test_only_those_two_keys(self):
        self.make(TW, EGG)
        for op, args in (("key", {"key": "p"}), ("key", {"key": "g"}), ("click", {"x": .65, "y": ROW_AT}), ("down", {"key": "f"}), ("mouse", {"dx": 5})):
            with self.subTest(op=op), self.task._lent_hands(EGG, ("神秘的蛋？？",), (.65, ROW_AT)), self.assertRaises(ValueError):
                self.task._execute(op, dict(args), None)
        with self.task._lent_hands(EGG, ("神秘的蛋？？",), None), self.assertRaises(ValueError):          # 按 F 一定要说在哪
            self.task._execute("key", {"key": "f"}, None)
        self.assertEqual([], self.hand.sent)

    def test_the_row_changes_at_the_last_moment(self):
        """认整屏要半秒多，这中间第一行换了：不按，也不算试过。"""
        self.make(TW, EGG)
        shown, looks = self.screen, []

        def screen():
            looks.append(1)
            return shown if len(looks) < 3 else self.world(box("打開", TW, COLUMN, ROW_AT))
        self.world = lambda *more: shown[:3] + list(more)
        self.screen = screen
        self.eyes.take()
        self.assertEqual(([], 1), (self.hand.sent, server_trial.left(TW, EGG)))

    def test_not_written_down_is_not_pressed(self):
        self.make(TW, EGG)
        with patch.object(server_trial, "_write", side_effect=OSError("满了")):
            self.eyes.take()
        self.assertEqual([], self.hand.sent)

    def test_a_bush_in_front_is_not_the_one(self):
        """挡在前面的草采掉再捡，不算用掉了那一个。"""
        for lang, job in ROW:
            self.make(lang, job)
            self.screen = self.world(box(BUSH[lang], lang, COLUMN, ROW_AT), box(ROW[lang, job], lang, COLUMN, ROW_AT + .04))
            self.eyes.take() if job == EGG else self.eyes.press("f", lambda rows: rows[:1] == ["灌木"])
            self.assertEqual((["f"], 1), (self.hand.sent, server_trial.left(lang, job)))


class PaidTests(HandsCase):
    def test_paid_words_after_the_press_end_the_whole_run(self):
        """按完冒出要花钱的字：松手，整趟停，Esc 也不按。"""
        for (lang, job) in ROW:
            with self.subTest(lang=lang, job=job):
                server_trial.STORE.unlink(missing_ok=True)
                self.make(lang, job)
                self.hand.after = lambda key: self.screen.append(box(BUY[lang], lang, .5, .7))
                if job == EGG:
                    with self.assertRaises(BackfillEnd) as end:
                        self.press()
                    self.assertIn("花钱", str(end.exception))
                else:
                    self.assertEqual(chest_hands.PAID, self.press())           # _press 抛 Paid，_fetch 停整趟（test_chest_round）
                self.assertEqual(["f"], self.hand.sent)

    def test_paid_words_a_moment_later_too(self):
        self.make(TW, EGG)
        shown, since = self.screen, []

        def screen():
            if self.hand.sent:
                since.append(1)
            return shown + [box("購買", TW, .5, .7)] * (len(since) > 1)
        self.screen = screen
        with self.assertRaises(BackfillEnd):
            self.eyes.take()
        self.assertEqual(["f"], self.hand.sent)

    def test_a_box_that_costs_something_is_left_to_him(self):
        self.make(JA, CHEST)
        self.screen = [box("スタミナ20を消費", JA, .4, .5), box("キャンセル", JA, .4, .7)]
        with self.assertRaises(chest_hands.Spend) as spend:
            port = self.eyes
            port.mind, port.world, port.foes, port.press = Mock(), lambda: True, lambda: False, Mock(return_value=chest_hands.PRESSED)
            words = iter([[HUD[JA][0]], port.words()])
            port.words = lambda: next(words)
            chest_hands._press(port, chest_look, lambda rows: True)
        self.assertFalse(spend.exception.back)
        port.press.assert_called_once()

    def test_costs_in_their_own_words(self):
        for lang, words in ((TW, ("消耗 20", "原初之流 ×20", "花費 5")), (JA, ("スタミナ20を消費", "原初の潮 ×20", "原 初 の 潮"))):
            for text in words:
                self.assertTrue(chest_look.costs(["骑乘", text], lang), text)
            self.assertTrue(chest_look.costs([], lang), "一个字都没认出来，当要花东西")
            self.assertFalse(chest_look.costs([*HUD[lang], ROW.get((lang, CHEST))], lang))
        self.assertFalse(chest_look.costs([]))
        self.assertFalse(chest_look.costs(["スタミナ20を消費"]), "国服照旧")


class RewardTests(HandsCase):
    def test_esc_only_closes_what_was_given(self):
        for lang, job in ROW:
            self.make(lang, job)
            if job != EGG:
                continue
            self.task._world_hud = lambda frame: True
            self.screen = self.world(box(GOT[lang], lang, .47, .3), box({TW: "風屬性奇波蛋", JA: "風属性キボのタマゴ"}[lang], lang, .47, .5))
            self.assertIsNotNone(self.eyes.reward())
            self.screen += [box(name, lang, .1, .3) for name in {JA: ("ミニマップ", "フィールド"), TW: ()}[lang]]        # 真的画面上假名多得很；只有这几块的话，汉字比假名多，会先认成繁中，不按
            self.hand.after = lambda key: setattr(self, "screen", self.world())
            self.eyes.close()
            self.assertEqual(["esc"], self.hand.sent)
            self.assertIsNone(self.eyes.reward())
            self.eyes.close()
            self.assertEqual(["esc"], self.hand.sent, "已经没有了再按，会打开主菜单")

    def test_rows_nobody_knows_still_take_their_place(self):
        """日文的名字常常一个汉字都没有，国服那样只留带汉字的，第一行就丢了，F 会按在别的东西上。"""
        self.make(JA, CHEST)
        self.screen = self.world(box("F", JA, COLUMN, ROW_AT), box("ヌルポガッ", JA, COLUMN, ROW_AT + .01), box("宝箱", JA, COLUMN, ROW_AT + .05))
        self.assertEqual([self.eyes.UNREAD, "宝箱"], self.eyes.offers())
        self.assertEqual("other", chest_look.named(self.eyes.offers()))


class TrialTests(HandsCase):
    def test_once_then_he_says(self):
        self.make(TW, EGG)
        self.eyes.take()
        self.eyes.take()
        self.assertEqual(["f", "f"], self.hand.sent, "同一个上面没反应的，还许再按")
        self.assertIn("做完了，这一样先到这里，别的照做", server_trial.rest(self.task, EGG))
        self.assertEqual([True, False], [server_trial.over(self.task, job) for job in (EGG, CHEST)])
        self.eyes.take()
        self.assertEqual(2, len(self.hand.sent), "没答以前一下都不按")
        self.assertIn("还没说做对没有", server_trial.why(self.task, EGG))
        self.assertEqual(1, server_trial.left(TW, CHEST), "一样归一样")
        server_trial.answer(TW, EGG, True)
        self.assertIsNone(server_trial.left(TW, EGG))
        self.eyes.take()
        self.assertEqual((3, ""), (len(self.hand.sent), server_trial.rest(self.task, EGG)))

    def test_wrong_shuts_it_until_the_program_changes(self):
        self.make(TW, EGG)
        self.eyes.take()
        server_trial.answer(TW, EGG, False)
        self.task._trial = None
        self.assertEqual((0, True), (server_trial.left(TW, EGG), server_trial.wrong(TW, EGG)))
        self.assertIn("没做对", server_trial.why(self.task, EGG))
        self.eyes.take()
        self.assertEqual(1, len(self.hand.sent))
        with patch.object(server_trial, "_app", return_value="9.9.9"):
            self.assertEqual(1, server_trial.left(TW, EGG))

    def test_an_old_nod_does_not_count_after_an_update(self):
        """说过没做对、软件更新了；说过做对了、游戏换成没核对过的一版：以前点的头不算，先问再做。再点一次就从头试一个。"""
        for lang in (TW, JA):
            who = f"{lang}:{EGG}"
            for right, new in ((False, patch.object(server_trial, "_app", return_value="9.9.9")), (True, patch.object(game_version, "last_seen", return_value=2))):
                with self.subTest(lang=lang, right=right):
                    server_trial.STORE.unlink(missing_ok=True)
                    with patch.object(game_version, "last_seen", return_value=1):
                        self.make(lang, EGG)
                        self.press()
                        server_trial.answer(lang, EGG, right)
                        self.assertTrue(server_trial.agreed(lang, EGG))
                    self.make(lang, EGG)
                    with new, patch.object(consent, "agree", return_value=True) as agree:
                        self.assertIn("要你先点头", server_trial.why(self.task, EGG))
                        self.press()
                        self.assertEqual([], self.hand.sent)
                        with patch.object(server_trial, "_write", side_effect=OSError("满了")), patch.object(game_version, "server", return_value=lang):
                            self.assertFalse(actions.nod("new_server", who))
                            self.assertEqual(("new_server", who), actions.newcomer(EGG))
                            self.assertIn("换了新版本以后还没有人试过", actions.new_words(EGG))
                        self.assertTrue(actions.nod("new_server", who))
                        agree.assert_called_with("new_server", who)
                        self.assertEqual((1, ""), (server_trial.left(lang, EGG), server_trial.why(self.task, EGG)))

    def test_only_the_one_waiting_is_answered(self):
        """没试过的、答过的，再来一个回答都不写：不然没试过的服就不限个数了。"""
        server_trial.answer(TW, EGG, True)
        self.assertEqual(1, server_trial.left(TW, EGG))
        self.make(TW, EGG)
        self.press()
        server_trial.answer(TW, EGG, False)
        server_trial.answer(TW, EGG, True)
        self.assertTrue(server_trial.wrong(TW, EGG))

    def test_a_new_game_version_starts_over(self):
        seen = self.enterContext(patch.object(game_version, "last_seen", return_value=1))
        self.make(TW, EGG)
        self.eyes.take()
        server_trial.answer(TW, EGG, True)
        for version, left in ((1, None), (2, 1), (min(game_version.CHECKED[TW]), None), (None, None)):
            seen.return_value = version
            self.assertEqual(left, server_trial.left(TW, EGG), version)

    def test_a_broken_file_means_nobody_tried(self):
        for text in ("", "[]", "{", '{"zh-TW:egg": 3}'):
            server_trial.STORE.write_text(text, encoding="utf-8")
            self.assertEqual((1, None, 0), (server_trial.left(TW, EGG), server_trial.left(CN, EGG), server_trial.left(JA, "还没有的一样")))

    def test_three_in_a_row_with_nothing_pressed_stops(self):
        self.make(TW, CHEST)
        self.assertEqual(["", ""], [server_trial.rest(self.task, CHEST, True) for _ in range(2)], "今天本来就没有的不算")
        self.assertEqual(["", ""], [server_trial.rest(self.task, CHEST) for _ in range(2)])
        self.assertEqual("", server_trial.rest(self.task, EGG), "各数各的：蛋的头一处没弄成，不能算成连着第 3 处")
        said = server_trial.rest(self.task, CHEST)
        self.assertEqual("捡宝箱连着 3 处都没做成，先不捡宝箱了。捡宝箱一下都没按，不算试过，可以再来一次", said, "写明是哪一样：别的还在做")
        self.assertEqual([(True, False), (False, False)], [(server_trial.over(self.task, job), server_trial.tried(self.task, job)) for job in (CHEST, EGG)])
        self.assertEqual("", server_trial.asks(self.task), "一下都没按，没有要他看的")
        from src.ui.ui_state import classify
        self.task._trial_over = {EGG: True, CHEST: True}
        for line in (server_trial.asks(self.task), "繁中服先试的 1 个蛋做完了，这一样先到这里，别的照做。都做完了再请你看看做对了没有", said):
            self.assertEqual("other", classify(line), "不能被当成要人帮忙的哪一种")
        vars(self.task).update(_game_lang=CN, _server_proof=SURE(CN))
        self.assertEqual("", server_trial.rest(self.task, CHEST))

    def test_only_the_window_may_answer(self):
        import threading
        caught = []

        def ask():
            try:
                server_trial.answer(TW, EGG, True)
            except PermissionError as error:
                caught.append(error)
        line = threading.Thread(target=ask)
        line.start()
        line.join()
        self.assertEqual(1, len(caught))

    def test_a_round_stops_after_one(self):
        """三个巢都有蛋：头一个按过就停，成不成都一样；一直没按成的，三个以后停。"""
        nests = [Nest(n, "随机蛋巢", 1000. + 100 * n, 1000., 100., HAS) for n in range(1, 6)]
        doors = [NS(name="甲站", x=900., y=1000., region="xysg", category="transfer", sub="transfer")]
        for pressed, went in ((True, 1), (False, server_trial.MISSES)):
            server_trial.STORE.unlink(missing_ok=True)
            self.make(TW, EGG)
            flown = []

            def pick(port, nest, scale):
                if pressed:
                    port.take()
                raise egg_pick.Miss("按了 F，没看到「获得」" if pressed else "够不着", False)
            with patch.object(egg_sightings, "todo", lambda region: nests), patch.object(egg_pick, "pick", pick), patch.object(egg_pick, "closed", return_value=""), \
                    patch.object(KiboRouteTask, "_exact_ready", return_value=True), patch.object(_EggHands, "by_the_nest", return_value=False), patch("src.kibo.no_go.zones", return_value=()), \
                    patch.object(module, "_transfer_data", lambda *a: (NS(points=doors),) * 2):
                self.task._boss_points, self.task._mark_teleport_ground = lambda region: [], Mock()
                with self.assertRaises(BackfillEnd) as end:
                    self.task._egg_round("xysg", Mock(), lambda: NS(located=True, region="xysg", x=1000., y=1000., mounted=False),
                                         lambda region, point, label, direct: flown.append(point.x) or (True, "到了"))
            self.assertEqual(went, len(set(flown)))
            self.assertIn("先到这里" if pressed else "捡蛋连着 3 处都没做成，先不捡蛋了", str(end.exception))
            self.assertEqual(["f"] * pressed, self.hand.sent)

    def day(self, trips, fails=(), stops=None):
        """「每天刷新」的一趟照真的那一套走：哪几张图上有蛋、有箱子都当有 3 个。fails 里的那一样按完以后，账存不下来；stops 里的按完就该整趟停。返回 (去过哪几处, 为什么没捡完)。"""
        went = []

        def one(job, region):
            """到了一处：真的问许不许、真的按。做完了、一直没做成，就到这里。"""
            for n in range(3):
                if why := server_trial.why(self.task, job):
                    self.task._run_summary.stop(why)
                went.append((job, region))
                with self.task._lent_hands(job, (), None, True):
                    server_trial.begin(self.task, TW, job)
                    self.hand.sent.append("f")
                if job in fails:
                    raise OSError("硬盘满了")
                if job in (stops or {}):
                    self.task._run_summary.stop(stops[job])
                if stop := server_trial.rest(self.task, job):
                    return stop
            return ""

        def eggs(region, *_):
            if stop := one(EGG, region):
                raise BackfillEnd(stop)
        self.task._release_forward_hard = Mock()
        self.task._egg_round = eggs
        nav = NS(exact_source=lambda region: None)
        with patch.object(egg_sightings, "todo", lambda region: [1]), patch.object(chest_hands, "_round", lambda task, region, *_: one(CHEST, region)), \
                patch.object(chest_hands, "barred", return_value=""), patch.object(chest_hands, "count"), patch.object(chest_hands, "_special_mimic"), \
                patch.object(chest_hands, "KiboMarks", NS(shared=lambda: NS(marks=lambda: []))), patch("src.kibo.no_go.walled_off", return_value=False):
            self.task._mark_teleport_ground = Mock()
            return went, self.task._pick_trips(trips, nav, lambda: NS(located=True, region="xysg", x=1000., y=1000., mounted=False), None)

    TRIPS = [(CHEST, ("xysg",)), (EGG, ("xysg",)), (CHEST, ("fls",)), (EGG, ("fls",))]

    def test_one_trial_does_not_end_the_whole_trip(self):
        """玩家反馈（2026-12-30，繁中服）：蛋先试了一个就整趟停下，后面的宝箱没去。一样试完只停那一样；每样还是只按一下，换了图也不再试。"""
        for trips in (self.TRIPS, self.TRIPS[::-1]):
            server_trial.STORE.unlink(missing_ok=True)
            self.make(TW, EGG)
            went, why = self.day(trips)
            self.assertEqual([(kind, regions[0]) for kind, regions in trips[:2]], went)
            self.assertEqual((["f", "f"], ""), (self.hand.sent, why), "试完一个不是出了岔子")
            self.assertEqual([0, 0], [server_trial.left(TW, job) for job in (EGG, CHEST)])
            self.assertIsNone(self.task._run_summary.cancelled)
            self.assertIn("先试的 1 个", server_trial.asks(self.task))
            self.assertTrue(all(unit in server_trial.asks(self.task) for unit in ("1 个蛋", "1 个箱子")), server_trial.asks(self.task))

    def test_the_other_one_that_is_free_goes_all_the_way(self):
        """宝箱他说过做对了：蛋试完一个，宝箱两张图照捡，一个不少。"""
        self.make(TW, EGG)
        server_trial.begin(self.task, TW, CHEST)
        server_trial.answer(TW, CHEST, True)
        self.task._trial = None
        went, why = self.day(self.TRIPS)
        self.assertEqual([(CHEST, "xysg")] * 3 + [(EGG, "xysg")] + [(CHEST, "fls")] * 3, went)
        self.assertEqual("", why)
        self.assertEqual("繁中服先试的 1 个蛋做完了，请看看做对了没有。软件都忙完以后，到「每天刷新」说一声。", server_trial.asks(self.task))

    def test_trouble_after_the_press_is_still_the_one(self):
        """按过以后出了岔子、没走到收尾那一步：照样算试过了，换了图也绝不再按第二个。"""
        self.make(TW, EGG)
        went, why = self.day([(EGG, ("xysg",)), (CHEST, ("xysg",)), (EGG, ("fls",))], fails=(EGG,))
        self.assertEqual([(EGG, "xysg"), (CHEST, "xysg")], went)
        self.assertEqual((["f", "f"], "硬盘满了"), (self.hand.sent, why))
        self.assertIn("1 个蛋、1 个箱子", server_trial.asks(self.task))

    def test_the_last_line_says_which_one_never_worked(self):
        """蛋连着 3 处没弄成、宝箱照开：最后那句写明没成的是捡蛋，读起来不能像是宝箱没成。"""
        self.make(TW, CHEST)
        summary = RunSummary()
        summary.picking = "捡宝箱"
        summary.chests += [("xysg", NS(id=i, x=1., y=1.), "开了", "") for i in range(12)]
        summary.eggs += [("xysg", NS(id=i, x=1., y=1.), "", "飞不到") for i in range(3)]
        why = [server_trial.rest(self.task, EGG) for _ in range(3)][-1]
        self.task._trial_over[CHEST] = True
        line = summary.headline({"xysg": "新芽山谷"}, why) + server_trial.asks(self.task)
        self.assertTrue(line.startswith("没捡完（捡蛋连着 3 处都没做成，先不捡蛋了。捡蛋一下都没按，"), line)
        self.assertIn("开了 12 个", line)
        self.assertIn("先试的 1 个箱子做完了", line)

    def test_what_it_asks_is_true_in_the_middle_of_a_list_too(self):
        """挂机单子每做完一样都弹这一句，那时候「每天刷新」不问：写明要等软件忙完了再去。"""
        self.make(TW, EGG)
        self.task._trial_over = {EGG: True}
        self.assertIn("软件都忙完以后，到「每天刷新」说一声", server_trial.asks(self.task))

    def test_a_real_stop_right_after_the_press_ends_everything(self):
        """刚按过先试的那一个，冒出要花钱的字、发现了特殊奇波要停：整趟都停，别的一样都不做。"""
        for kind in (EGG, CHEST):
            for why in ("画面上有要花钱的字", FOUND):
                with self.subTest(kind=kind, why=why):
                    server_trial.STORE.unlink(missing_ok=True)
                    self.make(TW, EGG)
                    trips = self.TRIPS if kind == CHEST else self.TRIPS[1:]
                    self.assertEqual(([(kind, "xysg")], why), self.day(trips, stops={kind: why}))
                    self.assertEqual(["f"], self.hand.sent)
                    self.assertIn("先试的 1 个", server_trial.asks(self.task), "按过了，做对了没有照样请他看")

    def test_only_eggs_ends_as_done(self):
        """专门去捡蛋的那种趟：试完一个就到头了，不当成没捡完；一直没做成的照样写为什么。"""
        self.make(TW, EGG)
        with patch.object(egg_sightings, "todo", lambda region: [1]), patch("src.kibo.no_go.walled_off", return_value=False):
            self.task._mark_teleport_ground = Mock()

            def one(*_):
                raise BackfillEnd(server_trial.rest(self.task, EGG))
            self.task._egg_round = one
            trip = lambda: self.task._egg_trip(["xysg"], None, lambda: NS(located=True, region="xysg", x=1., y=1., mounted=False), None)
            server_trial.begin(self.task, TW, EGG)
            self.assertEqual("", trip())
            self.task._trial_over, self.task._trial_missed = {}, {EGG: 2}
            self.assertIn("一下都没按", trip())


class PeaceTests(HandsCase):
    """外服先试的时候不还手，国服点过的头也不算。"""

    def test_never_hits_back(self):
        self.make(TW, EGG)
        self.assertFalse(clear_hands.allowed(self.task))
        clear_hands.ready(self.task, Mock(), None, "xysg")
        self.assertNotIn("_clearer", vars(self.task))
        self.task._game_lang = CN
        for lang, proof, may in ((CN, SURE(CN), True), (CN, None, True), (None, None, True), (None, GUESS(TW), False), (CN, GUESS(TW), False), (CN, SURE(JA), False)):
            vars(self.task).update(_game_lang=lang, _server_proof=proof)
            self.assertEqual(may, clear_hands.allowed(self.task), (lang, proof))

    def test_beset_or_unsure_leaves_it(self):
        for lang, job in ROW:
            for bitten, stays in ((True, False), (None, False), (False, True)):
                with self.subTest(lang=lang, job=job, bitten=bitten):
                    self.make(lang, job)
                    self.eyes.beset = lambda: bitten
                    if stays:
                        self.assertFalse(self.eyes.clear())
                        continue
                    with self.assertRaises(clear_hands.Beset) as why:
                        self.eyes.clear()
                    self.assertFalse(why.exception.again)
                    self.assertTrue(self.task._backfill_relocate, "下一处先传送走")
                    self.assertEqual([], self.hand.sent)

    def test_a_mimic_is_left_alone_and_nothing_is_caught_on_the_way(self):
        self.agreed |= {module.CATCHING}
        self.make(JA, CHEST)
        self.task.config[module.ON_MIMIC], self.task._chest_cards = "特殊的就抓", "凭证"
        with patch.object(chest_book, "CATCH_RARE", True), patch.object(module.catch_skips, "READY", True):
            self.assertEqual("leave", chest_hands.mimic(self.task))
            self.task._game_lang = CN
            self.assertEqual("leave", chest_hands.mimic(self.task), "画面认岔成国服，文件说是日服")
            self.task._server_proof = SURE(CN)
            self.assertEqual("catch", chest_hands.mimic(self.task))
        self.task.config |= {"路线来源": module.FULL_MAP, "发现后": "记录并去抓"}
        with patch.object(module.catch_skips, "READY", True):
            self.assertTrue(KiboRouteTask._wants_catch(self.task))
            self.task._game_lang = JA
            self.assertFalse(KiboRouteTask._wants_catch(self.task))

    def test_bosses_are_given_more_room(self):
        self.make(TW, EGG)
        self.assertEqual(boss_territory.ABROAD_M, KiboRouteTask._boss_room(self.task))
        self.task._game_lang, self.task._server_proof = CN, SURE(CN)
        self.assertEqual(boss_territory.DEFAULT_M, KiboRouteTask._boss_room(self.task))
        self.assertGreater(boss_territory.ABROAD_M, boss_territory.DEFAULT_M)
        for lang, text in ((TW, "已進入鐵鬃霸主的領地"), (JA, "鉄鬃の覇者の縄張り")):
            self.assertIsNotNone(boss_territory.prompt_name([canonical(text, lang)]), text)


class MapTests(HandsCase):
    """跑图：两个服都开着，点地图以前也要看清。"""

    def test_the_teleport_button(self):
        """认不出的和国服一样照点，记下读到的原字、存一张图（2026-12-30 日服玩家：认不出就不点，两趟一段都没飞成）；写着追踪的、要花钱的照旧不点。"""
        for lang, go, track in ((TW, "傳送", ("追蹤", "追蹤中", "追踪")), (JA, "ワープ", ("追跡", "追跡解除", "◎追跡"))):
            self.make(lang, RUN)
            self.task._feedback, self.task.log_info = Mock(), Mock()
            for text, unlit in ((go, False), *((one, True) for one in track)):
                self.screen = [box(text, lang, .83, .926)]
                self.assertIs(unlit, KiboRouteTask._not_lit(self.task, self.task.next_frame()), text)
            self.task._feedback.assert_not_called()
            for shown in ([], [box("ヌルポ", lang, .83, .926)], [box("F" + go, lang, .83, .926)]):
                self.screen = shown
                self.assertIs(False, KiboRouteTask._not_lit(self.task, self.task.next_frame()))
                self.assertIn("".join(one.raw_name for one in shown), self.task.log_info.call_args.args[0])
            self.assertEqual({"teleport_button"}, {one.args[0] for one in self.task._feedback.call_args_list})
            for text in ("購買", "¥120", "120円"):
                self.screen = [box(text, lang, .83, .926)]
                with self.assertRaisesRegex(RuntimeError, "没有点"):
                    KiboRouteTask._not_lit(self.task, self.task.next_frame())

    def test_a_second_bigger_look(self):
        self.make(JA, RUN)
        reads = iter([[], [box("ワープ", JA, .4, .5)]])
        sizes = []
        self.task.ocr = lambda *part, frame=None: sizes.append(frame.shape[:2]) or next(reads)
        self.assertFalse(KiboRouteTask._not_lit(self.task, self.task.next_frame()))
        self.assertLess(sizes[1][0], sizes[0][0])

    def test_home_button_works_as_before(self):
        self.make(CN, RUN)
        self.task._words = lambda *a, **k: ""
        self.assertFalse(KiboRouteTask._not_lit(self.task, self.task.next_frame()), "国服没认出来照旧点")

    def test_the_map_is_not_touched_while_money_is_on_it(self):
        for lang in (TW, JA):
            self.make(lang, RUN)
            KiboRouteTask._guard_foreign_map_input(self.task)
            for screen in ([], self.world(box(BUY[lang], lang, .1, .4))):
                self.screen = screen
                with self.assertRaises(LaunchPaused):
                    KiboRouteTask._guard_foreign_map_input(self.task)
        self.make(CN, RUN)
        self.screen = []
        KiboRouteTask._guard_foreign_map_input(self.task)
        self.task._game_lang = None
        self.task._server_proof = None
        KiboRouteTask._guard_foreign_map_input(self.task)
        self.task._server_proof = SURE(TW)
        with self.assertRaises(LaunchPaused):
            KiboRouteTask._guard_foreign_map_input(self.task)


GUESS = lambda lang: Proof(lang, "猜的", False)


class FileFirstTests(HandsCase):
    """软件按国服走、游戏文件却说是外服的：他选了国服，或者头几块字两边写法一样。文件不确凿也一样，只许更紧。"""

    def as_home(self, proof, lang=TW, job=EGG, **more):
        self.enterContext(patch.object(game_version, "chosen", return_value=CN))
        self.make(lang, job, **dict(_game_lang=CN, _screen_lang=CN, _server_proof=proof) | more)

    def test_nothing_but_running(self):
        for proof in (SURE(TW), GUESS(TW), SURE(JA), SURE(KO)):
            for chosen in (CN, "")[:1 + (proof not in (SURE(TW), SURE(JA)))]:           # 没选过、文件又确凿的，不会按国服读
                with self.subTest(proof=proof, chosen=chosen), patch.object(game_version, "chosen", return_value=chosen):
                    self.make(TW, EGG, _game_lang=CN, _screen_lang=CN, _server_proof=proof)
                    self.assertTrue(all(server_trial.why(self.task, job) for job in (EGG, CHEST, HUNT)))
                    self.assertTrue(self.task._may_act())
                    self.eyes.take()
                    with self.task._lent_hands(), self.assertRaises(ValueError):
                        self.task._execute("key", {"key": "f"}, None)
                    self.assertEqual([], self.hand.sent)

    def test_the_map_is_checked_by_the_file_too(self):
        for proof in (SURE(TW), GUESS(TW)):
            self.as_home(proof)
            self.screen = self.world(box("購買", TW, .5, .5))
            self.task._refresh_guard = lambda **_: False
            with patch.object(KiboRouteTask, "_uncovered", lambda *a, **k: False), patch.object(module, "_check_route_active", lambda task: None):
                for name, spot in (("click", (.5, .5)), ("swipe_relative", (.5, .5, .4, .5))):
                    with self.assertRaises(LaunchPaused):
                        getattr(self.task, name)(*spot)
            self.assertEqual([], self.hand.sent)
            self.screen = [box("購買", TW, .83, .926)]
            with self.assertRaisesRegex(RuntimeError, "没有点"):
                KiboRouteTask._not_lit(self.task, self.task.next_frame())
            self.screen = [box("傳送", TW, .83, .926)]
            self.assertFalse(KiboRouteTask._not_lit(self.task, self.task.next_frame()))
            self.assertFalse(KiboRouteTask._wants_catch(self.task))

    def test_a_task_that_only_mentions_buying_is_fine(self):
        """认准了是大世界，左边任务里写着购买：照点。认不准的停。"""
        for lang, text in ((TW, "前往雜貨店購買種子"), (JA, "お店で種を購入する")):
            self.make(lang, RUN)
            self.screen.append(box(text, lang, .05, .4))
            for known in (True, False):
                self.task._known = lambda boxes, frame: known
                if known:
                    KiboRouteTask._guard_foreign_map_input(self.task)
                else:
                    with self.assertRaises(LaunchPaused):
                        KiboRouteTask._guard_foreign_map_input(self.task)

    def test_the_title_is_not_clicked_for_him(self):
        for proof, clicks in ((GUESS(TW), False), (SURE(JA), False), (SURE(CN), True), (None, True)):
            self.make(TW, RUN, _game_lang=None, _screen_lang=None, _server_proof=proof)
            shown = [NS(raw_name=text, name=text, x=x, y=900., width=160, height=36, confidence=.95) for text, x in (("开始旅程", 880.), ("适龄提示", 30.))]
            self.assertEqual(clicks, KiboRouteTask._title_entry(self.task, self.task.next_frame(), shown)[0] is not None, proof)


    def test_home_by_the_file_is_not_doubted_for_one_misread_block(self):
        """文件说是国服，标题页只读到一块、还读成了繁体：照样替他点，和后台桌面那条路一样。文件没看成的照旧不点。"""
        for proof, clicks in ((SURE(CN), True), (GUESS(CN), True), (None, False)):
            self.make(TW, RUN, _game_lang=None, _screen_lang=None, _server_proof=proof)
            shown = [NS(raw_name="開始旅程", name="开始旅程", x=880., y=900., width=160, height=36, confidence=.95)]
            self.assertEqual(clicks, KiboRouteTask._title_entry(self.task, self.task.next_frame(), shown)[0] is not None, proof)


class ChosenTests(HandsCase):
    """他在设置里选的服，和开着的游戏不是一个。"""

    def test_he_is_told_and_nothing_is_flown(self):
        for chosen, proof, stops, says in ((CN, SURE(JA), True, "开着的游戏是日服.*改选日服.*再点开始"), (TW, SURE(JA), True, "你选的是繁中服"), (JA, SURE(CN), False, "改选国服。"),
                                           (CN, GUESS(TW), False, ""), (CN, SURE(CN), False, ""), (CN, None, False, ""), (JA, SURE(JA), False, ""), ("", SURE(JA), False, ""), (CN, SURE(KO), False, "")):
            with self.subTest(chosen=chosen, proof=proof), patch.object(game_version, "chosen", return_value=chosen):
                self.make(TW, RUN, _server_proof=proof)
                self.assertEqual(stops, KiboRouteTask._wrong_server(self.task))
                told = [call.args[0] for call in self.task.log_info.call_args_list]
                self.assertEqual((bool(says), stops), (bool(told), self.task.info_set.called))
                if says:
                    self.assertRegex(told[0], says)

    def test_the_run_ends_there(self):
        """真的开跑那条路：自己的桌面上，不去点标题页；后台的，助手都不叫。"""
        self.agreed.add(("first_r2", "打群落"))
        for back in (False, True):
            with self.subTest(back=back), patch.object(game_version, "chosen", return_value=CN), patch("src.kibo.map_service.uses_child_session", return_value=back), \
                    patch.object(module, "own_running", return_value=SURE(JA)), patch.object(module, "korean_here", return_value=""), patch.object(ai, "_met"):
                self.make(TW, RUN, _child=None, _game_lang=None, _screen_lang=None, _server_proof=None)
                for name in ("_migrate_defaults", "_default_route_source", "_start_child", "_leave_title", "_tested_screen", "_fresh_look", "_sheet_stop"):
                    setattr(self.task, name, Mock())
                self.task._restore_game = lambda: ai.know_server(self.task, SURE(JA))
                with patch.object(KiboRouteTask, "_tested_screen"), patch.object(KiboRouteTask, "_fresh_look"), patch.object(KiboRouteTask, "_sheet_stop") as sheet, patch.object(KiboRouteTask, "_leave_title") as title:
                    self.task._run_route()
                self.assertIn("改选日服", self.task.log_info.call_args.args[0])
                self.assertEqual([False] * 3, [one.called for one in (sheet, title, self.task._start_child)])

    def test_digits_by_the_file(self):
        """他选了国服、开着的确凿是日服：数字照日服的样板读，速度也是。文件是猜的照他选的。"""
        for proof, book, blind in ((SURE(JA), JA, False), (GUESS(TW), CN, False), (None, CN, False)):
            with self.subTest(proof=proof), patch.object(game_version, "chosen", return_value=CN), patch.object(ai, "_met"), patch("ok.BaseTask.fix_texts", lambda task, boxes: boxes):
                ai.use_digits(None)
                self.make(TW, RUN, _game_lang=None, _screen_lang=None, _server_proof=None)
                ai.know_server(self.task, proof)
                self.task.fix_texts([box("ジャンプ", JA, .8, .6)])
                self.assertEqual((CN, book, blind), (self.task._game_lang, screen_marker._set[0], speed_gauge.blind()))


class ChannelTests(HandsCase):
    """AI 通道：开着的是哪个服先问文件，隔几秒再问，换了服就从头认。"""

    def channel(self, proof, **more):
        self.make(TW, EGG, _game_lang=None, _screen_lang=None, _server_proof=None, _server_asked=float("-inf"), **more)
        vars(self.task).pop("_server_votes")
        self.here = self.enterContext(patch("src.kibo.game_launcher.here", return_value=proof))
        self.met = self.enterContext(patch.object(ai, "_met"))

    def act(self):
        with self.task._lent_hands():
            return self.task._execute("click", {"x": .5, "y": .5}, None)

    def test_a_korean_client_is_never_touched(self):
        self.enterContext(patch.object(game_version, "chosen", return_value=CN))
        self.channel(SURE(KO))
        self.screen = [box("구매", KO, .5, .5), box("충전", KO, .5, .6), box("公告", CN, .4, .7)]
        with self.assertRaises(ValueError):
            self.act()
        self.assertEqual([], self.hand.sent)

    def test_home_is_asked_now_and_then_and_still_works(self):
        self.channel(SURE(CN))
        self.screen = [box(text, CN, .8, y) for text, y in (("骑乘", .6), ("编队", .7), ("召出奇波", .8))]
        clock = self.enterContext(patch.object(ai.time, "monotonic", side_effect=lambda: self.now))
        self.now = 100.
        self.act()
        self.act()
        self.assertEqual((["click"] * 2, 1), (self.hand.sent, self.here.call_count))
        self.now += ai.ASK_S
        self.act()
        self.assertEqual(2, self.here.call_count)

    def test_another_server_starts_over(self):
        for proof in (SURE(TW), GUESS(TW)):
            with self.subTest(proof=proof):
                task = NS(_server_proof=SURE(CN), _game_lang=CN, _screen_lang=CN, _server_votes={f"开始冒险{n}": CN for n in range(900)})
                with patch.object(ai, "_met"):
                    ai.know_server(task, proof)
                self.assertEqual({}, vars(task).get("_server_votes") or {})
                self.assertNotEqual(CN, task._game_lang)
        task = NS(_server_proof=SURE(CN), _game_lang=CN, _screen_lang=CN, _server_votes={"开始": CN})
        ai.know_server(task, GUESS(CN))
        self.assertEqual((CN, 1), (task._game_lang, len(task._server_votes)), "还是国服的，不从头认")

    def test_coming_back_home_is_written_down_again(self):
        """国服换到台服、又换回国服：不再记一次，软件会一直当他玩的是台服。"""
        self.channel(SURE(CN), _met_home=False)
        self.enterContext(patch("ok.BaseTask.fix_texts", lambda task, boxes: boxes))
        words = lambda: self.task.fix_texts([box(text, CN, .8, y) for text, y in (("骑乘", .6), ("编队", .7), ("召出奇波", .8))])
        for proof in (SURE(CN), SURE(TW), SURE(CN)):
            ai.know_server(self.task, proof)
            if proof.lang == CN:
                words()
        self.assertEqual([CN, TW, CN], [call.args[0] for call in self.met.call_args_list])

    def test_the_channel_asks_when_it_opens(self):
        from src.tasks.AIControlTask import AIControlTask
        task = AIControlTask.__new__(AIControlTask)
        vars(task).update(config={ai.IDLE: 5, RISK: True}, log_info=Mock(), ai_open=Mock(side_effect=InterruptedError), ai_close=Mock(), _enabled=True, exit_is_set=lambda: False)
        with patch("src.kibo.map_service.uses_child_session", return_value=False), patch("src.kibo.game_launcher.here", return_value=SURE(KO)), patch.object(task, "_yield_control", return_value=False), self.assertRaises(InterruptedError):
            task._serve_channel()
        self.assertEqual(KO, task._game_lang)

    def test_a_game_opened_later_is_noticed_without_a_command(self):
        from src.tasks.AIControlTask import AIControlTask
        task, now = AIControlTask.__new__(AIControlTask), [100.]

        def serve():
            now[0] += 2 * ai.ASK_S
            if task._server_proof is None:
                return None
            self.assertEqual(JA, screen_marker._set[0], "换成日服自己的样板了")
            return "stop"
        vars(task).update(config={ai.IDLE: 5, RISK: True}, log_info=Mock(), ai_open=Mock(), ai_close=Mock(), ai_serve=serve, _do_errand=lambda: False, held=set(), _ai_last=100., _ai_child=None, _enabled=True, exit_is_set=lambda: False)
        with patch("src.kibo.map_service.uses_child_session", return_value=False), patch("src.kibo.game_launcher.here", side_effect=[None, SURE(JA)]) as here, patch.object(task, "_yield_control", return_value=False), \
                patch.object(ai, "_met"), patch.object(ai.kicked, "pending", return_value=None), patch.object(ai.kicked, "why", return_value=""), patch.object(ai.time, "monotonic", side_effect=lambda: now[0]):
            task._serve_channel()
        self.assertEqual((2, JA), (here.call_count, task._game_lang))


class AfterPressTests(HandsCase):
    """键发出去以后出的错，都当按过了。"""

    def test_no_picture_after_the_press_is_not_not_pressed(self):
        for lang in (TW, JA):
            with self.subTest(lang=lang):
                server_trial.STORE.unlink(missing_ok=True)
                self.make(lang, CHEST)
                good, lost = self.task.next_frame, []
                self.task._frame = lambda: ai.AIControlMixin._frame(self.task)
                self.task.next_frame = lambda *a: None if self.hand.sent and not lost.append(1) and len(lost) == 1 else good()
                self.assertEqual(chest_hands.UNREAD, self.press())
                self.assertEqual(["f"], self.hand.sent)

    def test_a_box_that_costs_is_seen_even_then(self):
        self.make(TW, CHEST)
        good, lost, port = self.task.next_frame, [], self.eyes
        self.task._frame = lambda: ai.AIControlMixin._frame(self.task)
        self.task.next_frame = lambda *a: None if self.hand.sent and not lost.append(1) and len(lost) == 1 else good()
        self.hand.after = lambda key: self.screen.append(box("消耗 20", TW, .4, .4))
        port.mind, port.world, port.foes, port.bitten, port.loot, port.sleep = Mock(), lambda: True, lambda: False, lambda: False, lambda: (), lambda s: None
        with self.assertRaises(chest_hands.Spend):
            chest_hands._press(port, chest_look, lambda rows: chest_look.named(rows) == "box", [])
        self.assertEqual((["f"], True), (self.hand.sent, port.tapped))

    def test_an_error_on_the_way_out_uses_the_one_up(self):
        self.make(TW, EGG)
        steps = [ValueError("发出去以后出错"), {"late": True}]

        def out(op, args):
            step = steps.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        self.task._input = out
        self.eyes.take()
        self.assertEqual(0, server_trial.left(TW, EGG))
        self.eyes.take()
        self.assertEqual(0, server_trial.left(TW, EGG), "头一下发出去过，第二下没发也不还")

    def test_surely_not_sent_gives_it_back(self):
        from src.kibo.camera_agent import ChildInputAway
        self.make(TW, EGG)
        self.task._input = Mock(side_effect=ChildInputAway("不在最前面"))
        with self.assertRaises(ChildInputAway):
            self.eyes.take()
        self.assertEqual(1, server_trial.left(TW, EGG))
        self.make(TW, EGG)
        self.task._input = Mock(return_value={"late": True})
        self.eyes.take()
        self.assertEqual((1, 1), (self.task._input.call_count, server_trial.left(TW, EGG)), "隔得太久没发的，也还回来")
        self.make(TW, EGG)
        self.task._check_owner = Mock(side_effect=ValueError("停了"))
        self.eyes.take()
        self.assertEqual(([], 1), (self.hand.sent, server_trial.left(TW, EGG)), "临按以前停的，一下都没发")

    def test_the_first_row_has_its_own_place(self):
        """第一行和按键的图标读成了一块、只读出个标点：第二行不能当成第一行。最后那一眼也查。"""
        for lang, job in ROW:
            for text, x in (("F打開", .575), ("？", COLUMN), ("...", COLUMN), ("7", COLUMN)):
                with self.subTest(lang=lang, job=job, text=text):
                    self.make(lang, job)
                    self.screen = self.world(box(text, lang, x, ROW_AT), box(ROW[lang, job], lang, COLUMN, ROW_AT + .051))
                    self.press()
                    self.assertEqual([], self.hand.sent)
        self.make(TW, EGG)
        shown, looks = self.screen, []

        def screen():
            looks.append(1)
            return shown if len(looks) < 3 else shown[:3] + [box(ROW[TW, EGG], TW, COLUMN, ROW_AT + .051)]
        self.screen = screen
        self.eyes.take()
        self.assertEqual([], self.hand.sent)

    def test_paused_after_the_press_does_not_fly_there_again(self):
        """先试的那个箱子按过了，他按了暂停又继续：不再飞第二回，停下来问他。"""
        from src.kibo.channel import work
        for pressed, times in ((True, 1), (False, 2)):
            server_trial.STORE.unlink(missing_ok=True)
            self.make(TW, CHEST)
            task, flown = self.task, []

            def visit(*_a):
                if len(flown) == 1:
                    if pressed:
                        task._trial = TW, CHEST, False
                    raise work.Halted(chest_hands.PAUSED)
                return chest_hands.NONE
            vars(task).update(_chest_short={}, _chest_seen=set(), _chest_enough=set(), _chest_good={}, _backfill_blocked=[], _mark_teleport_ground=Mock())
            spot = NS(id=7, x=1., y=1., height=1., kind="box", group=1, side=None)
            nav = NS(exact_stood=None)
            with patch.object(chest_hands, "visit", visit), patch.object(chest_hands, "_land", return_value=NS(ground=None, shut=(), bosses=(), near=())), patch.object(chest_hands, "_calm"), \
                    patch.object(chest_hands, "_roof", return_value=9.), patch.object(chest_hands, "_open_sky", return_value=()), patch.object(chest_hands.chest_pick, "beside", return_value=()), \
                    patch.object(chest_hands.chest_pick, "ways", return_value=()), patch.object(chest_hands, "_wait"), patch.object(chest_hands, "_write"), patch.object(chest_hands.chest_book, "note"):
                got = chest_hands._fetch(task, "xysg", spot, "第 1/1 处", True, nav, lambda: NS(located=True, region="xysg", x=0., y=0., mounted=False), lambda *a: flown.append(1) or (True, ""))
            self.assertEqual((times, chest_hands.UNSURE if pressed else chest_hands.NONE), (len(flown), got))


class RestDigitsTests(HandsCase):
    """没有任务在跑，地图、「帮我盯着」也在读离多远：照开着的游戏，游戏没开照上回玩的，不拿国服的样板猜。"""

    def test_by_the_open_game_then_by_the_last_one(self):
        for proof, last, book in ((SURE(JA), None, JA), (None, JA, JA), (SURE(CN), JA, CN), (SURE(TW), JA, CN), (SURE(KO), None, None), (None, None, CN), (None, CN, CN)):          # 繁中服的米数和国服是同样的字
            with self.subTest(proof=proof, last=last), patch("src.kibo.game_launcher.here", return_value=proof), patch.object(game_version, "server", return_value=last), \
                    patch("ok.og", NS(executor=NS(current_task=None))):
                ai.use_digits(None)
                ai.rest_digits()
                self.assertEqual(book, screen_marker._set and screen_marker._set[0])

    def test_a_running_task_is_left_alone(self):
        ai.use_digits(JA)
        with patch("src.kibo.game_launcher.here", return_value=SURE(CN)), patch("ok.og", NS(executor=NS(current_task=object()))):
            ai.rest_digits()
        self.assertEqual(JA, screen_marker._set[0])

    def test_a_finished_run_goes_back_to_the_last_server(self):
        from src.tasks.AIControlTask import AIControlTask
        task = AIControlTask.__new__(AIControlTask)
        vars(task).update(config={ai.IDLE: 5}, log_info=Mock(), ai_close=Mock())
        with patch.object(game_version, "server", return_value=JA), patch("src.kibo.map_service.uses_child_session", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            task._serve_channel()
        self.assertEqual(JA, screen_marker._set[0])


class StartTests(HandsCase):
    def test_the_file_is_heard_before_the_picture(self):
        """确凿是外服的，一个字都没认以前就照它读字、换数字样板、记下来。国服的不提前。"""
        for proof, lang, blind in ((SURE(JA), JA, False), (SURE(TW), TW, False), (Proof(TW, "猜的", False), None, False), (SURE(CN), None, False), (None, None, False)):
            with self.subTest(proof=proof):
                ai.use_digits(None)
                task = NS(_game_lang=None)
                with patch.object(ai, "_met") as met:
                    ai.know_server(task, proof)
                self.assertEqual((lang, blind), (task._game_lang, speed_gauge.blind()))
                self.assertEqual([lang] if lang else [], [call.args[0] for call in met.call_args_list])
        task = NS(_game_lang=None)
        with patch.object(ai, "_met"):
            ai.know_server(task, Proof(KO, "试的", True))
        self.assertEqual(KO, task._game_lang)

    def test_digits_go_back_home(self):
        ai.use_digits(JA)
        self.assertEqual((JA, JA), (nest_gauge._set[0], screen_marker._set[0]))
        ai.use_digits(None)
        self.assertEqual((CN, CN), (nest_gauge._set[0], screen_marker._set[0]))
        self.assertFalse(speed_gauge.blind())

    def test_home_is_never_asked(self):
        """国服：没点过「没人试过」、没有记录、文件没看成，都照旧能按。"""
        for proof in (None, SURE(CN), Proof(CN, "猜的", False)):
            task = NS(_game_lang=CN, _screen_lang=CN, _server_proof=proof)
            self.assertEqual(["", ""], [KiboRouteTask._may_act(NS(**vars(task))), server_trial.why(task, EGG)])
        self.assertTrue(KiboRouteTask._may_act(NS(_game_lang=CN, _server_proof=SURE(JA))), "他选了国服，文件确凿是日服")

    def test_first_trip_after_a_run_is_not_a_trial(self):
        """「跑完顺便捡蛋」不替他头一个试；他说做对过才接着捡。"""
        self.make(TW, EGG)
        self.task.config[module.EGGS_AFTER], self.task._count_eggs = True, Mock()
        self.task._pick_trips = Mock(return_value="")
        nav = NS(floor_follow=True)
        with patch.object(egg_sightings, "todo", lambda region: [1]), patch.object(KiboRouteTask, "_leave_replay_for_backfill"):
            self.task._picks_after(["xysg"], nav, None, None)
            self.task._pick_trips.assert_not_called()
            self.assertIn("试过一个", self.task.log_info.call_args.args[0])
            self.eyes.take()
            server_trial.answer(TW, EGG, True)
            self.task._recorder.folder = self.root
            self.task._picks_after(["xysg"], nav, None, None)
            self.task._pick_trips.assert_called_once()


class BlindSpeedTests(unittest.TestCase):
    """没有样板的服，速度数字读不出：两类坐骑都用真的导航飞一遍，不撞、不卡、不傻等。"""

    def test_flies_the_whole_way_without_the_number(self):
        from src.kibo.route import Waypoint
        from tests.test_exact_follow import Flight
        import math
        hills = lambda x, z: 100 + 40 * math.exp(-((x + 60) / 25) ** 2) + 40 * math.exp(-((x - 70) / 25) ** 2)
        line = (-180, 0), (-60, 0), (60, 0), (180, 0), (180, 80), (60, 80), (-60, 80), (-180, 80)
        for kind in (HANG, FIXED):
            for seed in (1, 2):
                with self.subTest(kind=kind, seed=seed):
                    sees, gone = (Flight(make(height=hills), *line, kind=kind, seed=seed, blank=blank) for blank in (.08, 1.))
                    self.assertTrue(gone.result["done"])
                    self.assertEqual(([], []), (gone.result["hits"], gone.result["stuck"]))
                    self.assertLess(gone.result["seconds"], 1.3 * sees.result["seconds"])
                    self.assertLess(max(gap for gap, _ in gone.result["gaps"]), module.BLIND_SPEED_M + 5, "高度多算了这么多，靠多飞高的那 15 米兜着")
                    self.assertIsNone(gone.world.rates.level)

    def test_flies_higher_and_forgets_the_last_mount(self):
        asked = []

        def ground(region, clearance):
            asked.append(clearance)
            return NS(clearance=clearance, data=NS(version="1"))
        task = KiboRouteTask.__new__(KiboRouteTask)
        vars(task).update(_game_lang=JA, config={}, log_info=Mock())
        self.addCleanup(ai.use_digits, None)
        with patch("src.kibo.exact_ground.ground_for", ground), patch.object(game_version, "ground", return_value="same"):
            ai.use_digits(KO)
            self.assertEqual((30. + module.BLIND_SPEED_M, ""), (task._ground_by_age("xysg", 30.)[0].clearance, task._ground_by_age("xysg", 30.)[1]))
            for lang in (TW, JA):                               # 日服的样板拿真画面核过了（2026-12-27）
                ai.use_digits(lang)
                self.assertEqual(30., task._ground_by_age("xysg", 30.)[0].clearance, "核对过的那一版，照他设的飞")
        with patch("src.kibo.exact_ground.ground_for", ground), patch.object(game_version, "ground", return_value="unknown"):
            self.assertEqual((module.ROUGH_CLEARANCE_M, "abroad"), (task._ground_by_age("xysg", 10.)[0].clearance, task._ground_by_age("xysg", 10.)[1]))
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        store = folder / "flight_rates.json"
        store.write_text('{"last": ["%s", 5.5]}' % FIXED, encoding="utf-8")
        with patch.object(module, "FLIGHT_RATES_FILE", store), patch.object(KiboRouteTask, "_open_flight_keys", return_value=None):
            for lang, kind in ((None, FIXED), (KO, None), (JA, FIXED), (None, FIXED)):
                ai.use_digits(lang)
                task._attach_exact(NS(flight=1, exact_during=None, exact_froze=None, exact_roof_near=None), 30.)
                self.assertEqual(kind, task._flight_rates.kind)

    def test_pressing_down_still_ends_without_the_number(self):
        """点地、降落：读数一直没有，画面停住了照样松手；画面也看不出来的，按到时限为止。"""
        from src.kibo.flight_rates import FlightRates, HoldWatch
        watch = HoldWatch(FlightRates(), -1, False)
        ended = next(k * .1 for k in range(1, 60) if watch.sample(None, k * .1, max(0., k * .1 - 1.5), True))
        self.assertLess(ended, 2.)
        self.assertTrue(watch.finish(ended).blocked)
        watch = HoldWatch(FlightRates(), -1, False)
        self.assertFalse(any(watch.sample(None, k * .1, None, False) for k in range(1, 60)))


if __name__ == "__main__":
    unittest.main()
