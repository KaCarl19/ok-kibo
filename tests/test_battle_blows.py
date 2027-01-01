"""没在打的时候挨打了没有（src/kibo/battle/blows.py）。数都是编的。"""
import unittest

from src.kibo.battle.blows import BAR, BITE, RUSH, Blows


def feed(rows, **more):
    """rows 是 (时刻, 血)，返回每一眼说什么。"""
    blows = Blows()
    return [blows.take(t, 1, (hp, 100., 100.), **more) for t, hp in rows]


class BlowTests(unittest.TestCase):
    def test_a_bite_that_stays(self):
        """一口就掉了一截、再看还是少的才算；叫人看勤一点的是 wary。"""
        blows = Blows()
        said = []
        for t, hp in ((0., 100.), (2., 100.), (4., 94.), (4.2, 94.)):
            said.append((blows.take(t, 1, (hp, 100., 100.)), blows.wary))
        self.assertEqual([("", False), ("", False), ("", True), (BITE, True)], said)

    def test_small_bites(self):
        """低的那几级，一口只掉一个百分点，两三秒一口（20261230_163218，一百秒从满血到七成）。隔 2 秒看一眼的先看勤，再来一口就看得出。"""
        blows, t, seen, bites = Blows(), 0., [], lambda t: 100. - 1. * sum(t >= at for at in (10., 13., 16.4, 19.))
        while t < 21.:
            seen.append((t, blows.take(t, 1, (bites(t), 100., 100.))))
            t += .3 if blows.wary else 2.
        first = next(t for t, said in seen if said)
        self.assertLess(first, 17.)
        self.assertEqual("", seen[4][1])

    def test_one_small_drop_is_not_enough(self):
        self.assertEqual({""}, set(feed([(.2 * k, 100. - (k > 20)) for k in range(200)])))

    def test_one_misread_is_not_a_bite(self):
        self.assertEqual([""] * 5, feed([(0., 100.), (.2, 60.), (.4, 100.), (.6, 100.), (.8, 100.)]))
        self.assertEqual([""] * 5, feed([(0., 100.), (.2, 60.), (.25, 60.), (.4, 100.), (.6, 100.)]), "特效盖住，连着两张都读错")

    def test_burning_and_hunger_are_not_bites(self):
        """匀着掉的不算，隔两三秒才看一眼也不算；一秒一下、一下一个百分点的（烧着、中毒）也不算。"""
        for every in (.1, .5, 2., 3.):
            for speed in (.2, 1.):
                rows = [(k * every, 100. - speed * k * every) for k in range(int(40 / every))]
                with self.subTest(every=every, speed=speed):
                    self.assertEqual({""}, set(feed(rows)))
        self.assertEqual({""}, set(feed([(.1 * k, 100. - k // 10) for k in range(300)])))

    def test_landing_is_not_a_bite(self):
        blows = Blows()
        blows.take(0., 1, (100., 100., 100.))
        self.assertEqual(["", "", ""], [blows.take(t, 1, (80., 100., 100.), falling=t < 1.) for t in (.5, 1.2, 1.4)])

    def test_someone_else_is_bitten_or_swapped_in(self):
        """换了人上场，血少的那位不是刚挨的；别人的血不看。"""
        blows = Blows()
        blows.take(0., 1, (100., 40., 100.))
        self.assertEqual(["", ""], [blows.take(t, 2, (100., 40., 100.)) for t in (.3, .6)])
        self.assertEqual(["", ""], [blows.take(t, 2, (50., 40., 100.)) for t in (.9, 1.2)])

    def test_a_long_gap_starts_over(self):
        self.assertEqual(["", "", ""], feed([(0., 100.), (30., 70.), (30.3, 70.)]))

    def test_the_skill_bar(self):
        """技能栏少一格是游戏自己说的；刚打完那两秒还没变回来，不算。"""
        blows = Blows()
        blows.calm(10.)
        self.assertEqual("", blows.take(11., 1, (100.,) * 3, engaged=True))
        self.assertEqual(BAR, blows.take(12.5, 1, (100.,) * 3, engaged=True))
        self.assertEqual("", blows.take(13., 1, (100.,) * 3, engaged=False))
        self.assertEqual("", blows.take(13., 1, (100.,) * 3))

    def test_coming_at_us(self):
        """别人在旁边打的那只：顶着血条、亮着预警，可是不过来。我自己走过去的，血条也会变大。"""
        def run(sizes, alert=True, step=0.):
            blows = Blows()
            return [blows.take(.5 * k, 1, (100.,) * 3, bars=(size,), alert=alert, at=(step * k, 0.)) for k, size in enumerate(sizes)][-1]
        self.assertEqual(RUSH, run((12., 16., 24.)))
        self.assertEqual("", run((26., 26., 26.)), "站在旁边不动的")
        self.assertEqual("", run((12., 16., 24.), alert=False))
        self.assertEqual("", run((12., 16., 24.), step=2.))
        self.assertEqual("", run((5., 8., 12.)), "还远")

    def test_what_happened_in_the_last_fight_is_over(self):
        blows = Blows()
        blows.take(0., 1, (100.,) * 3)
        blows.take(.3, 1, (90., 100., 100.))
        self.assertEqual(BITE, blows.take(.6, 1, (90., 100., 100.)))
        blows.calm(.7)
        self.assertEqual("", blows.take(.9, 1, (90., 100., 100.)))


if __name__ == "__main__":
    unittest.main()
