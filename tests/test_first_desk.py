"""第一次在哪里跑、「后台桌面」一页上面那一块：讲清两种的差别，头一次弄后台的几步自己打勾，每一处都退得回自己的桌面。

页面是框架自己那一份（_child_page 把碰得到这台电脑的地方换成了假的），状态机、外壳都是真的。"""
from dataclasses import replace
import shutil
import types
import unittest
from unittest.mock import patch

from tests import _child_page as child, _floating_env as env
from tests.test_home_panels import FIRST, FOUND, MAP, RISK, SOURCE, Board, clipped, inside, settle, words
from tests.test_shell import Shelled

load_tests = env.own_process(__name__)
BACK = dict(where="back", ran_before=False, risk=False, setup=frozenset({"where"}), desk_new=True, link="none", located=False, region=None)


def facts(**more):
    from tests.test_home_panels import facts as base
    return base(**more)


def child_opened():
    from src.kibo import child_apps
    return child_apps.opened_at


class Words(unittest.TestCase):
    """只算话，不开窗口。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def test_the_one_to_try_first_comes_first(self):
        """12-24 群里：很多人一打开就点了标着「推荐」的后台，然后卡在密码、卡在里面没有游戏。"""
        from src.ui.ui_state import view
        got = view(facts(ran_before=False, risk=False, where=None, setup=frozenset()))
        desk, back, watch = got.options
        self.assertEqual([("set_where", "desk"), ("set_where", "back"), ("watch_on", None)], [(one.do, one.arg) for one in got.options])
        self.assertEqual(["第一次先用这个", "用熟了再开", ""], [one.tag for one in got.options])
        self.assertEqual([True, False, False], [one.best for one in got.options], "只有一样是主色的")
        self.assertNotIn("推荐", " ".join(one.name + one.tag + one.note for one in got.options))
        for said in ("马上能用", "先别碰", "停下来等你", "3 分钟"):
            self.assertIn(said, desk.note)
        for said in ("接着用电脑", "几分钟", "密码", "另开一次游戏"):
            self.assertIn(said, back.note)
        self.assertNotIn("反复打奇波", desk.note + back.note, "两种都能打，不用在这里挑")

    def test_step_one_says_why_the_other_one_did_not_open(self):
        """选了后台、Windows 没让开的：以前只弹一句，几秒就没了。现在一直写在那一项上。"""
        from src.ui.desk import Desk
        from src.ui.ui_state import view
        new = facts(ran_before=False, risk=False, where=None, setup=frozenset())
        admin = view(replace(new, desk=Desk(on=False, refused="admin"))).options[1]
        self.assertEqual("restart_admin", admin.do)
        self.assertIn("管理员", admin.tag + admin.note)
        no = view(replace(new, desk=Desk(on=False, refused="no"))).options[1]
        self.assertEqual(("set_where", "back"), (no.do, no.arg), "还能再试一次")
        self.assertIn("家庭版", no.note)
        self.assertIn("一样能跑图", no.note)

    def steps(self, **desk):
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_steps
        return desk_steps(facts(**(BACK | dict(desk=Desk(**desk)))))

    def test_four_steps_tick_themselves(self):
        for desk, done, go in ((dict(on=False), 0, "desk_allow"), (dict(on=True), 1, "desk_login"), (dict(on=True, stage="going"), 1, None),
                               (dict(on=True, stage="password"), 1, "desk_password"), (dict(on=True, stage="saved"), 1, "desk_password"), (dict(on=True, stage="stuck"), 1, "see_desk"), (dict(on=True, stage="late"), 1, "see_desk"),
                               (dict(on=True, stage="late", helper="tried"), 1, "desk_helper"), (dict(on=True, stage="late", helper="denied"), 1, "desk_helper"), (dict(on=True, stage="late", helper="starting"), 1, "see_desk"), (dict(on=True, stage="unsure"), 1, "see_desk"),
                               (dict(on=True, stage="in"), 2, "desk_hands"), (dict(on=True, stage="in", game=True), 3, "desk_done")):
            with self.subTest(desk):
                rows = self.steps(**desk)
                self.assertEqual([True] * done + [False] * (4 - done), [row.done for row in rows])
                self.assertEqual([i == done for i in range(4)], [row.now for row in rows], "停在哪一步，只有一处")
                self.assertTrue(rows[done].note, "停着的那一步写着怎么办")
                self.assertEqual(go, rows[done].go and rows[done].go.do)
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_steps
        self.assertTrue(all(row.done for row in desk_steps(facts(**(BACK | dict(desk=Desk(on=True, stage="in", game=True), link="on", located=True))))))

    def test_what_blocks_each_step_is_said(self):
        self.assertIn("不是 PIN", self.steps(on=True, stage="password")[1].note)
        self.assertIn("没有密码", self.steps(on=True, stage="password")[1].note)
        self.assertIn("不是 PIN", self.steps(on=True, stage="stuck")[1].note)
        self.assertIn("管理员", self.steps(on=False, refused="admin")[0].note)
        self.assertEqual("restart_admin", self.steps(on=False, refused="admin")[0].go.do)
        self.assertIn("家庭版", self.steps(on=False, refused="no")[0].note)
        for own, said, go in (("game_here", "先把它关掉", "desk_check"), ("launcher_here", "退出启动器", "desk_check"), ("maybe_here", "好像", "desk_hands")):
            row = self.steps(on=True, stage="in", own=own)[2]
            self.assertIn(said, row.note)
            self.assertEqual(go, row.go.do)
            self.assertNotIn("再点开始", row.note, "这时候还没有「开始」可点")

    def test_only_a_guess_about_my_own_desktop_does_not_block(self):
        """别的服、别处装的，只是「好像」开着，本来也许能一起开：照样给「我来打开」，不能只剩一个点多少次都一样的「再看一次」。"""
        row = self.steps(on=True, stage="in", own="maybe_here")[2]
        self.assertEqual("我来打开", row.go.text)
        self.assertIn("不是的话，点「我来打开」", row.note)
        row = self.steps(on=True, stage="in", own="maybe_here", look_only=False)[2]
        self.assertNotIn("点「我来打开」", row.note, "已经点过了")
        self.assertIn("鼠标已经点得进画面了", row.note)

    def test_logged_in_but_the_helper_is_late_does_not_ask_for_a_password(self):
        for helper in ("", "starting", "denied", "tried"):
            row = self.steps(on=True, stage="late", helper=helper)[1]
            self.assertIn("登录好了", row.note)
            self.assertNotIn("填", row.note)
            self.assertNotIn("PIN", row.note)
        self.assertEqual("再试一次", row.go.text)
        self.assertIn("「再试一次」", row.note)

    def test_said_no_to_windows_is_not_told_as_tried_twice(self):
        row = self.steps(on=True, stage="late", helper="denied")[1]
        self.assertIn("没点「是」", row.note)
        self.assertNotIn("两次", row.note)

    def test_what_the_button_did_is_seen_on_the_page(self):
        """说不准的时候点了「再试一次」：正在起的写正在起、收起按钮；没成的写没成，给「停止」这条出路。"""
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_page
        row = {helper: desk_page(facts(**(BACK | dict(desk=Desk(on=True, stage="unsure", helper=helper, live=True))))).todo[1] for helper in ("", "starting", "tried", "denied")}
        self.assertEqual(4, len({one.note for one in row.values()}))
        self.assertIn("正在再起一次", row["starting"].note)
        self.assertIsNone(row["starting"].go)
        for said in ("又试了两次", "先填密码", "「再试一次」", "右边红色的「停止」"):
            self.assertIn(said, row["tried"].note)
        self.assertIn("没点「是」", row["denied"].note)
        for helper in ("", "tried", "denied"):
            self.assertEqual("desk_helper", row[helper].go.do)
        for one in row.values():
            self.assertNotIn("登录好了", one.note)

    def test_the_other_way_out_when_it_never_comes_up(self):
        """12-24 又一位：在里面开启动器弹「不支持该请求」。"""
        note = self.steps(on=True, stage="late", helper="tried")[1].note
        for said in ("不用在里面再开一个", "不支持该请求", "用我现在的桌面", "打包"):
            self.assertIn(said, note)

    def test_not_sure_is_said_as_not_sure(self):
        row = self.steps(on=True, stage="unsure")[1]
        for said in ("说不准", "输密码", "不是 PIN", "已经看到桌面"):
            self.assertIn(said, row.note)
        for never in ("没登录进去", "登录好了"):
            self.assertNotIn(never, row.note)

    def test_words_on_the_page_itself_point_at_what_is_below(self):
        """人已经在「后台桌面」页上了，不再叫他去看那一页。"""
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_page, desk_steps
        for stage in ("stuck", "late", "unsure"):
            with self.subTest(stage):
                f = facts(**(BACK | dict(desk=Desk(on=True, stage=stage, live=True))))
                self.assertIn("那一页", desk_steps(f)[1].note)
                self.assertNotIn("那一页", desk_page(f).todo[1].note)
                self.assertIn("「再试一次」" if stage == "unsure" else "红色的「停止」", desk_page(f).todo[1].note)
        self.assertEqual("desk_helper", desk_page(f).todo[1].go.do, "看得到桌面的，就在这里再试")

    def test_the_game_on_my_own_desktop_is_said_before_signing_in(self):
        """不等他登录完才说。"""
        self.assertIn("自己的桌面", self.steps(on=True, own="game_here")[1].note)
        self.assertNotIn("自己的桌面", self.steps(on=True, own="maybe_here")[1].note)
        self.assertNotIn("自己的桌面", self.steps(on=True)[1].note)

    def test_the_password_he_just_typed_may_be_wrong(self):
        self.assertIn("刚才填的密码不对", self.steps(on=True, stage="saved")[1].note)

    def test_each_way_of_not_getting_in_has_its_own_words(self):
        """12-24 玩家日志：不管哪种失败都叫人「填密码」，没设密码的人越填越锁，远程桌面服务没开的人填什么都没用。照 Windows 给的代码说。"""
        for code, said, never, go, saved_go in (
                (2055, ("没登录进去（代码 2055）", "密码不对", "登录这台电脑的密码", "不是 PIN"), (), "desk_password", "desk_password"), (3079, ("（代码 3079）", "没有密码", "重启电脑"), ("不是 PIN",), "desk_login", "desk_login"),
                (3335, ("（代码 3335）", "锁了", "等十几分钟"), ("不是 PIN",), "desk_login", "desk_login"), (516, ("（代码 516）", "没连上", "和密码没关系", "先重启一次电脑", "services.msc"), ("不是 PIN",), "desk_login", "desk_login"),
                (264, ("（代码 264）", "和密码没关系"), ("不是 PIN",), "desk_login", "desk_login"), (1796, ("和密码没关系",), (), "desk_login", "desk_login"), (2308, ("和密码没关系",), (), "desk_login", "desk_login"),
                (3847, ("过期",), (), "desk_login", "desk_password"), (4615, ("改",), (), "desk_login", "desk_password"), (2823, ("停用",), (), "desk_login", "desk_login"),
                (3591, ("过期",), (), "desk_login", "desk_login"), (8455, ("（代码 8455）", "没见过", "先重启一次电脑", "截图", "作者"), (), "desk_password", "desk_password"), (-1007, ("-1007",), (), "desk_password", "desk_password")):
            for stage, want in (("password", go), ("saved", saved_go)):
                with self.subTest(code, stage=stage):
                    row = self.steps(on=True, stage=stage, code=code)[1]
                    for one in said:
                        self.assertIn(one, row.note)
                    for one in never:
                        self.assertNotIn(one, row.note)
                    self.assertEqual(want, row.go.do)
                    self.assertEqual("blank" if stage == "saved" and code in (3079, 3335) else None, row.go.arg, "再拿存着的那个去试，只会锁得更久")
                    if "「" in row.note and row.go.do == "desk_login" and code in (3079, 3335):
                        self.assertIn(f"「{row.go.text}」", row.note, "话里说的按钮，就是下面那个")

    def test_the_codes_come_from_the_same_place_as_the_help_page(self):
        """页面上说的、帮助页说的是同一句；说明书另有一张表，代码要一样多，分法也要一样。"""
        from pathlib import Path
        import re
        from src.ui import desk
        from src.ui.texts import t
        rows = {tuple(map(int, t(f"trouble.login.{n}_at").split("、"))): t(f"trouble.login.{n}") for n in range(1, 8)}
        self.assertEqual({code for codes in rows for code in codes}, set(desk.FAILS))
        for n, (codes, said) in enumerate(rows.items(), 1):
            forget = t(f"trouble.login.{n}_forget") if n <= 3 else ""
            self.assertIn(forget, said)
            for code in codes:
                note = self.steps(on=True, stage="saved", code=code)[1].note
                self.assertIn(said.replace(forget, ""), note)
                self.assertLessEqual(note.count("忘掉"), 1, "按钮自己会先忘掉，不说两遍")
        table = re.findall(r"^\| ([\d、]+) \|", (Path(__file__).resolve().parents[1] / "README.md").read_text(encoding="utf-8"), re.M)
        self.assertEqual(set(rows), {tuple(map(int, one.split("、"))) for one in table})

    def test_cut_off_on_this_computer_is_not_a_wrong_password(self):
        """玩家 2026-12-25：1.0.8 登进去过一次，以后换哪一版都是代码 1。那是没给密码、Windows 弹的小窗关掉了，不能说没见过、叫他重启。"""
        row = self.steps(on=True, stage="password", code=1)[1]
        self.assertTrue(row.note.startswith("没登录进去（代码 1）：密码没有错"))
        self.assertEqual("desk_password", row.go.do)
        self.assertIn(f"「{row.go.text}」", row.note)
        self.assertEqual("desk_login", self.steps(on=True, stage="saved", code=1)[1].go.do, "存着密码的不叫他重填")

    def test_just_switched_on_says_restart_first(self):
        self.assertIn("先重启一次电脑", self.steps(on=True, fresh=True)[1].note)
        self.assertNotIn("重启", self.steps(on=True)[1].note)
        row = self.steps(on=True, stage="password", code=2055, fresh=True)[1]
        self.assertTrue(row.note.startswith("没登录进去（代码 2055）：先重启一次电脑"))
        self.assertIn("没连上", self.steps(on=True, stage="password", code=516, fresh=True)[1].note, "和密码没关系的，照它自己的说")

    def test_switched_on_since_this_start(self):
        from src.kibo import child_apps
        import time
        self.assertLess(child_apps._started(), time.time())
        now = time.time()
        for opened, started, want in ((None, now - 100, False), (now - 50, now - 100, True), (now - 200, now - 100, False), (now + 900, now - 100, False)):
            with self.subTest(opened=opened), patch.object(child_apps, "opened_at", opened), patch.object(child_apps, "_started", lambda started=started: started):
                self.assertEqual(want, child_apps.just_opened())

    def test_who_has_been_using_it_is_not_told_to_stop(self):
        """老用户：卡在登录上的才摆这几步；正在做事的、只是助手没跟上的不摆，那时候叫他点「停止」会把里面的游戏一起关掉。"""
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_page
        old = lambda stage, **more: desk_page(facts(where="back", desk=Desk(on=True, stage=stage, live=True), **more))
        self.assertIsNotNone(old("stuck"))
        self.assertIsNone(old("stuck", phase="run"))
        self.assertIsNone(old("late"))
        self.assertIsNone(old("unsure"))
        self.assertIsNone(old("in"))

    def test_home_shows_the_steps_until_the_game_inside_is_open(self):
        """选了后台，第 2 步先弄好它。以前直接叫人去改游戏设置，可是里面连游戏都没有。"""
        from src.ui.desk import Desk
        from src.ui.ui_state import view
        got = view(facts(**(BACK | dict(desk=Desk(on=True)))))
        self.assertEqual(("first", 2, 4), (got.id, got.step, len(got.todo)))
        self.assertEqual("desk_login", got.main.do)
        self.assertEqual(("set_where", "desk"), (got.second.do, got.second.arg), "随时退得回自己的桌面")
        going = view(facts(**(BACK | dict(desk=Desk(on=True, stage="going")))))
        self.assertFalse(going.main.on)
        self.assertEqual("desk", going.second.arg)
        opened = view(facts(**(BACK | dict(desk=Desk(on=True, stage="in", game=True), link="on"))))
        self.assertEqual(("去游戏里弄好两样", ()), (opened.title, opened.todo))
        self.assertEqual("去游戏里弄好两样", view(facts(**(BACK | dict(where="desk", desk_new=False)))).title)

    def test_the_page_on_top_says_which_one_is_in_use(self):
        from src.ui.desk import Desk
        from src.ui.ui_state import desk_page
        for where, said in ((None, "你还没选在哪里跑"), ("desk", "你现在用的是自己的桌面")):
            with self.subTest(where):
                page = desk_page(facts(where=where))
                self.assertIn(said, " ".join(page.lines))
                self.assertEqual({("home_desk", None), ("set_where", "back")}, {(one.do, one.arg) for one in (page.main, page.second)})
                self.assertEqual("home_desk", page.main.do, "主色的是马上能用的那个")
        page = desk_page(facts(where="desk", can_back=False))
        self.assertEqual(("home_desk", None), (page.main.do, page.second))
        page = desk_page(facts(where="desk", desk=Desk(on=False, refused="admin")))
        self.assertEqual("restart_admin", page.second.do)
        page = desk_page(facts(where="desk", desk=Desk(on=True, live=True)))
        self.assertIn("还开着", " ".join(page.lines))
        self.assertIsNone(desk_page(facts(where="back")), "早就弄好了的老用户，这一页和以前一样")
        page = desk_page(facts(**(BACK | dict(desk=Desk(on=True)))))
        self.assertEqual((4, "home_desk"), (len(page.todo), page.second.do))
        self.assertEqual("home_desk", desk_page(facts(where="back", desk=Desk(on=True, stage="password"))).second.do, "弄好过的，卡在密码上也写")
        page = desk_page(facts(**(BACK | dict(desk_new=False, desk=Desk(on=True, stage="in", game=True), link="on"))))
        self.assertEqual("go_home", page.main.do, "里面弄好了，带他回首页做剩下的")

    def test_reads_the_page(self):
        """从框架那一页读出来停在哪一步。没有那一页、页面是假的，也答得上来。"""
        from src.ui import desk
        from types import SimpleNamespace as NS
        self.assertEqual(desk.Desk(), desk.read(None))
        self.assertEqual(desk.Desk(), desk.read(NS(view=NS(is_connected=True))))
        now = [100.]
        def tab(status=(), connected=False, starting=False, **more):
            return NS(_status=dict(enabled=True) | dict(status), view=NS(is_connected=connected), _starting=starting, view_only_switch=NS(isChecked=lambda: True), **more)
        with patch.object(desk, "_now", lambda: now[0]):
            for one, stage, live in ((tab(), "", False), (tab(starting=True, _kibo_began=95.), "going", True), (tab(starting=True, _kibo_began=60.), "stuck", True), (tab(connected=True, _kibo_began=95.), "going", True),
                                     (tab(connected=True, _kibo_began=60., _kibo_user=(3, False), _launch_generation=3), "stuck", True), (tab(_kibo_signin="password"), "password", False),
                                     (tab(connected=True, _kibo_began=60., _kibo_user=(3, True), _launch_generation=3), "late", True),
                                     (tab(connected=True, _kibo_began=60.), "unsure", True), (tab(connected=True, _kibo_began=60., _kibo_user=(2, True), _launch_generation=3), "unsure", True),
                                     (tab(connected=True, _kibo_began=60., _kibo_user=(3, False), _launch_generation=3, _logged_in=True), "unsure", True),
                                     (tab(_kibo_signin="saved"), "saved", False),
                                     (tab(dict(session=7, agent=dict(session=7, exists=False)), connected=True), "in", True),
                                     (tab(dict(session=7, agent=dict(session=6, exists=True)), connected=True, _kibo_began=95.), "going", True)):
                got = desk.read(one)
                self.assertEqual((stage, live, True), (got.stage, got.live, got.on))
            self.assertTrue(desk.read(tab(dict(session=7, agent=dict(session=7, exists=True)), connected=True)).game)
            self.assertEqual("late", desk.read(tab(connected=True, _kibo_began=60., _logged_in=True)).stage)
            self.assertEqual("going", desk.read(tab(connected=True, _kibo_began=95., _logged_in=True)).stage)

    def test_once_inside_it_stays_inside_until_the_line_drops(self):
        """里面的助手断一下、回话慢一拍、这一次没看成，都不算又退回登录那一步：人早就登录好了。"""
        from src.ui import desk
        from types import SimpleNamespace as NS
        now = [100.]
        tab = NS(_status=dict(enabled=True, session=7, agent=dict(session=7, exists=True)), view=NS(is_connected=True), _starting=False, _logged_in=True,
                 view_only_switch=NS(isChecked=lambda: True), _launch_generation=3, _kibo_began=0.)
        with patch.object(desk, "_now", lambda: now[0]):
            desk.remember(tab)
            for status in (dict(enabled=True, session=7, agent=None), {}):
                with self.subTest(status):
                    tab._status = status
                    desk.remember(tab)
                    self.assertEqual(("in", True), (desk.read(tab).stage, desk.read(tab).game))
            tab._launch_generation = 4                              # 断开了又重新登录
            self.assertEqual("late", desk.read(tab).stage)
            tab.view.is_connected = False
            self.assertEqual("", desk.read(tab).stage)


class Apart(unittest.TestCase):
    """选了在后台跑，游戏却自己开在自己的桌面上：地图一直认不出位置，软件一句都没说（12-24 群里）。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def said(self, **more):
        from src.ui.desk import Desk
        from src.ui.ui_state import alerts
        return next((one for one in alerts(facts(**(dict(where="back", link="none", located=False, region=None, desk=Desk(on=True, apart=True)) | more))) if one.kind == "apart"), None)

    def test_says_it_and_gives_the_way_over(self):
        got = self.said()
        self.assertIn("你选了在后台跑", got.title)
        self.assertIn("你自己的桌面", got.title)
        self.assertEqual([("用我现在的桌面", "set_where", "desk")], [(one.text, one.do, one.arg) for one in got.buttons])

    def test_not_while_something_is_going_on(self):
        from src.ui.desk import Desk
        for more in (dict(phase="run"), dict(phase="boot"), dict(phase="count"), dict(link="linking"), dict(link="on"), dict(where="desk"), dict(where=None), dict(owner="mcp"), dict(desk=Desk(on=True))):
            with self.subTest(more):
                self.assertIsNone(self.said(**more))

    def test_only_names_and_sessions_are_looked_at(self):
        from src.kibo import game_launcher as launch
        from ok.child_session import win_api
        game, other = "azurpromilia.exe", "launcher.exe"
        with patch.object(win_api, "current_session_id", lambda: 1), patch.object(launch, "_path_of", side_effect=AssertionError("不看在哪个文件夹")):
            for child_id, rows, want in ((7, [(1, 10, game)], True), (None, [(1, 10, game)], True), (7, [(1, 10, game), (7, 11, game)], False), (7, [(7, 11, game)], False),
                                         (7, [(1, 10, other)], False), (7, [], False), (7, [(2, 10, game)], False)):
                with self.subTest(child_id=child_id, rows=rows), patch.object(win_api, "child_session_id", lambda: child_id), patch.object(launch, "_processes", lambda: rows):
                    self.assertIs(want, launch.only_on_own_desktop())
            with patch.object(win_api, "child_session_id", lambda: 7), patch.object(launch, "_processes", side_effect=OSError):
                self.assertIs(False, launch.only_on_own_desktop(), "看不了的当没有")


class Stopped(unittest.TestCase):
    """点了开始、没等到后台桌面，停下来以后：红条照现在的样子说，不能他早就登录好了还写着没登录进去（12-24 玩家截图）。"""

    @classmethod
    def setUpClass(cls):
        if not env.OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def help(self, words, **desk):
        from src.ui.desk import Desk
        from src.ui.ui_state import view
        return view(facts(where="back", phase="idle", ending="help:desk", ending_text=words, maps=(), seg=None, link="none", located=False, region=None, desk=Desk(on=True, **desk)))

    def test_follows_what_it_is_now(self):
        from src.ui.ok_patches import _SESSION_WAIT
        for desk, said, never, do in ((dict(stage="late", live=True), "登录好了", ("没登录进去", "PIN"), "see_desk"), (dict(stage="late", helper="tried", live=True), "登录好了", ("没登录进去", "PIN"), "desk_helper"),
                                      (dict(stage="late", helper="denied", live=True), "没点「是」", ("两次", "PIN"), "desk_helper"), (dict(stage="unsure", helper="starting", live=True), "正在再起一次", ("登录好了",), "see_desk"),
                                      (dict(stage="unsure", live=True), "说不准", ("没登录进去", "登录好了"), "see_desk"), (dict(stage="stuck", live=True), "还没登录进去", ("登录好了",), "see_desk"),
                                      (dict(stage="saved", code=2055), "（代码 2055）", (), "desk_password"), (dict(stage="password", code=516), "（代码 516）", ("PIN",), "desk_login"),
                                      (dict(stage="in", live=True), "登录好了", ("没登录进去", "PIN"), "reconnect")):
            with self.subTest(desk):
                got = self.help(_SESSION_WAIT, **desk)
                everything = " ".join((got.say, got.line, *(step.text for step in got.steps), *(f"{one.title} {one.line}" for one in got.alerts)))
                self.assertIn(said, everything)
                for word in never:
                    self.assertNotIn(word, everything)
                self.assertEqual(do, got.main.do)
        self.assertEqual(1, len({self.help(_SESSION_WAIT, **desk).notify for desk in (dict(stage="late"), dict(stage="in"), {})}), "样子变了不再弹一遍")

    def test_closed_or_signing_in_again_does_not_point_at_a_button_that_is_not_there(self):
        """停下以后他点了「停止」，或者正在重新登录：原话里的「再试一次」这时候没有。"""
        from src.ui.ok_patches import _SESSION_LATE, _SESSION_UNSURE
        for words in (_SESSION_LATE, _SESSION_UNSURE):
            for desk, said in (({}, "关着"), (dict(stage="going", live=True), "正在登录")):
                with self.subTest(words=words[:12], desk=desk):
                    got = self.help(words, **desk)
                    everything = " ".join((got.say, got.line, *(step.text for step in got.steps), *(one.line for one in got.alerts)))
                    self.assertIn(said, everything)
                    self.assertNotIn("再试一次", everything)

    def test_never_came_up_gives_the_way_back(self):
        extra = self.help("后台桌面还没登录进去", stage="late", helper="tried").extra
        self.assertEqual(("set_where", "desk"), (extra.do, extra.arg))

    def test_other_reasons_are_left_alone(self):
        from src.kibo.helpers_alive import FAILED
        self.assertIn("后台桌面断开了", self.help(FAILED, stage="in").say)


class Fits(Board):
    """那几种新样子，1280×720 有一条提醒时不用滚，最窄的一栏里字也不切。"""

    def cases(self):
        from src.ui.desk import Desk
        made = {f"{stage}-{own}-{refused}": facts(**(BACK | dict(desk=Desk(on=not refused, stage=stage, own=own, refused=refused))))
                for stage, own, refused in (("", "", ""), ("going", "", ""), ("stuck", "", ""), ("password", "", ""), ("saved", "", ""), ("in", "", ""), ("in", "game_here", ""),
                                            ("in", "launcher_here", ""), ("in", "maybe_here", ""), ("late", "", ""), ("unsure", "", ""), ("", "game_here", ""), ("", "", "admin"), ("", "", "no"))}
        new = dict(ran_before=False, risk=False, where=None, setup=frozenset())
        made |= {f"{stage}-{code}": facts(**(BACK | dict(desk=Desk(on=True, stage=stage, code=code)))) for stage in ("password", "saved") for code in (2055, 3079, 3335, 516, 264, 3847, 2823, 8455)}
        made |= {f"{stage}-{helper}": facts(**(BACK | dict(desk=Desk(on=True, stage=stage, helper=helper)))) for stage in ("late", "unsure") for helper in ("starting", "tried", "denied")}
        made |= {f"stopped-{stage}-{helper}": facts(where="back", ending="help:desk", ending_text="后台桌面还没登录进去", maps=(), seg=None, desk=Desk(on=True, stage=stage, helper=helper)) for stage in ("late", "unsure") for helper in ("starting", "tried", "denied")}
        made |= {**{f"stopped-{stage}-{code}": facts(
            where="back", ending="help:desk", ending_text="后台桌面还没登录进去", maps=(), seg=None, desk=Desk(on=True, stage=stage, code=code)) for stage, code in (("saved", 516), ("saved", 2055), ("unsure", 0), ("late", 0), ("stuck", 0), ("in", 0))}}
        made |= {"fresh": facts(**(BACK | dict(desk=Desk(on=True, fresh=True, own="game_here")))), "fresh-password": facts(**(BACK | dict(desk=Desk(on=True, fresh=True, stage="password")))),
                 "ready-net": facts(desk_new=True, desk=Desk(on=True, stage="password", code=516))}
        return made | {f"first-{refused}": facts(**(new | dict(desk=Desk(on=not refused, refused=refused)))) for refused in ("", "admin", "no")} | {
            "ready": facts(desk_new=True, desk=Desk(on=True)), "ready-password": facts(desk_new=True, desk=Desk(on=True, stage="password")),
            "still": facts(where="desk", desk=Desk(on=True, stage="in", live=True)),
            "first-still": facts(**(BACK | dict(where="desk", desk_new=False, desk=Desk(on=True, stage="in", live=True))))}

    def test_fits(self):
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 604, 536)
        for size in ((604, 536), (571, 536), (408, 452)):
            panel.setGeometry(0, 0, *size)
            for name, f in self.cases().items():
                with self.subTest(name, size=size):
                    self.feed(panel, f)
                    self.assertEqual([], clipped(panel))
                    if size[0] > 500:
                        self.assertEqual(0, panel.area.verticalScrollBar().maximum(), "要滚才看得完")
                    for press, button in ((panel.view.main, panel.go), (panel.view.second, panel.second)):
                        self.assertTrue(press is None or inside(panel, button))

    def test_home_always_says_which_one(self):
        """在哪里跑，什么时候都看得到、点一下就能换；还在问他选哪一种的时候不摆。"""
        from src.ui.panels.p_home import StartPanel
        from tests.test_home_panels import cases
        panel = self.put(StartPanel(), 604, 536)
        for name, f in cases().items():
            with self.subTest(name):
                self.feed(panel, f)
                self.assertEqual(name != "first-1", inside(panel, panel.where_row))
                if name != "first-1":
                    self.assertEqual(f.where, panel.where.current_key())
        self.feed(panel, facts(where="desk", can_back=False))
        self.assertTrue(inside(panel, panel.where_row), "开不了后台的，那张灰着写为什么")
        self.assertFalse(panel.where.card["back"].isEnabled())

    def test_ready_says_what_is_left_for_the_first_time_in_the_back(self):
        """跑过图的人头一次换成后台：照样能点开始，旁边写着还差几步、去哪弄。"""
        from src.ui.desk import Desk
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 604, 536)
        self.feed(panel, facts(desk_new=True, desk=Desk(on=True), located=False, link="none"))
        self.assertTrue(panel.desk_row.isVisible())
        self.assertIn("还差 3 步", " ".join(words(panel.desk_row)))
        panel.desk_row.go.clicked.emit()
        self.assertEqual([("see_desk", None)], self.did())
        self.feed(panel, facts(desk_new=True, desk=Desk(on=True, stage="password"), located=False, link="none"))
        self.assertIn("密码", " ".join(words(panel.desk_row)), "停在要填密码，首页上也要提")
        self.feed(panel, facts())
        self.assertFalse(panel.desk_row.isVisible())
        self.feed(panel, facts(desk_new=True, desk=Desk(on=True, stage="password", code=516), located=False, link="none"))
        self.assertNotIn("密码", " ".join(words(panel.desk_row)), "没连上的，填什么密码都没用")

    def test_home_keeps_saying_that_the_other_one_is_still_open(self):
        """换回自己的桌面时后台还开着：只弹一句几秒就没了，可是自己桌面上的游戏因此开不了。"""
        from src.ui.desk import Desk
        from src.ui.panels.p_home import StartPanel
        panel = self.put(StartPanel(), 604, 536)
        self.feed(panel, facts(where="desk", desk=Desk(on=True, stage="in", live=True)))
        self.assertTrue(panel.desk_row.isVisible())
        self.assertIn("后台桌面还开着", " ".join(words(panel.desk_row)))
        self.feed(panel, facts(**(BACK | dict(where="desk", desk_new=False, desk=Desk(on=True, stage="in", live=True)))))
        self.assertTrue(panel.desk_row.isVisible(), "第一次弄到一半退回来的，最需要这一句")
        self.feed(panel, facts(where="desk", desk=Desk(on=True)))
        self.assertFalse(panel.desk_row.isVisible())


class Page(Shelled):
    """真的主窗口、框架自己那一页、真的状态机。"""
    tabs = [env.HOME, env.MAP]
    capture = "WGC"
    mode = "advanced"

    def setUp(self):
        from src.kibo import child_apps
        from src.ui import desk
        shutil.rmtree("user_data/runs", ignore_errors=True)
        self.enterContext(patch.object(child_apps, "refused", ""))
        self.enterContext(patch.object(child_apps, "opened_at", None))
        self.enterContext(patch.object(desk.HERE, "own", ""))
        self.enterContext(patch.object(desk.HERE, "apart", False))
        self.apart = self.enterContext(patch("src.kibo.game_launcher.only_on_own_desktop", return_value=False))
        self.here = self.enterContext(patch.object(desk, "look_here", return_value=""))
        self.desk = child.put_on(self)
        super().setUp()
        devices = self.env.devices
        devices.set_capture = lambda name: setattr(devices, "capture", name)
        devices.hwnd_window.exists = False
        self.task.config.update({RISK: False, SOURCE: "整图全覆盖", MAP: "两图都跑", FIRST: 1, FOUND: "记录并继续"})
        self.task.default_config = {MAP: "两图都跑"}
        self.tab, self.guide = self.window.child_session_tab, self.shell.guide
        self.tick()

    def tick(self):
        self.desk.look()
        self.shell.state.tick()
        self.shell.beat()
        settle()

    def tap(self, button):
        self.assertTrue(button.isVisible() and button.isEnabled(), button.text())
        with patch("src.ui.actions.FLIP_S", 0):
            button.clicked.emit()
        self.tick()

    def row(self):
        """正停着的那一步。"""
        return next(row for row in self.guide.list.rows if row.isVisible() and row.property("now"))

    def test_looking_at_the_page_starts_nothing(self):
        """还没选、选的是自己桌面的人点进来：只有说明和两个按钮，「启动」不露出来，什么都没开。"""
        for where in (None, "desk"):
            with self.subTest(where):
                if where:
                    self.shell.do(types.SimpleNamespace(do="set_where", arg=where))
                self.shell.go("child")
                self.tick()
                self.tick()
                self.assertEqual([], self.desk.calls)
                self.assertTrue(self.guide.isVisible())
                self.assertFalse(self.tab.start_button.isVisible() or self.tab.aspect_view.isVisible())
                self.assertEqual(["回首页，用我现在的桌面", "我要在后台跑"], [one.text() for one in (self.guide.main, self.guide.second)])
                self.assertEqual("WGC", self.env.devices.capture)
        self.tap(self.guide.main)
        self.assertEqual("home", self.shell.bench.current)

    def test_choosing_my_own_desktop_from_the_page(self):
        self.shell.go("child")
        self.tick()
        self.tap(self.guide.main)
        self.assertEqual(("home", "desk"), (self.shell.bench.current, self.shell.state.facts.where))
        self.assertEqual("去游戏里弄好两样", self.shell.start.title.text())

    def test_from_nothing_to_walking_around(self):
        """一步一步照着点到底。密码那一步先让 Windows 不让直接登录。"""
        self.desk.enabled = False
        self.shell.go("child")
        self.tick()
        self.tap(self.guide.second)
        self.assertEqual(("ChildSession", ["enable"]), (self.env.devices.capture, self.desk.calls), "选了也不自动登录，等他点")
        self.assertEqual("登录后台桌面", self.row().name.text())
        self.assertIn("还差 3 步", self.guide.title.text())
        self.assertIn("先重启一次电脑", self.row().note.text(), "那个功能是刚打开的")
        self.assertEqual(child_opened(), self.shell.prefs.data["desk_opened"], "软件重开也记得")
        self.tap(self.row().go)
        self.assertEqual("connect", self.desk.calls[-1])
        self.assertTrue(self.tab.aspect_view.isVisible(), "登录的时候要看得到画面")
        self.assertEqual("going", self.shell.state.facts.desk.stage)
        self.desk.refused(2055)
        self.tick()
        self.assertEqual("password", self.shell.state.facts.desk.stage)
        self.assertIsNone(self.tab._error_toast, "这一页上写着了，下面不再弹一份")
        self.assertIn("不是 PIN", self.row().note.text())
        with patch.object(self.tab, "_ask_password", return_value=("PC\\me", "x")) as ask:
            self.tap(self.row().go)
        ask.assert_called_once_with()
        self.desk.signed_in()
        self.tick()
        self.assertEqual("在里面打开游戏", self.row().name.text())
        self.assertTrue(self.tab.view_only_switch.isChecked())
        self.tap(self.row().go)
        self.assertFalse(self.tab.view_only_switch.isChecked(), "点了「我来操作」，鼠标要点得进去")
        self.desk.game = self.env.devices.hwnd_window.exists = True
        from src.kibo.map_service import MapService
        with patch.object(MapService, "ensure_running") as locate:
            self.tick()
            self.tick()
        locate.assert_called_once_with(timeout=0)
        self.assertEqual("进到能走动的画面", self.row().name.text())
        self.tap(self.row().go)
        self.assertIs(True, self.shell.prefs.data["setup"]["desk"])
        self.assertEqual("回首页，下一步", self.guide.main.text())
        self.tap(self.guide.main)
        self.assertEqual(("home", "去游戏里弄好两样"), (self.shell.bench.current, self.shell.start.title.text()))

    def test_the_block_takes_no_more_room_than_it_needs(self):
        """画面露着的时候，上面这一块不许空出一截；只有说明的时候，按钮紧跟在话下面，不掉到页底。"""
        self.shell.go("child")
        self.tick()
        gap = lambda: self.guide.main.mapTo(self.guide, self.guide.main.rect().topLeft()).y() - max(
            one.mapTo(self.guide, one.rect().bottomLeft()).y() for one in self.guide.lines if one.isVisible())
        self.assertLess(gap(), 40)
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.tick()
        self.tap(self.row().go)
        for stage in ("going", "in"):
            with self.subTest(stage):
                if stage == "in":
                    self.desk.signed_in()
                    self.tick()
                row, button = self.row(), self.guide.second
                self.assertLess(button.mapTo(self.guide, button.rect().topLeft()).y() - row.mapTo(self.guide, row.rect().bottomLeft()).y(), 40)
                self.assertGreater(self.tab.aspect_view.height(), self.guide.height())
                self.assertEqual(1, sum(text.startswith("后台桌面") for text in words(self.tab)), "标题不写两遍")

    def test_nothing_to_press_that_does_nothing(self):
        """已经在这一页上了，不给「去看看」；鼠标已经点得进去了，不再给「我来打开」。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.tick()
        self.tap(self.row().go)
        self.tab._kibo_began -= 60
        self.tab.view.is_connected, self.desk.session, self.desk.user = True, child.BACK, False
        self.tick()
        self.assertEqual("stuck", self.shell.state.facts.desk.stage)
        self.assertFalse(self.row().go.isVisible())
        self.desk.signed_in()
        self.tick()
        self.tap(self.row().go)
        self.assertFalse(self.row().go.isVisible())

    def test_the_software_opens_the_launcher_for_him(self):
        """12-24 第四位：在里面自己点启动器，弹「不支持该请求」。按「我来打开」就由助手去开，不用他点。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.desk.signed_in()
        self.tick()
        self.shell.do(types.SimpleNamespace(do="desk_hands", arg=None))
        for _ in range(100):                                    # 在后台那条线里开
            if "launcher" in self.desk.calls:
                break
            env.pump(.02)
        self.assertEqual(1, self.desk.calls.count("launcher"))

    def test_not_while_it_is_running_or_the_game_is_there(self):
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.desk.signed_in(game=True)
        self.tick()
        self.shell.do(types.SimpleNamespace(do="desk_hands", arg=None))
        self.assertNotIn("替他打开启动器", self.shell._busy)
        self.assertNotIn("launcher", self.desk.calls)

    def test_could_not_open_it_says_so(self):
        for got, said in (("unknown", "装在哪"), ("failed", "没能替你打开"), (None, "没能替你打开")):
            with self.subTest(got), patch.object(self.shell, "toast") as toast:
                self.shell._launcher_opened(got)
                self.assertIn(said, toast.call_args.args[0])
                self.assertIn("用我现在的桌面", toast.call_args.args[0])
        with patch.object(self.shell, "toast") as toast:
            self.shell._launcher_opened("opened")
            toast.assert_not_called()

    def test_the_button_stays_when_he_cannot_open_it_himself(self):
        from src.ui.ui_state import desk_page
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.desk.barred = True
        self.desk.signed_in()
        self.tick()
        self.assertTrue(self.shell.state.facts.desk.barred)
        self.shell.do(types.SimpleNamespace(do="desk_hands", arg=None))
        self.tick()
        self.assertTrue(self.row().go.isVisible())
        self.assertIn("不支持该请求", desk_page(self.shell.state.facts).todo[2].note)

    def test_starting_from_home_leaves_the_picture_ready(self):
        """人在首页点了开始，后台桌面自己去登录：那一页藏着，画面照样先露出来。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.tick()
        self.assertTrue(self.tab.aspect_view.isHidden())
        self.shell.go("home")
        self.tab.start_session()
        self.tick()
        self.assertFalse(self.tab.aspect_view.isHidden())

    def test_a_wrong_saved_password_is_forgotten_first(self):
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.desk.saved = ("PC\\me", "old")
        self.shell.go("child")
        self.tick()
        self.tap(self.row().go)
        self.desk.refused()
        self.tick()
        self.assertEqual("saved", self.shell.state.facts.desk.stage)
        with patch.object(self.tab, "_ask_password", return_value=None):
            self.tap(self.row().go)
        self.assertIn("forget", self.desk.calls)
        self.assertIsNone(self.desk.saved)

    def test_no_password_on_the_account(self):
        """存着密码去登，3079：下一步是去掉它、不带密码再登，不再问密码。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.desk.saved = ("PC\\me", "old")
        self.shell.go("child")
        self.tick()
        self.tap(self.row().go)
        self.desk.refused(3079)
        self.tick()
        self.assertIn("没有密码", self.row().note.text())
        self.assertEqual("不填密码，再登录", self.row().go.text())
        with patch.object(self.tab, "_ask_password") as ask:
            self.tap(self.row().go)
        ask.assert_not_called()
        self.assertEqual((["forget", "connect"], None), (self.desk.calls[-2:], self.desk.saved))

    def test_could_not_connect_does_not_ask_for_a_password(self):
        """连不上的：首页、后台桌面页、弹出来的那一条，说的都一样，都不叫他填密码。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("home")
        self.shell.prefs.put(setup={**self.shell.prefs.data["setup"], "desk": True})
        self.tab.start_session()
        with patch("ok.ui.qt.kit.show_toast") as toast:
            self.desk.refused(516)
        (_tab, said), more = toast.call_args.args, toast.call_args.kwargs
        self.assertIn("没连上", said)
        self.assertEqual("再试一次", more["action"][0])
        self.desk.calls.clear()
        with patch.object(self.tab, "_ask_password") as ask:
            more["action"][1]()
        ask.assert_not_called()
        self.assertEqual(["connect"], self.desk.calls)
        self.desk.refused(516)
        self.shell.go("child")
        self.tick()
        self.assertIn("没连上", self.row().note.text())
        self.tap(self.row().go)
        self.assertEqual("connect", self.desk.calls[-1])
        self.assertEqual(0, self.shell.state.facts.desk.code, "又去登录了，上一次的不再挂着")

    def test_on_the_desktop_without_a_helper(self):
        """12-24 玩家截图：画面里已经是桌面了，软件的助手没起来，却叫他填密码。首页、这一页、红条都只说助手，按「再试一次」真的再起。"""
        from src.kibo import helpers_alive
        keeper = self.enterContext(patch.object(helpers_alive, "KEEPER", helpers_alive.Keeper()))
        for old in (False, True):
            with self.subTest(old=old):
                self.env.devices.capture = "ChildSession"
                self.shell.prefs.put(setup=dict(where="back", desk=old))
                self.shell.go("child")
                self.desk.signed_in(agent=False)
                self.tab._kibo_began, keeper.failed = -1e9, ""
                self.tick()
                self.tick()                                             # 上面那一块收起来，下一眼才轮到下面那一行说
                self.assertEqual("late", self.shell.state.facts.desk.stage)
                said = " ".join(words(self.tab))
                self.assertIn("登录好了", said)
                for never in ("没登录进去", "PIN"):
                    self.assertNotIn(never, said)
                keeper.failed = helpers_alive.NEVER_UP
                self.tick()
                again = self.tab._kibo_notice.retry if old else self.row().go
                self.assertEqual("再试一次", again.text())
                with patch.object(keeper, "again") as more:
                    self.tap(again)
                more.assert_called_once_with()

    def test_pressing_the_button_while_not_sure(self):
        """真的点一下：字马上变、按钮收起；两次没成，写没成。重新登录以后从头算。"""
        from src.kibo import helpers_alive
        now = [1000.]
        starts = []
        keeper = self.enterContext(patch.object(helpers_alive, "KEEPER", helpers_alive.Keeper(relaunch=lambda *_: starts.append(1) or (False, "没成"), sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])))
        keeper.allow("X:/假的检出", lambda: child.BACK)
        self.tab._kibo_keeper = keeper
        self.enterContext(patch.object(helpers_alive, "look", lambda *_: (helpers_alive.NONE, None, None)))
        self.env.devices.capture = "ChildSession"
        self.shell.prefs.put(setup=dict(where="back", desk=False))
        self.shell.go("child")
        self.desk.signed_in(agent=False)
        self.desk.user, self.tab._logged_in, self.tab._kibo_began = None, False, -1e9
        self.tab._kibo_agent_started, self.tab._kibo_agent_generation, self.tab._kibo_launching = True, self.tab._launch_generation, -1e9
        self.tick()
        self.assertIn("说不准", self.row().note.text())
        with patch.object(helpers_alive.threading, "Thread"):          # 那条线还没跑起来
            self.tap(self.row().go)
            self.tick()
        self.assertIn("正在再起一次", self.row().note.text())
        self.assertFalse(self.row().go.isVisible())
        keeper._tend("用例")
        self.assertEqual(2, len(starts))
        self.tick()
        self.assertIn("又试了两次", self.row().note.text())
        self.assertTrue(self.row().go.isVisible())
        self.tab._starting = self.tab.view.is_connected = False
        self.tab.start_session()
        self.assertEqual(("", False), (keeper.failed, keeper.starting), "重新登录了，上一次的不算")

    def test_not_sure_where_it_is(self):
        self.env.devices.capture = "ChildSession"
        self.shell.prefs.put(setup=dict(where="back", desk=True))
        self.shell.go("child")
        self.desk.signed_in(agent=False)
        self.desk.user, self.tab._logged_in, self.tab._kibo_began = None, False, -1e9
        self.tick()
        self.assertEqual("unsure", self.shell.state.facts.desk.stage)
        self.assertIn("说不准", self.tab._kibo_notice.note.text())
        self.assertTrue(self.tab._kibo_notice.retry.isVisible())

    def test_the_game_is_on_my_own_desktop(self):
        self.apart.return_value = True
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        for _ in range(3):
            env.pump(.05)
            self.tick()
        kinds = lambda: [one.kind for one in self.shell.state.view.alerts]
        self.assertIn("apart", kinds())
        self.assertEqual(1, self.apart.call_count, "数一遍所有程序，不能每一拍都来")
        self.shell.do(next(one for one in self.shell.state.view.alerts if one.kind == "apart").buttons[0])
        self.tick()
        self.assertEqual(("desk", "WGC"), (self.shell.state.facts.where, self.env.devices.capture))
        self.assertNotIn("apart", kinds())

    def test_refused_stays_written_and_nothing_changes(self):
        self.desk.enabled, self.desk.lets = False, False
        self.shell.go("child")
        self.tick()
        self.tap(self.guide.second)
        self.assertEqual("WGC", self.env.devices.capture)
        self.assertIn("家庭版", " ".join(words(self.guide)))
        self.assertTrue(self.guide.main.isVisible())
        self.shell.go("home")
        self.tick()
        self.assertIn("家庭版", " ".join(words(self.shell.start)))

    def test_my_own_game_is_noticed_and_looked_at_again(self):
        self.here.return_value = "game_here"
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.desk.signed_in()
        for _ in range(3):
            env.pump(.05)
            self.tick()
        self.assertIn("先把它关掉", self.row().note.text())
        self.here.return_value = ""
        self.tap(self.row().go)
        for _ in range(3):
            env.pump(.05)
            self.tick()
        self.assertNotIn("先把它关掉", self.row().note.text())

    def test_opening_the_software_only_connects_for_who_chose_it(self):
        """软件一打开自己去连后台桌面，只给选了的人。以前按过「上一步」、又退回还没选的，截图方式还停在后台，下次打开照样自己连。"""
        self.env.devices.capture = "ChildSession"
        for setup, want in ((dict(where=None), []), (dict(where="back"), ["connect"])):
            with self.subTest(setup):
                self.shell.prefs.put(setup=setup)
                self.tab._auto_start_checked = False
                self.tab.refresh()
                self.assertEqual(want, self.desk.calls)

    def test_choosing_it_later_does_not_sign_in_by_itself(self):
        """打开软件时还没选，过一会儿才选后台：那一次「打开时自己连」已经过去了，登录要他自己点。"""
        self.env.devices.capture = "ChildSession"
        self.shell.prefs.put(setup=dict(where=None))
        self.tab._auto_start_checked = False
        self.tab.refresh()
        self.shell.go("child")
        self.tick()
        self.tap(self.guide.second)
        self.assertEqual("back", self.shell.state.facts.where)
        for _ in range(3):
            self.tab.refresh()
            self.tick()
        self.assertNotIn("connect", self.desk.calls)
        self.tap(self.row().go)
        self.assertIn("connect", self.desk.calls)

    def test_who_has_run_before_still_connects_when_opening(self):
        """跑过图的人，首页照截图方式写着「在后台跑」，记着的「在哪跑」是空的也一样：照旧自己连。"""
        self.env.devices.capture = "ChildSession"
        self.shell.state.index.ran_before = True
        self.shell.prefs.put(setup=dict(where=None))
        self.tab._auto_start_checked = False
        self.tab.refresh()
        self.assertEqual(["connect"], self.desk.calls)

    def test_back_out_at_any_step(self):
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.tick()
        self.tap(self.guide.second)
        self.assertEqual(("WGC", "home"), (self.env.devices.capture, self.shell.bench.current))
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.do(types.SimpleNamespace(do="first_back", arg=None))
        self.assertEqual("WGC", self.env.devices.capture, "退回还没选的时候，下次打开软件不会自己去开后台")

    def test_who_has_been_using_it_sees_the_old_page(self):
        """老用户：选过的不再问，设置不变，这一页原样。"""
        self.env.devices.capture = "ChildSession"
        self.shell.state.index.ran_before = True
        self.shell.go("child")
        self.desk.signed_in(game=True)
        self.tick()
        self.assertFalse(self.guide.isVisible())
        self.assertTrue(self.tab.start_button.isVisible() and self.tab.aspect_view.isVisible() and self.tab.view_only_switch.isVisible())
        self.assertNotIn("setup", self.shell.prefs.data)
        self.assertEqual("ready" if self.task.config[RISK] else "need", self.shell.state.view.id)

    def test_a_helper_that_drops_out_does_not_bring_the_steps_back(self):
        """里面的截图助手断一下（helpers_alive 会补它），这一次没看成，正在跑，都一样：老用户那一页不变，登录好了的不叫他再登录。"""
        self.env.devices.capture = "ChildSession"
        self.shell.state.index.ran_before = True
        self.shell.go("child")
        self.desk.signed_in(game=True)
        self.tab._kibo_began = -1e9
        self.tick()
        for busy in (False, True):
            self.task.enabled = self.task.running = busy
            for status in (self.desk.status() | dict(agent=None), {}):
                with self.subTest(busy=busy, status=status):
                    self.tab._apply_status(status)
                    self.shell.state.tick()
                    self.shell.beat()
                    settle()
                    self.assertEqual("in", self.shell.state.facts.desk.stage)
                    self.assertFalse(self.guide.isVisible())
                    self.assertTrue(self.tab.info_label.isVisible() and self.tab.start_button.isVisible())

    def test_a_helper_that_drops_out_keeps_the_ticks(self):
        """头一次弄到第 3、4 步的人，助手断一下，打过的勾还在。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("child")
        self.desk.signed_in()
        self.tab._kibo_began = -1e9
        for game, name in ((False, "在里面打开游戏"), (True, "进到能走动的画面")):
            with self.subTest(name):
                self.desk.agent, self.desk.game = True, game
                self.tick()
                self.assertEqual(name, self.row().name.text())
                self.desk.agent = False
                self.tick()
                self.assertEqual(name, self.row().name.text())

    def test_who_finished_the_three_steps_before_is_not_asked_again(self):
        """1.1.1 里三步都点完、只是还没跑过的人：升上来那一页和以前一样，「启动」还在。"""
        self.env.devices.capture = "ChildSession"
        self.shell.prefs.put(setup=dict(where="back", game=True, risk=True))
        self.shell.go("child")
        self.tick()
        self.assertFalse(self.shell.state.facts.desk_new)
        self.assertTrue(self.tab.start_button.isVisible())
        self.shell.do(types.SimpleNamespace(do="set_where", arg="desk"))
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.tick()
        self.assertFalse(self.shell.state.facts.desk_new, "换走再换回来，也不从头来")

    def test_the_password_button_stays_until_the_steps_are_seen(self):
        """框架自己弹的那条带着「填密码」。人在别的页上、那几步没摆在眼前的时候留着它。"""
        self.shell.state.index.ran_before = True
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.shell.go("home")
        self.tab.start_session()
        self.desk.refused()
        self.tick()
        self.assertTrue(self.shell.state.facts.desk_new)
        self.assertIsNotNone(self.tab._error_toast)
        self.shell.go("child")
        self.tick()
        self.assertIsNone(self.tab._error_toast)

    def test_changing_over_after_years_on_my_own_desktop(self):
        """跑过图的人头一次换成后台，也看得到那几步；早就在后台跑的人换来换去，不从头来。"""
        self.shell.state.index.ran_before = True
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.tick()
        self.assertTrue(self.shell.state.facts.desk_new)
        self.shell.prefs.put(setup={})
        self.tick()
        self.assertFalse(self.shell.state.facts.desk_new, "以前就在后台跑的，没有记过这一样")
        self.shell.do(types.SimpleNamespace(do="set_where", arg="desk"))
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.tick()
        self.assertFalse(self.shell.state.facts.desk_new)

    def test_view_only_comes_back_when_it_runs(self):
        """替他关掉的「仅查看」，跑起来就替他打开：鼠标划过画面会碰到游戏。他自己关的不动。"""
        self.shell.do(types.SimpleNamespace(do="set_where", arg="back"))
        self.desk.signed_in()
        self.shell.do(types.SimpleNamespace(do="desk_hands", arg=None))
        self.assertFalse(self.tab.view_only_switch.isChecked())
        with patch("src.ui.panels.shell.doing", return_value="AI 通道开着"):          # 有别的开着，不是在跑图：他正要自己动手
            self.tick()
            self.assertTrue(self.shell.now.stop)
            self.assertFalse(self.tab.view_only_switch.isChecked())
        self.task.enabled = self.task.running = True
        self.tick()
        self.assertTrue(self.tab.view_only_switch.isChecked())
        self.tab.view_only_switch.setChecked(False)
        self.tick()
        self.assertFalse(self.tab.view_only_switch.isChecked())

    def test_no_words_for_programmers(self):
        """这一页是框架的，原来写着「子会话」「代理程序」「截图方式」。"""
        from tests.test_ui_texts import JARGON
        from ok.ui.qt.child_session import child_session_tab as tab
        import ast
        from pathlib import Path
        asked = {node.args[0].value for node in ast.walk(ast.parse(Path(tab.__file__).read_text(encoding="utf-8")))
                 if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "_tr" and isinstance(node.args[0], ast.Constant)}
        for text in sorted(asked):
            with self.subTest(text):
                said = tab._tr(text)
                self.assertEqual([], [word for word in (*JARGON, "代理", "ok-script", "会话") if word in said], said)

    def test_taken_off_cleanly(self):
        """新外壳拆下来，框架那一页要和原来一样。"""
        self.shell.go("child")
        self.tick()
        self.assertFalse(self.tab.start_button.isVisible())
        self.shell.unbuild()
        env.pump()
        self.window.switch_to(self.tab)
        env.pump()
        self.assertTrue(self.tab.start_button.isVisible() and self.tab.aspect_view.isVisible())
        self.assertEqual([], [one for one in self.tab.children() if type(one).__name__ == "DeskGuide"])

    def test_small_windows(self):
        """窗口缩到最小，按钮还在，字不切。"""
        for size in ((1200, 800), (900, 600), (600, 450)):
            for where in ("desk", "back"):
                with self.subTest(size=size, where=where):
                    self.window.resize(*size)
                    self.env.devices.capture = "WGC" if where == "desk" else "ChildSession"
                    self.shell._setup(where=where)
                    self.shell.go("child")
                    self.tick()
                    self.assertEqual([], clipped(self.guide))
                    self.assertTrue(inside(self.guide, self.guide.main) or inside(self.guide, self.guide.second))


if __name__ == "__main__":
    unittest.main()
