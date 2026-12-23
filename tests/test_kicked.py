"""游戏自己把号退出来的那个框（docs/spec/kicked.md）：是哪一种、怎么说，该拦的一直拦到用户自己再点开始。

字和位置照 2026-12-23 那张真图，缘故照客户端的 errorCode 表。号码、名字、封禁理由都是编的。不读图，不碰用户的文件。
"""
import json
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import game_launcher as launch, kicked as k
from src.kibo.channel import pages, scenes as s
from src.kibo.plain_words import classify
from src.ui.texts import TEXTS
from tests.test_child_prepare import (BAG, BLACK, ESC, HOME, LAUNCHER_CLICK, LEAVE, LEAVE_CLICK, LOADING, ON_TITLE, PRESS_H, TITLE, TITLE_CLICK, UNHELD, WORLD,
                                      Desk, Stopped, page, shown, until)
from tests.test_pages import look, world
from tests.test_ui_state import Film

HEAD, SPOT = ("退出登录", .309, .405), (.499, .496)
BEHIND = (("PAMY'S SATRAELE MOUSE", .5, .911), (s.TIPS[4], .496, .949))          # 框后面是加载图，底下照样有小提示
REASONS = (                                 # (哪一种, 国服, 日服, 繁中服)
    (k.KICKED, "重复登录", "重複ログインが検出されました。", "重複登入"),
    (k.KICKED, "该账号已在其它设备上登录", "このアカウントは他のデバイスでログイン中です。", "該賬號已在其它裝置上登入"),
    (k.BARRED, "客户端行为检测异常 断开连接", "クライアントの動作に異常が検出されたため、接続が切断されました。", "客戶端行為檢測異常 斷開連線"),
    (k.BARRED, "客户端环境异常，请检查客户端完整性", "クライアントに異常が検出されました。ゲームファイルの整合性をご確認ください。", "客戶端環境異常，請檢查客戶端完整性"),
    (k.BARRED, "已被封禁", "利用が停止されています。", "已被封禁"),
    (k.BARRED, "速度范围检测异常", "速度範囲の検出に異常があります。", "速度範圍檢測異常"),
    (k.BARRED, "客户端加速", "クライアントの加速が検出されました。", "客戶端加速"),
    (k.BARRED, "客户端作弊", "クライアントの不正行為が検出されました。", "客戶端作弊"),
    (k.UPKEEP, "服务器维护中", "サーバーはメンテナンス中です。", "伺服器維護中"),
    (k.UPKEEP, "服务器正在维护中", "サーバーメンテナンス中です。", "伺服器正在維護中"),
    (k.UPKEEP, "暂时无法登录，请稍后重试", "現在ログインできません。しばらくしてから再試行してください。", "暫時無法登入，請稍後重試"),
    (k.UPDATE, "检测到游戏更新，请重启游戏完成更新", "ゲームの更新が検出されました。ゲームを再起動し更新を完了してください。", "檢測到遊戲更新，請重啟遊戲完成更新"),
    (k.UPDATE, "资源需要更新", "リソースの更新が必要です。", "資源需要更新"),
    (k.UPDATE, "服务器版本号过时", "古いサーバーバージョンです。", "伺服器版本號過時"),
    (k.DROPPED, "链接心跳超时", "通信がタイムアウトしました。", "連結心跳超時"),
    (k.DROPPED, "无法恢复上一次连接", "前回の接続を復元できません。", "無法恢復上一次連線"),
    (k.DROPPED, "系统维护更新完成，请重新登录", "システムメンテナンスが完了しました。再度ログインしてください。", "系統維護更新完成，請重新登入"),
)
HEADS = {"zh-CN": "退出登录", "ja": "ログアウト", "zh-TW": "退出登入"}
REAL = Path(r"ui_refs\launch\被顶下线_重复登录.jpg")
SCENE = {k.KICKED: "kicked", k.BARRED: "barred", k.UPKEEP: "upkeep", k.UPDATE: "update", k.DROPPED: "offline", k.OTHER: "signed_out"}


def box(*lines, head="退出登录", **more):
    """那个框：标题，和正中间一行一行的正文。"""
    top = SPOT[1] - .02 * (len(lines) - 1)
    return look((head, HEAD[1], HEAD[2] - .02 * (len(lines) - 1)), *[(line, SPOT[0], top + .04 * i) for i, line in enumerate(lines)], *BEHIND, **more)


def read(*lines, **more):
    return pages.signed_out(box(*lines, **more))


class ReadTests(unittest.TestCase):
    def test_the_real_picture(self):
        """2026-12-23 实机：主人在别处登录，电脑这边弹的就是它。原来认成要登录，叫人去登。"""
        seen = pages.recognise(box("重复登录"))
        self.assertEqual(("kicked", .9), (seen.scene, seen.sure))
        self.assertEqual(k.Out(k.KICKED, "重复登录"), read("重复登录"))

    def test_every_reason_in_three_languages(self):
        for kind, *texts in REASONS:
            for (lang, head), text in zip(HEADS.items(), texts):
                with self.subTest(text):
                    self.assertEqual(kind, getattr(read(text, head=head, lang=lang), "kind", None))
                    self.assertEqual(SCENE[kind], pages.recognise(box(text, head=head, lang=lang)).scene)

    def test_what_it_says_is_the_wording_of_the_game(self):
        """说给用户听的是游戏的原文，不是认出来的那几个字：认错一个字、日文、繁体，都一样说得清。"""
        for kind, zh, *others in REASONS:
            for lang, text in zip(("ja", "zh-TW"), others):
                self.assertEqual(read(zh), read(text, head=HEADS[lang], lang=lang))

    def test_a_reason_written_in_two_lines_or_with_one_wrong_character(self):
        for lines, kind in ((("客户端行为检测异常", "断开连接"), k.BARRED), (("该账号己在其它设备上登录",), k.KICKED), (("该账号已在其他设备上登录",), k.KICKED),
                            (("客户端环境异常", "请检查客户端完整性"), k.BARRED), (("服务器正在维护申",), k.UPKEEP)):
            with self.subTest(lines):
                self.assertEqual(kind, read(*lines).kind)

    def test_cut_off_with_a_reason(self):
        """「您已断开连接」下面另写着原因。原因要紧的照原因算；没认出原因、说不清的，不敢当成断线自己登回去。"""
        for reason, kind in (("重复登录", k.KICKED), ("该账号已在其它设备上登录", k.KICKED), ("客户端行为检测异常 断开连接", k.BARRED), ("已被封禁", k.BARRED),
                             ("服务器维护中", k.UPKEEP), ("资源需要更新", k.UPDATE), ("链接心跳超时", k.DROPPED), ("网络超时", k.DROPPED), ("重连失败", k.DROPPED),
                             ("账号在别处使用", k.OTHER), ("管理员操作", k.OTHER), ("1906", k.OTHER), ("", k.OTHER),
                             ("重复澄录", k.OTHER), ("强制下线", k.OTHER), ("行为异常", k.OTHER), ("强制断开连接", k.OTHER), ("登录超时", k.OTHER)):      # 没见过的说法，认错了字的，都不敢当成断线
            with self.subTest(reason):
                self.assertEqual(kind, read("您已断开连接", f"原因：{reason}").kind)
                self.assertEqual(kind, read(f"您已断开连接原因：{reason}").kind)
        self.assertEqual(k.OTHER, read("您已断开连接").kind)
        self.assertEqual(k.DROPPED, read("您己断开连接", "原因：网络超时").kind)
        for lang, first, second in (("ja", "接続が切断されました。", "原因：重複ログインが検出されました。"), ("zh-TW", "您已斷開連線", "原因：重複登入")):
            self.assertEqual(k.KICKED, read(first, second, head=HEADS[lang], lang=lang).kind)

    def test_reason_nobody_has_seen_before(self):
        """标题对、缘故不在表里：照样停，把它写的原话说出来。"""
        for text in ("登录验证失败，请重新登录", "玩家已下线", "请未成年玩家合理安排游戏时间", "重夏登录"):
            with self.subTest(text):
                got = read(text)
                self.assertEqual((k.OTHER, text), (got.kind, got.said))
                self.assertEqual("signed_out", pages.recognise(box(text)).scene)

    def test_nothing_personal_is_repeated(self):
        """封禁的框上写着 UID、到什么时候、为什么。只说到「账号已被封禁」为止。"""
        ban = read("UID:123456789", "您的账号已被封禁，如有问题请联系客服。", "封禁结束时间：2026-12-31 00:00:00", "封禁理由：某某在世界频道说的话")
        self.assertEqual(k.BARRED, ban.kind)
        japanese = read("UID:123456789", "お客様のアカウントは利用停止されています。", "停止理由：某某", head="ログアウト", lang="ja")
        odd = read("UID：123456789", "请联系客服处理", "编号 987654321", "处理理由：某某说的话")
        frozen = read("您的账号已被冻结", "冻结原因：某某在世界频道说的话", "到期时间：2026-12-31")
        self.assertEqual((k.BARRED, k.OTHER, k.OTHER), (japanese.kind, odd.kind, frozen.kind))
        self.assertIn("账号在别处使用", k.words(read("您已断开连接", "原因：账号在别处使用")), "断开的原因不是个人的东西，要说出来")
        for out in (ban, japanese, odd, frozen):
            for word in ("123456789", "987654321", "某某", "2026", "UID"):
                self.assertNotIn(word, k.words(out))
        self.assertIn("您的账号已被封禁", k.words(ban))
        self.assertIn("请联系客服处理", k.words(odd))

    def test_the_same_words_somewhere_else_are_not_the_box(self):
        page = (("邮件", .06, .04),)
        for name, shot in {
            "设置里的按钮": look(("设置", .049, .041), ("退出登录", .30, .42), ("切换账号", .5, .5), ("账户", .72, .911)),
            "问要不要退出": look(HEAD, ("是否确认要登出账号？", .5, .5), ("取消", .4, .57), ("确认", .6, .57)),
            "问要不要回到登录": look(HEAD, ("即将返回登录界面，是否确认？", .5, .5), ("取消", .4, .57), ("确认", .6, .57)),
            "邮件里的维护公告": look(*page, ("亲爱的星临者，服务器维护中将无法登录游戏", .5, .5), ("服务器维护中", .5, .54)),
            "没见过的一页上的长句子": look(("每日重复登录可以领取更多奖励", .5, .5), ("服务器维护中的补偿已经发放到邮箱", .5, .55), *[(f"别的字{i}", .3, .2 + .05 * i) for i in range(6)]),
            "大世界里聊天": world(("骑乘", .93, .6), ("动作表情", .93, .71), ("编队", .93, .16), ("重复登录", .5, .5), mounted=False),
            "左边队友说话": look(("重复登录", .1, .5)),
            "登录页": look(("登录", .5, .6), ("手机号", .5, .45), ("验证码", .5, .5)),
            "只有标题": look(HEAD),
            "标题页": look(("AppVer:1.0.0.30", .05, .02), ("适龄提示", .05, .9), ("开始旅程", .5, .82)),
        }.items():
            with self.subTest(name):
                self.assertIsNone(pages.signed_out(shot))
                self.assertNotIn(pages.recognise(shot).scene, s.SENT_OUT)

    def test_the_title_was_read_wrong(self):
        """标题认错一个字、少一个字的，还是那个框。当成登录页的话，框一关软件就自己进去了。"""
        for head in ("退出登灵", "退出登", "出登录", "退.登录", "退出澄录"):
            for lines, kind in ((("重复登录",), k.KICKED), (("您已断开连接", "原因：重复登录"), k.KICKED), (("登录验证失败",), k.OTHER)):
                with self.subTest(head=head, lines=lines):
                    self.assertEqual(kind, read(*lines, head=head).kind)
        for head in ("返回登录", "退出游戏", "提示"):
            self.assertIsNone(read("登录验证失败", head=head))

    def test_a_long_reason_read_in_two_halves(self):
        """没见过的缘故写成长长一行，识字常切成左右两块，哪块都不在正中间。"""
        halves = look(HEAD, ("检测到您的账号存在安全风险", .42, .496), ("请联系游戏客服处理以后再来", .58, .498), *BEHIND)
        self.assertEqual("signed_out", pages.recognise(halves).scene)

    def test_the_title_was_not_read(self):
        """标题没认出来：正中间整句话对得上也算。只认那几句要紧的，断线的照老办法。"""
        for text, kind in (("重复登录", k.KICKED), ("你被挤掉了", k.KICKED), ("该账号已在其它设备上登录", k.KICKED), ("服务器正在维护中，请星临者耐心等待", k.UPKEEP),
                           ("客户端行为检测异常 断开连接", k.BARRED), ("您的账号己被封禁，如有问题请联系客服", k.BARRED)):
            with self.subTest(text):
                self.assertEqual(kind, pages.signed_out(look((text, .5, .5), *BEHIND)).kind)
        for lines, kind in ((("您已断开连接", "原因：重复登录"), k.KICKED), (("客户端行为检测异常", "断开连接"), k.BARRED)):
            self.assertEqual(kind, pages.signed_out(look(*[(line, .5, .48 + .04 * i) for i, line in enumerate(lines)], *BEHIND)).kind)
        self.assertIsNone(pages.signed_out(look(("网络重连失败，是否重试？", .5, .5), ("重试", .6, .6))))

    def test_it_may_pop_up_over_any_page(self):
        """在背包里、大世界里突然被顶：后面那一页的字也都还在。"""
        for name in ("背包", "角色", "大地图", "步行", "设置·别的页", "主菜单"):
            if name in pages_real():
                under = pages_real()[name]
                with self.subTest(name):
                    self.assertEqual("kicked", pages.recognise(look(*under, HEAD, ("重复登录", *SPOT), minimap=name == "步行")).scene)


def pages_real():
    from tests.test_pages import REAL
    return {name: rows for name, (_, _, rows) in REAL.items()}


class WordsTests(unittest.TestCase):
    def test_what_he_is_told(self):
        self.assertEqual("这个号在别的设备上登录了，软件已经停下，不会自己登回去，免得把那边挤下线。要接着用，先在那边退出，再点一次开始。", k.words(read("重复登录")))
        self.assertEqual("游戏断开了连接，说：『客户端行为检测异常 断开连接』。软件已经停下。建议先别用自动操作，自己登录看一下账号有没有问题。",
                         k.words(read("客户端行为检测异常", "断开连接")))
        self.assertEqual("游戏服务器在维护，开了以后再点一次开始。", k.words(read("服务器正在维护中")))
        self.assertIn("『玩家已下线』", k.words(read("玩家已下线")))
        self.assertNotIn("『", k.words(k.Out(k.OTHER)))                # 说不出原话的，不留一对空引号

    def test_each_has_its_own_help_on_the_front_page(self):
        for kind, case in ((k.KICKED, "kicked"), (k.BARRED, "barred"), (k.OTHER, "barred"), (k.UPKEEP, "upkeep"), (k.UPDATE, "update"), (k.DROPPED, "dropped")):
            out = k.Out(kind, "某一句话")
            self.assertEqual((case, case), (classify(k.words(out)), out.case))

    def test_the_words_of_the_table_say_the_same(self):
        """导航停下时用场景表里的那两句拼，拼出来要和这里说的是一回事。"""
        for kind in (k.KICKED, k.UPKEEP):
            scene = s.SCENES[SCENE[kind]]
            self.assertEqual(k.words(k.Out(kind)).replace("，", "。"), f"{scene.head}。{scene.ask}".replace("，", "。"))
        for kind in (k.BARRED, k.OTHER):
            scene = s.SCENES[SCENE[kind]]
            self.assertEqual("barred", classify(f"{scene.head}。{scene.ask}"))


class Held(unittest.TestCase):
    """拦着的那一次记在内存里，每个测试都从没有开始。"""

    def setUp(self):
        self.now, self.who = 1000., ""                       # who：现在是哪个游戏号，空的是认不出
        self.enterContext(patch.multiple(k, **UNHELD))
        self.enterContext(patch.object(k.time, "monotonic", lambda: self.now))
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "kicked.json"

    def reopen(self):
        """关掉软件再打开。"""
        vars(k).update(UNHELD)
        k.remember(self.file, who=lambda: self.who)

    def clean(self):
        """从头演下一种。"""
        vars(k).update({**UNHELD, "_file": k._file})


class HoldTests(Held):
    def test_held_until_he_starts_again_himself(self):
        for kind in (k.KICKED, k.BARRED, k.OTHER):
            out = k.Out(kind, "某一句话")
            with self.subTest(kind):
                self.assertEqual("", k.why())
                self.assertEqual(k.words(out), k.stop(out))
                self.assertEqual((out, k.words(out)), (k.held(), k.why()))
                self.now += 3 * 24 * 3600                                # 过了几天也一样
                self.assertEqual(out, k.held())
                k.go_on()
                self.assertEqual((None, ""), (k.held(), k.why()))
                self.now += 3600                                         # 进得慢（在更新、等他登录）也不要紧，他点的那一次还在做
                self.assertIsNone(k.held())
                k.entered()
                self.assertEqual((None, ""), (k.held(), k.why()))

    def test_his_start_counts_for_that_one_time_only(self):
        """点了开始又马上点停止，或者没开成、没进去就完了：最后还是没进去，接着拦。不然十来秒以后 AI 通道自己打开，就登回去了。"""
        k.remember(self.file)
        for kind in (k.KICKED, k.BARRED, k.OTHER):
            out, doing = k.Out(kind, "某一句话"), [True]
            k.stop(out)
            with self.subTest(kind):
                k.go_on(lambda: doing[0])
                self.assertEqual((None, "", out, True), (k.held(), k.why(), k.pending(), k.waiting(out)))
                k.settled()                                              # 框关掉了，正在加载，他点了停止
                self.assertTrue(self.file.exists(), "还没进去软件就崩了的，下次打开也接着拦")
                doing[0] = False
                self.assertEqual((out, k.words(out), None, False), (k.held(), k.why(), k.pending(), k.waiting(out)))
                k.entered()                                              # 他自己登进去看账号了，又有人看见是大世界：没点过开始就不算
                self.assertEqual(out, k.held())
                k.go_on()
                self.assertTrue(k.waiting(out), "再点一次，还当上次留下的办")
                k.entered()
                self.assertEqual((None, False), (k.held(), self.file.exists()))

    def test_what_was_said_when_his_try_ended(self):
        """他又点了一次，为别的停下的：接着拦，说的是那一回的缘故。还在做、没话说的，说拦着的缘故。"""
        out, ended = k.Out(k.KICKED), [True]
        k.stop(out)
        k.go_on(lambda: ended[0])
        self.assertEqual("", k.told())
        for ended[0], said in (("游戏不在最前面。", "游戏不在最前面。"), ("", k.words(out)), (False, k.words(out))):
            self.assertEqual((said, out), (k.told(), k.held()))

    def test_kicked_then_maintenance(self):
        """被顶过、又点了开始，进去时碰上维护：还没进去，接着拦，说的是眼前的缘故。"""
        k.remember(self.file)
        k.stop(k.Out(k.KICKED))
        k.go_on()
        k.settled()
        self.assertEqual("游戏服务器在维护，开了以后再点一次开始。", k.stop(k.Out(k.UPKEEP)))
        self.assertEqual("upkeep", k.held().case)
        self.reopen()
        self.assertEqual(k.UPKEEP, k.held().kind)

    def test_waiting_is_enough_for_the_others(self):
        for kind in (k.UPKEEP, k.UPDATE, k.DROPPED):
            self.assertEqual(k.words(k.Out(kind)), k.stop(k.Out(kind)))
            self.assertIsNone(k.held())
            self.clean()

    def test_closing_the_software_does_not_lift_it(self):
        """崩了、关了再开、第二天开机自己打开，都不算用户点过开始。"""
        k.remember(self.file)
        k.stop(k.Out(k.BARRED, "客户端作弊", (.3, .4)))
        self.reopen()
        self.assertEqual(k.Out(k.BARRED, "客户端作弊"), k.held())
        self.assertIn("『客户端作弊』", k.why())
        k.go_on()
        k.entered()
        self.assertFalse(self.file.exists())
        self.reopen()
        self.assertIsNone(k.held())

    def test_a_file_that_cannot_be_read_still_holds(self):
        for text in ("", "{", "[]", '{"kind": "没这种"}', json.dumps({"kind": k.DROPPED})):
            with self.subTest(text):
                self.file.write_text(text, "utf-8")
                self.reopen()
                self.assertEqual(k.OTHER, k.held().kind)
                self.assertIn("再点一次开始", k.why())
                k.go_on()
                k.entered()
                self.assertFalse(self.file.exists())

    def test_stopped_before_the_file_was_known(self):
        k.stop(k.Out(k.KICKED, "重复登录"))
        k.remember(self.file)
        self.assertTrue(self.file.exists())
        self.assertEqual(k.KICKED, k.held().kind)

    def test_nothing_is_written_unless_told_where(self):
        with patch.object(k.os, "replace") as moved:
            k.stop(k.Out(k.KICKED, "重复登录"))
            k.go_on()
            k.entered()
        moved.assert_not_called()

    def test_a_disk_that_refuses_changes_nothing_in_memory(self):
        k.remember(self.file)
        with patch.object(k.os, "replace", side_effect=PermissionError), patch.object(Path, "unlink", side_effect=PermissionError), \
                patch("src.kibo.ai_control.time.sleep"), self.assertLogs(k.logger, "WARNING"):
            k.stop(k.Out(k.KICKED, "重复登录"))
        self.assertEqual((k.KICKED, False), (k.held().kind, self.file.exists()))
        k.stop(k.Out(k.KICKED, "重复登录"))
        self.assertTrue(self.file.exists(), "再看到的时候补写，不然软件一重开就不拦了")
        k.go_on()
        with patch.object(Path, "unlink", side_effect=PermissionError), self.assertLogs(k.logger, "WARNING"):
            k.entered()
        self.assertIsNone(k.held())

    def test_every_way_to_open_the_software_reads_it_first(self):
        """抢到「只开一份」以后、窗口出来之前。晚了的话，后台桌面一连上，软件自己就先去开游戏了。"""
        for name in ("main.py", "main_debug.py"):
            text = (Path(k.__file__).resolve().parents[2] / name).read_text("utf-8")
            with self.subTest(name):
                self.assertLess(text.index("OK(config)"), text.index("kicked.remember()"))
                self.assertLess(text.index("kicked.remember()"), text.rindex(".start()"))

    def test_a_start_by_the_ai_does_not_count(self):
        """外面的 AI 叫跑图，走的是用户那个开始按钮。维护的不拦，它叫一次软件就关一次框、点一次开始旅程，成了反复去点。"""
        k.stop(k.Out(k.UPKEEP))
        with k.not_him():
            k.go_on()
        self.assertFalse(k.waiting(k.Out(k.UPKEEP)))
        k.stop(k.Out(k.KICKED))
        with self.assertRaises(ValueError), k.not_him():
            k.go_on()
            raise ValueError
        self.assertEqual(k.KICKED, k.held().kind)
        k.go_on()
        self.assertIsNone(k.held())

    def test_only_what_he_was_told_about_is_written_down(self):
        k.remember(self.file)
        k.stop(k.Out(k.OTHER, "玩家已下线"))
        self.assertEqual({"kind", "said", "at", "who"}, set(json.loads(self.file.read_text("utf-8"))))
        self.assertEqual([self.file], list(self.file.parent.iterdir()))

    def test_remembers_when_it_first_stopped(self):
        """头一回停下是几时，首页靠它认是哪一趟被停下的。又点了一次、碰上维护的，关掉再开的，都还是那个时刻；进去过、又被退出来的，才是新的。"""
        at = lambda hour: patch.object(k, "datetime", NS(now=lambda _zone: datetime(2026, 12, 22, hour)))
        k.remember(self.file)
        with at(1):
            k.stop(k.Out(k.KICKED))
        k.go_on(lambda: "没进去")
        with at(2):
            k.stop(k.Out(k.UPKEEP))
        self.assertEqual((k.UPKEEP, "2026-12-22 01:00:00"), (k.held().kind, k.held().since))
        self.reopen()
        self.assertEqual((k.UPKEEP, "2026-12-22 01:00:00"), (k.held().kind, k.held().since))
        k.go_on()
        k.entered()
        with at(3):
            k.stop(k.Out(k.KICKED))
        self.assertEqual("2026-12-22 03:00:00", k.held().since)


class BackTests(Held):
    """他自己登回来在玩了（首页看得到他走动）：以前听过的都不算了，闸照样关着。"""

    def test_what_he_heard_no_longer_counts(self):
        for kind in ("kicked", "upkeep"):
            with self.subTest(kind):
                self.setUp()
                out = k.Out("kicked", "重复登录")
                k.stop(out)
                k.stop(k.Out(kind, "某某原因"))
                k.came_back(k.held())
                self.assertEqual(k.AGAIN, k.why())
                self.assertEqual(k.AGAIN, k.told())
                self.assertIn("再点一次开始", k.AGAIN)
                self.assertIsNotNone(k.held(), "登回来的是他自己，软件还不许进")
                k.go_on()
                self.assertIsNone(k.left_over(), "那个框早没了：以后再弹的是新的一次，要停下告诉他，不许替他关")
                self.assertFalse(k.waiting(out))
                self.assertIsNotNone(k.pending())
                self.assertIn("在别的设备上登录了", k.stop(out))
                self.assertIn("在别的设备上登录了", k.why(), "又被顶了一次，从头说起")

    def test_seen_again_without_a_press(self):
        """他没再点开始，那个框又被看到一次：从头说起，不能还说他在玩。"""
        k.stop(k.Out("kicked", "重复登录"))
        k.came_back(k.held())
        k.stop(k.Out("kicked", "重复登录"))
        self.assertIn("在别的设备上登录了", k.why())

    def test_only_the_one_that_is_held(self):
        """被查、说不清的照旧说；说的不是现在拦着的那一次、他又点了开始的，不算。"""
        k.came_back(None)
        for kind in ("barred", "signed_out"):
            k.stop(k.Out(kind, "某某原因"))
            k.came_back(k.held())
            self.assertIn("某某原因", k.why())
        self.setUp()
        k.stop(k.Out("kicked", "重复登录"))
        k.came_back(k.Out("kicked", "重复登录"))
        self.assertIn("在别的设备上登录了", k.why())
        out = k.held()
        k.go_on()
        k.came_back(out)
        self.assertIsNotNone(k.left_over(), "刚点了开始，还在进去的路上")


class SwitchTests(Held):
    """被退出来以后他换了个号来玩（主号、小号来回换）。话要跟着换，闸一下都不能松。"""
    BOX = k.Out(k.KICKED, "重复登录")

    def setUp(self):
        super().setUp()
        self.who = "大号"
        k.remember(self.file, who=lambda: self.who)

    @staticmethod
    def at(hour):
        return patch.object(k, "datetime", NS(now=lambda _zone: datetime(2026, 12, 22, hour)))

    def test_says_it_was_another_account_and_still_holds(self):
        """只换话。原话里的「先在那边退出」跟现在这个号没关系；可软件照样不自己进游戏，等他亲手点。"""
        k.stop(self.BOX)
        self.assertEqual(("大号", "大号"), (k.held().who, json.loads(self.file.read_text("utf-8"))["who"]))
        for again in (False, True):
            if again:
                self.reopen()
            with self.subTest(again=again):
                self.who = "小号"
                for said in (k.why(), k.told()):
                    self.assertNotIn("在别的设备上登录", said)
                    self.assertIn("再点一次开始", said)
                    self.assertIn("再试一次", launch.try_again(launch.SignedOut(said)))
                    self.assertNotIn(classify(said), ("kicked", "barred", "upkeep"))
                k.entered()                                                  # 他自己登进了大世界
                with k.not_him():
                    k.go_on()                                                # 外面的 AI 叫的开始
                self.assertEqual(self.BOX.kind, k.held().kind, "换了号不等于放行")
                self.who = "大号"
                self.assertEqual([k.words(self.BOX)] * 2, [k.why(), k.told()], "换回来的，照说原话")
        self.who = "小号"
        k.go_on()
        self.assertIsNone(k.held(), "他亲手点了才算")
        k.entered()
        self.assertFalse(self.file.exists())

    def test_whose_it_was_is_not_known(self):
        """认不出现在是哪个号、停下时没认出来、以前的版本没写着的：照原来说，不能当成没事。"""
        k.stop(self.BOX)
        self.who = ""
        self.assertEqual(k.words(self.BOX), k.why())
        for saved in ({"kind": "kicked", "said": "重复登录", "at": "2026-12-22 01:00:00"}, {"kind": "kicked", "said": "重复登录", "at": "2026-12-22 01:00:00", "who": ""}):
            self.file.write_text(json.dumps(saved), "utf-8")
            self.reopen()
            self.who = "小号"
            self.assertEqual(k.words(self.BOX), k.why())
            k.stop(self.BOX)
            self.assertEqual(("小号", "2026-12-22 01:00:00"), (k.held().who, k.held().since), "这回认得出了，补上；还是那一回")

    def test_asking_who_must_not_break_the_gate(self):
        k.remember(self.file, who=Mock(side_effect=OSError("名单读不出来")))
        with self.assertLogs(k.logger, "WARNING"):
            self.assertEqual(k.words(self.BOX), k.stop(self.BOX))
            self.assertEqual((k.KICKED, ""), (k.held().kind, k.held().who))
            self.assertEqual(k.words(self.BOX), k.why())

    def test_the_computer_itself_may_be_the_trouble(self):
        """被查、说不清的，多半是这台电脑的事，换号一样有风险：换了号照旧说原话。"""
        for kind in (k.BARRED, k.OTHER):
            with self.subTest(kind):
                self.who, out = "大号", k.Out(kind, "客户端环境异常，请检查客户端完整性")
                k.stop(out)
                self.who = "小号"
                self.assertEqual([k.words(out)] * 2, [k.why(), k.told()])
                self.assertEqual(kind, k.held().kind)
                k.go_on()
                k.entered()

    def test_the_other_account_gets_its_own_warning(self):
        """大号听过缘故以后换了小号、点了开始，小号也弹出那个框：不是上次留下的，不能替他关掉、接着登进去。先停下告诉他，记成新的一回。"""
        with self.at(1):
            k.stop(self.BOX)
        self.now += 60
        self.who = "小号"
        k.go_on()
        self.assertFalse(k.waiting(self.BOX))
        self.assertIsNotNone(k.pending(), "他点的那一次还在做")
        with self.at(5):
            self.assertEqual(k.words(self.BOX), k.stop(self.BOX))
        self.assertEqual(("小号", "2026-12-22 05:00:00"), (k.held().who, k.held().since))
        k.go_on()
        self.assertTrue(k.waiting(self.BOX), "小号也听过了，再点一次才替他关")

    def test_maintenance_on_the_other_account(self):
        """小号碰上维护，停下说维护。拦着的还是大号被顶的那一回：换回去照样要说。"""
        with self.at(1):
            k.stop(self.BOX)
        self.who = "小号"
        k.go_on(lambda: "没进去")
        with self.at(2):
            self.assertEqual(k.words(k.Out(k.UPKEEP)), k.stop(k.Out(k.UPKEEP)))
        self.assertEqual(k.words(k.Out(k.UPKEEP)), k.told(), "后台桌面那一页写的是最近对他说的那句")
        self.assertEqual((k.KICKED, "大号", "2026-12-22 01:00:00"), (k.held().kind, k.held().who, k.held().since))
        self.who = "大号"
        self.assertEqual([k.words(self.BOX)] * 2, [k.why(), k.told()])

    def test_what_the_page_says_belongs_to_this_account(self):
        """后台桌面那一页写的是上一回对他说的话。换了号，上一个号的那句就不算了，这个号自己的照写。"""
        k.stop(self.BOX)
        k.go_on(lambda: "启动器没开起来。")
        self.assertEqual("启动器没开起来。", k.told())
        self.who = "小号"
        self.assertEqual(k.why(), k.told())
        k.go_on(lambda: "小号没进去。")
        self.assertEqual("小号没进去。", k.told())


class LeftOverBoxTests(Held):
    """用户听过那句话、又自己点了开始：留在画面上的多半还是那个框。"""

    def test_only_after_he_was_told_and_until_it_is_gone(self):
        k.go_on()
        self.assertIsNone(k.left_over(), "还没告诉过他，先告诉")
        for kind in SCENE:
            out = k.Out(kind)
            k.stop(out)
            self.assertFalse(k.waiting(out), "他还没点开始")
            k.go_on()
            self.assertEqual([kind], [one for one in SCENE if k.waiting(k.Out(one))], "他听过的是哪一种，就只认哪一种")
            k.settled()
            self.assertFalse(k.waiting(out), "那个框没了，再弹的是新的一次")

    def test_started_but_never_got_as_far_as_the_box(self):
        """点了开始，助手没准备好就停了，弄好再点一次：画面上还是他听过的那个，不用再从头听一遍。"""
        k.stop(k.Out(k.KICKED))
        k.go_on(lambda: False)
        self.now += k.FRESH_S + 1
        k.go_on()
        self.assertTrue(k.waiting(k.Out(k.KICKED)))

    def test_the_second_time_he_is_told_how_to_close_it(self):
        """听过、又点了开始，框还在、软件又不关的：再说一遍缘故没有用，点多少次都一样。告诉他自己关掉。"""
        for kind in (k.KICKED, k.BARRED, k.OTHER, k.UPKEEP, k.DROPPED):
            out = k.Out(kind, "某一句话")
            with self.subTest(kind):
                self.assertEqual(k.words(out), k.stop(out))
                k.go_on()
                back = k.stop(out)
                k.go_on()
                desk = k.stop(out, back=False)
                self.assertIn("请到后台桌面里点它右上角的 ×", back)
                self.assertIn("请点它右上角的 ×", desk)
                self.assertEqual(("popup", "popup"), (classify(back), classify(desk)))
                self.assertEqual(k.words(out) if kind in k.HOLDS else "", k.why(), "别的路问起来，说的还是缘故")
                self.clean()
        k.stop(k.Out(k.UPDATE))
        k.go_on()
        self.assertEqual(k.words(k.Out(k.UPDATE)), k.stop(k.Out(k.UPDATE)), "要更新的，关掉也进不去")

    def test_the_same_box_seen_once_more(self):
        """停下以后作业还会再看一眼：同一个框，请他自己关的那句不换回缘故；头一眼只认得一半的，换成认清了的。"""
        for kind in (k.KICKED, k.BARRED, k.OTHER, k.UPKEEP):
            out = k.Out(kind, "某一句话")
            with self.subTest(kind):
                k.stop(out)
                k.go_on()
                said = k.stop(out)
                self.assertIn("右上角的 ×", said)
                self.now += 3
                self.assertEqual((said, said), (k.stop(out), k.told()))
                k.go_on()
                self.assertEqual("软件没能关掉", k.stop(out, said="软件没能关掉"))
                self.now += 3
                self.assertEqual("软件没能关掉", k.stop(out))
                self.assertEqual(k.words(out) if kind != k.UPKEEP else "", k.why())
            self.clean()
        half, whole = k.Out(k.OTHER, "重复登"), k.Out(k.KICKED, "重复登录")
        k.stop(half)
        self.assertEqual((k.words(whole), k.KICKED), (k.stop(whole), k.held().kind))
        self.assertEqual((k.words(whole), k.KICKED), (k.stop(half), k.held().kind), "认清过的，不会越认越糊涂")
        self.clean()
        k.stop(k.Out(k.UPKEEP))
        self.now += 3600
        self.assertEqual((k.words(half), k.OTHER), (k.stop(half), k.held().kind), "隔了那么久，是另一个框")

    def test_what_he_was_told_after_the_software_was_opened_again(self):
        k.remember(self.file)
        k.stop(k.Out(k.BARRED, "客户端作弊"))
        k.go_on()
        self.assertIn("右上角的 ×", k.stop(k.Out(k.BARRED, "客户端作弊")))
        self.reopen()
        self.assertEqual(k.why(), k.told())
        self.assertIn("『客户端作弊』", k.told())

    def test_not_an_hour_later(self):
        """点了开始可是没用上（用自己的桌面跑的）：过后别的事进游戏时碰上新弹的框，不能当成留下的那个。"""
        k.stop(k.Out(k.KICKED))
        k.go_on()
        self.now += k.FRESH_S + 1
        self.assertIsNone(k.left_over())


def picture(size=(1920, 1080), at=(1429, 424), arms=4, dot=True):
    """照真图画一个那样的框：白板的右上角是一大块圆角，露出深色的底，× 就在那里：斜着四片尖叶子，正中间一个小白点。
    at 是 × 的中心，框跟着它走；arms 是画出来几片。"""
    image, (x, y) = np.full((1080, 1920, 3), 12, np.uint8), at
    cv2.rectangle(image, (x - 949, y - 17), (x + 16, y + 238), (50, 48, 47), -1)
    cv2.rectangle(image, (x - 949, y - 13), (x - 72, y + 238), (242, 242, 241), -1)
    cv2.rectangle(image, (x - 72, y + 60), (x + 11, y + 238), (242, 242, 241), -1)
    cv2.ellipse(image, (x - 72, y + 60), (83, 73), 0, 270, 360, (242, 242, 241), -1)
    for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1))[:arms]:
        leaf = [(4, 4), (9, 6), (12, 12), (6, 9)]
        cv2.fillPoly(image, [np.array([(x + a * dx, y + b * dy) for a, b in leaf])], (255, 255, 255), cv2.LINE_AA)
    if dot:
        cv2.circle(image, at, 2, (255, 255, 255), -1, cv2.LINE_AA)
    return cv2.resize(image, size, interpolation=cv2.INTER_AREA)


class PanelTests(unittest.TestCase):
    def test_a_white_box_in_the_middle(self):
        for size in ((1920, 1080), (1280, 720)):
            self.assertTrue(k.panel(picture(size)))
        lines = picture()
        for y in (450, 490, 530):                                         # 字多的，占不了多少
            cv2.putText(lines, "text text text text text", (700, y), cv2.FONT_HERSHEY_SIMPLEX, 1., (90, 90, 90), 2)
        self.assertTrue(k.panel(lines))

    def test_ordinary_pictures_are_not_read_for_nothing(self):
        """认一遍整屏的字要一两秒。飞着丢定位是常事，画面上没有那块白的，就不去认。"""
        night, sky = np.full((1080, 1920, 3), 40, np.uint8), np.zeros((1080, 1920, 3), np.uint8)
        sky[:] = np.linspace(120, 235, 1080)[:, None, None]
        small = night.copy()
        cv2.rectangle(small, (800, 480), (1120, 600), (245, 245, 245), -1)
        for name, image in (("黑", night), ("天空", sky), ("一小块白", small)):
            with self.subTest(name):
                self.assertFalse(k.panel(image))


class CrossTests(unittest.TestCase):
    OUT = k.Out(k.DROPPED, "", HEAD[1:])

    def test_found_where_it_is_drawn(self):
        for size in ((1920, 1080), (2560, 1440), (1600, 900), (1280, 720)):
            for at in ((1429, 424), (1425, 421), (1433, 428)):          # 标题认出来的位置每次差几个像素
                with self.subTest(size=size, at=at):
                    x, y = k.cross(picture(size, at), self.OUT)
                    self.assertAlmostEqual(at[0] / 1920, x, delta=.002)
                    self.assertAlmostEqual(at[1] / 1080, y, delta=.004)
                    self.assertIsNotNone(k.cross(picture(size, at, dot=False), self.OUT), "画面一缩小，那个点就糊了")

    @unittest.skipUnless(REAL.is_file(), "这台电脑上没有那张真图")
    def test_on_the_real_picture(self):
        frame = cv2.imdecode(np.fromfile(REAL, np.uint8), cv2.IMREAD_COLOR)
        for size in ((1920, 1080), (1280, 720), (1366, 768), (1600, 900), (2560, 1440), (3840, 2160)):
            image = cv2.resize(frame, size, interpolation=cv2.INTER_AREA if size[0] < 1920 else cv2.INTER_CUBIC)
            for title in ((.3094, .4046), (.3110, .4060), (.3080, .4030)):
                with self.subTest(size=size, title=title):
                    x, y = k.cross(image, k.Out(k.KICKED, "", title))
                    self.assertAlmostEqual(1429.3 / 1920, x, delta=.002)
                    self.assertAlmostEqual(424 / 1080, y, delta=.003)
                    self.assertTrue(k.panel(image))

    def test_it_moves_with_the_title(self):
        """字多的框高一些，标题和 × 一起往上。"""
        up = picture(at=(1429, 370))
        self.assertIsNone(k.cross(up, self.OUT))
        self.assertAlmostEqual(370 / 1080, k.cross(up, k.Out(k.DROPPED, "", (.309, .355)))[1], delta=.004)

    def test_anything_else_is_not_clicked(self):
        plus = picture(arms=0)
        cv2.line(plus, (1419, 424), (1439, 424), (255, 255, 255), 4)
        cv2.line(plus, (1429, 414), (1429, 434), (255, 255, 255), 4)
        for name, image, out in (("还没画出来", picture(arms=0), self.OUT), ("只画了一半", picture(arms=2), self.OUT), ("是个加号", plus, self.OUT), ("一片白", np.full((1080, 1920, 3), 250, np.uint8), self.OUT),
                                 ("一片黑", np.zeros((1080, 1920, 3), np.uint8), self.OUT), ("不知道标题在哪", picture(), k.Out(k.DROPPED)),
                                 ("快淡完了", (picture() * .3).astype(np.uint8), self.OUT)):
            with self.subTest(name):
                self.assertIsNone(k.cross(image, out))


CROSS, LOGIN = ("click", .74, .39), page("账号登录", "请输入密码")
LINES = {k.KICKED: ("重复登录",), k.BARRED: ("客户端行为检测异常", "断开连接"), k.OTHER: ("玩家已下线",), k.UPKEEP: ("服务器正在维护中",),
         k.UPDATE: ("检测到游戏更新，请重启游戏完成更新",), k.DROPPED: ("您已断开连接", "原因：链接心跳超时")}
FRAME = {kind: shown(box(*lines)) for kind, lines in LINES.items()}


class EnterTests(Held):
    """进大世界那条路（camera.enter_world）碰上它。后台桌面是假的，见 test_child_prepare.Desk。"""

    def setUp(self):
        super().setUp()
        self.found = self.enterContext(patch.object(k, "cross", return_value=(.744, .393)))

    def desk(self, *views, **more):
        desk = Desk(self, *views, **{"opened": True, **more})
        desk.game["foreground"] = True
        return desk

    def counted(self, *views, **more):
        """同一下要按好几回的：(画面, n) 是按到第 n 下才往后走。desk.real 是真按了的那几下。"""
        desk = self.desk(*[NS(view=one[0], action=f"第{one[1]}下") if isinstance(one, tuple) else one for one in views], **more)
        desk.real, press = [], desk.press

        def count(cmd, **args):
            before = len(desk.sent)
            got = press(cmd, **args)
            if len(desk.sent) > before:
                desk.real.append(desk.sent[-1])
                desk.sent.append(f"第{len(desk.real)}下")
            return got
        desk.helper.call.side_effect = count
        return desk

    def stopped(self, desk, kind=None, **more):
        """该停下、说得清是哪一种。返回那句话。"""
        with self.assertRaises(launch.LaunchPaused) as caught:
            desk.enter(**more)
        if kind:
            self.assertEqual(k.Out(kind).case, classify(caught.exception), caught.exception)
        return str(caught.exception)

    def test_it_stops_says_why_and_presses_nothing(self):
        for kind in (k.KICKED, k.BARRED, k.OTHER, k.UPKEEP):
            desk = self.desk(FRAME[kind])
            with self.subTest(kind):
                said = self.stopped(desk, kind)
                self.assertEqual([], desk.sent)
                self.assertLess(desk.now, 10)
                self.assertNotIn("登好以后", desk.logs)
                self.assertEqual((said, kind) if kind != k.UPKEEP else ("", None), (k.why(), k.held() and k.held().kind))
                self.clean()

    def test_closing_the_box_by_hand_does_not_let_the_software_in(self):
        """原来的毛病：主人把框一关，露出标题页，软件就去点「开始旅程」，把正在别处玩的人挤下线。"""
        for kind in (k.KICKED, k.BARRED, k.OTHER):
            desk = self.desk(*[FRAME[kind]] * 4, TITLE, LOADING, WORLD)
            said = self.stopped(desk, kind)
            for views, more in (((TITLE,), {}), ((WORLD,), {}), ((), dict(opened=False)), ((FRAME[kind],), {})):          # 崩溃重开、看门狗、软件打开时自己来，都是这条路
                again = self.desk(*views, LOADING, WORLD, **more)
                with self.subTest(kind=kind, views=len(views)):
                    self.assertEqual(said, self.stopped(again, kind))
                    self.assertEqual(([], 0.), (again.sent, again.now), "连看都不用看")
            self.clean()

    def test_one_or_two_glances_are_not_enough(self):
        for many in (1, 2):
            desk = self.desk(*[FRAME[k.KICKED]] * many, WORLD)
            desk.enter()
            self.assertEqual(([], None), (desk.sent, k.held()))

    def test_picture_that_stands_still(self):
        """框是静止的，截图接口十来秒才给一张新的，没有新的就是没变。"""
        desk, took = self.desk(FRAME[k.KICKED]), []
        desk.frame = lambda: (desk.sleep(2), took.append(1), FRAME[k.KICKED] if len(took) % 5 == 1 else None)[2]
        self.stopped(desk, k.KICKED)
        self.assertLess(desk.now, 20)

    def test_a_glance_that_could_not_read_the_reason(self):
        """三眼里有一眼没认出缘故：说得出的那一眼算数。"""
        odd = shown(box("重夏登录"))
        self.stopped(self.desk(FRAME[k.KICKED], FRAME[k.KICKED], odd), k.KICKED)
        self.assertEqual(k.KICKED, k.held().kind)

    def test_wherever_it_shows_up_on_the_way(self):
        login, box_ = page("账号登录", "请输入密码"), FRAME[k.KICKED]
        for name, views, sent in (("等他登录的时候", [*[login] * 6, box_], []), ("点了开始旅程以后", [ON_TITLE, LOADING, box_], [TITLE_CLICK]),
                                  ("走回大世界的路上", [until(BAG, ESC), box_], [ESC]), ("黑屏以后", [BLACK] * 9 + [box_], []),
                                  ("加载过了三分钟", [ON_TITLE, *[LOADING] * 118, box_], [TITLE_CLICK]), ("点标题之前再看的那一眼", [TITLE, box_], [])):
            desk = self.desk(*views)
            with self.subTest(name):
                self.stopped(desk, k.KICKED)
                self.assertEqual(sent, desk.sent)
                self.clean()

    def test_right_at_the_time_limit(self):
        """快到三分钟才弹出来的，看满三眼再停，不能说成「等了很久没进去」。"""
        for late in (0., .3, .6, .9, 1.2):
            desk, wait = self.desk(*[LOADING] * 105, FRAME[k.KICKED]), [late]
            desk.on_look = lambda: wait and desk.sleep(wait.pop())
            with self.subTest(late):
                self.stopped(desk, k.KICKED)
                self.assertLess(desk.now, 185)
                self.clean()

    def test_a_still_picture_after_the_three_minutes(self):
        """只看不点的那两分钟快完了才弹出来，框一动不动，十来秒才有一张新图：看满三眼就停，不能说成等过了头。"""
        for kind in (k.KICKED, k.DROPPED):
            desk, took = self.desk(ON_TITLE, *[LOADING] * 164, FRAME[kind]), []
            grab = desk.frame

            def frame():
                got = grab()
                if got is not FRAME[kind]:
                    return got
                desk.sleep(2)
                took.append(1)
                return got if len(took) % 6 == 1 else None
            desk.frame = frame
            with self.subTest(kind):
                self.stopped(desk, kind)
                self.assertGreater(desk.now, 270)
                self.assertEqual(kind == k.KICKED, k.held() is not None)
            self.clean()

    def test_seen_once_or_twice_and_then_closed_by_somebody(self):
        """还没看满三眼，框就被人点掉了，露出标题页：记得看到过，不去点「开始旅程」。"""
        for kind in (k.KICKED, k.BARRED, k.OTHER, k.UPKEEP):
            for many in (1, 2):
                desk = self.desk(*[FRAME[kind]] * many, TITLE)
                with self.subTest(kind, many=many):
                    self.stopped(desk, kind)
                    self.assertEqual([], desk.sent)
                self.clean()
        desk = self.desk(ON_TITLE, *[LOADING] * 118, FRAME[k.KICKED], TITLE)                    # 只看不点的那一段也记得
        self.stopped(desk, k.KICKED)
        self.assertEqual([TITLE_CLICK], desk.sent)
        self.clean()
        desk = self.desk(FRAME[k.DROPPED], ON_TITLE, LOADING, WORLD)
        desk.enter()
        self.assertEqual([TITLE_CLICK], desk.sent, "断线的本来就可以自己进去")

    def test_closed_by_somebody_after_the_title_was_clicked(self):
        """框多半就在点完「开始旅程」以后弹。只看到一两眼就被人点掉，又回到标题页：当场停、说缘故，不干等三分钟，也不说成「加载中出现新画面」。"""
        for name, views, sent in (("一眼", [ON_TITLE, LOADING, FRAME[k.KICKED], TITLE], [TITLE_CLICK]), ("两眼", [ON_TITLE, *[FRAME[k.KICKED]] * 2, TITLE], [TITLE_CLICK]),
                                  ("点标题之前再看的那一眼", [TITLE, FRAME[k.KICKED], TITLE], []), ("走回大世界的路上", [until(BAG, ESC), FRAME[k.KICKED], TITLE], [ESC])):
            desk = self.desk(*views)
            with self.subTest(name):
                self.stopped(desk, k.KICKED)
                self.assertEqual((sent, k.KICKED), (desk.sent, k.held().kind))
                self.assertLess(desk.now, 20)
            self.clean()

    def test_seen_for_a_moment_whatever_ends_it(self):
        """看到过一眼就没了的，最后不管凭什么停，都要告诉他是被顶了，都要拦上：一直黑着、认不出、游戏被他关了，还有他关掉框、跟着点了停止。"""
        for name, after in (("一直黑着", [BLACK]), ("冒出要人点的小框", [page("提示", "确认", "取消")]), ("要更新", [page("需要更新", "确认")])):
            desk = self.desk(FRAME[k.KICKED], *after)
            with self.subTest(name):
                self.stopped(desk, k.KICKED)
                self.assertEqual(([], k.KICKED), (desk.sent, k.held().kind))
            self.clean()
        for name, does in (("他点了停止", lambda desk: setattr(desk, "stopped", True)), ("他把游戏关了", lambda desk: desk.game.update(exists=False))):
            desk = self.desk(FRAME[k.KICKED], TITLE)
            desk.on_look = lambda: does(desk)
            with self.subTest(name), self.assertRaises((Stopped, launch.SignedOut)):
                desk.enter()
            self.assertEqual(([], k.KICKED), (desk.sent, k.held().kind), "不能又打开启动器登回去")
            self.clean()

    def test_a_kick_is_not_forgotten_because_of_what_follows(self):
        """被顶的框闪了一眼就被人关掉，跟着弹出断线的，或者停在登录页等他登好：关了断线的、他登好了，也不能当没看见，去点「开始旅程」。"""
        for name, before, after in (("断线的", [], [BLACK, FRAME[k.DROPPED]]), ("停在登录页", [], [*[LOGIN] * 6, TITLE]),
                                    ("过了三分钟才断线的", [ON_TITLE, *[LOADING] * 118], [BLACK, BLACK, FRAME[k.DROPPED]])):
            desk = self.desk(*before, FRAME[k.KICKED], *after)
            with self.subTest(name):
                self.stopped(desk, k.KICKED)
                self.assertEqual(([TITLE_CLICK] * bool(before), k.KICKED), (desk.sent, k.held().kind))
            self.clean()

    def test_he_closed_the_box_and_went_in_himself(self):
        """看到过一眼，可后来认出人在游戏里面：是他自己登进去的，照常走回大世界。"""
        desk = self.desk(FRAME[k.KICKED], until(BAG, ESC), WORLD)
        desk.enter()
        self.assertEqual(([ESC], None), (desk.sent, k.held()))
        desk = self.desk(FRAME[k.KICKED], until(BAG, ESC), *[BLACK] * 200)
        self.assertNotIn("在别的设备上登录了", self.stopped(desk))
        self.assertIsNone(k.held())

    def test_cut_off_and_somebody_closed_that_box(self):
        """点了「开始旅程」以后断线，框被人点掉了：回到标题页再进一次，和软件自己关的一样。做到一半才来的也说得清。"""
        for midway in (False, True):
            desk = self.counted((TITLE, 1), LOADING, FRAME[k.DROPPED], (TITLE, 2), LOADING, WORLD) if not midway else self.counted(FRAME[k.DROPPED], (TITLE, 1), LOADING, WORLD)
            with self.subTest(midway=midway):
                desk.enter(midway=midway)
                self.assertEqual([TITLE_CLICK] * (1 if midway else 2), desk.real)

    def test_another_box_right_after_the_one_that_was_closed(self):
        """刚关掉一个，紧跟着弹出来的是另一种：说的是它的缘故，不是「软件没能关掉，请点 ×」。"""
        for first, second in ((k.DROPPED, k.KICKED), (k.DROPPED, k.BARRED), (k.KICKED, k.UPKEEP)):
            if first != k.DROPPED:
                k.stop(k.Out(first))
                k.go_on()
            desk = self.desk(until(FRAME[first], CROSS), FRAME[first], FRAME[second])
            with self.subTest(first=first, second=second):
                self.stopped(desk, second)
                self.assertEqual(([CROSS], second), (desk.sent, k.held() and k.held().kind))
            self.clean()

    def test_one_look_like_a_cut_off_and_two_that_say_otherwise(self):
        """头一眼认岔了像断线，后两眼看清是说不清的：照说不清的停，不能自己登回去。"""
        clear = shown(box("您已断开连接", "原因：账号在别处使用"))
        for views in ([FRAME[k.DROPPED], clear, clear], [clear, clear, FRAME[k.DROPPED]], [clear, FRAME[k.DROPPED], FRAME[k.DROPPED]]):
            desk = self.desk(*views)
            self.stopped(desk, k.OTHER)
            self.assertEqual([], desk.sent)
            self.clean()

    def test_money_on_the_same_screen(self):
        """框后面正开着付款、验证的画面：一个键都不按，× 也不去点。平常归软件关的那几种也一样。"""
        for kind in FRAME:
            for text, x, y in (("立即支付", .5, .7), ("请完成人脸验证", .5, .75), ("购买", .8, .9), ("￥68", .85, .5)):
                view = box(*LINES[kind])
                view = shown(replace(view, words=(*view.words, pages.Word(text, x, y))))
                for told in (False, True):
                    if told:
                        k.stop(k.Out(kind))
                        k.go_on()
                    desk = self.desk(view)
                    with self.subTest(kind, text=text, told=told):
                        self.stopped(desk)
                        self.assertEqual([], desk.sent)
                        self.found.assert_not_called()
                    self.clean()

    def test_the_picture_is_kept_after_the_hold_and_never_while_he_signs_in(self):
        """硬盘满了存不下图，也不能耽误拦着。等他登录时弹出来的不留图：上面可能有手机尾号。"""
        held, desk = [], self.desk(FRAME[k.KICKED])
        launch.save_shot.side_effect = lambda frame: held.append(k.held())
        self.stopped(desk, k.KICKED)
        self.assertEqual([k.KICKED], [out.kind for out in held])
        self.clean()
        desk = self.desk(*[LOGIN] * 6, FRAME[k.KICKED])
        self.stopped(desk, k.KICKED)
        launch.save_shot.assert_not_called()

    def test_the_game_cannot_be_brought_to_the_front(self):
        """该替他关，可是游戏切不到最前面：不点，也不能一直转下去。"""
        desk = self.desk(FRAME[k.DROPPED])
        desk.game["foreground"] = False
        desk.call = desk.try_call = lambda cmd, call=desk.call, **args: {"ok": True} if cmd == "front" else call(cmd, **args)
        self.assertIn("最前面", self.stopped(desk))
        self.assertEqual([], desk.sent)
        self.assertLess(desk.now, 200)

    def test_the_game_is_gone_right_after_the_box(self):
        """软件自己开起来的，看到一眼框游戏就没了：到了时限要停，不能一直转。"""
        desk, looks = self.desk(BLACK, FRAME[k.DROPPED], opened=False), []

        def look():
            looks.extend([1] * (desk.target is launch.GAME_WINDOW))
            if len(looks) == 2:
                desk.game["exists"] = False
        desk.on_look = look
        self.stopped(desk)
        self.assertLess(desk.now, 400)

    def test_maintenance_is_not_tried_again_and_again(self):
        desk = self.desk(ON_TITLE, LOADING, FRAME[k.UPKEEP])
        self.assertEqual("游戏服务器在维护，开了以后再点一次开始。", self.stopped(desk, k.UPKEEP))
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_an_update_is_told_the_way_it_always_was(self):
        desk = self.desk(FRAME[k.UPDATE])
        with self.assertRaises(launch.UpdateRequired) as caught:
            desk.enter()
        self.assertEqual(([], "update"), (desk.sent, classify(caught.exception)))

    def test_other_servers_are_told_too(self):
        desk = self.desk(shown(box("重複ログインが検出されました。", "お知らせをご確認ください。", head="ログアウト")))
        self.stopped(desk, k.KICKED)
        self.assertEqual([], desk.sent)
        self.clean()
        for lines, head in ((("您已斷開連線", "原因：連結心跳超時", "網路異常，請重新登入遊戲"), "退出登入"),
                            (("接続が切断されました。", "通信がタイムアウトしました。", "お知らせをご確認ください。"), "ログアウト")):
            desk = self.desk(shown(box(*lines, head=head)))                  # 外服一下都不点，断线的也不替他关
            self.assertIn("掉线", self.stopped(desk, k.DROPPED))
            self.assertEqual([], desk.sent)
            self.clean()

    # ---- 用户听过以后，自己又点了开始 ----

    def test_started_again_by_himself_the_old_box_is_closed_and_in_it_goes(self):
        for kind in (k.KICKED, k.UPKEEP):
            self.stopped(self.desk(FRAME[kind]), kind)
            doing = [True]
            k.go_on(lambda: doing[0])
            desk = self.desk(until(FRAME[kind], CROSS), FRAME[kind], ON_TITLE, LOADING, WORLD)          # 点完以后框还要淡出一会儿
            with self.subTest(kind):
                desk.enter()
                self.assertEqual([CROSS, TITLE_CLICK], desk.sent)
                doing[0] = False
                self.assertIsNone(k.held(), "进去过了，这一趟跑完也不再拦")

    def test_the_old_box_is_misread_for_a_moment(self):
        """他听过被顶、又点了开始。旧框头一眼认岔了，后面几眼认清还是它：照样替他关掉、进去，不能到了标题页又停一次。"""
        self.stopped(self.desk(FRAME[k.KICKED]), k.KICKED)
        k.go_on()
        desk = self.desk(shown(box("重夏登录")), until(FRAME[k.KICKED], CROSS), ON_TITLE, LOADING, WORLD)
        desk.enter()
        self.assertEqual([CROSS, TITLE_CLICK], desk.sent)

    def test_kicked_off_again_right_away_stops_again(self):
        """那边还没退，刚进去又被顶：关过一次就不再关，停下重新等他。"""
        for between in ([], [ON_TITLE, LOADING], [ON_TITLE, *[LOADING] * 5]):
            self.stopped(self.desk(FRAME[k.KICKED]), k.KICKED)
            k.go_on()
            desk = self.desk(until(FRAME[k.KICKED], CROSS), *(between or [BLACK]), FRAME[k.KICKED])
            with self.subTest(len(between)):
                self.stopped(desk, k.KICKED)
                self.assertEqual([CROSS] + [TITLE_CLICK] * bool(between), desk.sent)
                self.assertEqual(k.KICKED, k.held().kind)
            self.clean()

    def test_the_old_box_was_gone_before_he_started_again(self):
        """旧框他自己关掉了，或者游戏是重新开的。进去的路上又弹一个：那边刚登回来，是新的一次。当成旧的关掉再进，就又把那边挤下线。"""
        for kind in (k.KICKED, k.UPKEEP):
            for name, views, more, sent in (("停在标题页", [ON_TITLE, LOADING], {}, [TITLE_CLICK]), ("他自己点进去了", [BLACK, LOADING], {}, []),
                                            ("游戏重新开的", [BLACK], dict(opened=False), [("launch", "launcher.exe"), LAUNCHER_CLICK])):
                self.stopped(self.desk(FRAME[kind]), kind)
                k.go_on()
                desk = self.desk(*views, FRAME[kind], **more)
                with self.subTest(name, kind=kind):
                    self.stopped(desk, kind)
                    self.assertEqual(sent, desk.sent)
                self.clean()
        self.stopped(self.desk(FRAME[k.KICKED]), k.KICKED)
        k.go_on()
        self.desk(WORLD).enter()
        self.assertIsNone(k.left_over(), "人已经在大世界了")

    def test_another_kind_of_box_is_not_the_one_he_heard_about(self):
        """听过「在维护」又点了开始，进去却是被顶：这个他还没听过，先告诉他。"""
        for told, now in ((k.UPKEEP, k.KICKED), (k.KICKED, k.BARRED), (k.KICKED, k.OTHER)):
            self.stopped(self.desk(FRAME[told]), told)
            k.go_on()
            desk = self.desk(FRAME[now])
            with self.subTest(told=told, now=now):
                self.stopped(desk, now)
                self.assertEqual([], desk.sent)
            self.clean()

    def test_box_that_will_not_go_away(self):
        """× 点了没反应，或者找不着它：请他自己关，说清在哪。不一直点。"""
        for there in ((.744, .393), None):
            self.found.return_value = there
            self.stopped(self.desk(FRAME[k.KICKED]), k.KICKED)
            k.go_on()
            desk = self.desk(FRAME[k.KICKED])
            with self.subTest(there=there):
                said = self.stopped(desk)
                self.assertIn("右上角的 ×", said)
                self.assertEqual("popup", classify(said))
                self.assertLessEqual(len(desk.sent), 2)
                self.assertLess(desk.now, 30)
                self.assertEqual(k.KICKED, k.held().kind)
                self.clean()

    def test_account_trouble_is_left_for_him_to_look_at(self):
        """游戏说账号、客户端有问题：他又点了开始也不替他关，告诉他自己关。他登进去看过了，框没了，才照常跑。"""
        for kind in (k.BARRED, k.OTHER):
            self.stopped(self.desk(FRAME[kind]), kind)
            k.go_on()
            desk = self.desk(FRAME[kind])
            said = self.stopped(desk)
            self.assertIn("点它右上角的 ×", said)
            self.assertEqual(("popup", [], kind), (classify(said), desk.sent, k.held().kind))
            k.go_on()
            desk = self.desk(WORLD)
            desk.enter()
            self.assertIsNone(k.held())

    # ---- 断线的可以自己回去 ----

    def test_cut_off_goes_back_in_by_itself(self):
        desk = self.desk(until(FRAME[k.DROPPED], CROSS), ON_TITLE, LOADING, WORLD)
        desk.enter()
        self.assertEqual([CROSS, TITLE_CLICK], desk.sent)
        self.assertIsNone(k.held())
        self.assertIn("掉线", desk.logs)

    def test_cut_off_wherever_it_shows_up(self):
        """正要点标题的那一眼、往大世界走着、快到三分钟的那一刻断的线，都一样：关掉，重新进去，不能说成别的就停了。"""
        again = [until(FRAME[k.DROPPED], CROSS), ON_TITLE, LOADING, WORLD]
        for name, views, sent in (("点标题之前再看的那一眼", [TITLE], []), ("走回大世界的路上", [until(BAG, ESC)], [ESC]), ("快到三分钟", [LOADING] * 105, [])):
            for late in (0., .3, .6, .9, 1.2):
                desk, wait = self.desk(*views, *again), [late]
                desk.on_look = lambda: wait and desk.sleep(wait.pop())
                with self.subTest(name, late=late):
                    desk.enter()
                    self.assertEqual([*sent, CROSS, TITLE_CLICK], desk.sent)

    def test_cut_off_while_getting_in(self):
        """点了「开始旅程」以后才断的：关掉以后回到标题页，要再点一次。"""
        desk = self.desk(ON_TITLE, LOADING, until(FRAME[k.DROPPED], CROSS), NS(view=TITLE, action="又点了"), LOADING, WORLD)
        pressed = desk.press

        def press(cmd, **args):
            got = pressed(cmd, **args)
            if desk.sent.count(TITLE_CLICK) == 2:
                desk.sent.append("又点了")
            return got
        desk.helper.call.side_effect = press
        desk.enter()
        self.assertEqual([TITLE_CLICK, CROSS, TITLE_CLICK, "又点了"], desk.sent)

    def test_cut_off_again_and_again_has_an_end(self):
        desk = self.desk(FRAME[k.DROPPED])
        desk.views = [NS(view=FRAME[k.DROPPED], action="一"), *[LOADING] * 6, NS(view=FRAME[k.DROPPED], action="二"), *[LOADING] * 6, FRAME[k.DROPPED]]
        pressed = desk.press

        def press(cmd, **args):
            got = pressed(cmd, **args)
            if desk.sent[-1:] == [CROSS]:
                desk.sent[-1] = "一" if "一" not in desk.sent else "二"
            return got
        desk.helper.call.side_effect = press
        said = self.stopped(desk, k.DROPPED)
        self.assertIn("『链接心跳超时』", said)
        self.assertEqual(["一", "二"], desk.sent)

    def test_nothing_is_clicked_when_the_buttons_are_left_to_him(self):
        """关着「自动启动并进入大世界」的，断了线也不自己回去。"""
        for kind in (k.DROPPED, k.KICKED, k.UPKEEP):
            desk = self.desk(FRAME[kind])
            self.stopped(desk, kind, entry=False)
            k.go_on()
            again = self.desk(FRAME[kind])                                   # 他又点了开始，软件还是不关：再说一遍缘故没有用，告诉他自己关
            with self.subTest(kind):
                self.assertIn("点它右上角的 ×", self.stopped(again, entry=False))
                self.assertEqual(([], []), (desk.sent, again.sent))
            self.clean()

    def test_cut_off_on_the_way_out_of_home(self):
        """出家园的时候断了线，关掉框重新进去，人又在家园里：照样按 H 出来，不能当成已经出来过了。"""
        desk = self.counted((HOME, 1), (LEAVE, 2), LOADING, (FRAME[k.DROPPED], 3), (TITLE, 4), LOADING, (HOME, 5), (LEAVE, 6), LOADING, WORLD)
        desk.enter()
        self.assertEqual([PRESS_H, LEAVE_CLICK, CROSS, TITLE_CLICK, PRESS_H, LEAVE_CLICK], desk.real)

    # ---- 半路上突然到了标题页 ----

    def test_title_page_nobody_can_explain(self):
        """跑到一半人到了标题页，游戏还是那一个：框没看到就没了（谁按掉的不知道），多半是被顶。不自己进去。"""
        desk = self.desk(TITLE)
        said = self.stopped(desk, k.OTHER, midway=True)
        self.assertEqual([], desk.sent)
        self.assertEqual(said, k.why())
        self.assertNotIn("『", said)

    def test_he_signed_in_himself_halfway(self):
        """半路掉到登录页，请他登好、说好了会接着进：出来的标题页就说得清了，不能又说号被退出来了。"""
        desk = self.desk(*[LOGIN] * 6, ON_TITLE, LOADING, WORLD)
        desk.enter(midway=True)
        self.assertEqual([TITLE_CLICK], desk.sent)

    def test_the_helper_breaks_after_it_opened_the_game_itself(self):
        """半路游戏闪退，软件自己重新开起来，加载时助手断了一下，从头再看：标题页是新开的游戏的，照常进。"""
        from ok.child_session.protocol import AgentError
        self.enterContext(patch("src.kibo.helpers_alive.KEEPER", Mock(watching=True, broken=False)))
        desk, left = self.desk(LOADING, ON_TITLE, LOADING, WORLD, opened=False), [AgentError("cannot reach")]
        desk.helper.regain = Mock()

        def look():
            if desk.target is launch.GAME_WINDOW and left:
                raise left.pop()
        desk.on_look = look
        call = desk.call
        desk.call = desk.try_call = lambda cmd, **args: dict(ok=True) if cmd == "ping" else call(cmd, **args)
        desk.enter(midway=True)
        self.assertEqual([("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK], desk.sent)
        desk.helper.regain.assert_called_once()

    def test_the_helper_breaks_right_after_the_box_was_seen(self):
        """看到一眼框，助手就断了。等它接上的时候他点了停止，或者一直接不上：一样要拦上，说的也是被顶。"""
        from ok.child_session.protocol import AgentError
        from src.kibo import helpers_alive
        self.enterContext(patch("src.kibo.helpers_alive.KEEPER", Mock(watching=True, broken=False)))
        for error in (Stopped(), helpers_alive.HelperGone("后台桌面的助手一直没接上")):
            desk, left = self.desk(FRAME[k.KICKED], TITLE), [AgentError("cannot reach")]
            grab = desk.frame
            desk.frame = lambda: grab() if len(desk.views) == 2 or not left else (_ for _ in ()).throw(left.pop())
            desk.helper.regain = Mock(side_effect=error)
            with self.subTest(type(error).__name__), self.assertRaises(Stopped if isinstance(error, Stopped) else launch.SignedOut):
                desk.enter()
            desk.helper.regain.assert_called_once()
            self.assertEqual(([], k.KICKED), (desk.sent, k.held().kind))
            self.clean()

    def test_title_page_that_can_be_explained(self):
        """刚开跑停在标题页、游戏崩了重新开起来的、断线的框是软件自己关的：照常点进去。"""
        for name, views, more, sent in (("刚开跑", [ON_TITLE, LOADING, WORLD], {}, [TITLE_CLICK]),
                                        ("崩了重开", [ON_TITLE, LOADING, WORLD], dict(midway=True), [("launch", "launcher.exe"), LAUNCHER_CLICK, TITLE_CLICK]),
                                        ("断线", [until(FRAME[k.DROPPED], CROSS), ON_TITLE, LOADING, WORLD], dict(midway=True), [CROSS, TITLE_CLICK])):
            desk = self.desk(*views, opened=name != "崩了重开")
            with self.subTest(name):
                desk.enter(**more)
                self.assertEqual(sent, desk.sent)


# ---- 正在跑图的时候 ----

def words_on(image, *lines):
    """框架认出来的字，带像素位置。"""
    h, w = image.shape[:2]
    rows = [("退出登录", .309, .405), *((line, .5, .48 + .04 * i) for i, line in enumerate(lines))]
    return [NS(name=text, x=x * w - 20, y=y * h - 10, width=40, height=20) for text, x, y in rows]


class RunTests(Held):
    """KiboRouteTask 的那几样。任务是壳子，画面是画出来的，钟自己拨。"""

    def setUp(self):
        super().setUp()
        from src.tasks import KiboRouteTask as module
        self.module, self.Route = module, module.KiboRouteTask
        self.enterContext(patch.object(module.time, "monotonic", lambda: self.now))

    def run_(self, *lines, image=None, still=False, child=True):
        image = picture() if image is None else image
        task = self.Route.__new__(self.Route)
        task.config, task._run_summary, task._refresh_enabled, task._holding = {launch.RISK: True}, None, False, False
        vars(task).update(_child=NS(call=self.sent) if child else None, _pressed=set(), log_info=lambda *a, **more: self.said.append(a[0]))
        task.ocr = self.ocr(words_on(image, *lines))
        self.enterContext(patch.object(self.Route, "executor", NS(_last_frame=image, next_frame=lambda time_out: None if still else image, check_enabled=lambda **_: None),
                                       create=True))
        self.enterContext(patch.object(self.Route, "enabled", True, create=True))
        return task

    def sent(self, cmd, **more):
        self.pressed.append((cmd, more.get("key")))
        return {}

    def ocr(self, boxes):
        def read(*_, **__):
            self.reads += 1
            return boxes
        return read

    pressed, said, reads = [], [], 0

    def fresh(self, *lines, **more):
        self.pressed, self.said, self.reads = [], [], 0
        return self.run_(*lines, **more)

    def test_seen_as_soon_as_the_position_is_gone_and_no_key_goes_out_after_that(self):
        """原来飞着被顶，软件会按空格、按 M 一两分钟，不知道会不会把那个框按掉。"""
        for lines, kind in ((("重复登录",), k.KICKED), (("客户端行为检测异常", "断开连接"), k.BARRED), (("玩家已下线",), k.OTHER), (("服务器维护中",), k.UPKEEP)):
            for more in ({}, dict(still=True), dict(child=False)):
                task = self.fresh(*lines, **more)
                with self.subTest(kind=kind, **more):
                    with self.assertRaises(launch.SignedOut) as caught:
                        task._box_up()
                    self.assertEqual(k.Out(kind).case, classify(caught.exception))
                    for press in (lambda: task._hold_forward(True), task._refresh_guard, lambda: task._refresh_guard(clicking=True), task._require_front):
                        with self.assertRaises(launch.SignedOut):         # 半路上哪里把它吞掉了也没关系：起步、每一下按键和点击之前都过这一关
                            press()
                    self.assertEqual([], self.pressed)
                    self.clean()

    def test_every_place_that_waits_for_a_picture_looks_for_it(self):
        """等传送加载、补飞要点之前：这些地方不看定位。原来要过好几分钟才问得出来，补飞的干脆当成跑完了。断线的接回来以后，这一步重来。"""
        summary = NS(check=lambda: None, stop=Mock(side_effect=AssertionError("说成是补飞的事了")))
        for name, wait in (("等加载", lambda task: task._await_world_after_transfer()), ("补飞", lambda task: task._verify_backfill_screen(summary))):
            for lines, error in ((("重复登录",), launch.SignedOut), (("您已断开连接", "原因：链接心跳超时"), self.module.Rejoined)):
                task, back = self.fresh(*lines), Mock()
                vars(task).update(_transfer_pending=True, _moving=name == "等加载", next_frame=lambda: None, sleep=lambda seconds: None, _restore_game=back)
                with self.subTest(name, lines=lines):
                    with self.assertRaises(error):
                        wait(task)
                    self.assertEqual([dict(known=True)] * (error is self.module.Rejoined), [call.kwargs for call in back.call_args_list])
                    self.assertEqual([], self.pressed)
                self.clean()

    def test_cut_off_while_flying_moving_or_fighting(self):
        """断了线就接回来：飞着的接着飞，重新进去的那一两分钟不算在这一程头上；传送到一半的接不上，从头来；刚落地、正上坐骑的也接，不能对着框按 M。
        打群落打着、等重生、等人回答的只说没定位：它自己会来接，两边都接的话，次数算两回，第二次断线就说用完了。"""
        there, gone, looks = NS(located=True), NS(located=False), []
        locator = NS(state=lambda: looks.append(1) or NS(located=len(looks) % 3 == 0))
        for where, back, error in ((dict(_in_navigation=True), True, None), (dict(_moving=True), True, self.module.Rejoined), ({}, True, None),
                                   (dict(hunt="在打"), False, None), (dict(hunt="在打", _in_navigation=True), True, None), (dict(hunt="在打", _moving=True), True, self.module.Rejoined)):
            task, restore = self.fresh("您已断开连接", "原因：链接心跳超时"), Mock(side_effect=lambda **_: setattr(self, "now", self.now + 90))
            vars(task).update(dict(hunt=None, _refresh_paused=5., _route_locator=locator), **where, _restore_game=restore)
            looks.clear()
            with self.subTest(where), patch.object(self.module.time, "sleep", lambda seconds: setattr(self, "now", self.now + seconds)):
                self.assertFalse(task._came_back(there))
                self.assertEqual(0, self.reads, "有定位的不去看")
                if error:
                    with self.assertRaises(error):
                        task._came_back(gone)
                else:
                    self.assertIs(back, task._came_back(gone))
                    self.assertAlmostEqual(5 + 90 * back + .6 * ("_in_navigation" in where), task._refresh_paused, delta=.01)
                    self.assertEqual(3 * ("_in_navigation" in where), len(looks), "飞着的要等定位认出来")
                self.assertEqual(int(back), restore.call_count)
            task = self.fresh("重复登录")
            vars(task).update(where)
            with self.subTest(where, kind=k.KICKED), self.assertRaises(launch.SignedOut):
                task._came_back(gone)
            self.clean()

    def test_located_means_he_is_in(self):
        """用自己的桌面玩、坐骑格是「自动」的，开跑时不看人在不在大世界。跑着认出了位置，他点的开始就算数了，这一趟完了不能又说号没登回来。
        请他动过一次手以后，人又回到大世界了：再停在标题页，还是半路被退出来的，不能自己登回去。"""
        k.stop(k.Out(k.KICKED))
        doing = [True]
        k.go_on(lambda: doing[0])
        task = self.fresh(child=False)
        task._entered = False
        self.assertFalse(task._came_back(NS(located=True)))
        doing[0] = False
        self.assertEqual((None, True), (k.held(), task._entered))

    def test_a_transfer_cut_in_the_middle_is_not_a_failed_one(self):
        """传送到一半断线、接回来了：从头再传一次，不记成传送失败。又断一次的才往外说。"""
        for cuts, tries, failed in ((1, 2, 0), (2, 2, 1)):
            task, window = self.fresh(), NS(failures=0)
            results = [self.module.Rejoined("断过")] * cuts + ["到了"]
            vars(task).update(_teleport_to_start=Mock(side_effect=results), _transfer_window=window, _transfer_failures=0)
            with self.subTest(cuts):
                if failed:
                    with self.assertRaises(self.module.Rejoined):
                        task._transfer(None, None)
                else:
                    self.assertEqual("到了", task._transfer(None, None))
                self.assertEqual((tries, failed, failed), (task._teleport_to_start.call_count, window.failures, task._transfer_failures))
        for lines, tries, failed in ((("您已断开连接", "原因：链接心跳超时"), 2, 0), (("骑乘",), 1, 1)):              # 开着大地图时断的，报的是「没认出地图」
            task, back = self.fresh(*lines), Mock()
            if tries == 1:
                task.ocr = self.ocr([])
            vars(task).update(_teleport_to_start=Mock(side_effect=[RuntimeError("未确认地图标题"), "到了"]), _transfer_failures=0, _restore_game=back)
            with self.subTest(lines):
                if failed:
                    with self.assertRaisesRegex(RuntimeError, "未确认地图标题"):
                        task._transfer(None, None)
                else:
                    self.assertEqual("到了", task._transfer(None, None))
                self.assertEqual((tries, failed, tries - 1), (task._teleport_to_start.call_count, task._transfer_failures, back.call_count))

    def test_a_slow_network_that_breaks_in_the_end(self):
        """左下角先显示延迟高，松了键等网络恢复；等着等着断了线，框弹出来：接回来就接着跑，不用干等满九十秒。被顶的当场停。"""
        for lines, error in ((("您已断开连接", "原因：链接心跳超时"), None), (("重复登录",), launch.SignedOut)):
            task, back = self.fresh(*lines), Mock()
            vars(task).update(_lag_bad=1, _lag_next=0., _lag_seen=True, _restore_game=back, _lag_read=lambda frame=None: float("inf") if self.now < 1002 else None)
            began = self.now = 1000.
            with self.subTest(lines), patch.object(self.module.time, "sleep", lambda seconds: setattr(self, "now", self.now + seconds)):
                if error:
                    with self.assertRaises(error):
                        task._lag_guard()
                else:
                    self.assertTrue(task._lag_guard())
                    back.assert_called_once_with(known=True)
                self.assertLess(self.now - began, 10)
            self.clean()

    def test_the_locator_got_the_picture(self):
        """画面一动不动，弹出来的那一张给了定位那边：跑图手里的还是大世界，要看两边里晚的那一张。"""
        from src.kibo import map_service
        for seen, got in (((picture(), 0., 200.), True), ((picture(), 0., 50.), False), ((None, 0., 0.), False)):
            task = self.fresh("您已断开连接", "原因：链接心跳超时", image=np.zeros((1080, 1920, 3), np.uint8), still=True)
            self.Route.executor._last_frame_time = 100.
            with patch.object(map_service, "_seen", seen), self.subTest(seen[2]):
                self.assertIs(got, task._box_up())

    def test_what_was_half_done_is_done_again(self):
        """传送到一半断了线，接回来以后：这一趟从头再做一遍，不算没飞到，也不整趟停掉。标记只在传送那一段里有。"""
        task, seen = self.fresh(), []
        vars(task).update(_prepare_game=lambda *a, **more: None, _entered=True)

        def step(self_, route, state, force=False, *, station=None):
            seen.append(vars(self_)["_moving"])
            if len(seen) == 1:
                KiboRouteTask._rejoin(self_)
            return "传送好了"
        KiboRouteTask = self.Route
        with patch.object(KiboRouteTask, "_teleport", step), patch.object(KiboRouteTask, "_helpers_back", return_value=False), patch("ok.og"):
            self.assertEqual("传送好了", task._through_break(lambda: task._teleport_to_start(None, None)))
            self.assertEqual(([True, True], False), (seen, vars(task)["_moving"]))
            self.now += 200
            with self.assertRaisesRegex(RuntimeError, "别的缘故"):
                task._through_break(Mock(side_effect=RuntimeError("别的缘故")))       # 过去好一会儿了，不能还赖在断线头上

    def test_at_four_in_the_morning(self):
        """4 点那十分钟，小地图没了就当成月卡、奖励画面，松开键请他去关。其实是号被退出来了：要说得出来，要拦着。"""
        task = self.fresh("重复登录")
        vars(task).update(_refresh_enabled=True, _in_navigation=True, _refresh_paused=0., next_frame=picture, logger=Mock())
        with patch.object(self.module, "datetime", NS(now=lambda zone: NS(hour=4, minute=5))), patch("bsm.calibrate.detect_minimap", return_value=None), \
                patch("src.kibo.map_service.MapService"), patch.object(self.Route, "_refresh_reference", return_value=None), self.assertRaises(launch.SignedOut):
            task._refresh_guard()
        self.assertEqual(([("release_all", None)], k.KICKED), (self.pressed, k.held().kind))
        self.clean()
        task, seen = self.fresh("您已断开连接", "原因：链接心跳超时"), [None]
        back = Mock(side_effect=lambda **_: seen.__setitem__(0, object()))
        vars(task).update(_refresh_enabled=True, _in_navigation=True, _refresh_paused=0., next_frame=picture, logger=Mock(), _restore_game=back)
        with patch.object(self.module, "datetime", NS(now=lambda zone: NS(hour=4, minute=5))), patch("bsm.calibrate.detect_minimap", side_effect=lambda frame: seen[0]), \
                patch("src.kibo.map_service.MapService"), patch.object(self.Route, "_refresh_reference", return_value=None), patch.object(self.module.time, "sleep"):
            self.assertTrue(task._refresh_guard(), "断了线的接回来，接着跑，不抛错：打群落的时候没有人接得住")
        back.assert_called_once_with(known=True)

    def test_the_others_that_end_the_run_press_nothing_either(self):
        """要更新的；用自己的桌面玩、断了线的，软件不替他重新进去。"""
        for lines, child, error in ((("资源需要更新",), True, launch.UpdateRequired), (("您已断开连接", "原因：链接心跳超时"), False, launch.LaunchPaused)):
            task = self.fresh(*lines, child=child)
            with self.subTest(lines):
                with self.assertRaises(error) as caught:
                    task._box_up()
                self.assertEqual("update" if child else "dropped", classify(caught.exception))
                with self.assertRaisesRegex(error, str(caught.exception)):
                    task._hold_forward(True)
                self.assertEqual(([], None), (self.pressed, k.held()))

    def test_looking_costs_little(self):
        night = np.full((1080, 1920, 3), 40, np.uint8)
        task = self.fresh("重复登录", image=night)
        for _ in range(20):
            self.assertFalse(task._box_up())
            self.now += .1
        self.assertEqual(0, self.reads, "没有那块白的，不去认字")
        task = self.fresh("骑乘")                                         # 一片白，字却不是：隔好几秒才认一回
        task.ocr = self.ocr([])
        for _ in range(60):
            self.assertFalse(task._box_up())
            self.now += .1
        self.assertLessEqual(self.reads, 3)

    def test_no_picture_at_all(self):
        """游戏卡住、截图正被占着：不算看见了什么，也不能抛出去把飞着的这一段打断。取画面的时候要记着，卡久了好松开前进。"""
        from ok.task.exceptions import CaptureBusyException, CaptureException
        for error in (CaptureBusyException("忙"), CaptureException("没有")):
            task, noted = self.fresh(image=np.zeros((1080, 1920, 3), np.uint8)), []

            def grab(time_out):
                noted.append(task._shooting)
                self.now += 4
                raise error
            self.Route.executor.next_frame = grab
            self.assertFalse(task._box_up())
            self.assertEqual(([self.now - 4], None), (noted, task._shooting))
            self.assertFalse(task._box_up())
            self.assertEqual(1, len(noted), "刚等了四秒的，先别又去等")

    def test_cut_off_is_told_to_the_caller(self):
        task = self.fresh("您已断开连接", "原因：链接心跳超时")
        self.assertTrue(task._box_up())
        self.module._check_route_active(task)                             # 要重新进去，手还得能用

    def test_asked_why_the_game_is_gone(self):
        """_game_lost 问过以后就会去重开游戏：被顶、被查的不许走到那一步。用自己的桌面玩的也要问。"""
        for back in (True, False):
            with patch("src.kibo.map_service.uses_child_session", return_value=back), patch("ok.og") as og:
                og.device_manager.child_session_client.return_value.call.return_value = {"exists": True}
                for lines, error in ((("重复登录",), launch.SignedOut), (("服务器维护中",), launch.SignedOut), (("资源需要更新",), launch.UpdateRequired)):
                    task = self.fresh(*lines)
                    task.next_frame = picture
                    with self.subTest(lines, back=back), self.assertRaises(error):
                        task._game_lost()
                    self.clean()
                task = self.fresh("重复登录")                               # 一动不动的画面不给新的：最后那张就是现在的样子
                task.next_frame = lambda: None
                with self.assertRaises(launch.SignedOut):
                    task._game_lost()
                self.clean()
                task = self.fresh("您已断开连接", "原因：链接心跳超时")
                task.next_frame = picture
                self.assertEqual("游戏掉线了" if back else None, task._game_lost())
                for words, lost in ((("AppVer:1.0.0.30", "适龄提示", "重新连接"), False), (("网络连接失败", "重新连接", "取消"), True)):       # 标题页的入口有时就写「重新连接」：说不清怎么到的，不算掉线
                    task = self.fresh()
                    task.next_frame, task.ocr = picture, self.ocr([NS(name=text, x=900, y=800 - 40 * i, width=120, height=30) for i, text in enumerate(words)])
                    self.assertEqual("游戏掉线了" if back and lost else None, task._game_lost(), words)

    def test_the_run_is_not_reopened(self):
        """崩溃重开那条路：问出来是被顶，整趟停，不重开。"""
        task = self.fresh("重复登录")
        task.next_frame = picture
        with patch("src.kibo.map_service.uses_child_session", return_value=True), patch("ok.og") as og, patch.object(self.Route, "_restore_game") as restore:
            og.device_manager.child_session_client.return_value.call.return_value = {"exists": True}
            with self.assertRaises(launch.SignedOut):
                task._recover_game("第 2/8 段")
        restore.assert_not_called()

    def test_coming_back_from_the_middle_is_told_apart_from_the_start(self):
        task, asked = self.fresh(), []
        task._prepare_game = lambda *a, **more: asked.append(more["midway"])
        with patch("ok.og"):
            for more in ({}, {}, dict(reserved=True), dict(known=True)):     # 刚开跑；跑到一半定不了位；问清了是掉线、闪退；看见了断线的框
                task._restore_game(**more)
        self.assertEqual([False, True, False, False], asked)

    def test_getting_back_in_ends_the_run_as_well(self):
        """半路重新进游戏时看见的。打群落的手把别的停法当成「等人帮一下，再点继续」，这一种不等：下一个键就停。"""
        for error in (launch.SignedOut("某一句"), launch.LaunchPaused("请先登录")):
            task, told = self.fresh(), {}
            task.info_set, task._entered = told.__setitem__, True
            with self.subTest(str(error)), patch("src.kibo.camera.enter_world", side_effect=error), patch("ok.child_session.win_api.child_session_id", return_value=2):
                with self.assertRaises(launch.LaunchPaused):
                    task._prepare_game(None, lambda: True, task._child)
                self.assertEqual(str(error), told["游戏准备"])
                self.assertEqual(isinstance(error, launch.SignedOut), task._entered, "请他动过手的，再回来停在标题页就不奇怪")
                if isinstance(error, launch.SignedOut):
                    with self.assertRaisesRegex(launch.SignedOut, "某一句"):
                        task._refresh_guard()
                else:
                    self.module._check_route_active(task)

    def test_the_front_page_is_told_why_wherever_it_stopped(self):
        """核对设置、认是哪个号的时候就停了的，跑图自己悄悄退了，没有总结可看。"""
        for out in (None, launch.SignedOut("某一句")):
            task, told = self.fresh(), {}
            task.info_set, task._child = told.__setitem__, None
            with patch.object(self.Route, "_run_route", lambda run: vars(run).update(_out=out)), patch("src.kibo.stall_watch.StallWatch"):
                task._run_watched()
            self.assertEqual({"游戏准备": "某一句"} if out else {}, told)

    def test_a_run_nobody_asked_for_does_not_start(self):
        """拦着的时候，命令行、别的地方自己开起来的跑图：连游戏都不看一眼，把缘故留在首页看得到的地方。"""
        task, told = self.fresh(), {}
        task.info_set = told.__setitem__
        k.stop(k.Out(k.KICKED, "重复登录"))
        with patch("src.kibo.consent.given", side_effect=AssertionError("走太远了")):
            self.assertIsNone(task._run_route())
        self.assertEqual(k.why(), told["游戏准备"])
        self.assertIn(k.why(), self.said)

    def test_parked_on_his_own_desktop(self):
        for lines, kind in ((("重复登录",), k.KICKED), (("您已断开连接", "原因：链接心跳超时"), k.DROPPED)):
            task = self.fresh(*lines, child=False)
            self.assertEqual(k.Out(kind).case, classify(task._parked(picture())))
            self.now += k.JUST_S + 1
        self.assertEqual(k.KICKED, k.held().kind)
        k.go_on()
        self.assertIn("请点它右上角的 ×，自己进到大世界", self.fresh("您已断开连接", "原因：链接心跳超时", child=False)._parked(picture()), "软件不替他关，再说一遍缘故没有用")

    def test_his_own_desktop_and_he_is_back_in_the_world(self):
        """他自己关掉框、回到大世界，点了开始：上次那个就算过去了，再弹的是新的一次。"""
        k.stop(k.Out(k.KICKED))
        k.go_on()
        task = self.fresh(child=False)
        front = NS(is_foreground=lambda: True)
        with patch.multiple(self.Route, create=True, hwnd=front, click=Mock(), sleep=Mock(), next_frame=lambda run: picture(), _wheel_requested=lambda run: False,
                            _route_screen_warning=lambda run, frame: None, _world_hud=lambda run, frame: True):
            task._take_over()
        self.assertIsNone(k.left_over())


class FrontPageTests(Film):
    def test_the_front_page_names_the_reason(self):
        """不能只写「停了」。还没起飞就停的没有总结，任务把那句写进「游戏准备」就够。"""
        for kind, case in ((k.KICKED, "kicked"), (k.BARRED, "barred"), (k.OTHER, "barred"), (k.UPKEEP, "upkeep"), (k.UPDATE, "update"), (k.DROPPED, "dropped")):
            said = k.words(k.Out(kind, "某一句话"))
            for flown in (False, True):
                with self.subTest(kind, flown=flown):
                    self.setUp()
                    self.start()
                    if flown:
                        self.fly(1, 5)
                    self.next(prepare=said)
                    got = self.finish(f"没跑完（{said}）：新芽山谷，用时 2 分钟，0/1 段到了终点，这趟没发现特殊奇波。" if flown else None)
                    self.assertEqual(("help", case), (got.id, got.case))
                    self.assertIn(TEXTS[f"case.{case}.short"], got.say)


if __name__ == "__main__":
    unittest.main()
