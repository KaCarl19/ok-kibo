"""配队养成那一页背后的计算：读到的和自己填的怎么合、今天刷哪几样、一张表每行写什么、什么时候换新的一天。名字和数字全是编的。"""
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest

from src.kibo.growth import mine as M
from src.kibo.growth import today as T
from src.kibo.records import BEIJING
from tests.test_growth_data import BLUE, BOOK, FIRE, GLASS, GOLD, RED1, RED2, TICKET, TOME, sample

READ = "2026-12-22 16:00:00"


def at(day=22, hour=17, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=BEIJING)


def seen(stock=None, missing=(), heroes=None, when=READ):
    """读游戏的作业存下来的那份。"""
    heroes = {"阿木": {"level": 4, "exp": 0, "rank": 1, "filled": []}} if heroes is None else heroes
    return {"at": when, "stock": {GOLD: 100, RED1: 2} if stock is None else stock, "kibo": [], "missing": list(missing),
            "goals": {name: [{"kind": "角色", "name": name, "now": now}] for name, now in heroes.items()}}


class Base(unittest.TestCase):
    def setUp(self):
        self.data = sample()

    def work(self, mine, raw=None, now=None):
        return T.work_out(self.data, mine, seen() if raw is None else raw, now or at())

    @staticmethod
    def wish(goal="own", own=None, hero="1", **more):
        return {"hero": hero, "goal": goal, "own": own or {}, **more}


class KeepTests(unittest.TestCase):
    """自己那份文件：存得住，坏了不丢，别人写的那份碰不到它。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "growth" / "plan.json"

    def test_round_trip(self):
        mine = M.Mine(wishes=[{"hero": "1", "goal": "cap", "own": {}}], home=True)
        mine.fill_hero("1", {"level": 7}, "2026-12-22 17:00:00")
        mine.fill_stock(RED1, 30, "2026-12-22 17:00:00")
        M.save(mine, self.path)
        self.assertEqual(mine, M.load(self.path))

    def test_nothing_saved_yet(self):
        self.assertEqual(M.Mine(), M.load(self.path))

    def test_a_broken_file_is_kept_aside(self):
        """手填的都在里面，坏了也不能悄悄扔掉。"""
        self.path.parent.mkdir()
        self.path.write_text("{坏的", "utf-8")
        with self.assertLogs("src.kibo.growth.mine", "WARNING"):
            self.assertEqual(M.Mine(), M.load(self.path))
        M.save(M.Mine(home=True), self.path)
        self.assertEqual(["{坏的"], [old.read_text("utf-8") for old in self.path.parent.glob("plan.坏了*.json")])
        self.assertTrue(M.load(self.path).home)

    def test_odd_things_inside_do_not_break_it(self):
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({"wishes": "x", "heroes": [], "stock": {RED1: [3, READ], BLUE: "多"}, "home": 1, "以后才有的": 5}), "utf-8")
        mine = M.load(self.path)
        self.assertEqual(([], {}, {RED1: [3, READ]}, False), (mine.wishes, mine.heroes, mine.stock, mine.home))


class NowTests(Base):
    """读到的、自己填的、刷完的，合成一份。"""

    def look(self, mine, raw=None, now=None):
        return T.look(self.data, mine, seen() if raw is None else raw, now or at())

    def test_mine_stays_after_the_next_reading(self):
        """手改的要记住，下次读不会冲掉。"""
        mine = M.Mine()
        mine.fill_hero("1", {"rank": 2}, READ)
        mine.fill_stock(BLUE, 9, READ)
        for raw in (seen(), seen(when="2026-12-23 16:00:00", stock={GOLD: 5, BLUE: 4}, heroes={"阿木": {"level": 6, "rank": 1, "filled": [1]}})):
            now = self.look(mine, raw)
            self.assertEqual((2, 9), (now.person("1").now["rank"], now.stock[BLUE]))

    def test_says_when_mine_and_the_game_disagree(self):
        """后来又看到了、和填的不一样，要说出来，不能一直悄悄用旧的。"""
        mine = M.Mine()
        mine.fill_hero("1", {"level": 5, "rank": 1}, READ)
        mine.fill_stock(BLUE, 9, READ)
        same = seen(when=READ, heroes={"阿木": {"level": 4}})
        self.assertEqual((), self.look(mine, same).clashes, "填的时候就是照那一次改的，不算")
        later = seen(when="2026-12-22 18:00:00", stock={GOLD: 5, BLUE: 4}, heroes={"阿木": {"level": 6, "rank": 1}})
        self.assertEqual({("1", "level", 5, 6), (BLUE, "", 9, 4)}, {tuple(one) for one in self.look(mine, later).clashes})

    def test_somebody_filled_in_by_hand(self):
        mine = M.Mine()
        mine.fill_hero("2", {"level": 8}, READ)
        now = self.look(mine)
        self.assertEqual(["双生子", "阿木"], [one.name for one in now.people], "等级高的在前")
        self.assertEqual((False, True), (now.person("2").read, now.person("1").read))

    def test_what_was_not_seen_clearly(self):
        raw = seen(heroes={"阿木": {"level": 4, "exp": 0}}, missing=["有个74 级的角色没算进去：名字不在角色名单里，要自己选是谁", "阿木：灵子的等级没读清",
                                                                  "蓝石一：数量没读清，没算进去", "背包里有 9 格图标不认识，没算进去"])
        now = self.look(M.Mine(), raw)
        self.assertEqual(("rank", "filled"), now.person("1").holes)
        self.assertEqual((74,), now.strangers)
        self.assertIn(BLUE, now.unsure)
        self.assertEqual((), now.gaps, "那几句都不算没看全")
        mine = M.Mine()
        mine.fill_hero("1", {"rank": 1, "filled": 2}, READ)
        mine.fill_hero("2", {"level": 74, "named": 1}, READ)
        mine.fill_stock(BLUE, 3, READ)
        now = self.look(mine, raw)
        self.assertEqual(((), ()), (now.person("1").holes, now.strangers), "填过的就不再说")
        self.assertNotIn(BLUE, now.unsure)

    def test_the_one_it_cannot_name_is_remembered(self):
        """主角在游戏里写的是玩家起的名字，每次看都认不出。说过一次是谁，以后就当还是他；等级变了问一句，不从头再问。"""
        line, mine = "有个{} 级的角色没算进去：名字没读清".format, M.Mine()
        mine.fill_hero("2", {"level": 74, "named": 1}, READ)
        now = self.look(mine, seen(missing=[line(74)]))
        self.assertEqual(((), (), {"level": 74}), (now.strangers, now.clashes, now.person("2").now))
        now = self.look(mine, seen(missing=[line(80)], when="2026-12-23 16:00:00"))
        self.assertEqual(((), [("2", "level", 74, 80)]), (now.strangers, [tuple(one) for one in now.clashes]))
        now = self.look(mine, seen(missing=[line("看不清几")], when="2026-12-23 16:00:00"))
        self.assertEqual(((), ()), (now.strangers, now.clashes), "几级都没看清的，没什么好问的")
        self.assertEqual((30,), self.look(mine, seen(missing=[line(30), line(74)])).strangers, "两个都认不出的，几级对得上的才是他")

    def test_filling_in_someone_else_does_not_hide_the_stranger(self):
        mine = M.Mine()
        mine.fill_hero("2", {"level": 30}, READ)
        self.assertEqual((74,), self.look(mine, seen(missing=["有个74 级的角色没算进去：名字没读清"])).strangers)

    def test_one_picture_for_several_things(self):
        raw = seen(missing=["背包第 1 个页签第 3 行第 2 格（20 个）可能是红石二、蓝石一，点开那一格再读一次"])
        self.assertLessEqual({RED2, BLUE}, self.look(M.Mine(), raw).unsure)

    def test_what_the_bag_never_shows(self):
        """有几种背包里根本不显示，没读到不等于没有。"""
        now = self.look(M.Mine())
        self.assertLessEqual({FIRE, GLASS}, now.unsure)
        self.assertNotIn(GOLD, now.unsure)
        self.assertNotIn(BLUE, now.unsure, "背包翻完了还没有的，就是真的没有")

    def test_half_read(self):
        for line in ("背包没读，材料有多少不知道", "背包「道具」的第 2 个页签没翻到底", "背包第 1 个小页签翻过了头，中间可能漏了几行"):
            with self.subTest(line):
                now = self.look(M.Mine(), seen(missing=[line]))
                self.assertEqual((line,), now.gaps)
                self.assertIn(BLUE, now.unsure, "没翻完，没看到的说不准")

    def test_never_read(self):
        now = T.look(self.data, M.Mine(), None, at())
        self.assertEqual(("", (), ()), (now.at, now.people, now.gaps))
        self.assertIn(BLUE, now.unsure)

    def test_finished_runs_count_until_the_next_reading(self):
        """刷完一样，按平均掉落先加上；再读一遍背包以后以读到的为准，不加两遍。"""
        mine = M.Mine(ticks=[{"id": "daily:1", "times": 2, "at": "2026-12-22 17:00:00", "day": "2026-12-22"}])
        self.assertEqual(100 + 20000, self.look(mine).stock[GOLD])
        self.assertEqual(7, self.look(mine, seen(when="2026-12-22 18:00:00", stock={GOLD: 7})).stock[GOLD])
        mine.fill_stock(GOLD, 50, "2026-12-22 17:30:00")
        self.assertEqual(50, self.look(mine).stock[GOLD], "填的时候已经刷完了")

    def test_weekly_tickets_used_this_week(self):
        """每周限次的打过就少一次，下周一凌晨 4 点补回来。2026-12-21 是周一。"""
        mine = M.Mine(ticks=[{"id": "weekly:1", "times": 2, "at": "2026-12-22 17:00:00", "day": "2026-12-22"}])
        self.assertEqual(1, self.look(mine).stock[TICKET])
        self.assertNotIn(TICKET, self.look(mine, now=at(28, 4)).stock)
        self.assertEqual(1, self.look(mine, now=at(28, 3)).stock[TICKET])


class GoalTests(Base):
    def choices(self, now, **more):
        one = T.Person("1", "阿木", now, **more)
        return {choice.id: choice for choice in T.choices(self.data, one, cap=8)}

    def test_ready_made_goals(self):
        got = self.choices({"level": 4, "rank": 1, "filled": 2}, main=(1, 2))
        self.assertEqual({"level": 8}, got["cap"].goal)
        self.assertEqual({"rank": 2}, got["next"].goal)
        self.assertEqual({"小招": 6, "大招": 3}, got["skills"].goal["skills"])
        self.assertEqual({"level": 10, "rank": 3, "filled": 5}, got["full"].goal)
        self.assertEqual(["cap", "next", "skills", "full", "own"], list(got))
        self.assertFalse(any(choice.done for choice in got.values()))

    def test_already_there(self):
        got = self.choices({"level": 10, "rank": 3, "filled": 5}, main=(1,))
        self.assertTrue(got["cap"].done and got["next"].done and got["skills"].done and got["full"].done)

    def test_no_main_skill_known(self):
        """没有战斗资料，不知道哪个是主力技能，就不给这一条。"""
        self.assertNotIn("skills", self.choices({"level": 4, "rank": 1}))

    def test_how_high_you_can_go(self):
        """账号等级没填，按最高的那个角色推：能练到 6 级的人，至少开到了 8 级。"""
        people = [T.Person("1", "阿木", {"level": 6})]
        self.assertEqual(8, T.level_cap(self.data, people))
        self.assertEqual(5, T.level_cap(self.data, people[:0]))
        self.assertEqual(10, T.level_cap(self.data, people, 25))


class SheetTests(Base):
    def test_what_to_do_today(self):
        """升到第 2 阶要 3 个红石一，手里没有，一次出 4 个：今天去一次。刷不到的那几样也要列出来，不能当没这回事。"""
        mine, raw = M.Mine(wishes=[self.wish(own={"level": 4})]), seen(stock={GOLD: 10 ** 7}, heroes={"阿木": {"level": 10, "rank": 1, "filled": []}})
        self.assertEqual((), self.work(mine, raw).today, "已经到了，今天什么都不用刷")
        self.data = sample(recipes=[], stages=[one for one in self.data.part("stages") if one["id"] in ("boss:1", "daily:1")])
        mine = M.Mine(wishes=[self.wish(own={"rank": 2})])
        sheet = self.work(mine, raw)
        self.assertEqual([("boss:1", "首领·石像 一", 1, 30, "")], [tuple(row.values()) for row in sheet.today])
        self.assertEqual({"没有常驻来源"}, {row.where for row in sheet.rows if row.name in ("蓝石一", "红石二")})
        self.assertEqual((("1", "阿木", "石阶 1→2"),), sheet.wishes)

    def big(self, **more):
        """只有一种副本能刷经验：1 级到 10 级要 4500，手里没有，每次平均 3000。"""
        mine = M.Mine(wishes=[self.wish(own={"level": 10})], **more)
        return mine, seen(stock={GOLD: 10 ** 7}, heroes={"阿木": {"level": 1, "rank": 1, "filled": []}})

    def test_today_follows_the_calendar(self):
        """体力按一整天算时，今天这一份和计算那边按天排的第一天一样。"""
        self.data = sample(levels={**self.data.part("levels"), "hero": {"exp": [100000] * 10, "player": [1] * 10, "gold": 0}})
        mine, raw = self.big()
        sheet = self.work(mine, raw)
        first = sheet.plan["calendar"][0]["runs"]
        self.assertEqual(first, {row["name"]: row["times"] for row in sheet.today})
        self.assertEqual(240, sum(row["times"] * row["stamina"] for row in sheet.today))

    def test_ticked_rows_stay_and_the_rest_does_not_jump(self):
        self.data = sample(levels={**self.data.part("levels"), "hero": {"exp": [100000] * 10, "player": [1] * 10, "gold": 0}})
        mine, raw = self.big()
        first = self.work(mine, raw)
        T.keep_today(mine, first)
        T.tick(mine, 0, True, at(hour=18))
        again = self.work(mine, raw, at(hour=18))
        self.assertEqual([(row["id"], row["times"]) for row in first.today], [(row["id"], row["times"]) for row in again.today])
        self.assertTrue(again.today[0]["done"])
        self.assertLess(again.plan["stamina"], first.plan["stamina"], "刷完的从总数里扣掉")
        T.keep_today(mine, again)
        T.tick(mine, 0, False, at(hour=19))
        self.assertEqual([], mine.ticks)
        self.assertFalse(mine.today["rows"][0]["done"])

    def test_new_day_at_four(self):
        self.data = sample(levels={**self.data.part("levels"), "hero": {"exp": [100000] * 10, "player": [1] * 10, "gold": 0}})
        mine, raw = self.big()
        T.keep_today(mine, self.work(mine, raw))
        T.tick(mine, 0, True, at(hour=18))
        self.assertTrue(self.work(mine, raw, at(23, 3, 59)).today[0]["done"], "凌晨 4 点以前还是昨天")
        fresh = self.work(mine, raw, at(23, 4))
        self.assertEqual("2026-12-23", fresh.day)
        self.assertFalse(any(row["done"] for row in fresh.today))
        self.assertEqual(240, sum(row["times"] * row["stamina"] for row in fresh.today))

    def test_changing_the_goal_keeps_what_is_done(self):
        """刷了一半换目标：刷完的还在，剩下的体力排新的。"""
        self.data = sample(levels={**self.data.part("levels"), "hero": {"exp": [100000] * 10, "player": [1] * 10, "gold": 0}})
        mine, raw = self.big(set={"per_day": 90})
        T.keep_today(mine, self.work(mine, raw))
        T.tick(mine, 0, True, at(hour=18))
        mine.set["per_day"] = 150
        rows = self.work(mine, raw, at(hour=18)).today
        self.assertEqual([(3, True), (2, False)], [(row["times"], bool(row["done"])) for row in rows])

    def test_only_a_little_stamina_left_today(self):
        self.data = sample(levels={**self.data.part("levels"), "hero": {"exp": [100000] * 10, "player": [1] * 10, "gold": 0}})
        mine, raw = self.big(set={"spare": ["2026-12-22", 70, "2026-12-22 17:00:00"]})
        self.assertEqual([2], [row["times"] for row in self.work(mine, raw).today])
        self.assertEqual([8], [row["times"] for row in self.work(mine, raw, at(23, 12)).today], "只管今天")

    def test_weekly_first(self):
        """每周限次的先打，打完这周的就轮到别的。"""
        mine = M.Mine(wishes=[self.wish(own={"rank": 3})])
        raw = seen(stock={GOLD: 0}, heroes={"阿木": {"level": 10, "rank": 2, "filled": [1, 2, 3, 4, 5]}})
        sheet = self.work(mine, raw)
        self.assertEqual(("weekly:1", 1), (sheet.today[0]["id"], sheet.today[0]["times"]))
        self.assertTrue(any("每周" in line for line in sheet.why))

    def test_table(self):
        self.data = sample(recipes=[])
        mine = M.Mine(wishes=[self.wish(own={"level": 6, "filled": 3})])
        rows = {row.name: row for row in self.work(mine, seen(stock={GOLD: 10 ** 7, RED1: 1, BLUE: 5})).rows}
        self.assertEqual((2, 1, 1, "首领·石像 一", 1, 30), tuple(getattr(rows["红石一"], key) for key in ("need", "have", "lack", "where", "times", "stamina")))
        self.assertEqual((0, "", 0), (rows["蓝石一"].lack, rows["蓝石一"].where, rows["蓝石一"].times), "够了的不写去哪刷")
        self.assertTrue(rows["火尘"].unsure)
        self.assertIn("野外的奇波", rows["火尘"].where, "不用刷的写从哪来")
        self.assertEqual([True, False], sorted({bool(row.lack) for row in rows.values()}, reverse=True))
        order = [bool(row.lack) for row in self.work(mine).rows]
        self.assertEqual(sorted(order, reverse=True), order, "差的在前，够了的在后")

    def test_one_stage_for_two_things_is_counted_once(self):
        """两样材料刷同一个副本：次数和体力只写一遍，不然加起来会多出一倍。"""
        self.data = sample(recipes=[], stages=[one for one in self.data.part("stages") if one["id"] in ("story:1", "daily:2")])
        mine = M.Mine(wishes=[self.wish(own={"filled": 5})])
        sheet = self.work(mine, seen(stock={GOLD: 10 ** 7, RED2: 5, FIRE: 99}))
        both = [row for row in sheet.rows if row.lack]
        self.assertEqual({"红石一", "蓝石一"}, {row.name for row in both})
        self.assertEqual(sheet.plan["stamina"], sum(row.stamina for row in both))
        self.assertIn("顺带", " ".join(row.where for row in both))

    def test_made_from_a_lower_one(self):
        """差的那种要拿低一级的合成：写清去哪刷低一级的。"""
        self.data = sample(stages=[one for one in self.data.part("stages") if one["id"] in ("boss:1", "daily:1")])
        mine = M.Mine(wishes=[self.wish(own={"filled": 5})])
        raw = seen(stock={GOLD: 10 ** 7, RED1: 2, BLUE: 1, FIRE: 99}, heroes={"阿木": {"level": 4, "rank": 1, "filled": [1, 2, 3, 4]}})
        row = next(row for row in self.work(mine, raw).rows if row.name == "红石二")
        self.assertEqual(("boss:1", 1, 30), (row.stage, row.times, row.stamina))
        self.assertIn("合成", row.where)

    def test_opened_from_a_box(self):
        """手里有自选的盒子：写打开它，不能说成拿低一级的合成。"""
        self.data = sample(recipes=[], stages=[])
        mine = M.Mine(wishes=[self.wish(own={"filled": 1})])
        row = next(row for row in self.work(mine, seen(stock={GOLD: 10 ** 7, FIRE: 99, "3:90": 5})).rows if row.name == "红石一")
        self.assertEqual((0, True), (row.times, "盒子" in row.where or "没有" in row.where))

    def test_exp_books_add_up(self):
        mine = M.Mine(wishes=[self.wish(own={"level": 6})])
        row = next(row for row in self.work(mine, seen(stock={GOLD: 10 ** 7, BOOK: 3, TOME: 0})).rows if row.key == "exp:hero")
        self.assertEqual((900, 300, 600), (row.need, row.have, row.lack))

    def test_level_unknown_is_filled_from_the_rank(self):
        """等级没看清、第几阶看清了：到得了这一阶，至少有那么多级。"""
        mine = M.Mine(wishes=[self.wish(own={"level": 9})])
        sheet = self.work(mine, seen(heroes={"阿木": {"rank": 2, "filled": []}}))
        self.assertTrue(sheet.ok, sheet.problems)
        self.assertTrue(any("阿木" in line and "没看清" in line for line in sheet.guess))

    def test_filled_in_wrong(self):
        mine = M.Mine(wishes=[self.wish(own={"level": 9})])
        mine.fill_hero("1", {"level": 2, "rank": 2}, READ)
        sheet = self.work(mine)
        self.assertFalse(sheet.ok)
        self.assertIn("至少要 5 级", sheet.problems[0])

    def test_kibo_and_gear_go_along(self):
        raw = seen()
        raw["goals"]["阿木"] += [{"kind": "装备", "name": "铁剑", "now": {"level": 1}}, {"kind": "奇波", "name": "小鸟", "now": {"level": 2}}]
        mine = M.Mine(wishes=[self.wish(own={"level": 5}, kibo=True, gears=True)])
        sheet = self.work(mine, raw)
        self.assertEqual({"阿木", "小鸟", "铁剑"}, {goal["name"] for goal in sheet.plan["goals"]})
        self.assertEqual(1, len(sheet.wishes), "一个角色说一句")

    def test_what_is_a_guess_is_said(self):
        mine = M.Mine(wishes=[self.wish(own={"filled": 3})], ticks=[{"id": "daily:1", "times": 1, "at": "2026-12-22 16:30:00", "day": "2026-12-22"}])
        self.data = sample(stages=[*self.data.part("stages"), {**self.data.part("stages")[0], "id": "daily:9", "name": "日常·很难", "recommend": 70}])
        said = "\n".join(self.work(mine).guess)
        for part in ("240", "先当一个都没有", "平均", "最高只排到 20 级"):
            self.assertIn(part, said)
        mine.set.update(per_day=100, reach=1000)
        mine.fill_stock(FIRE, 9, READ)
        said = "\n".join(self.work(mine).guess)
        for part in ("240", "先当一个都没有", "最高"):
            self.assertNotIn(part, said, "自己填过的就不是估的")

    def test_nothing_chosen(self):
        sheet = self.work(M.Mine())
        self.assertEqual((True, (), ()), (sheet.ok, sheet.today, sheet.rows))

    def test_somebody_the_pack_does_not_know(self):
        """换了游戏资料，以前选的那个没有了：不算他，不报错。"""
        self.assertEqual((), self.work(M.Mine(wishes=[self.wish(hero="77")])).wishes)

    def test_too_hard_is_left_out(self):
        """没说能打多难的，按等级最高的角色估；自己说了的听自己的。"""
        self.data = sample(recipes=[], stages=[{**one, "recommend": 50} if one["id"] == "daily:2" else one for one in self.data.part("stages")])
        mine = M.Mine(wishes=[self.wish(own={"level": 6})])
        row = lambda: next(row for row in self.work(mine).rows if row.key == "exp:hero")
        self.assertIn("50", row().where)
        self.assertEqual(0, row().times)
        mine.set["reach"] = 60
        self.assertGreater(row().times, 0)

    def test_everything_said_is_plain(self):
        """「怎么算的」每一段都有标题和内容，没有材料编号。"""
        mine = M.Mine(wishes=[self.wish(own={"level": 9, "rank": 2, "filled": 3})])
        sheet = self.work(mine)
        self.assertGreater(len(sheet.steps), 3)
        for title, lines in sheet.steps:
            self.assertTrue(title and lines)
        text = "\n".join("\n".join(lines) for _title, lines in sheet.steps)
        self.assertNotRegex(text, r"\d+:\d+")
        self.assertNotIn("推荐等级上限", text, "那是计算那边的叫法，界面上叫别的")


class ShortTests(unittest.TestCase):
    def test_big_numbers(self):
        self.assertEqual(["7", "99999", "12.3 万", "1254.6 万", "1.2 亿"], [T.short(n) for n in (7, 99999, 123456, 12546151, 120000000)])


if __name__ == "__main__":
    unittest.main()
