from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.kibo.map_service import MapService

from apmap.bsm.locator import CENTER, RADIUS
from apmap.bsm.render import METERS_PER_PIXEL
from apmap.bsm.special_kibo import icon_to_map
from src.kibo.kibo_marks import CROSSED, KiboMarks, flown, is_likely, is_over, judge, outcome, record_position
from src.kibo.records import BEIJING


class MarksTests(unittest.TestCase):
    def test_new_notice_rejects_stale_foreign_or_future_feedback(self):
        with TemporaryDirectory() as d:
            now = 1800000000
            svc = MapService(KiboMarks(Path(d) / "marks", lambda: now))
            for age, region, fresh in [(1, "fls", True), (1.01, "fls", False),
                                       (-1, "fls", False), (0, "xysg", False)]:
                with self.subTest(age=age, region=region):
                    svc.region = region
                    svc._apply("special_kibo_seen", ("fls", 100, 100, True, .9))
                    now += age
                    svc._apply("special_kibo", 0)
                    now = max(now, now - age)
                    self.assertEqual("只看到个方向" in svc.mark_notice("fls"), fresh)

    def test_how_the_catching_went_stays_on_the_mark(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "marks"
            store = KiboMarks(path)
            id = store.observe("fls", 100, 100, False)["id"]
            self.assertNotIn("catch", store.marks()[0])
            before = store.version
            self.assertTrue(store.note_catch(id, "caught", "抓到了异色加多利。接着跑图。"))
            self.assertGreater(store.version, before)
            kept = KiboMarks(path).marks()[0]["catch"]
            self.assertEqual(("caught", "抓到了异色加多利。接着跑图。"), (kept["how"], kept["text"]))
            store.observe("fls", 101, 100, False)
            self.assertEqual("caught", store.marks()[0]["catch"]["how"], "又看到一眼，记过的还在")
            before = store.version
            for odd in ("没有这一只", "", None):
                self.assertFalse(store.note_catch(odd, "left", "没走过去。"))
            self.assertEqual(before, store.version)

    def test_a_new_one_on_the_same_spot_is_not_the_caught_one(self):
        """抓到了以后隔一阵又在近处看准：同一处又冒出来一只，不能还写着「已经抓到了」。刚抓完那几眼、只在边上闪过的、只看到一眼的都不算。"""
        with TemporaryDirectory() as d:
            clock = [datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()]
            store = KiboMarks(Path(d) / "marks", clock=lambda: clock[0])

            def see(seconds, edge=False):
                clock[0] += seconds
                store.observe("fls", 100, 100, edge)
                return (store.marks()[0].get("catch") or {}).get("how")
            see(0)
            id = store.marks()[0]["id"]
            for how, stays in (("caught", False), ("gone", False), ("spared", True), ("left", True), ("unsure", True)):
                with self.subTest(how):
                    store.note_catch(id, how, "那一句。")
                    self.assertEqual([how] * 5, [see(1.), see(5.), see(20., True), see(1., True), see(20.)])
                    self.assertEqual(how if stays else None, see(1.))
                    self.assertEqual(how if stays else None, see(1.))

    def test_what_he_says_about_one_can_be_taken_back(self):
        """他标的「抓到了」「去了没有」存得住，点错改得回来。一只都不少，没标过的旧档照样读。"""
        with TemporaryDirectory() as d:
            path = Path(d) / "marks"
            store = KiboMarks(path)
            one, two, three = (store.observe("fls", 100 + 1000 * i, 100, False)["id"] for i in range(3))
            self.assertEqual([""] * 3, [outcome(mark) for mark in store.marks()])
            before = store.version
            self.assertTrue(store.say(one, "caught") and store.say(two, "away"))
            self.assertGreater(store.version, before)
            store = KiboMarks(path)
            self.assertEqual(["caught", "away", ""], [outcome(mark) for mark in store.marks()])
            self.assertEqual({one: "caught", two: "away"}, store.over_today())
            self.assertTrue(store.say(one, ""))
            self.assertEqual({two: "away"}, store.over_today())
            self.assertNotIn("mine", store.marks()[0], "没人说过的样子，和没点过一样")
            before = store.version
            for odd in ("没有这一只", "", None):
                self.assertFalse(store.say(odd, "caught"))
            self.assertEqual(before, store.version)

    def test_his_word_beats_the_software_until_it_catches_again(self):
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d) / "marks")
            id = store.observe("fls", 100, 100, False)["id"]
            store.note_catch(id, "caught", "抓到了。")
            self.assertTrue(is_over(store.marks()[0]))
            store.say(id, "")
            self.assertEqual("", outcome(store.marks()[0]), "软件说抓到了，他说还在：听他的")
            store.note_catch(id, "spared", "留给你的。")
            self.assertEqual("spared", outcome(store.marks()[0]))
            store.say(id, "away")
            store.note_catch(id, "left", "没走过去。")
            self.assertEqual("away", outcome(store.marks()[0]), "没走到跟前的，不能盖掉他说的")
            store.note_catch(id, "gone", "它跑了。")
            self.assertEqual("gone", outcome(store.marks()[0]))

    def test_said_gone_comes_back_only_when_seen_again(self):
        """标过「去了没有」的地方，再路过又在近处看准两眼，自动改回还在。反过来没有：多久没看到、从旁边飞过没看到，都不会自己改成不在。"""
        with TemporaryDirectory() as d:
            clock = [datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()]
            store = KiboMarks(Path(d) / "marks", clock=lambda: clock[0])

            def see(seconds, edge=False):
                clock[0] += seconds
                store.observe("fls", 100, 100, edge)
                return outcome(store.marks()[0])
            self.assertEqual("", see(0))
            id = store.marks()[0]["id"]
            clock[0] += 5 * 3600
            store.recheck([[(clock[0] - 60 + i, "fls", 100, 100, True) for i in range(30)]])
            self.assertEqual(("", 1), (outcome(store.marks()[0]), len(store.marks())))
            for how in ("away", "caught"):
                with self.subTest(how):
                    store.say(id, how)
                    self.assertEqual([how] * 5, [see(1.), see(5.), see(20., True), see(1., True), see(20.)])
                    self.assertEqual("", see(1.))

    def test_the_same_one_marked_twice_comes_back_too(self):
        """同一个刷新点上的两条是同一只，说的话写在先看到的那条上；后来看到的是另一条，也要改回来。"""
        with TemporaryDirectory() as d:
            clock = [datetime(2030, 1, 1, 12, tzinfo=BEIJING).timestamp()]
            store = KiboMarks(Path(d) / "marks", clock=lambda: clock[0], snapper=lambda region, spots: dict(id="p1", x=100., y=100., sure=.9))
            first = store.observe("fls", 100, 100, False)["id"]
            clock[0] += 1
            other = store.observe("fls", 400, 100, False)["id"]
            self.assertEqual([first], [mark["id"] for mark in store.marks()])
            store.say(first, "away")
            self.assertEqual({first: "away", other: "away"}, store.over_today())
            for seconds, want in ((20., "away"), (1., "")):
                clock[0] += seconds
                self.assertEqual(other, store.observe("fls", 400, 100, False)["id"])
                self.assertEqual(want, outcome(store.marks()[0]))

    def test_stop_clears_notice_but_preserves_mark(self):
        with TemporaryDirectory() as d:
            svc = MapService(KiboMarks(Path(d) / "marks"))
            svc._apply("special_kibo_seen", ("fls", 100, 100, False, .9))
            svc._apply("special_kibo", 0)
            svc.stop()
            self.assertEqual(svc.special_kibo_at, 0)
            self.assertNotIn("看清了", svc.mark_notice("fls"))
            self.assertEqual(len(svc.kibo_marks.marks()), 1)

    def test_first_interior_hit_replaces_optimistic_edge_estimate(self):
        with TemporaryDirectory() as d:
            path = Path(d) / "marks"
            store = KiboMarks(path)
            first = store.observe("fls", 100, 100, True, radius=12)
            self.assertFalse(store.marks())
            store.observe("fls", 110, 100, False, radius=28)
            mark, = KiboMarks(path).marks()
            self.assertEqual((mark["id"], mark["edge"], mark["x"]), (first["id"], False, 110))
            self.assertEqual((mark["best_radius"], mark["samples"]), (28, [[110, 100]]))
            store.observe("fls", 111, 100, True, radius=12)
            self.assertEqual(store.marks()[0]["x"], 110)

    def test_map_explains_edge_then_confirmed_without_double_counting(self):
        with TemporaryDirectory() as d:
            now = 1800000000
            store = KiboMarks(Path(d) / "marks", lambda: now)
            svc = MapService(store)
            edge = ("fls", 100, 100, True, .9)
            exact = ("fls", 102, 100, False, .9)
            svc._apply("special_kibo_seen", edge)
            self.assertIn("只看到个方向", svc.mark_notice("fls"))
            self.assertNotIn("只看到个方向", svc.mark_notice("xysg"))
            self.assertFalse(store.marks())
            svc._apply("special_kibo_seen", exact)
            self.assertIn("看清了", svc.mark_notice("fls"))
            svc._apply("special_kibo_seen", exact)
            self.assertIn("位置更准了", svc.mark_notice("fls"))
            svc._apply("special_kibo_seen", edge)
            self.assertIn("就是标过的那一只", svc.mark_notice("fls"))
            mark, = store.marks()
            store.delete(mark["id"])
            svc._apply("special_kibo_seen", exact)
            self.assertIn("说过看错了", svc.mark_notice("fls"))
            self.assertFalse(store.marks())
            now += 10
            self.assertNotIn("说过看错了", svc.mark_notice("fls"))

    def test_coordinates(self):
        cx, cy = CENTER
        def convert(dx, dy):
            return icon_to_map(300, 500, 1.7, (2*(cx+dx), 2*(cy+dy)), 580)
        self.assertEqual(convert(0, 0), (300, 500, False))
        self.assertEqual(convert(10, -20), (317, 466, False))
        self.assertTrue(convert(.86*RADIUS, 0)[2])
        self.assertFalse(convert(.65*RADIUS, 0)[2])

    def test_edge_sighting_on_ray_merges_into_precise_mark(self):
        # 2026-12-08 实测：精确点 (3566,3980)，飞离后边缘推算点 (3642,4119) 约 97 米外被记成第二只
        from math import atan2, hypot
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: 1000)
            store.observe("fls", 3566, 3980, False)
            ox, oy = 3480, 3830
            dx, dy = 3566-ox, 3980-oy
            ray = (ox, oy, atan2(dx, -dy))
            store.observe("fls", ox+dx*1.8, oy+dy*1.8, True, radius=36, ray=ray)
            self.assertEqual(len(store.marks("fls", include_suspect=True)), 1)
            # 偏离射线 60 米的边缘观测仍是新标点
            L = hypot(dx, dy); px, py = -dy/L, dx/L
            from apmap.bsm.render import METERS_PER_PIXEL
            off = 60 / METERS_PER_PIXEL["fls"]
            store.observe("fls", ox+dx*1.8+px*off, oy+dy*1.8+py*off, True, radius=36,
                          ray=(ox+px*off, oy+py*off, atan2(dx, -dy)))
            self.assertEqual(len(store.marks("fls", include_suspect=True)), 2)

    def test_hit_only_disk_throttle(self):
        now = 1000
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: now)
            with patch.object(store, "_save", wraps=store._save) as save:
                store.observe("fls", 0, 0, False)
                now += 1
                store.observe("fls", 0, 0, True)
                self.assertEqual(save.call_count, 1)
                now += 1
                store.observe("fls", 0, 0, True)
                self.assertEqual(save.call_count, 2)
                store.observe("fls", 4, 4, False)
                self.assertEqual(save.call_count, 3)

    def test_service_rollover_without_worker(self):
        now = datetime(2026, 12, 8, 3, 59, tzinfo=BEIJING).timestamp()
        with TemporaryDirectory() as directory:
            store = KiboMarks(Path(directory)/"marks.json", lambda: now)
            service = MapService(store)
            service._apply("special_kibo_seen", ("xysg", 30, 40, False, .9))
            service._apply("special_kibo", 100)
            service.record_scan(SimpleNamespace(region="xysg", x=30, y=40))
            self.assertEqual(len(store.marks("xysg", include_suspect=True)), 1)
            version = service.marks_version
            now += 120
            service.poll()
            self.assertGreater(service.marks_version, version)
            self.assertFalse(store.marks(include_suspect=True))
            self.assertFalse(service.scans)
            self.assertEqual(service.special_kibo_at, 0)

    def test_daily_marks(self):
        now = datetime(2026, 12, 8, 3, 59, tzinfo=BEIJING).timestamp()
        with TemporaryDirectory() as directory:
            path = Path(directory)/"marks.json"
            store = KiboMarks(path, lambda: now)
            first = store.observe("xysg", 20, 40, True)
            store.observe("xysg", 30, 50, True)
            store.observe("xysg", 10, 20, False)
            store.observe("xysg", 12, 24, False)
            mark = store.observe("xysg", 20, 40, True)
            self.assertEqual(mark["id"], first["id"])
            self.assertEqual((mark["x"], mark["y"], mark["edge"], mark["hits"]), (11, 22, False, 5))
            state = SimpleNamespace(fix=True, region="xysg", x=25, y=35)
            self.assertEqual(record_position(state, "", store), (11, 22, "小地图图标推算"))
            now += 11
            self.assertEqual(record_position(state, "", store), (None, None, ""))
            self.assertTrue(store.delete(first["id"]))
            store = KiboMarks(path, lambda: now)
            self.assertIsNone(store.observe("xysg", 21, 40, True))
            store.observe("fls", 20, 40, False)
            now += 109
            self.assertTrue(store.ensure_day(now))
            self.assertFalse(store.marks(include_suspect=True))
            self.assertIsNotNone(store.observe("xysg", 21, 40, True))


class RestoreOneTests(unittest.TestCase):
    """地图卡片上的「撤销」：只找回刚删掉的那一只，别的删掉的不动。"""

    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "marks.json"
        self.store = KiboMarks(self.path, lambda: 1800000000)
        self.one, self.two = (self.store.observe("xysg", x, 40, False, now=1800000000) for x in (100, 3000))

    def ids(self, store=None):
        return {mark["id"] for mark in (store or self.store).marks(include_suspect=True)}

    def test_only_that_one_comes_back(self):
        self.store.delete(self.one["id"])
        self.store.delete(self.two["id"])
        version = self.store.version
        self.assertTrue(self.store.restore(self.one["id"]))
        self.assertEqual({self.one["id"]}, self.ids())
        self.assertGreater(self.store.version, version)
        self.assertEqual({self.one["id"]}, self.ids(KiboMarks(self.path, lambda: 1800000000)))          # 存盘了
        self.assertEqual([self.two["id"]], [mark["id"] for mark in self.store.data["deleted"]])

    def test_comes_back_exactly_as_it_was(self):
        before, = [mark for mark in self.store.marks() if mark["id"] == self.one["id"]]
        self.store.delete(self.one["id"])
        self.store.restore(self.one["id"])
        after, = [mark for mark in self.store.marks() if mark["id"] == self.one["id"]]
        self.assertEqual(before, after)

    def test_seen_again_joins_it(self):
        """删掉以后同一个地方不再记；撤销以后要能接着记，而且还是原来那只。"""
        self.store.delete(self.one["id"])
        self.assertIsNone(self.store.observe("xysg", 101, 40, False, now=1800000000))
        self.store.restore(self.one["id"])
        self.assertEqual(self.one["id"], self.store.observe("xysg", 101, 40, False, now=1800000000)["id"])

    def test_a_question_mark_he_dismissed_does_not_hide_the_real_one(self):
        """问号的位置是猜的，差二三十米。他走过去没看到，点了「看错了」；真的那只在旁边，近处看准了照样要记。看准过的那种照旧不再记。"""
        ray = (900., 1000., 1.5707963)
        maybe = self.store.observe("xysg", 1100, 1000, True, now=1800000000, ray=ray)
        self.assertTrue(self.store.delete(maybe["id"]))
        self.assertIsNone(self.store.observe("xysg", 1100, 1000, True, now=1800000001, ray=ray), "远远看到个方向的，照旧不记")
        self.assertIsNotNone(self.store.observe("xysg", 1080, 1010, False, now=1800000002))
        self.store.delete(self.one["id"])
        self.assertIsNone(self.store.observe("xysg", 110, 40, False, now=1800000003))
        self.store.data["deleted"].append({"region": "xysg", "x": 2000, "y": 40})           # 旧版只存坐标，不知道准不准
        self.assertIsNone(self.store.observe("xysg", 2010, 40, False, now=1800000004))

    def test_unknown_or_twice_changes_nothing(self):
        self.store.delete(self.one["id"])
        self.store.restore(self.one["id"])
        version = self.store.version
        self.store.data["deleted"].append({"region": "fls", "x": 1, "y": 2})           # 旧版只存坐标，没有编号
        for mark_id in (self.one["id"], self.two["id"], "没有这只", None, ""):
            self.assertFalse(self.store.restore(mark_id))
        self.assertEqual(version, self.store.version)

    def test_yesterday_is_gone(self):
        self.store.delete(self.one["id"])
        self.store.clock = lambda: 1800000000 + 86400
        self.assertFalse(self.store.restore(self.one["id"]))

    def test_mark_under_review_counts_after_the_owner_says_so(self):
        """待复核的被人亲手找回来，就是人说它是真的，和「全部找回」一个道理。"""
        self.store.data["marks"][0]["review"] = "历史零散命中"
        self.store.delete(self.one["id"])
        self.store.restore(self.one["id"])
        mark, = [mark for mark in self.store.marks() if mark["id"] == self.one["id"]]
        self.assertTrue(mark["restored"])
        self.assertNotIn("review", mark)


class PointTests(unittest.TestCase):
    """标记对到登记的刷新点：坐标原样留着，另外记下是哪个点；同一个点只算一只。"""
    T = 1800000000

    def store(self, *rows, path=None):
        from src.kibo import snap
        from tests.test_snap import table
        book = table(*rows)
        self.now = getattr(self, "now", self.T)
        self.path = path or Path(self.enterContext(TemporaryDirectory())) / "marks.json"
        return KiboMarks(self.path, lambda: self.now, lambda region, spots: snap.fix(region, spots, book))

    def look(self, store, east, south=0., after=1., **kwargs):
        from tests.test_snap import seen
        self.now += after
        return store.observe("xysg", *seen(east, south), kwargs.pop("edge", False), now=self.now, **kwargs)

    def test_point_is_added_and_the_coordinates_stay(self):
        from tests.test_snap import seen, spawn
        store = self.store(spawn(7, 0), spawn(8, 60))
        mark = self.look(store, 0)
        self.assertEqual((7, "群落1"), (mark["snap"]["id"], mark["snap"]["site"]))
        self.assertEqual(seen(0), (mark["x"], mark["y"]))
        saved, = json.loads(self.path.read_text(encoding="utf-8"))["marks"]
        self.assertEqual(7, saved["snap"]["id"])

    def test_first_look_of_each_approach_outweighs_wandering(self):
        """图标一开始停在刷新点正中，之后跟着奇波走到别的点旁边：还是原来那个点。再飞近一次就更有把握。"""
        from tests.test_snap import spawn
        store = self.store(spawn(7, 0), spawn(8, 5))
        self.look(store, 0)
        for _ in range(12):
            mark = self.look(store, 4.6)
        self.assertEqual((1, 7), (len(mark["arrivals"]), mark["snap"]["id"]))
        mark = self.look(store, 0, after=60)               # 离开又回来，第一眼再记一次
        self.assertEqual((2, 7), (len(mark["arrivals"]), mark["snap"]["id"]))
        self.assertGreater(mark["snap"]["sure"], .95)

    def test_where_its_icon_was_a_moment_ago(self):
        """标记写的是它住的地方；去抓的时候要知道它这会儿走到哪了。过了几秒的不算。"""
        from tests.test_snap import spawn
        store = self.store(spawn(7, 0), spawn(8, 60))
        mark = self.look(store, 0, frame_key=1)
        moved = self.look(store, 4, after=1, frame_key=2)
        self.assertEqual(mark["id"], moved["id"])
        first, = store.data["marks"]
        x, y = store.latest(mark["id"])
        self.assertGreater(x, first["arrivals"][0][0])
        self.now += 60
        self.assertIsNone(store.latest(mark["id"]))
        self.assertIsNone(store.latest("没有这条"))

    def test_two_icons_on_one_point_are_one_kibo(self):
        from tests.test_snap import spawn
        store = self.store(spawn(7, 0, stand=[(6, 0), (-6, 0)]), spawn(8, 60))
        first, second = self.look(store, 0, frame_key=1), self.look(store, 6, after=0, frame_key=1)
        self.assertNotEqual(first["id"], second["id"])
        self.assertEqual([first["id"]], [m["id"] for m in store.marks(include_suspect=True)])
        self.assertEqual(2, len(store.data["marks"]))       # 记录都留着
        store.delete(first["id"])
        self.assertEqual([], store.marks(include_suspect=True))

    def test_two_points_are_two_kibo(self):
        from tests.test_snap import spawn
        store = self.store(spawn(7, 0), spawn(8, 8))
        self.look(store, 0, frame_key=1)
        self.look(store, 8, after=0, frame_key=1)
        self.assertEqual({7, 8}, {m["snap"]["id"] for m in store.marks()})

    def test_old_file_gets_points_and_loses_nothing(self):
        from tests.test_snap import spawn
        with TemporaryDirectory() as folder:
            path = Path(folder) / "marks.json"
            self.now = self.T
            plain = KiboMarks(path, lambda: self.now)
            self.look(plain, 0)
            before, = json.loads(path.read_text(encoding="utf-8"))["marks"]
            self.assertNotIn("snap", before)
            after, = self.store(spawn(7, 0), path=path).marks()
            self.assertEqual(7, after.pop("snap")["id"])
            self.assertEqual(before, after)

    def test_direction_only_has_no_point_until_the_lines_cross(self):
        from tests.test_snap import spawn
        store = self.store(spawn(7, 0), spawn(8, 60))
        self.assertNotIn("snap", self.look(store, 0, edge=True))
        mark = self.look(store, 0, edge=True, source="小地图多方位交会", radius=8)
        self.assertEqual(7, mark["snap"]["id"])
        self.assertEqual([], store.marks())                 # 没有近处看准过，照样不计数
        mark = self.look(store, 30)                         # 看准了，原来在两个点中间：不能还说是方向线交出来的那个
        self.assertNotIn("id", mark["snap"])


class GlimpseTests(unittest.TestCase):
    """只看准过一眼、离哪个刷新点都太远，旁边又有一颗对得上的：是那一只，不另画一颗星。拿不准的都照旧算两只。"""
    T = 1800000000
    look = PointTests.look

    def setUp(self):
        from tests.test_snap import spawn
        self.now, self.key = self.T, 0
        self.store = PointTests.store(self, spawn(7, 0), spawn(8, 100), spawn(9, 104))

    def see(self, *easts, after=1.):
        """一拍里看准了这几处。"""
        self.key += 1
        return [self.look(self.store, east, after=after if i == 0 else 0, frame_key=self.key) for i, east in enumerate(easts)]

    def stars(self):
        return {mark["id"] for mark in self.store.marks()}

    def test_one_glimpse_beside_a_star_is_that_star(self):
        star = self.see(0)[0]["id"]
        self.see(0)
        stray, = self.see(45, after=60)
        self.assertEqual({star}, self.stars())
        self.assertEqual(star, next(m for m in self.store.data["marks"] if m["id"] == stray["id"])["same_as"], "留在文件里，只是不显示")
        self.assertEqual([], self.store.likely())
        again = KiboMarks(self.path, lambda: self.now, self.store.snapper)
        self.assertEqual({star}, {mark["id"] for mark in again.marks()})

    def test_the_star_seen_later_takes_the_glimpse_too(self):
        self.see(45)
        self.assertEqual(1, len(self.stars()), "旁边没有别的星，照旧标出来")
        star, = self.see(0, after=60)
        self.assertEqual({star["id"]}, self.stars())

    def test_a_second_look_makes_it_its_own_star(self):
        star, = self.see(0)
        self.see(45, after=60)
        stray, = self.see(45)
        self.assertEqual({star["id"], stray["id"]}, self.stars())

    def test_seen_together_with_the_star_it_is_another_one(self):
        """同一拍里两个图标都亮过几回：真有两只。第二只只看准过一眼，其余都只看得出方向，也一样。"""
        star, stray = self.see(0, 45)
        for _ in range(3):
            self.see(0)
            self.look(self.store, 45, after=0, edge=True, frame_key=self.key, source="画面测距＋小地图", radius=12)
        self.assertEqual({star["id"], stray["id"]}, self.stars())

    def test_after_the_star_was_caught_it_is_another_one(self):
        for how in ("说的", "抓的"):
            with self.subTest(how):
                self.setUp()
                star, = self.see(0)
                if how == "说的":
                    self.store.say(star["id"], "caught")
                else:
                    self.store.note_catch(star["id"], "gone", "跑了")
                stray, = self.see(45, after=60)
                self.assertEqual({star["id"], stray["id"]}, self.stars())

    def test_caught_after_the_glimpse_changes_nothing(self):
        star, = self.see(0)
        self.see(45, after=60)
        self.now += 5
        self.store.say(star["id"], "caught")
        self.see(0, after=2)
        self.assertEqual({star["id"]}, self.stars())

    def test_near_a_spawn_point_or_too_far_from_the_star_it_stays(self):
        self.see(0)
        for east, why in ((-70, "离星太远"), (102, "在两个刷新点中间，只是分不清是哪个")):
            self.see(east, after=60)
        self.assertEqual(3, len(self.stars()))

    def test_between_two_spawn_points_beside_a_star(self):
        self.see(100)
        self.setUp()
        from tests.test_snap import spawn
        self.store = PointTests.store(self, spawn(7, 0), spawn(8, 48), spawn(9, 52))
        self.see(0)
        stray, = self.see(50, after=60)
        self.assertNotIn("id", stray["snap"])
        self.assertEqual(2, len(self.stars()), "旁边就有刷新点，多半真有一只")

    def test_deleting_the_star_leaves_the_glimpse_beside_it(self):
        """说那颗星看错了，只说的是它。旁边那一眼还在，再看准照样记，不能到凌晨 4 点都不收。"""
        star, = self.see(0)
        stray, = self.see(55, after=60)
        self.assertEqual({star["id"]}, self.stars())
        self.store.delete(star["id"])
        self.assertEqual([star["id"]], [mark["id"] for mark in self.store.data["deleted"]])
        self.assertEqual({stray["id"]}, self.stars())
        self.assertEqual(stray["id"], self.see(75)[0]["id"])
        self.store.restore(star["id"])
        self.assertEqual({star["id"], stray["id"]}, self.stars(), "看准过两眼了，找回来也各是各的")

    def test_measured_twice_it_is_already_sure(self):
        """空气墙里量到过两眼米数的，已经是一颗星。再近处看准一眼，不能反而不见了。"""
        star, = self.see(0)
        other = dict(star, id="量过的", x=star["x"] + 45 / METERS_PER_PIXEL["xysg"], precise_hits=0, hits=2, measured=2, edge=True,
                     best_radius=12, radius=12, source="画面测距＋小地图", snap={"why": "太远"})
        del other["arrivals"], other["near_at"]
        self.store.data["marks"].append(other)
        self.assertEqual(2, len(self.stars()))
        self.assertEqual("量过的", self.see(45, after=60)[0]["id"])
        self.assertEqual({star["id"], "量过的"}, self.stars())

    def test_a_question_mark_seen_up_close_once_becomes_a_star(self):
        """地图上画着问号的，飞过去看准了一眼：是它自己，不能连问号一起没了。"""
        star, = self.see(0)
        scale = METERS_PER_PIXEL["xysg"]
        for more in (dict(hits=14, rays=[[0, k, 0.] for k in range(14)], source="小地图多方位交会", radius=9), dict(hits=2, onscreen=2)):
            with self.subTest(more=more):
                self.store.data["marks"] = [mark for mark in self.store.data["marks"] if mark["id"] == star["id"]]
                self.store.data["marks"].append({**dict(star, id="问号", x=star["x"] + 45 / scale, precise_hits=0, edge=True, best_radius=30, radius=30, source="小地图边缘方向"), **more})
                self.store.data["marks"][-1].pop("snap"), self.store.data["marks"][-1].pop("arrivals")
                self.assertEqual(["问号"], [mark["id"] for mark in self.store.likely()])
                self.assertEqual("问号", self.see(45, after=60)[0]["id"])
                self.assertEqual({star["id"], "问号"}, self.stars())

    def test_directions_that_leak_to_it_afterwards_prove_nothing(self):
        """那一眼要是错的，旁边那颗星的方向线会漏一些到它头上。漏得再多，也不能把它又变成一颗星。"""
        star, = self.see(0)
        stray, = self.see(45, after=60)
        mark = next(one for one in self.store.data["marks"] if one["id"] == stray["id"])
        mark.update(hits=20, rays=[[0, k, 0.] for k in range(9)])
        self.see(0)
        self.assertEqual({star["id"]}, self.stars())

    def test_what_is_written_down_for_good(self):
        """看准一眼就对上了刷新点的、他说抓到了的，也算数：长期记录要有。只晃到一眼、哪个刷新点都不挨着的不算。"""
        from src.kibo.kibo_marks import is_sure
        on_point, = self.see(0)
        off_point, = self.see(-70, after=60)
        self.assertEqual([True, False], [is_sure(on_point), is_sure(off_point)])
        self.store.say(off_point["id"], "away")
        self.assertFalse(is_sure(self.store.marks()[1]), "去了没有，说不定就是看错的")
        self.store.say(off_point["id"], "caught")
        self.assertTrue(is_sure(self.store.marks()[1]))
        self.assertTrue(is_sure({"precise_hits": 0, "hits": 3, "mine": {"how": "caught"}}), "没看清、可是他抓到了的也算数（2026-12-30）；对上的刷新点靠不住，写的时候不带")
        self.assertFalse(is_sure({"precise_hits": 0, "hits": 3, "mine": {"how": "away"}}))


class LikelyTests(unittest.TestCase):
    """没看清、但像真的：地图上才写「可能还有」，跑图最后才专程飞过去看一眼。"""
    T = 1800000000
    OFTEN = {"id": "看了很多眼", "region": "xysg", "x": 1000., "y": 1000., "edge": True, "precise_hits": 0, "source": "小地图多方位交会",
             "radius": 8, "hits": 52, "first": T, "last": T}

    def store(self, *changes):
        path = Path(self.enterContext(TemporaryDirectory())) / "marks.json"
        store = KiboMarks(path, lambda: self.T)
        store.data["marks"] = [{**self.OFTEN, **change} for change in changes]
        return store

    def test_only_what_was_seen_often_and_from_several_sides(self):
        store = self.store({}, {"id": "闪了一下", "source": "画面测距＋小地图", "hits": 1}, {"id": "交会过但只有几眼", "hits": 3},
                           {"id": "只知道方向", "radius": 40}, {"id": "近处看准了", "x": 3000., "edge": False, "precise_hits": 5, "source": "小地图图标推算"},
                           {"id": "看错了的", "doubt": "多半看错了"}, {"id": "和别的是同一只", "same_as": "近处看准了"}, {"id": "别的图上的", "region": "fls"})
        self.assertEqual(["看了很多眼"], [m["id"] for m in store.likely("xysg")])
        self.assertEqual({"看了很多眼", "别的图上的"}, {m["id"] for m in store.likely()})

    def test_what_sits_on_a_star_or_on_another_one_is_not_a_second_one(self):
        """同一只有时会画出两个图标，几条方向线能在它旁边又交出一处来。"""
        near = 12 / METERS_PER_PIXEL["xysg"]
        star = {"id": "星", "x": 3000., "edge": False, "precise_hits": 5, "source": "小地图图标推算"}
        store = self.store(star, {"id": "贴着星", "x": 3000. + near}, {}, {"id": "贴着它", "x": 1000. + near}, {"id": "远一点", "x": 1000. + 3 * near, "together": {"看了很多眼": 3}},
                           {"id": "同一个刷新点", "x": 5000., "snap": {"id": 7}}, {"id": "同一个刷新点的另一条", "x": 5100., "snap": {"id": 7}})
        self.assertEqual(["看了很多眼", "远一点", "同一个刷新点"], [m["id"] for m in store.likely()])

    def test_close_to_a_star_it_must_have_been_seen_together_with_it(self):
        """离星 40 米以内的：同一拍里各认出过一个图标，才是另一只。没同时看到过的，多半是同一只走开了。旧档没写，也当同一只。"""
        step = 1 / METERS_PER_PIXEL["xysg"]
        star = {"id": "星", "edge": False, "precise_hits": 5, "source": "小地图图标推算"}
        for away, together, seen in ((25, {}, 0), (25, {"together": {"星": 2}}, 0), (25, {"together": {"星": 3}}, 1), (25, {"together": {"别的": 9}}, 0), (45, {}, 1)):
            with self.subTest(away=away, together=together):
                self.assertEqual(seen, len(self.store(star, {"x": 1000. + away * step, **together}).likely()))
        self.assertEqual(1, len(self.store({**star, "together": {"看了很多眼": 3}}, {"x": 1000. + 25 * step}).likely()), "记在哪一条上都算")

    def test_a_few_good_lines_that_meet_on_a_spawn_point_are_enough(self):
        """2026-12-22 新号 (3171, 5172)：只看到 5 眼，几条线却交得准、正好落在一个刷新点上。软件不去看；专门飞过去，真有一只。"""
        few = dict(region="xysg", x=3000., y=1000., hits=5, precise_hits=0, source=CROSSED, radius=8, rays=[[0, 0, 0]] * 5)
        self.assertTrue(is_likely({**few, "snap": {"id": 4500243}}))
        for weak in (few, {**few, "snap": {"why": "太远"}}, {**few, "snap": {"id": 1}, "rays": [[0, 0, 0]] * 3}, {**few, "snap": {"id": 1}, "radius": 14},
                     {**few, "snap": {"id": 1}, "source": "小地图边缘方向"}):
            self.assertFalse(is_likely(weak), weak)

    def test_changing_what_comes_back_does_not_change_the_store(self):
        store = self.store({})
        store.likely()[0]["x"] = 0
        self.assertEqual(1000., store.likely()[0]["x"])


class SaveTests(unittest.TestCase):
    """2026-12-21 实飞时别的程序正读着这个文件，换名被拒，界面线程抛了没人接的错。"""
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "marks.json"
        self.store = KiboMarks(self.path, lambda: 1800000000)

    def test_a_moment_of_being_read_by_someone_else(self):
        from apmap.bsm import fsutil
        real, tries = os.replace, []

        def busy(*args):
            tries.append(1)
            if len(tries) < 3:
                raise PermissionError("别的程序正开着")
            real(*args)
        with patch.object(fsutil.os, "replace", busy):
            self.store.observe("xysg", 100, 100, False)
        self.assertEqual(1, len(KiboMarks(self.path, lambda: 1800000000).marks()))

    def test_still_busy_is_only_a_note_and_the_next_save_has_it(self):
        from apmap.bsm import fsutil
        with patch.object(fsutil.os, "replace", side_effect=PermissionError("一直占着")), patch.object(fsutil.time, "sleep"), \
                self.assertLogs("src.kibo.kibo_marks", "WARNING"):
            self.assertIsNotNone(self.store.observe("xysg", 100, 100, False))
        self.assertEqual(1, len(self.store.marks()))
        self.store.observe("xysg", 900, 900, False)
        self.assertEqual(2, len(KiboMarks(self.path, lambda: 1800000000).marks()))


class JudgeTests(unittest.TestCase):
    """只在小地图边上看到过的，后来从旁边飞过又没看到：多半看错了。"""
    T = 1800000000
    MARK = {"region": "xysg", "x": 4096., "y": 4096., "edge": True, "precise_hits": 0, "radius": 8, "last": T}

    def fly(self, away, seconds=6., after=60., clear=True, region="xysg", step=.5):
        """从标记旁边 away 米处直着飞过去，每秒 12 米。"""
        scale = METERS_PER_PIXEL["xysg"]
        ticks = int(seconds / step) + 1
        return [(self.T + after + i * step, region, 4096 + (i - ticks / 2) * step * 12 / scale, 4096 + away / scale, clear)
                for i in range(ticks)]

    def test_flew_past_and_saw_nothing(self):
        self.assertIn("多半看错了", judge(self.MARK, [self.fly(300), self.fly(54)]))

    def test_not_enough_to_say(self):
        mark = self.MARK
        lost = [(t, r, None, None, False) if i % 4 == 0 else (t, r, x, y, c) for i, (t, r, x, y, c) in enumerate(self.fly(20))]
        for name, passes in {"没再飞过": [], "太远": [self.fly(70)], "一晃而过": [self.fly(20, seconds=2)],
                             "小地图看不见": [self.fly(20, clear=False)], "在另一张图": [self.fly(20, region="fls")],
                             "就是看到它的那次": [self.fly(20, after=-3)], "刚看到": [self.fly(20, after=2)],
                             "老是认不出位置": [lost], "两拍隔太久": [self.fly(20, step=3)]}.items():
            with self.subTest(name):
                self.assertEqual("", judge(mark, passes))

    def test_only_doubts_what_was_never_seen_up_close(self):
        passes = [self.fly(20)]
        self.assertTrue(judge(self.MARK, passes))
        self.assertEqual("", judge({**self.MARK, "precise_hits": 1, "edge": False}, passes))
        self.assertEqual("", judge({**self.MARK, "restored": True}, passes))

    def test_rough_position_needs_a_closer_look(self):
        """只有一个方向时，标的位置可能差几十米，离标记 50 米不等于离它 50 米。"""
        rough = {**self.MARK, "radius": 40}
        self.assertEqual("", judge(rough, [self.fly(50)]))
        self.assertTrue(judge(rough, [self.fly(20)]))

    def doubted(self):
        self.now = self.T
        self.path = Path(self.enterContext(TemporaryDirectory())) / "marks.json"
        store = KiboMarks(self.path, lambda: self.now)
        self.real = store.observe("xysg", 1000, 1000, False, now=self.now)
        self.fake = store.observe("xysg", 4096, 4096, True, now=self.now, radius=8)
        version = store.version
        self.now += 100
        self.assertEqual(1, store.recheck([self.fly(20)]))
        self.assertGreater(store.version, version)
        return store

    def test_doubted_mark_is_hidden_not_counted_and_kept(self):
        store = self.doubted()
        for book in (store, KiboMarks(self.path, lambda: self.now)):
            self.assertEqual([self.real["id"]], [m["id"] for m in book.marks(include_suspect=True)])
            self.assertEqual(0, book.suspect_count())
            hidden, = book.doubted()
            self.assertEqual(self.fake["id"], hidden["id"])
            self.assertIn("多半看错了", hidden["doubt"])
        self.assertEqual(0, store.recheck([self.fly(20)]))    # 说过一次就不再说

    def test_owner_can_bring_it_back(self):
        store = self.doubted()
        store.restore_deleted()                             # 「全部找回」只管人亲手删的
        self.assertEqual(1, len(store.doubted()))
        self.assertTrue(store.restore(self.fake["id"]))
        self.assertEqual(2, len(store.marks()))
        self.assertEqual(0, store.recheck([self.fly(20)]))
        self.assertFalse(store.restore(self.fake["id"]))

    def test_seen_again_reopens_it(self):
        store = self.doubted()
        self.assertEqual(self.fake["id"], store.observe("xysg", 4100, 4096, True, now=self.now)["id"])
        self.assertEqual(1, store.suspect_count())          # 又出现了，重新当线索
        self.now += 20
        store.data["marks"][1]["doubt"] = "多半看错了"
        store.observe("xysg", 4100, 4096, False, now=self.now)
        self.assertEqual(2, len(store.marks()))             # 近处看准了，就是真的

    def test_doubted_mark_does_not_swallow_a_direction(self):
        """作废的那条不能把后面真的那只的方向吸走，不然真的也跟着看不见。"""
        store = self.doubted()
        x, y = 4096, 4096 - 100 / METERS_PER_PIXEL["xysg"]
        ray = 4096, 4096 + 20 / METERS_PER_PIXEL["xysg"], 0.
        seen = store.observe("xysg", x, y, True, now=self.now, radius=30, ray=ray)
        self.assertNotEqual(self.fake["id"], seen["id"])
        self.assertEqual(1, store.suspect_count())

    def test_passes_from_a_run_log(self):
        folder = Path(self.enterContext(TemporaryDirectory())) / "20270115_160000"
        folder.mkdir()
        base = {"type": "flight", "region": "xysg", "located_fix": True, "x": 5., "y": 6., "cloud": 0}
        rows = [{**base, "t": 1.}, {**base, "t": 1.5, "cloud": 2}, {**base, "t": 2., "located_fix": False}, {"t": 3., "event": "别的"}]
        (folder / "log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        start = datetime(2027, 1, 15, 16, tzinfo=BEIJING).timestamp()
        self.assertEqual([(start + 1, "xysg", 5., 6., True), (start + 1.5, "xysg", 5., 6., False), (start + 2, "xysg", None, None, False)],
                         flown(folder))
        for name in ("20270115_170000", "不是时间"):         # 没有日志、名字看不懂的，当没飞过
            self.assertEqual([], flown(folder.with_name(name)))


class FusionTests(unittest.TestCase):
    def test_edge_and_camera_disagreement(self):
        from apmap.bsm.kibo_screen import estimate
        from apmap.bsm.render import METERS_PER_PIXEL
        scale = METERS_PER_PIXEL["fls"]
        fix = SimpleNamespace(region="fls", x=0, y=0)
        mini = (0, -40/scale, True)
        x, y, edge, source, radius = estimate(fix, mini, 180, (.5, 80))
        self.assertAlmostEqual(x, 0)
        self.assertAlmostEqual(-y*scale, 70)
        self.assertTrue(edge)
        self.assertNotIn("测距", source)
        self.assertGreaterEqual(radius, 20)

    def test_record_without_fix_and_old_capture(self):
        from src.kibo.records import RecordBook
        with TemporaryDirectory() as d:
            book = RecordBook(Path(d)/"records")
            self.assertIsNone(book.add("fls", None, None, None, "map_minimap"))
            self.assertIsNone(book.add("fls", 1, 2, None, "map_catch"))
            self.assertFalse(book.path.exists())

    def test_waypoint_weighted_progress(self):
        from src.kibo.route import Route, Waypoint
        with TemporaryDirectory() as d:
            service = MapService(KiboMarks(Path(d)/"marks"))
            routes = [Route("段", "xysg", [Waypoint(3491,5114)]*n) for n in (2,8)]
            paths = [Path(d)/str(i) for i in range(2)]
            for route,path in zip(routes,paths):
                route.save(path)
            service.set_route(routes[0])
            service.set_progress(1,1,2,[2,8])
            service.set_route(routes[1])
            service.set_progress(2,2,2,[2,8])
            snap = service.route_snapshot("xysg")
            self.assertIn("点 3/8 · 本段 25% · 整图 30%", snap["progress"])
            service.set_route(None)
            self.assertFalse(service.route_snapshot("xysg")["progress"])

    def test_screen_icon_requires_distance(self):
        import cv2
        import numpy as np
        from apmap.bsm.kibo_screen import marker
        from apmap.bsm.special_kibo import load_template
        template = load_template()
        frame = np.zeros((540,960,3), np.uint8)
        frame[280:300,590:610] = cv2.resize(template,(20,20))
        self.assertIsNone(marker(frame,template,lambda _: "菜单"))
        self.assertIsNone(marker(frame,template,lambda _: "180m"))
        self.assertEqual(marker(frame,np.dstack((template,template[:,:,0])),lambda _: "90m"), (600/960,90))

    def test_best_radius_survives_departure(self):
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            first = store.observe("fls", 1, 2, True, radius=16)
            for radius in range(18, 56, 2):
                mark = store.observe("fls", radius, 2, True, radius=radius)
            self.assertEqual(mark["id"], first["id"])
            self.assertEqual(mark["best_radius"], 16)
            self.assertLessEqual(mark["radius"], 20)
            self.assertIn([1, 2], mark["samples"])
            store.marks(include_suspect=True)[0]["samples"].clear()
            self.assertTrue(store.marks(include_suspect=True)[0]["samples"])

    def test_crossing_rays_and_parallel_rejection(self):
        from math import pi
        from src.kibo.kibo_marks import intersect
        self.assertIsNone(intersect([(0,10,0), (1,10,0)], 1))
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            store.observe("fls", 1, 2, True, ray=(0,40,0))
            mark = store.observe("fls", 3, 2, True, ray=(-40,0,pi/2))
            self.assertAlmostEqual(mark["x"], 0)
            self.assertAlmostEqual(mark["y"], 0)
            self.assertIn("交会", mark["source"])

    def test_bad_json_legacy_fields_and_restore(self):
        import json
        with TemporaryDirectory() as d:
            path = Path(d)/"marks"
            path.write_text("{")
            store = KiboMarks(path)
            mark = store.observe("fls", 3, 4, False)
            data = json.loads(path.read_text("utf8"))
            del data["deleted"]
            path.write_text(json.dumps(data))
            store = KiboMarks(path)
            self.assertTrue(store.delete(mark["id"]))
            store.restore_deleted()
            self.assertEqual(store.marks(include_suspect=True), [mark])

    def test_stale_fix_cannot_bind_or_change_region(self):
        from src.kibo.kibo_marks import recent_mark
        with TemporaryDirectory() as d:
            store = KiboMarks(Path(d)/"marks")
            service = MapService(store)
            fix = SimpleNamespace(region="fls", x=3, y=4, score=.9)
            service._apply("frame", (0, fix, "定位中", 0, 8, 20))
            self.assertIsNone(service.region)
            self.assertEqual(service.fix_at, 0)
            store.observe("fls", 3, 4, False)
            self.assertIsNone(recent_mark(SimpleNamespace(fix=False,region="fls",x=3,y=4), store))

    def test_watchdog_preserves_selection_while_searching(self):
        import time
        from unittest.mock import Mock
        service = MapService(Mock())
        with patch("src.kibo.map_service.load_apmap") as app, patch(
                "src.kibo.map_service.uses_child_session", return_value=False):
            service.start()
            service.set_region("fls")
            before = service.generation
            service.status = "定位中"
            service._framed = True          # 出过画面以后断了二十秒
            service.frame_at = time.time()-20
            service.poll()
            self.assertEqual(service.generation, before+1)
            self.assertEqual(app.return_value.LiveWorker.call_args.args, (8., "fls"))

    def test_rim_threshold_stability_and_pairing(self):
        import math
        import numpy as np
        from apmap.bsm.special_kibo import SpecialKiboMonitor
        from apmap.bsm.kibo_screen import clamped, estimate
        from apmap.bsm.locator import FRAME_SIZE
        from apmap.bsm.render import METERS_PER_PIXEL
        frame = np.zeros((FRAME_SIZE[1], FRAME_SIZE[0],3), np.uint8)
        for radius, expected in ((.659,False),(.661,True)):
            self.assertEqual(clamped(frame,(CENTER[0]+radius*RADIUS,CENTER[1])),expected)
        monitor = SpecialKiboMonitor()
        self.assertFalse(monitor.stable_edge("fls",math.radians(359)))
        self.assertTrue(monitor.stable_edge("fls",0))
        self.assertFalse(monitor.stable_edge("fls",math.radians(6)))
        fix = SimpleNamespace(region="fls",x=0,y=0)
        scale = METERS_PER_PIXEL["fls"]
        mini = (0,-40/scale,True)
        self.assertIsNone(estimate(fix,mini,180,(.5,90),single_channel=True))
        self.assertIsNone(estimate(fix,mini,0,(.5,20),single_channel=True))
        x,y,*_ = estimate(fix,mini,20,(.5,90))
        self.assertAlmostEqual(x,0)
        self.assertAlmostEqual(-y*scale,math.sqrt(90**2-18**2))
        self.assertGreater(estimate(fix,(*mini[:2],False),0,(.5,94))[-1],8)

    def test_the_book_does_not_grow_all_night(self):
        """远处一直有一只的时候，只有方向的废标记越记越多：十分钟没再看到的只留最近两百条。看准过的、画着问号的、他点过的、去抓过的、刚看到的，一条都不动。"""
        with TemporaryDirectory() as folder:
            clock = [1_800_000_000.]
            store = KiboMarks(Path(folder) / "marks.json", lambda: clock[0])
            row = lambda id, ago=3600., **more: dict(dict(id=id, region="fls", x=100., y=100., edge=True, source="小地图边缘方向", radius=55, hits=3, precise_hits=0, first=clock[0] - ago, last=clock[0] - ago), **more)
            keep = [row("看准过", precise_hits=3, edge=False), row("问号", onscreen=3), row("他点过", mine={"how": "away", "at": 1.}), row("去抓过", catch={"how": "left", "at": 1.}), row("刚看到", ago=10.)]
            store.data["marks"] = [*keep, *(row(f"废{n}", ago=3600. + n) for n in range(900))]
            store.saved["废899"] = 1.
            store.save()
            left = {mark["id"] for mark in store.data["marks"]}
            self.assertLessEqual({mark["id"] for mark in keep}, left)
            self.assertEqual(200, len([id for id in left if id not in ("看准过", "问号", "他点过", "去抓过")]))
            self.assertTrue("废0" in left and "废899" not in left and "废899" not in store.saved)
            self.assertEqual(len(left), len(json.loads((Path(folder) / "marks.json").read_text(encoding="utf8"))["marks"]))
            store.data["marks"] = [row(f"新{n}", ago=30.) for n in range(300)]
            store.save()
            self.assertEqual(300, len(store.data["marks"]), "十分钟以内看到过的，再多也先留着")

    def test_narrow_one_on_bright_background(self):
        import numpy as np
        from apmap.bsm.kibo_screen import read_digits
        strip = np.full((38,75,3),198,np.uint8)
        strip[10:23,22:25] = 253
        strip[17:23,28:34] = 253
        self.assertEqual(read_digits(strip),1)

    def test_progress_cannot_revive_cleared_plan(self):
        from threading import Event, Thread
        from src.kibo.route import Route, Waypoint
        service = MapService()
        service.set_route(Route("段","fls",[Waypoint(1,1)]))
        started = Event()
        def update():
            started.set()
            service.set_progress(0,1,1,[1])
        with service._lock:
            writer = Thread(target=update)
            writer.start()
            self.assertTrue(started.wait(1))
            service.set_route(None)
        writer.join(2)
        self.assertFalse(writer.is_alive())
        self.assertIsNone(service.plan_counts)
        self.assertIsNone(service.target_index)
        self.assertEqual(service.progress_text, "")
