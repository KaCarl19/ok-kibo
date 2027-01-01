"""开跑前和「测过的样子」比：清单写得对不对、比出来说不说、说的话看不看得懂、点过的记不记得住。只算数，不碰游戏。约定见 docs/spec/tested.md。"""
import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from src.kibo import game_settings as gs, pc_look, servers, tested as td
from src.kibo.plain_words import classify, pc_kind, plain
from tests import test_game_settings as sheets          # 整个装进来：只拿那一组的话，它的测试会在这里再跑一遍
from tests.test_game_settings import owner, stock

ROOT = Path(__file__).resolve().parents[1]
FULL, MINE, MY_REPLAY, AUTO = "整图全覆盖", "路线文件", "回放我的录制", "自动规划未扫奇波"
SOURCE, FILE, MOUNT, FOLLOW, LIFT, LOW = "路线来源", "路线文件", "使用坐骑格", "贴地 30 米（试验）", "地形提前爬升", "贴地离地高度(米)"
PRIOR, RADIUS = "传送先验重定位", "到点半径(米)"
RUN = (td.RUN,)
# 1.0.8 的默认值里，清单比得到的那些（git show v1.0.8:src/tasks/KiboRouteTask.py）。那时没有贴地那几项，升上来按新的补；传送先验是中间几版的「关」
OLD = {MOUNT: "自动", "跑图时循环扫描": True, "切人键": "1,2,3", "切人间隔(秒)": 4.0, SOURCE: FULL, "从第几段开始": 1, "自动传送到起点": True,
       "中途传送最少省时(秒)": 20, "传送点距航点(米)": 150, "前进键": "w", "骑乘方式": "长按空格", "长按空格时长(秒)": 1.5, "跑完后补飞(分钟)": 20,
       "按需点地校准高度": True, "启用避障": True, "画面预判撞墙": True, "地势提示(试验)": True, "前进效率受阻判定(试验)": False, "受阻禁区绕行(试验)": False,
       LIFT: True, "巡航离地高度(米)": 50., "爬升速度(米/秒)": 8., "下降速度(米/秒)": 8., "受阻灵敏度": .35, RADIUS: 10., "纠偏间隔(秒)": .35, PRIOR: False}


def whole(book):
    """一整套读到的 {名字: 值}。"""
    return sheets.ProblemTests().whole(book)


def defaults():
    from src.tasks.KiboRouteTask import KiboRouteTask
    return dict(KiboRouteTask(Mock(), Mock()).default_config)


DEFAULT = defaults()
OWNER = {**DEFAULT, MOUNT: "不切换"}                    # 一直这样跑的那一份


def soft(kind="", base=OWNER, **config):
    return td.soft({**base, **config}.get, DEFAULT.get, kind)


def rows(jobs=RUN, kind="", base=OWNER, **config):
    return {row.id: row for row in td.compare(soft(kind, base, **config), jobs)}


def game(jobs, *, base=owner, config=OWNER, **changed):
    read = {**whole(base()), **changed}
    return {row.id: row for row in td.compare(gs.as_tested(read, jobs, config), jobs)}


def pc(**look):
    return {row.id: row for row in td.compare(td.pc({"child": False, **look}), RUN)}


class PaceTests(unittest.TestCase):
    """骑得慢的，开跑前说大约多几分钟。数取自真跑完的几趟：弗利斯骑蝴蝶 29.0、26.3 分钟，新芽 20.8、19.6 分钟。"""

    def test_like_the_real_runs(self):
        for name, speed, region, took, usual in (("蝙蝠", 8.04, "fls", 32.8, 27.65), ("鹰", 7.57, "fls", 31.4, 27.65), ("龙", 9.33, "xysg", 21.3, 20.2)):
            with self.subTest(name):
                self.assertLess(abs(usual + td.later(speed, region) - took), 1.5)

    def test_what_it_says(self):
        for speed in (10.24, 9.35, 9.33, 0.):          # 蝴蝶；打奇波时飞得短，常停在 9.35；龙慢不到一成；没飞过
            self.assertEqual("", td.slower(speed, ("xysg", "fls")), speed)
        bat, hawk = td.slower(8.04, ("fls",)), td.slower(7.57, ("xysg", "fls"))
        self.assertIn("慢两成多", bat)
        self.assertIn("弗利斯城邦大约多 4 分钟", bat)
        self.assertNotIn("新芽山谷", bat)
        self.assertIn("新芽山谷大约多 3 分钟、弗利斯城邦大约多 5 分钟", hawk)
        self.assertIn("慢一成多", td.slower(8.9, ("fls",)))


class ListTests(unittest.TestCase):
    """清单本身。"""

    def test_nothing_is_stopped_over_a_guess(self):
        for item in td.ITEMS:
            for act, proof, *_ in ((item.act, item.proof), *item.odd.values()):
                self.assertIn(act, (td.ADAPT, td.STOP, td.ASK, td.WARN, td.NOTE), item.id)
                self.assertIn(proof, (td.LIVE, td.PLAYER, td.OFFLINE, td.CODE, td.GUESS), item.id)
                if act in (td.STOP, td.ASK):
                    self.assertNotEqual(td.GUESS, proof, item.id)

    def test_every_item_is_complete(self):
        ids = [item.id for item in td.ITEMS]
        self.assertEqual(len(ids), len(set(ids)))
        for item in td.ITEMS:
            self.assertRegex(item.id, {td.GAME: "^g[.]", td.SOFT: "^s[.]"}.get(item.place, "^p[.]"))
            self.assertLessEqual(set(item.jobs), {*td.JOBS, td.CATCH}, item.id)
            self.assertTrue(item.tried or item.act == td.NOTE, f"{item.id} 没有测过的值，拿什么比")
            for one in item.tried:
                self.assertRegex(one.last, f"^(2026-12-\\d\\d|{td.UNSURE})$", item.id)
                self.assertTrue(one.runs is None or one.runs > 0, item.id)

    def test_every_key_is_real(self):
        for item in td.ITEMS:
            for key in item.keys:
                if item.place == td.SOFT:
                    self.assertIn(key, DEFAULT, item.id)
                elif item.place == td.GAME:
                    self.assertIn(key, gs.WANT[item.tab], item.id)
                else:
                    self.assertIn(key, pc_look.KEYS, item.id)
            self.assertLessEqual(set(item.put), set(item.keys), item.id)
        for key in td.TUNING:
            self.assertIn(key, DEFAULT)
        self.assertFalse({"连续跳跃次数", "跳跃间隔(秒)", "视角放平(像素)", "旁路诊断模式", "跑图时开启 AI 操控通道"} & set(td.TUNING))

    def test_the_jobs_and_servers_are_written_once(self):
        self.assertIs(td.JOBS, gs.JOBS)
        self.assertIs(td.JAPANESE, gs.JAPANESE)
        self.assertNotIn(td.CATCH, td.JOBS)
        self.assertEqual({lang: servers.NAMES[lang] for lang in servers.MADE}, {lang: name for lang, name in td.SERVERS.items() if lang != "zh-CN"})

    def test_it_does_not_pull_in_anything_that_looks_at_pictures(self):
        """首页每一拍都要用它，不能为它把看图、认字、Qt 都装进来。"""
        code = "import sys; from src.kibo import tested, pc_look; print([m for m in ('cv2', 'numpy', 'PySide6', 'ok') if m in sys.modules])"
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", creationflags=0x08000000)
        self.assertEqual("[]", done.stdout.strip(), done.stderr)

    def test_the_check_and_the_list_agree(self):
        """开跑前核对用的那张表是从清单来的：同一样东西，两边说的不能一个拦一个不拦。"""
        for jobs in (RUN, (td.EGGS,), (td.HUNT,), (td.HUNT, td.CATCH)):
            for book in (owner, stock):
                read = {**whole(book()), "柔和镜头": 3, "伤害跳字": "大", "准心吸附强度": "高", "地图": "n", "星结奇波": "h"}
                said = {(one.name, one.stop) for one in gs.problems(read, jobs, OWNER) if one.name not in gs.KEYS}
                found = {(row.name, row.act == td.STOP) for row in td.compare(gs.as_tested(read, jobs, OWNER), jobs) if row.id not in ("g.keys", "g.link")}
                self.assertEqual(said, found, (jobs, book))


class SoftTests(unittest.TestCase):
    """软件自己的设置。"""

    def differences(self, base):
        """默认路线、画的线、录的线各比一遍，路线那一行不算。"""
        return {key for source in (FULL, MINE, MY_REPLAY) for key in rows(td.JOBS, base=base, **{SOURCE: source, FILE: "a.json"})} - {"s.route"}

    def test_a_new_install_is_what_was_tested(self):
        self.assertEqual(set(), self.differences(DEFAULT))

    def test_the_owner_has_nothing_to_change(self):
        self.assertEqual({}, rows(td.JOBS))
        self.assertEqual(set(), self.differences(OWNER))

    def test_old_defaults_differ_in_two_things(self):
        old = {**DEFAULT, **OLD}
        mine = {SOURCE: MINE, FILE: "a.json"}
        was, now = soft(base=old, **mine), soft(**mine)
        self.assertEqual({"s.mount", "s.prior"}, {key for key in now if was[key] != now[key]})
        self.assertEqual({"s.mount"}, self.differences(old), "传送先验开和关都跑完过整趟，不提")
        self.assertEqual({}, rows(td.JOBS, base=old), "跑整张图不看坐骑格")

    def test_which_route(self):
        self.assertNotIn("s.route", rows(**{SOURCE: AUTO}), "12-30 实机整趟飞完过")
        for source in (MINE, MY_REPLAY, "自主网格", "单入口冒烟"):
            self.assertEqual(td.WARN, rows(**{SOURCE: source, FILE: "a.json"})["s.route"].act, source)
        self.assertEqual({}, rows(**{SOURCE: MINE, FILE: " "}), "没选文件的，任务会当成默认路线")
        for source, job in (("去捡蛋", td.EGGS), ("反复打一种奇波", td.HUNT), ("去一个地方", td.RUN)):
            self.assertEqual({}, rows((job,), **{SOURCE: source}), "路线是软件借好的")

    def test_which_kind_of_mount(self):
        self.assertNotIn("s.kind", soft())
        self.assertEqual({}, rows(kind="吊挂"))
        self.assertEqual({}, rows(kind="固定"), "12-25 骑龙、骑鹰各跑完过一整张图")
        riding = rows((td.HUNT,), kind="固定")["s.kind"]
        self.assertEqual((td.WARN, {}), (riding.act, riding.put))
        self.assertNotIn("没飞完过", riding.say)
        for flat in ({FOLLOW: False}, {LIFT: False}):
            worse = rows(kind="固定", **flat)["s.kind"]
            self.assertEqual((td.ASK, {FOLLOW: True, LIFT: True, LOW: 15.}), (worse.act, worse.put), "换成测过的，高度才对得上")
            self.assertNotIn("s.kind", rows(kind="吊挂", **flat))

    def test_the_slot_only_matters_off_the_default_route(self):
        self.assertEqual({}, rows(**{MOUNT: "上"}))
        mine = rows(**{MOUNT: "上", SOURCE: MINE, FILE: "a.json"})
        self.assertEqual({"s.route", "s.mount"}, set(mine))
        self.assertEqual({MOUNT: "不切换"}, mine["s.mount"].put)
        self.assertNotIn("s.mount", rows(**{MOUNT: "自动", SOURCE: MY_REPLAY}), "回放自己录的，「自动」也不换")
        for source in ("去捡蛋", "去捡宝箱", "反复打一种奇波", "去一个地方"):
            self.assertEqual(("不切换", "上"), (soft(**{MOUNT: "自动", SOURCE: source})["s.mount"], soft(**{MOUNT: "上", SOURCE: source})["s.mount"]), source)

    def test_keys_to_switch(self):
        self.assertNotIn("s.keys", rows(**{"切人键": "1", "跑图时循环扫描": False}))
        for few in ("1", "", "1,1", "1, "):
            self.assertEqual(td.STOP, rows(**{"切人键": few})["s.keys"].act, few)
        self.assertEqual({}, rows(**{"切人键": "7,2,3"}), "游戏里也改了的，跟着改是对的")

    def test_a_gap_that_cannot_be_used(self):
        """间隔填 0，一开跑就报错（scan.ScanCycler），不只是会漏。"""
        from src.kibo.scan import ScanCycler
        for gap in (0, 0., -1):
            with self.assertRaises(ValueError):
                ScanCycler(interval=float(gap))
            row = rows(**{"切人间隔(秒)": gap})["s.scan"]
            self.assertEqual((td.STOP, {"跑图时循环扫描": True, "切人间隔(秒)": 4.}), (row.act, row.put), gap)
            self.assertEqual(td.WARN, rows(**{"切人间隔(秒)": gap, "跑图时循环扫描": False})["s.scan"].act, "不轮流换的，用不到")
        self.assertEqual(td.WARN, rows(**{"切人间隔(秒)": .5})["s.scan"].act)

    def test_a_little_quicker_or_slower_is_fine(self):
        """「切人速度」能自己调（主人 2026-12-29）：2 到 6 秒不提；再慢会漏，再快游戏可能不让换。"""
        for gap in (2., 3., 5., 6.):
            self.assertNotIn("s.scan", rows(**{"切人间隔(秒)": gap}), gap)
        for gap, why in ((8., "可能会漏"), (1., "太快")):
            row = rows(**{"切人间隔(秒)": gap})["s.scan"]
            self.assertEqual((td.WARN, f"每 {gap:g} 秒换一次"), (row.act, row.now))
            self.assertIn(why, str(row), gap)

    def test_the_forward_key_only_matters_in_a_fight(self):
        self.assertEqual({}, rows(**{"前进键": "e"}))
        self.assertEqual({"s.go": td.STOP}, {key: row.act for key, row in rows((td.HUNT,), **{"前进键": "e"}).items()})
        self.assertEqual({}, rows((td.HUNT,), **{"前进键": "W"}))

    def test_each_number_is_its_own_line(self):
        found = rows(**{RADIUS: 5, "纠偏间隔(秒)": .7, "视角放平(像素)": 900, "跳跃间隔(秒)": 1.})
        self.assertEqual({f"s.tuning.{RADIUS}", "s.tuning.纠偏间隔(秒)"}, set(found))
        one = found[f"s.tuning.{RADIUS}"]
        self.assertEqual(("到点半径", "5 米", "10 米", {RADIUS: 10.}), (one.name, one.now, one.tested, one.put))
        self.assertEqual(("开", "关"), rows(**{"受阻禁区绕行(试验)": True})["s.tuning.受阻禁区绕行(试验)"][2:4])

    def test_the_start_of_a_route_is_only_asked_off_the_default_route(self):
        self.assertEqual({}, rows(**{"自动传送到起点": False}))
        self.assertIn("s.tuning.自动传送到起点", rows(**{"自动传送到起点": False, SOURCE: MINE, FILE: "a.json"}))

    def test_how_high(self):
        for low in (15, 15., 20, 30):
            self.assertEqual({}, rows(**{LOW: low}))
        for low, word in ((10, "擦到"), (60, "看不清")):
            row = rows(**{LOW: low})["s.height"]
            self.assertEqual((td.WARN, f"贴着地面 {low} 米", "贴着地面 15 米"), (row.act, row.now, row.tested))
            self.assertIn(word, row.say)
        for flat in ({FOLLOW: False}, {LIFT: False}):
            found = rows(**flat)
            self.assertEqual({"s.height"}, set(found), "同一件事不说两遍")
            self.assertEqual("照录制的高度飞", found["s.height"].now)
            self.assertEqual({FOLLOW: True, LIFT: True, LOW: 15.}, found["s.height"].put)

    def test_the_rest(self):
        for key, value, which in (("启用避障", False, "s.dodge"), ("切人间隔(秒)", 9., "s.scan"), ("跑图时循环扫描", False, "s.scan"), ("跑完后补飞(分钟)", 0, "s.after.fill"),
                                  ("跑完顺便捡蛋", True, "s.after.eggs"), ("开跑前核对游戏设置", False, "s.check")):
            found = rows(**{key: value})
            self.assertEqual({which: td.WARN}, {name: row.act for name, row in found.items()}, key)
            back = {**OWNER, key: value, **found[which].put}
            self.assertEqual({}, rows(base=back), "点了「换成测过的」就该没有了")
        self.assertEqual({}, rows(**{"跑完后补飞(分钟)": 5}))

    def test_what_the_software_takes_care_of_is_not_said(self):
        for key, value in (("骑乘方式", "连续跳跃"), ("骑乘方式", "不骑乘"), ("巡航离地高度(米)", 60.), ("从第几段开始", 22), (PRIOR, False)):
            self.assertEqual({}, rows(**{key: value}), key)

    def test_nothing_to_read_is_nothing_to_say(self):
        """跑图任务还没准备好的时候，每一项都是空的。"""
        self.assertEqual({}, td.soft({}.get, {}.get))
        for broken in ({LOW: "x"}, {"切人间隔(秒)": None}, {"切人键": None}, {"从第几段开始": None}):
            rows(**broken)

    def test_what_goes_into_the_record_is_not_private(self):
        config = {**OWNER, SOURCE: MINE, FILE: "C:/Users/someone/a.json", "APbetterMap 令牌": "secret", "录制文件": "D:/b.json"}
        text = json.dumps({**td.soft(config.get, DEFAULT.get, "固定"), **td.pc({"child": False, "frame": (1920, 1080), "screen": (1920, 1080)}, "ja")}, ensure_ascii=False)
        for word in ("someone", "secret", ".json", "\\"):
            self.assertNotIn(word, text)


class CompareTests(unittest.TestCase):
    def test_a_newly_tested_value_is_no_longer_said(self):
        self.assertIn("p.size", pc(frame=(2560, 1440), screen=(2560, 1440)))
        more = tuple(item._replace(tried=(*item.tried, td.Tried((2560, 1440), 1, "2026-12-25"))) if item.id == "p.size" else item for item in td.ITEMS)
        with patch.object(td, "ITEMS", more):
            self.assertEqual({}, pc(frame=(2560, 1440), screen=(2560, 1440)))
            self.assertEqual("1920×1080、2560×1440", pc(frame=(1280, 720), screen=(1920, 1080))["p.size"].tested)

    def test_tested_in_one_job_is_not_tested_in_another(self):
        more = tuple(item._replace(tried=(*item.tried, td.Tried("开启", 1, "2026-12-25", RUN))) if item.id == "g.assist" else item for item in td.ITEMS)
        with patch.object(td, "ITEMS", more):
            self.assertIsNone(td.verdict(next(item for item in more if item.id == "g.assist"), "开启", RUN))
            self.assertEqual({}, {row.id: row for row in td.compare({"g.assist": "开启"}, RUN)})
            self.assertEqual(1, len(td.compare({"g.assist": "开启"}, (td.HUNT,))))
            self.assertEqual(1, len(td.compare({"g.assist": "开启"}, (td.RUN, td.HUNT))))
            read = {"移动方向视角辅助": "开启"}
            self.assertEqual((0, 1), (len(gs.problems(read, RUN)), len(gs.problems(read, (td.HUNT,)))), "核对那边也跟着")

    def test_not_seen_is_not_said(self):
        self.assertEqual((), td.compare({}, td.JOBS))
        with self.assertRaises(TypeError):
            td.compare({})

    def test_borrowed_while_it_flies(self):
        """「让软件规划」跑的时候借的是整图：任务自己核对的、写进记录的，还是他选的那一种。"""
        self.assertEqual(AUTO, soft(**{SOURCE: FULL, "只飞今天没看过的": True})["s.route"])
        self.assertEqual(FULL, soft(**{SOURCE: FULL, "只飞今天没看过的": False})["s.route"])

    def test_the_worst_comes_first(self):
        seen = {**soft(kind="固定", **{FOLLOW: False, RADIUS: 5, "切人键": "1"}), **td.pc({"child": False, "frame": (1920, 1200), "screen": (1920, 1200)})}
        acts = [row.act for row in td.compare(seen, RUN)]
        self.assertEqual({td.STOP, td.ASK, td.WARN}, set(acts))
        self.assertEqual(sorted(acts, key=[td.STOP, td.ASK, td.WARN].index), acts)

    def test_was_it_ever_run_like_this(self):
        self.assertTrue(td.ran("p.where", td.BACK))
        self.assertFalse(td.ran("p.where", td.DESKTOP), "自己的桌面还没跑完过一整趟")


class GameTests(unittest.TestCase):
    """游戏里的设置，和开跑前核对用的是同一份。"""

    def test_the_owner_and_a_new_player(self):
        for jobs in (*((job,) for job in td.JOBS), (td.HUNT, td.CATCH)):
            self.assertEqual({}, game(jobs), jobs)
        self.assertEqual({"g.mount": td.STOP, "g.assist": td.WARN, "g.show": td.WARN, "g.duel": td.WARN}, {key: row.act for key, row in game(RUN, base=stock).items()})
        self.assertIn("g.aimat", game((td.HUNT,), base=stock))

    def test_only_big_numbers_and_only_in_a_fight(self):
        changed = {"伤害跳字": "大", "星结瞄准模式准心吸附": "关闭"}
        self.assertEqual({}, game(RUN, **changed))
        self.assertEqual({"g.digits"}, set(game((td.HUNT,), **changed)))
        self.assertEqual({"g.digits", "g.snap.on"}, set(game((td.HUNT, td.CATCH), **changed)))
        for small in ("小", "关闭", "没认清"):
            self.assertEqual({}, game((td.HUNT,), **{"伤害跳字": small}))

    def test_the_catch_key(self):
        self.assertEqual({}, game((td.HUNT,), **{"星结奇波": "h"}))
        row = game((td.HUNT, td.CATCH), **{"星结奇波": "h"})["g.link"]
        self.assertEqual((td.STOP, "H", "G"), (row.act, row.now, row.tested))
        self.assertEqual({}, game((td.HUNT, td.CATCH), **{"星结奇波": "6"}), "长得像的字母不算改过")

    def test_changed_keys(self):
        row = game(RUN, **{"地图": "n", "普攻": "k"})["g.keys"]
        self.assertEqual((td.STOP, "「地图」是 N"), (row.act, row.now))
        self.assertIn("「普攻」是 K", game((td.HUNT,), **{"普攻": "k"})["g.keys"].now)
        self.assertEqual({}, game(RUN, config={**OWNER, "前进键": "e"}, **{"向前移动": "e"}), "在软件里说过的，照说的比")

    def test_what_does_not_matter_is_only_noted(self):
        changed = {"画质": "流畅", "帧数": "120帧", "垂直同步": "开启", "显示模式": "窗口", "战斗镜头自动回正": "关闭", "镜头灵敏度": 9}
        self.assertEqual({}, game(td.JOBS, **changed))
        self.assertLessEqual({"g.quality", "g.fps", "g.sync", "g.mode", "g.recenter", "g.aim"}, set(gs.as_tested({**whole(owner()), **changed}, RUN, OWNER)))

    def test_nothing_read_is_nothing_seen(self):
        self.assertEqual({}, gs.as_tested({}, td.JOBS, OWNER))

    def test_where_to_change_it(self):
        row = game(RUN, base=stock)["g.assist"]
        self.assertEqual(("开启", "关闭", "在游戏的 设置 → 其他 里改。", {}), (row.now, row.tested, row.fix, row.put))


class PcTests(unittest.TestCase):
    def test_what_counts_as_wide(self):
        for size in ((1920, 1080), (2560, 1440), (3840, 2160), (1366, 768), (1280, 720), (1600, 900)):
            self.assertTrue(td.wide(*size), size)
        for size in ((1920, 1200), (3440, 1440), (1024, 768), (0, 0), (0, 5)):
            self.assertFalse(td.wide(*size), size)

    def test_a_small_picture_on_a_small_screen(self):
        row = pc(frame=(1600, 900), window=(1600, 900), screen=(1920, 1080))["p.size"]
        self.assertEqual((td.WARN, "1600×900", "1920×1080"), (row.act, row.now, row.tested))
        self.assertIn("「显示模式」选成「全屏」", row.fix)
        self.assertIn("屏幕放不下", row.say)
        row = pc(frame=(1600, 900), screen=(2560, 1440))["p.size"]
        self.assertNotIn("全屏", row.fix)
        self.assertIn("「分辨率」选成 1920×1080", row.fix)
        row = pc(frame=(2560, 1440), screen=(2560, 1440))["p.size"]
        self.assertNotIn("字小", row.say)
        self.assertNotIn("全屏", pc(frame=(1600, 900))["p.size"].fix, "屏幕多大没问到，不猜")

    def test_a_screen_that_cannot_show_it(self):
        """1366×768 的屏幕选不了 1920×1080，不能叫他去选。"""
        row = pc(frame=(1280, 720), screen=(1366, 768))["p.size"]
        self.assertIn("全屏", row.fix)
        self.assertNotIn("1920×1080", row.fix)
        self.assertEqual("", pc(frame=(1366, 768), screen=(1366, 768))["p.size"].fix)
        self.assertEqual("", pc(frame=(1280, 720), screen=(1280, 1024))["p.size"].fix, "这种屏幕选了全屏，比例就不对了")

    def test_a_long_screen_is_not_told_to_go_full(self):
        """2560×1080：全屏时比例不对，刚叫他换掉。缩成 1600×900 以后又叫他选全屏，就来回打转。"""
        full = pc(frame=(2560, 1080), window=(2560, 1080), screen=(2560, 1080))["p.shape"]
        self.assertIn("不是「全屏」", full.fix)
        row = pc(frame=(1600, 900), window=(1600, 900), screen=(2560, 1080))["p.size"]
        self.assertIn("屏幕放不下", row.say)
        self.assertEqual("", row.fix)

    def test_a_picture_that_is_cut_off(self):
        found = pc(frame=(1536, 864), window=(1920, 1080), screen=(1920, 1080))
        self.assertEqual({"p.cut": td.STOP}, {key: row.act for key, row in found.items()}, "只有一角的时候，不叫他去换分辨率")
        for window in ((1920, 1111), (1936, 1119), (1920, 1300)):
            self.assertEqual({}, pc(frame=(1920, 1080), window=window), window)

    def test_the_wrong_shape(self):
        found = pc(frame=(1920, 1200), window=(1920, 1200), screen=(1920, 1200))
        self.assertEqual({"p.shape": td.STOP}, {key: row.act for key, row in found.items()})
        self.assertIn("不是「全屏」", found["p.shape"].fix)
        self.assertIn("选成「全屏」", pc(frame=(1920, 1200), screen=(2560, 1440))["p.shape"].fix)
        beside = pc(frame=(1720, 1440), screen=(3440, 1440))["p.shape"].fix
        self.assertNotIn("全屏", beside, "屏幕自己就不是 16:9，叫他选全屏还是不对；他也没在全屏")

    def test_only_when_the_game_really_is_higher(self):
        self.assertEqual({}, pc(higher=False))
        self.assertEqual(td.STOP, pc(higher=True)["p.admin"].act)
        self.assertEqual((), td.compare(td.pc({"child": True, "higher": True, "hdr": True}), RUN), "后台桌面有自己的助手")

    def test_the_rest(self):
        for look, which in (({"hdr": True}, "p.hdr"), ({"swap": True}, "p.swap")):
            self.assertEqual({which: td.WARN}, {key: row.act for key, row in pc(**look).items()})
        self.assertEqual({}, pc(hdr=False, swap=False, accel=True, scale=150), "指针精确度和显示缩放先只记下来")
        self.assertEqual((150, True, td.DESKTOP), tuple(td.pc({"child": False, "scale": 150, "accel": True})[key] for key in ("p.scale", "p.accel", "p.where")))
        for server, said in (("ja", 1), ("zh-TW", 1), ("zh-CN", 0), ("", 0), (None, 0)):
            self.assertEqual(said, len(td.compare(td.pc({}, server), RUN)), server)
        self.assertEqual({}, td.pc({}))


class SayTests(unittest.TestCase):
    """每句话：看得懂，不被旧界面换成别的话，停下来的拆得开。"""

    def said(self):
        for item in td.ITEMS:
            yield from (item.name, item.why, item.fix, *(why for _act, _proof, why, *_ in item.odd.values()))
        every = {**soft(kind="固定", **{SOURCE: MINE, FILE: "a.json", MOUNT: "右上", LOW: 70, "启用避障": False, "切人间隔(秒)": 9, "跑完后补飞(分钟)": 0, "跑完顺便捡蛋": True,
                                      "开跑前核对游戏设置": False, "前进键": "e", "切人键": "1", **{key: 3 for key in td.TUNING}})}
        books = [every, soft(kind="固定", **{FOLLOW: False, SOURCE: AUTO}), soft(**{FOLLOW: False}), soft(**{"切人间隔(秒)": 0})]
        books += [td.pc({"child": False, "frame": frame, "window": (1920, 1080), "screen": screen, "higher": True, "hdr": True, "swap": True}, "ja")
                  for frame in ((1536, 864), (1920, 1200), (1600, 900), (1920, 1080), (2560, 1440)) for screen in ((1920, 1080), (1920, 1200), (2560, 1440), (1366, 768))]
        read = {**whole(stock()), "柔和镜头": 3, "伤害跳字": "大", "准心吸附强度": "高", "星结瞄准模式准心吸附": "关闭", "地图": "n", "星结奇波": "h", "小地图锁定模式": "镜头朝向", "亮度": 58,
                "隐藏HUD右侧按键提示": "开启", "镜头水平反转": "开启"}
        books.append(gs.as_tested(read, (*td.JOBS, td.CATCH), OWNER))
        for seen in books:
            for row in td.compare(seen, (*td.JOBS, td.CATCH)):
                self.assertTrue(row.name and row.now and row.tested and row.say, row)
                self.assertTrue(row.say.endswith("。") and (not row.fix or row.fix.endswith("。")), row)
                yield from (row.say, row.fix, *(() if row.id.startswith("s.tuning") else (row.name, row.now, row.tested)))

    def test_plain(self):
        from tests.test_ui_texts import JARGON
        seen = {text for text in self.said() if text}
        self.assertGreater(len(seen), 60)
        for text in seen:
            self.assertEqual(text, plain(text))
            self.assertEqual([], [word for word in (*JARGON, "定位模块", "LaunchPaused", "同区", "安全", "封号", "官方") if word in text], text)
            self.assertNotRegex(text, r"None|\{|\}|\bg\.|\bs\.")

    def test_stopping_says_what_to_do(self):
        from src.ui.ui_state import _spoken
        shapes = [td.stop_shape((1920, 1200), screen) for screen in ((1920, 1200), (1920, 1080), (2560, 1600), None)]
        kinds = {**dict.fromkeys(shapes, "pc"), td.STOPS["p.cut"]: "pc", td.STOPS["p.admin"]: "pc"}
        for text in (*shapes, *td.STOPS.values(), *(td.stop_sheet(lang) for lang in ("ja", "zh-TW", "zh-CN", None))):
            with self.subTest(text):
                why, ask = _spoken(text)
                self.assertTrue(why and ask)
                self.assertEqual(text, plain(text))
                self.assertEqual(kinds.get(text, "other"), classify(text))
        for text in (td.stop_mount(lang, known) for lang in ("ja", "zh-TW", None) for known in (None, "连续跳跃", "长按跳跃")):
            with self.subTest(text):
                self.assertTrue(all(_spoken(text)))
                self.assertEqual((text, "mount"), (plain(text), classify(text)))
        self.assertEqual(("size", "cut", "admin"), (pc_kind(shapes[0]), pc_kind(td.STOPS["p.cut"]), pc_kind(td.STOPS["p.admin"])))
        self.assertIn("1920×1200", shapes[0])
        self.assertIn("不是「全屏」", shapes[0])
        self.assertIn("选成「全屏」", shapes[1])
        for item in td.ITEMS:
            if td.ASK in (item.act, *(act for act, *_ in item.odd.values())):
                self.assertIn(item.id, td.STOPS, "旧界面的任务页要靠这句")

    def test_the_three_to_check_by_hand(self):
        japan, home = td.sheet("ja"), td.sheet("zh-CN")
        self.assertEqual({want for name, want in td.JAPANESE.items() if name in ("空中骑乘快捷操作", "小地图锁定模式", "柔和镜头")}, {row[:3] for row in japan})
        self.assertEqual([("控制", "空中骑乘快捷操作", "长按跳跃"), ("其他", "小地图锁定模式", "锁定方向"), ("控制", "柔和镜头", "0")], [row[:3] for row in home])
        self.assertEqual(home, td.sheet(None))
        self.assertEqual([("控制", "空中騎乘快捷操作", "長按跳躍"), ("其他", "小地圖鎖定模式", "鎖定方向"), ("控制", "柔和鏡頭", "0")], [row[:3] for row in td.sheet("zh-TW")])
        self.assertEqual({tuple(book) for book in td.LOCAL.values()}, {tuple(td.JAPANESE)}, "两个服写的是同样几项")
        self.assertTrue(all(row[3].endswith("。") for row in japan))
        for row in japan:
            self.assertIn(row[1], td.stop_sheet("ja"))
        self.assertIn("日服", td.stop_sheet("ja"))
        self.assertNotIn("认出", td.stop_sheet(None))


class AbroadTests(unittest.TestCase):
    def test_each_server_reads_in_its_own_words(self):
        """两个服开跑前说的都是它自己的写法。"""
        for lang, name in (("ja", "飛行騎乗ショートカット操作"), ("zh-TW", "空中騎乘快捷操作")):
            short, whole = gs.abroad(lang)
            self.assertIn(name, short)
            self.assertNotIn("空中骑乘快捷操作", short + whole)
        self.assertEqual(("", ""), gs.abroad("zh-CN"))

    def test_which_keys_a_job_presses(self):
        self.assertEqual("W、S、A、D、F、空格、Z、T、Ctrl、Esc、M", gs.keys_of(td.EGGS))
        self.assertTrue(gs.keys_of(td.HUNT).endswith("1、2、3"))
        self.assertIn("鼠标左键", gs.keys_of(td.HUNT))


class NotesTests(unittest.TestCase):
    """点过「知道了」的、弹过的、问过的、自己对过的。"""

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "sub" / "tested.json"
        self.notes = td.Notes(self.path)
        self.row = rows(**{RADIUS: 5})[f"s.tuning.{RADIUS}"]

    def test_the_same_value_is_known_a_new_one_is_not(self):
        for which in ("known", "told", "asked"):
            self.assertFalse(self.notes.has(which, self.row))
            self.notes.add(which, [self.row])
            again = td.Notes(self.path)
            self.assertTrue(again.has(which, self.row))
            self.assertFalse(again.has(which, self.row._replace(now="6 米")))
        self.assertFalse(td.Notes(self.path).has("known", self.row._replace(id="p.size")))

    def test_known_is_forgotten_once_it_is_gone(self):
        size = pc(frame=(1600, 900))["p.size"]
        self.notes.add("known", [self.row, size])
        self.notes.tidy(soft(**{RADIUS: 5}))
        self.assertTrue(self.notes.has("known", self.row))
        self.notes.tidy(soft())
        self.assertFalse(self.notes.has("known", self.row))
        self.assertTrue(self.notes.has("known", size), "没看到的不算没有了")

    def test_known_in_a_fight_is_not_forgotten_on_the_home_page(self):
        """首页只比跑图的几样。打群落才要紧的还是那个值，不能因为首页不说它就忘了。"""
        read = {**whole(owner()), "索敌方式": "距离优先"}
        fight = game((td.HUNT,), **{"索敌方式": "距离优先"})["g.aimat"]
        self.notes.add("known", [fight])
        self.notes.tidy(gs.as_tested(read, RUN, OWNER))
        self.assertTrue(td.Notes(self.path).has("known", fight))
        self.notes.tidy(gs.as_tested(whole(owner()), RUN, OWNER))
        self.assertFalse(td.Notes(self.path).has("known", fight), "真改回去了的才忘")

    def test_a_file_that_is_busy_for_a_moment_is_not_empty(self):
        """杀毒、同步的程序常常占着一小会儿。当成空的，下一次存就把整份盖掉。"""
        self.notes.add("known", [self.row])
        self.notes.check("aaaa1111")
        read, busy = Path.read_text, [PermissionError("占着"), PermissionError("占着")]

        def slow(path, *args, **kwargs):
            if path == self.path and busy:
                raise busy.pop()
            return read(path, *args, **kwargs)
        with patch.object(Path, "read_text", slow):
            notes = td.Notes(self.path)
        notes.look_again(True)
        again = td.Notes(self.path)
        self.assertTrue(again.has("known", self.row) and again.checked("aaaa1111") and again.again)

    def test_a_file_that_stays_busy_does_not_stop_anything(self):
        with patch.object(Path, "read_text", side_effect=PermissionError("占着")), patch("time.sleep"), self.assertLogs(td.logger, "WARNING"):
            self.assertFalse(td.Notes(self.path).checked("aaaa1111"))

    def test_broken_files_count_as_never_asked(self):
        self.path.parent.mkdir()
        for text in ("{坏的", "[]", "3", '{"known": 3, "sheet": [], "again": "x"}', '{"known": {"a": {}}}'):
            self.path.write_text(text, encoding="utf-8")
            with patch.object(td.logger, "warning"):
                notes = td.Notes(self.path)
            self.assertFalse(notes.has("known", self.row))
            self.assertFalse(notes.checked("aaaa1111"))
            self.assertFalse(notes.again)
            notes.add("known", [self.row])
            self.assertTrue(td.Notes(self.path).has("known", self.row))

    def test_a_disk_that_cannot_be_written_does_not_ask_forever(self):
        """存不下来也不拦：这一回里记着，不然每次点开始都从头问。"""
        with patch.object(td, "write", side_effect=OSError("满了")), self.assertLogs(td.logger, "WARNING"):
            self.notes.add("asked", [self.row])
            self.notes.check("aaaa1111")
        self.assertTrue(self.notes.has("asked", self.row))
        self.assertTrue(self.notes.checked("aaaa1111"))

    def test_checked_before_the_account_was_known(self):
        """头一次用，还没认出是哪个号就对过了：算给头一个认出来的号，第二个号要另外对。"""
        self.assertFalse(self.notes.checked(""))
        self.notes.check("")
        self.assertTrue(self.notes.checked(""))
        self.assertTrue(td.Notes(self.path).checked("aaaa1111"))
        again = td.Notes(self.path)
        self.assertFalse(again.checked("bbbb2222"))
        self.assertTrue(again.checked("aaaa1111"))
        self.assertFalse(again.checked(""))

    def test_a_check_that_did_not_help_is_taken_back(self):
        self.notes.check("aaaa1111")
        self.notes.check("bbbb2222")
        self.notes.uncheck("aaaa1111")
        self.assertEqual((False, True), tuple(td.Notes(self.path).checked(who) for who in ("aaaa1111", "bbbb2222")))
        with patch.object(td, "SHEET", td.SHEET + 1):
            self.assertFalse(td.Notes(self.path).checked("bbbb2222"), "单子换过了，要再对一遍")

    def test_taken_back_when_it_was_checked_before_the_account_was_known(self):
        """空着编号时对过，跑起来才认出号、又叫不出坐骑：作废的就是空编号那条，不然下次又领过来算对过。"""
        self.notes.check("")
        self.notes.uncheck("aaaa1111")
        self.assertFalse(td.Notes(self.path).checked("aaaa1111"))
        self.assertFalse(self.notes.checked("aaaa1111"))
        self.assertFalse(self.notes.checked(""))

    def test_which_mount_each_account_rode(self):
        self.assertEqual("", self.notes.kind("aaaa1111"))
        self.notes.rode("aaaa1111", "固定")
        again = td.Notes(self.path)
        self.assertEqual(("固定", ""), (again.kind("aaaa1111"), again.kind("bbbb2222")))

    def test_how_fast_it_flew(self):
        self.assertEqual(0., self.notes.speed("aaaa1111"))
        self.notes.rode("aaaa1111", "吊挂", 8.04)
        again = td.Notes(self.path)
        self.assertEqual(("吊挂", 8.04, 0.), (again.kind("aaaa1111"), again.speed("aaaa1111"), again.speed("bbbb2222")))
        again.rode("aaaa1111", "吊挂")
        self.assertEqual(8.04, again.speed("aaaa1111"), "刚认出还是那一类，速度还没稳住：先留着上次的")
        again.rode("aaaa1111", "固定")
        self.assertEqual(0., td.Notes(self.path).speed("aaaa1111"), "换了一类，上次的速度不是它的")

    def test_look_again_next_time(self):
        self.assertFalse(self.notes.again)
        self.notes.look_again(True)
        self.assertIs(True, td.Notes(self.path).again)
        self.notes.look_again(False)
        self.assertIs(False, td.Notes(self.path).again)

    def test_one_copy_for_the_interface_and_the_task(self):
        with patch.object(td, "FILE", self.path), patch.object(td, "_notes", None):
            self.assertIs(td.notes(), td.notes())
            td.notes().check("aaaa1111")
        self.assertTrue(self.path.exists())


if __name__ == "__main__":
    unittest.main()
