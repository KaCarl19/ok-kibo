"""整数求解器：小规模题目和穷举逐一对比，保证「最省」是真的最省。题目全是随机造的，不用游戏数据。"""
import itertools
import math
import random
import time
import unittest

from src.kibo.growth.solver import solve


def brute(cost, gain, need, limit):
    """把每一种次数组合都试一遍，返回最小花费；怎么都不够就是 None。"""
    best = None
    for x in itertools.product(*(range(n + 1) for n in limit)):
        total = sum(c * n for c, n in zip(cost, x))
        if best is not None and total >= best:
            continue
        if all(sum(g * n for g, n in zip(row, x)) >= b - 1e-9 for row, b in zip(gain, need)):
            best = total
    return best


def enough(gain, need, x):
    return all(sum(g * n for g, n in zip(row, x)) >= b - 1e-6 for row, b in zip(gain, need))


class AgainstBruteForce(unittest.TestCase):
    def check(self, cost, gain, need, limit):
        want = brute(cost, gain, need, limit)
        got = solve(cost, gain, need, limit)
        detail = (cost, gain, need, limit, got)
        if want is None:
            self.assertIsNone(got, detail)
            return
        self.assertIsNotNone(got, detail)
        self.assertTrue(got.proven, detail)
        self.assertAlmostEqual(got.cost, want, 6, detail)
        self.assertTrue(enough(gain, need, got.counts), detail)
        self.assertTrue(all(isinstance(n, int) and 0 <= n <= top for n, top in zip(got.counts, limit)), detail)

    def test_random_stages(self):
        rng = random.Random(1)
        for _ in range(250):
            n, m = rng.randint(1, 4), rng.randint(1, 3)
            cost = [rng.choice((30, 40)) for _ in range(n)]
            gain = [[rng.choice((0, 0, 1, 2, 3, 4.5)) for _ in range(n)] for _ in range(m)]
            need = [rng.randint(0, 9) for _ in range(m)]
            self.check(cost, gain, need, [rng.randint(2, 8) for _ in range(n)])

    def test_random_with_crafting(self):
        """低级换高级：换的那一列花掉一种、得到另一种，不花体力。"""
        rng = random.Random(2)
        for _ in range(250):
            rate, rate2 = rng.randint(2, 5), rng.randint(2, 4)
            stages = rng.randint(1, 3)
            low = [rng.randint(0, 5) for _ in range(stages)]
            mid = [rng.randint(0, 2) for _ in range(stages)]
            top = [rng.randint(0, 1) for _ in range(stages)]
            gain = [low + [-rate, 0], mid + [1, -rate2], top + [0, 1]]
            # 手里已有的算进需求里就是负数
            need = [rng.randint(-6, 6), rng.randint(-3, 4), rng.randint(0, 2)]
            self.check([rng.choice((30, 40)) for _ in range(stages)] + [0, 0], gain, need, [7] * stages + [6, 3])

    def test_random_with_two_prices(self):
        """30 和 40 体力混着：总数差 10 的排法很多，最容易以为已经最省。"""
        rng = random.Random(5)
        for _ in range(150):
            n = rng.randint(3, 5)
            cost = [40] + [30] * (n - 1)
            gain = [[rng.choice((0, 1, 2, 4, 5.5)) for _ in range(n)] for _ in range(2)] + [[rng.randint(1, 3)] + [0] * (n - 1)]
            self.check(cost, gain, [rng.randint(3, 16), rng.randint(3, 16), rng.randint(1, 5)], [5] * n)

    def test_zero_cost_with_limit(self):
        """有次数上限、不花体力的来源要先用满。"""
        got = solve([0, 30], [[1, 2]], [9], [4, 100])
        self.assertEqual((got.counts, got.cost), ((4, 3), 90))

    def test_useless_exchange(self):
        """只消耗、什么都换不来的做法，一次都不该用。"""
        got = solve([0, 0, 30], [[0, 2, 1], [-1, -1, 0]], [5, -2], [9, 9, 9])
        self.assertEqual((got.counts, got.cost), ((0, 2, 1), 30))

    def test_nothing_needed(self):
        got = solve([30, 30], [[1, 0], [0, 1]], [0, -3], [math.inf, math.inf])
        self.assertEqual((got.counts, got.cost, got.proven), ((0, 0), 0, True))
        self.assertEqual(solve([], [], [], []).counts, ())

    def test_impossible(self):
        self.assertIsNone(solve([30], [[0]], [1], [math.inf]))
        self.assertIsNone(solve([30], [[1]], [5], [4]))


class Size(unittest.TestCase):
    def test_many_separate_families_and_two_shared(self):
        """十几组互不相干的材料各自取整，再共用两种：这种形状最容易把分支定界拖垮。"""
        rng = random.Random(3)
        families, rows, columns, cost = 14, [], [], []
        need = []
        for f in range(families):
            need += [rng.randint(1, 9), rng.randint(1, 7), rng.randint(1, 5)]
        for f in range(families):
            for low, mid, top in ((4, 0, 0), (0, 3, 0), (0, 1, 2), (0, 4, 2), (0, 0, 1)):
                column = [0.] * (3 * families + 2)
                column[3 * f:3 * f + 3] = low, mid, top
                column[-2:] = 1000 + 500 * top, 500 + 100 * mid
                columns.append(column); cost.append(30)
            for a, rate in ((0, 6), (1, 8)):
                column = [0.] * (3 * families + 2)
                column[3 * f + a], column[3 * f + a + 1] = -rate, 1
                columns.append(column); cost.append(0)
        for gold, exp in ((37500, 0), (0, 18750)):
            column = [0.] * (3 * families + 2)
            column[-2:] = gold, exp
            columns.append(column); cost.append(30)
        rows = [list(row) for row in zip(*columns)]
        need += [700_000, 830_000]
        begin = time.perf_counter()
        got = solve(cost, rows, need, [math.inf] * len(cost))
        spent = time.perf_counter() - begin
        self.assertTrue(enough(rows, need, got.counts))
        self.assertTrue(got.proven, got)
        self.assertLess(spent, 1., "一次求解要在 1 秒以内")

    def test_gives_up_honestly(self):
        """时间不够时照样给一个够用的排法，但要说没证明是最省的，并给出最多差多少。"""
        rng = random.Random(4)
        n = 30
        gain = [[rng.randint(0, 9) + rng.random() for _ in range(n)] for _ in range(20)]
        need = [rng.randint(50, 99) for _ in range(20)]
        got = solve([rng.randint(20, 40) for _ in range(n)], gain, need, [math.inf] * n, seconds=0.)
        self.assertTrue(enough(gain, need, got.counts))
        self.assertLessEqual(got.bound, got.cost)
        self.assertEqual(got.proven, got.bound >= got.cost)


if __name__ == "__main__":
    unittest.main()
