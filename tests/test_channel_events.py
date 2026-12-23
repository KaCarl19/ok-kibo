"""事件：变了才报、报一次；一闪而过的不报；不知道不算变化。"""
import unittest

from src.kibo.channel import state as S
from src.kibo.channel.events import EventFinder
from tests.test_channel_state import M, NOW, atlas, seen


class Finder(unittest.TestCase):
    def setUp(self):
        self.finder, self.atlas, self.t = EventFinder(), atlas(), NOW

    def run_for(self, seconds, step=.5, **kw):
        """同一种情况持续这么多秒，返回期间报出来的事件。"""
        out = []
        for _ in range(round(seconds / step)):
            self.t += step
            obs = seen(**{"now": self.t, "fix_at": self.t, "above_at": self.t, **kw})
            out += self.finder.feed(S.build(obs, self.atlas))
        return out

    def kinds(self, seconds, **kw):
        return [e.kind for e in self.run_for(seconds, **kw)]

    def test_first_state_is_not_news(self):
        self.assertEqual(self.kinds(5), [])

    def test_combat_is_reported_once_each_way(self):
        self.run_for(3)
        events = self.run_for(10, combat=True, foe="环影狼")
        self.assertEqual([e.kind for e in events], ["combat_started"])
        self.assertIn("环影狼", events[0].text)
        self.assertEqual(self.kinds(10), ["combat_ended"])

    def test_blink_is_ignored(self):
        self.run_for(3)
        self.assertEqual(self.kinds(.5, mounted=False), [])
        self.assertEqual(self.kinds(5), [])

    def test_unknown_is_not_a_change(self):
        self.run_for(3)
        self.assertEqual(self.kinds(5, mounted=None, airborne=None, above=None, combat=None), [])
        self.assertEqual(self.kinds(5), [])

    def test_mount_takeoff_and_landing(self):
        self.run_for(3, mounted=False, airborne=False)
        self.assertEqual(self.kinds(3, airborne=False), ["mounted"])
        self.assertEqual(self.kinds(3), ["took_off"])
        self.assertEqual(self.kinds(3, airborne=False), ["landed"])
        self.assertEqual(self.kinds(3, airborne=False, mounted=False), ["dismounted"])

    def test_position_lost_and_back(self):
        self.run_for(3)
        lost_at = self.t
        events = self.run_for(20, fix_at=lost_at)
        self.assertEqual([e.kind for e in events], ["fix_lost"])
        self.assertIn("迹影崖谷", events[0].text)
        events = self.run_for(3)
        self.assertEqual([e.kind for e in events], ["fix_back"])
        self.assertRegex(events[0].text, r"2\d 秒")

    def test_new_area_is_named_without_repeating_the_map(self):
        self.run_for(5)
        self.atlas.areas["xysg"][0] = "缘岩山地", self.atlas.areas["xysg"][0][1]
        events = self.run_for(5)
        self.assertEqual([(e.kind, e.text) for e in events], [("area_changed", "从迹影崖谷到了缘岩山地")])

    def test_scene_change_and_unknown_page_needs_longer(self):
        self.run_for(3)
        self.assertEqual(self.kinds(3, page="map"), ["page_changed"])
        self.assertEqual(self.kinds(3, page=None), [])
        self.assertEqual(self.kinds(5, page=None), ["page_changed"])
        self.assertEqual(self.kinds(3), ["page_changed"])

    def test_same_special_kibo_is_reported_once(self):
        self.run_for(3)
        first = S.Special("a", 4000 + 40 * M, 4000., self.t)
        events = self.run_for(5, specials=(first,))
        self.assertEqual([e.kind for e in events], ["special_found"])
        self.assertIn("东 40 米", events[0].text)
        self.assertEqual(self.kinds(5), [])
        again = replace_xy(first, 10 * M, "b")            # 换了编号，但离得很近：还是同一只
        self.assertEqual(self.kinds(5, specials=(again,)), [])
        other = replace_xy(first, 60 * M, "c")
        self.assertEqual(self.kinds(5, specials=(first, other)), ["special_found"])

    def test_job_steps_and_new_warnings(self):
        job = S.Job("跑图", "第 1/3 段")
        self.run_for(3, job=job)
        self.assertEqual(self.kinds(3, job=job._replace(detail="第 2/3 段", progress=.5)), ["job_changed"])
        self.assertEqual(self.kinds(3, job=job._replace(detail="第 2/3 段", state="done")), ["job_changed"])
        job = job._replace(detail="第 2/3 段", state="done")
        self.assertEqual(self.kinds(5, job=job, alerts=("被挡住 3 次",)), ["warning"])
        self.assertEqual(self.kinds(5, job=job, alerts=("被挡住 4 次",)), [])

    def test_a_question_is_news_every_time_it_changes(self):
        job = S.Job("打群落", "第 1/3 处")
        self.run_for(3, job=job)
        asks = [job._replace(state="asking", ask=text) for text in ("它还在不在（还在 / 不见了）", "抓到了没有（抓到了 / 没抓到）")]
        self.assertEqual(["打群落停着，在等用户回话：它还在不在（还在 / 不见了）"], [e.text for e in self.run_for(3, job=asks[0])])
        self.assertEqual([], self.run_for(3, job=asks[0]))
        self.assertEqual(1, len(self.run_for(3, job=asks[1])))

    def test_a_second_special_one_right_after_the_first_is_told_too(self):
        """提醒只说「附近有特殊奇波」。一分钟里接连路过两只，第二只以前就没记。"""
        rare = ("附近有特殊奇波",)
        self.run_for(3, marked=4)
        self.assertEqual(["附近有特殊奇波"], [e.text for e in self.run_for(4, alerts=rare, marked=4)])          # 先响，过一两眼才认准
        self.assertEqual([], self.run_for(4, alerts=rare, marked=5))
        self.assertEqual(1, len(self.run_for(4, alerts=rare, marked=6)))                                      # 还在响，又多一只
        self.assertEqual([], self.run_for(4, alerts=rare, marked=6))
        self.assertEqual([], self.run_for(9, marked=6))                                                       # 停了一会儿又响，还是那几只
        self.assertEqual([], self.run_for(4, alerts=rare, marked=6))
        self.run_for(9, marked=6)
        self.assertEqual(1, len(self.run_for(4, alerts=rare, marked=7)))                                      # 响的同时就认准了
        self.assertEqual([], self.run_for(4, alerts=rare, marked=None))
        self.assertEqual(1, len(self.run_for(4, marked=8)))                                                   # 一分钟里提醒只响一次，后来那只一声不响，也要报
        self.assertEqual([], self.run_for(4, marked=8))
        self.run_for(70, region=None, x=None, y=None, fix_at=None)                                            # 认不出在哪的时候，不知道认准了几只
        self.assertEqual(["附近有特殊奇波"], [e.text for e in self.run_for(4, alerts=rare, region=None, x=None, y=None, fix_at=None)])

    def test_counting_starts_over_on_another_map_or_another_day(self):
        """数的是眼前这张图今天标了几只：换了图、过了凌晨 4 点只对数，不能把以前标的说成刚发现。"""
        rare = ("附近有特殊奇波",)
        self.run_for(3, marked=2)
        for more in (dict(region="fls", marked=9), dict(marked=2), dict(region=None, x=None, y=None, fix_at=None, marked=None), dict(marked=2), dict(marked=0)):
            self.assertEqual([], [e.text for e in self.run_for(4, **more) if "特殊奇波" in e.text], more)
        self.assertEqual(1, len(self.run_for(4, marked=1)))
        self.assertEqual([], self.run_for(4, alerts=rare, marked=1), "先标上、后响的是同一只，不报两遍")
        for more in (dict(who="乙", marked=5), dict(who="甲", marked=9), dict(who="乙", marked=5)):                  # 换了游戏号，变回他自己那本账
            self.assertEqual([], [e.text for e in self.run_for(70, **more) if "特殊奇波" in e.text], more)
        self.assertEqual(1, len(self.run_for(4, who="乙", marked=6)))

    def test_an_alert_for_one_already_marked_does_not_hide_the_next(self):
        rare = ("附近有特殊奇波",)
        self.run_for(3, marked=2)
        self.assertEqual(1, len(self.run_for(4, alerts=rare, marked=2)))                                      # 又路过早就标过的那只
        self.run_for(25, marked=2)
        self.assertEqual(1, len(self.run_for(4, marked=3)))

    def test_low_health(self):
        self.run_for(3, party_hp=(100, 100, 90))
        self.assertEqual(self.kinds(3, party_hp=(100, 20, 90)), ["low_health"])
        self.assertEqual(self.kinds(3, party_hp=(100, 15, 90)), [])

    def test_events_are_plain_rows(self):
        self.run_for(3)
        row = self.run_for(3, combat=True)[0].row()
        self.assertEqual(set(row), {"at", "kind", "text"})


def replace_xy(special, shift, name):
    return special._replace(id=name, x=special.x + shift)


if __name__ == "__main__":
    unittest.main()
