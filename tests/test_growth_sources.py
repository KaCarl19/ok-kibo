"""材料从哪来、每次期望得多少、要多少体力、有没有次数限制。"""
import unittest

from src.kibo.growth import sources as S
from src.kibo.growth.model import read_request
from tests.test_growth_data import BLUE, BOOK, BOX, FANG, FIRE, GLASS, GOLD, PLUME, RED1, RED2, RED3, SHINE, STONE, SWORD, TICKET, sample

DATA = sample()


def opened(player=None, **options):
    raw = {"goals": [{"kind": "hero", "name": "阿木", "goal": {"level": 2}}], "player": player or {}, "options": options}
    return S.stages_for(DATA, read_request(raw, DATA))


class Stages(unittest.TestCase):
    def test_drops_and_exp_pool(self):
        stage = next(s for s in S.stages(DATA) if s.id == "daily:2")
        exp = stage.gain["exp:hero"]
        self.assertAlmostEqual(exp.mean, 3000)                  # 平均 10 本小书 + 2 本大书
        self.assertEqual((exp.low, exp.high), (2900, 3100))
        self.assertAlmostEqual(exp.spread, 100 ** 2 * 2 / 3)
        self.assertEqual(set(stage.gain), {"exp:hero"})         # 经验道具只以经验池出现，不会算两遍
        self.assertEqual(stage.stamina, 30)

    def test_player_level_locks_stages(self):
        ready, locked = opened({"level": 10})
        self.assertIn("boss:2", {s.id for s in ready})
        self.assertEqual({s.id: why for s, why in locked}, {"boss:3": "要冒险等级 20"})
        self.assertFalse(opened()[1])                           # 不知道账号等级就当都开了

    def test_story_recommend_and_skip(self):
        self.assertEqual({s.id: why for s, why in opened(max_recommend=9)[1]}["daily:1"], "推荐等级 10，超过你设的 9")
        self.assertEqual({s.id: why for s, why in opened(skip=["boss:1"])[1]}, {"boss:1": "你选了不打"})
        data = sample(stages=[{**DATA.part("stages")[0], "story": 1}, *DATA.part("stages")[5:6]])
        raw = {"goals": [{"kind": "hero", "name": "阿木", "goal": {"level": 2}}], "player": {"story": 0}}
        self.assertEqual(S.stages_for(data, read_request(raw, data))[1][0][1], "要先通关主线 1-1")


class Ways(unittest.TestCase):
    def text(self, key):
        return [way.text for way in S.ways(DATA, key)]

    def test_stage_recipe_shop(self):
        self.assertEqual(self.text(RED2), ["首领·石像 二：每次 3 个，30 体力", "首领·石像 三：每次 1 个，30 体力", "合成：5 个红石一换 1 个"])
        self.assertIn("杂货铺：25 个碎玻璃换 1 个，每月最多换 4 次", self.text(SHINE))
        self.assertEqual(self.text(FANG), ["每周·大蛇 一：每次 2 个，40 体力，每周最多 3 次"])
        self.assertIn("每周最多换 1 次", self.text(STONE)[0])

    def test_range_and_chance(self):
        self.assertEqual(self.text(FIRE), ["主线 1-1：每次平均 20 个（16 到 24），30 体力，第一次不花体力", "野外的奇波"])
        self.assertEqual(self.text(SWORD), ["装备·铁匠铺 一：每次平均 0.5 个（0 到 1），40 体力"])
        self.assertEqual(self.text("exp:hero"), ["日常·看书 一：每次平均 3000 点（2900 到 3100），30 体力"])

    def test_exp_pool_lists_every_book(self):
        """经验池没有自己的来源，要把能顶替的每种经验道具都列出来。"""
        self.assertEqual(self.text("exp:kibo"), ["小果：家园果树"])
        data = sample(shops=[{"shop": "书店", "make": BOOK, "count": 10, "use": {GLASS: 3}, "stock": None, "per": "once", "player": 0}])
        self.assertEqual([way.text for way in S.ways(data, "exp:hero")][-1], "小书：书店：3 个碎玻璃换 10 个")

    def test_numbers_are_there_for_programs(self):
        way = S.ways(DATA, FANG)[0]
        self.assertEqual((way.kind, way.id, way.stamina, way.gain.mean, way.limit), ("stage", "weekly:1", 40, 2, (3, "week")))

    def test_crafted_gear_is_still_farmed(self):
        """能手工做的装备：说一声，但那要花别的材料，不能当成白拿的。"""
        data = sample(items={**DATA.part("items"), SWORD: {"name": "铁剑", "other": ["手工制作"]}})
        self.assertEqual([way.text for way in S.ways(data, SWORD)][-1], "手工制作")
        self.assertFalse(S.gatherable(data, SWORD))

    def test_tickets_come_back_every_week(self):
        self.assertEqual(self.text(TICKET), ["每周一恢复 3 个"])

    def test_no_lasting_source_is_said(self):
        self.assertEqual(self.text(BOX), ["没有常驻来源"])
        self.assertTrue(all(S.ways(DATA, key) for key in DATA.part("items")))

    def test_which_materials_need_no_stamina(self):
        self.assertTrue(S.gatherable(DATA, PLUME))
        self.assertTrue(S.gatherable(DATA, FIRE))               # 副本顺带也掉，但平时靠野外收集
        self.assertTrue(S.gatherable(DATA, STONE))              # 只能拿别的东西换
        for key in (GOLD, RED1, BLUE, RED3, SHINE, "exp:hero"):
            self.assertFalse(S.gatherable(DATA, key), key)
        self.assertTrue(S.gatherable(DATA, GLASS))


if __name__ == "__main__":
    unittest.main()
