"""工种评分随世界等级往上加多少。抽的几种照韩服公示抄（2026-12-17 起那一份），四档都对得上才算。"""
import unittest

from src.kibo import work_score
from src.kibo.petbox import data as petbox_data

# 名字、工种个数、世界 1、2、3、4 到 7 各是几分到几分
PUBLISHED = (("嘟噜", (20, 35), (22, 38), (29, 46), (35, 53)), ("加多利", (15, 30), (17, 33), (24, 41), (30, 48)), ("雪球", (10, 70), (12, 73), (19, 81), (25, 88)),
             ("星云伊欧", (20, 45), (22, 48), (29, 56), (35, 63)), ("鹰嘴兽", (50, 75), (52, 78), (59, 86), (65, 93)))


class SpanTests(unittest.TestCase):
    def test_same_as_published(self):
        for name, *levels in PUBLISHED:
            for world, want in enumerate((*levels, levels[-1], levels[-1], levels[-1]), 1):
                with self.subTest(name=name, world=world):
                    self.assertEqual(want, work_score.span(*levels[0], world))

    def test_unknown_level_counts_as_the_highest(self):
        """不知道他开到第几档，按加满的算：宁可多留。"""
        self.assertEqual((35, 53), work_score.span(20, 35))

    def test_fixed_scores_never_grow(self):
        """乌尔、拱拱这类上下限一样的，什么时候得到都是那个数。"""
        for world in range(1, 8):
            self.assertEqual((30, 30), work_score.span(30, 30, world))

    def test_the_data_we_have_is_the_lowest_level(self):
        """资料里写的是世界 1 的。以后做资料的时候要是先加好了，这里会红，提醒别再加一遍。"""
        book = petbox_data.load()
        if not book.version:
            self.skipTest("本机没有奇波资料")
        for name, first, *_rest in PUBLISHED:
            for sid in book.named(name):
                self.assertEqual({first}, {(low, high) for _job, low, high in book.species(sid).labour}, name)


if __name__ == "__main__":
    unittest.main()
