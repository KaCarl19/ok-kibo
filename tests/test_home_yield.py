"""家园派驻：产出估算。期望值都是按写在 docs/spec/home.md 里的算式手算的。"""
import unittest

from src.kibo.home import data as home_data
from src.kibo.home.data import NoHomeData
from src.kibo.home.model import read_home
from src.kibo.home.yield_calc import GUESSES, estimate, merge, shown_percent
from tests.test_home_model import RAW_DATA, sample

DATA = sample()


def home(buildings, pets=(), **more):
    return read_home({"level": 3, "buildings": buildings, "pets": list(pets), **more}, DATA)


def pet(uid, species, labors, **more):
    return {"id": uid, "species": species, "labors": labors, **more}


CUTTER = pet("a", "毛团", {"砍树": 50, "木工": 50})


class MergeTests(unittest.TestCase):
    def test_each_way_of_stacking(self):
        self.assertEqual(merge([], 3), 0)
        self.assertAlmostEqual(merge([.1, .2], 3), .3)            # 相加
        self.assertAlmostEqual(merge([.1, .2], 4), .2)            # 取最大
        self.assertAlmostEqual(merge([.1, .2], 5), 1.1 * 1.2 - 1)  # (1+a)(1+b)-1
        self.assertAlmostEqual(merge([.1, .2], 6), 1 - .9 * .8)   # 1-(1-a)(1-b)
        self.assertAlmostEqual(merge([5, 3], 7), 3)               # 取最小
        self.assertAlmostEqual(merge([.1, .2], 1), .2)            # 不可叠加：只算最大的一个
        with self.assertRaises(ValueError):
            merge([.1, .2], 8)                                    # 多种参数并存，合不成一个数


class YieldTests(unittest.TestCase):
    def only(self, state, **more):
        report = estimate(state, **more)
        self.assertEqual(len(report.lines), 1)
        return report.lines[0]

    def test_gathering_speeds_up_with_the_score(self):
        line = self.only(home([{"name": "砍树点", "pets": "a"}], [CUTTER]))
        self.assertAlmostEqual(line.speed, 1 / .75)
        self.assertAlmostEqual(line.per_day["木头"], 86400 / 100 * 4 / .75)
        self.assertAlmostEqual(line.per_day["树皮"], 86400 / 200 / .75)
        self.assertAlmostEqual(line.value_per_day, 86400 / 100 * 4 / .75 * 2)

    def test_gathering_without_a_pet_stops(self):
        line = self.only(home([{"name": "砍树点"}]))
        self.assertEqual((line.speed, line.per_day), (0, {}))
        self.assertIn("停", line.text)

    def test_same_kind_of_bonus_adds_up_then_the_pet_multiplies(self):
        line = self.only(home([{"name": "砍树点", "pets": "a"}], [CUTTER], techs=["快斧头", "勤快手册"]))
        self.assertAlmostEqual(line.speed, 1 / ((1 - .05 - .1) * .75))
        self.assertEqual([(u.source, u.name, round(u.value, 4)) for u in line.used],
                         [("心得", "快斧头", .05), ("心得", "勤快手册", .1), ("评分", "毛团 砍树 50 分", .25)])

    def test_bonus_only_counts_where_it_applies(self):
        miner = pet("a", "石墩", {"挖晶": 50})
        line = self.only(home([{"name": "水晶台", "pets": "a"}], [miner], techs=["快斧头", "勤快手册", "好刨子"]))
        self.assertAlmostEqual(line.speed, 1 / (.9 * .75))

    def test_extra_products_are_not_sped_up(self):
        line = self.only(home([{"name": "砍树点", "pets": "a"}], [CUTTER], techs=["多砍一点"]))
        self.assertAlmostEqual(line.per_day["木头"], 86400 / 100 * 4 / .75 + 180)
        self.assertIn(GUESSES["extra"], estimate(home([{"name": "砍树点", "pets": "a"}], [CUTTER], techs=["多砍一点"])).guesses)

    def test_talents_of_the_pet(self):
        line = self.only(home([{"name": "砍树点", "pets": "a"}], [dict(CUTTER, talents=["双份"])]))
        self.assertAlmostEqual(line.per_day["木头"], 86400 / 100 * 4 / .75 * 1.1)
        miner = pet("a", "石墩", {"挖晶": 50}, talents=["红手", "双份"])
        line = self.only(home([{"name": "水晶台", "pets": "a"}], [miner]))
        self.assertAlmostEqual(line.per_day["红水晶"], 288 / .75 * 1.5)
        self.assertAlmostEqual(line.per_day["蓝水晶"], 288 / .75)
        logger = dict(CUTTER, talents=["红手"])      # 砍树点没有红元素的产物，这条天赋用不上，也不该列出来
        self.assertEqual([u.source for u in self.only(home([{"name": "砍树点", "pets": "a"}], [logger])).used], ["评分"])

    def test_making_things_rounds_down_to_whole_seconds(self):
        def seconds(score, recipe, **more):
            state = home([{"name": "木工房", "pets": "a", "recipe": recipe}], [pet("a", "毛团", {"木工": score})], **more)
            return self.only(state).seconds
        self.assertEqual(seconds(30, "小板凳"), (3, 2))       # 3×0.73=2.19
        self.assertEqual(seconds(38, "小板凳"), (3, 1))       # 3×0.658=1.974
        self.assertEqual(seconds(90, "小板凳"), (3, 1))       # 最快就是 1 秒，再高的评分没用
        self.assertEqual(seconds(50, "大柜子", techs=["好刨子"], wild=["风车"]), (60, 25))   # 60×(1-0.24)×0.55=25.08

    def test_making_things_without_a_pet_still_works(self):
        line = self.only(home([{"name": "木工房", "recipe": "大柜子"}], techs=["好刨子"]))
        self.assertEqual(line.seconds, (60, 48))
        self.assertAlmostEqual(line.speed, 60 / 48)

    def test_only_one_possible_time_needs_no_recipe(self):
        """这里能做的东西用时全一样，不说做什么也知道几秒。"""
        raw = [dict(b, recipes=[1]) if b["name"] == "木工房" else b for b in RAW_DATA["buildings"]]
        state = read_home({"level": 1, "buildings": [{"name": "木工房", "pets": "a"}], "pets": [CUTTER]}, sample(buildings=raw))
        line = self.only(state)
        self.assertEqual((line.seconds, line.speed), ((3, 1), 3))

    def test_making_things_without_a_recipe_only_gives_the_speed(self):
        report = estimate(home([{"name": "木工房", "pets": "a"}], [CUTTER], techs=["多一把"]))
        line = report.lines[0]
        self.assertIsNone(line.seconds)
        self.assertAlmostEqual(line.speed, 1 / .55)
        self.assertAlmostEqual(line.chances["多做出一个"], .1)
        self.assertEqual(line.per_day, {})

    def test_hungry_pet_keeps_only_part_of_its_bonus(self):
        state = home([{"name": "砍树点", "pets": "a"}], [dict(CUTTER, satiety=19)])
        self.assertAlmostEqual(self.only(state).speed, 1 / .75)                      # 做方案按吃饱算
        self.assertAlmostEqual(self.only(state, hungry=True).speed, 1 / (1 - .25 * .5))
        fed = home([{"name": "砍树点", "pets": "a"}], [dict(CUTTER, satiety=20)])
        self.assertAlmostEqual(self.only(fed, hungry=True).speed, 1 / .75)

    def test_pasture_adds_the_picker_to_the_same_bonus(self):
        pets = [pet("p", "铁豆", {"照看": 40}), pet("x", "毛团", {"砍树": 1}), pet("y", "石墩", {"砍树": 1})]
        state = home([{"name": "大草场", "pets": {"拾取": "p", "放养": ["x", "y"]}}], pets, techs=["好牧草"])
        line = self.only(state)
        self.assertAlmostEqual(line.speed, 1 / (1 - .1 - .2))
        self.assertAlmostEqual(line.per_day["绒毛"], 144 / .7)
        self.assertAlmostEqual(line.per_day["石片"], 96 / .7)
        alone = self.only(home([{"name": "大草场", "pets": {"放养": ["x"]}}], pets))
        self.assertAlmostEqual(alone.per_day["绒毛"], 144)
        self.assertIn("自己去捡", alone.text)

    def test_fields(self):
        pets = [pet("s", "水泡", {"种地": 40}), pet("w", "水泡", {"浇花": 50})]
        line = self.only(home([{"name": "菜园小屋", "pets": {"播种": "s", "浇水": "w"}}], pets))
        self.assertAlmostEqual(line.speed, 1 / .85)
        self.assertAlmostEqual(line.chances["播种不耗种子"], .06)
        self.assertNotIn("收获多得种子", line.chances)
        self.assertEqual([(u.effect, round(u.value, 4)) for u in line.used], [("概率", .06), ("用时", .15)])
        self.assertIn("收获", line.text)

    def test_hatching_and_forging(self):
        line = self.only(home([{"name": "暖蛋窝", "pets": "n"}], [pet("n", "铁豆", {"照看": 50})]))
        self.assertAlmostEqual(line.speed, 1 / .6)
        line = self.only(home([{"name": "铁匠棚", "pets": "n"}], [pet("n", "铁豆", {"打铁": 60})]))
        self.assertAlmostEqual(line.speed, 1 / .6)
        self.assertIn("第 2 档", line.text)

    def test_every_report_says_it_is_an_estimate(self):
        report = estimate(home([{"name": "砍树点", "pets": "a"}, {"name": "木工房"}], [CUTTER]))
        self.assertIn("估算", report.title)
        self.assertIn(GUESSES["gather"], report.guesses)
        self.assertNotIn(GUESSES["hatch"], report.guesses)
        self.assertTrue(all(line.text for line in report.lines))

    def test_empty_home(self):
        report = estimate(home([]))
        self.assertEqual(report.lines, ())

    def test_what_the_game_shows(self):
        """游戏界面写的是「效率+N%」，N = 1/(1-缩短)-1 去掉小数；种子类直接是概率。"""
        self.assertEqual(shown_percent(DATA, "加工", 90), 426)
        self.assertEqual(shown_percent(DATA, "采集", 50), 33)
        self.assertEqual(shown_percent(DATA, "播种", 45), 6)


class RealDataTests(unittest.TestCase):
    """本机有家园资料才跑：算式的结果要和游戏自己写在说明里的数对得上。"""

    def setUp(self):
        try:
            self.data = home_data.load()
        except NoHomeData as error:
            self.skipTest(str(error))

    def test_efficiency_texts_match_the_formula(self):
        """心得写「效率增加 N%」时，存的是缩短用时的比例：1/(1-x)-1 要等于 N%。"""
        steps = {round((1 / (1 - b.value / 10000) - 1) * 100, 1) for b in self.data.bonuses
                 if b.source == "心得" and b.effect == "用时" and set(b.roles) & {"采集", "加工", "拾取"}}
        self.assertTrue(steps and all(abs(s - round(s / 5) * 5) < .1 for s in steps), steps)

    def test_every_building_can_be_estimated(self):
        for kind in self.data.buildings.values():
            for post in kind.posts:
                if post.many:
                    continue
                labor = next((k for k in post.labors if k in self.data.labors), None)
                self.assertIsNotNone(labor, kind.name)
                raw = {"level": 1, "techs": "全部", "buildings": [{"name": kind.id, "pets": {post.role: "a"}}],
                       "pets": [{"id": "a", "name": "试", "size": post.sizes[0], "labors": {labor: 100}}]}
                line = estimate(read_home(raw, self.data)).lines[0]
                self.assertTrue(line.text, kind.name)
                if post.role == "采集":
                    self.assertGreater(line.speed, 1, kind.name)
                    self.assertTrue(line.per_day, kind.name)


if __name__ == "__main__":
    unittest.main()
