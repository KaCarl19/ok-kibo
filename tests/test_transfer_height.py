import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.route import FlightHeight, Route
from src.tasks.KiboRouteTask import KiboRouteTask, _resume_transfer, _unverified_arrival


class TransferHeightTest(unittest.TestCase):
    def arrival(self, mounted, *, located=True, x=100., initialized=True, ground=True, **more):
        flight = FlightHeight(height=68., grounded=3, ground_time=1., ground_level=3)
        flight.bound.land(1., "fls", (20., 10.), 1)
        flight.visual_samples = flight.replay_samples = flight.visual_window = ((7., 108.),)
        flight.visual_high = True
        flight.visual_median = 108.
        flight.visual_recent = (7., 108.)
        flight.last_anchor, flight.anchor_time = ((20.,10.), 68.), 6.
        sample = SimpleNamespace(region="xysg", x=x, y=90., located=located, mounted=mounted)
        task = SimpleNamespace(_flight=flight if initialized else None,
                               _ground_scan=Mock(), _coverage_break=Mock(),
                               _report_heights=[(7.,108.)], _report_height=(7.,108.),
                               _vh_dir=35., _vh_last=(7.,108.,.7), _vh_log=[108.])
        with patch("src.tasks.KiboRouteTask.time.monotonic",return_value=10.), \
                patch("src.tasks.KiboRouteTask.flight_zones",return_value=None):
            KiboRouteTask._mark_teleport_ground(task,sample,**({} if ground else {'ground':False}), **more)
        return task,flight

    def test_mount_retained_or_unknown_no_ground_credit(self):
        for mounted in (True,None):
            task,flight = self.arrival(mounted)
            self.assertTrue(flight.teleport_pending)
            self.assertEqual(flight.height,0.)
            self.assertEqual(flight.grounded,3)
            self.assertIsNone(flight.ground_time)
            self.assertIsNone(flight.bound.height)
            self.assertIsNone(flight.observed_height(11.,True,2))
            self.assertTrue(_unverified_arrival(task,flight))
            task._ground_scan.assert_not_called()
            flight.ground_time = 15.
            self.assertFalse(_unverified_arrival(task,flight))

    def test_rejected_landing_spot_still_counts_as_a_teleport(self):
        # 2026-12-21 实跑：三维落点校验不合格时整段跳过，传送后不再升高越障，直接撞山。
        task,flight = self.arrival(False, ground=False)
        self.assertTrue(flight.teleport_pending)
        self.assertEqual(task._last_landing, ("xysg", 100., 90.))
        self.assertEqual((flight.grounded, flight.ground_time), (3, None))
        self.assertIsNone(task._ground_mark)
        task._ground_scan.assert_not_called()
        fresh = FlightHeight(height=40.)
        _resume_transfer(task, fresh, 12., "xysg")
        self.assertTrue(fresh.teleport_pending)
        self.assertEqual(fresh.grounded, 0)

    def test_a_teleport_forgets_the_last_summon(self):
        """传送完骑着就起飞、没有再召唤：人在地上，不能还当被召唤带高了十米。"""
        task = SimpleNamespace(_flight=None, _summon_held=1.5)
        KiboRouteTask._mark_teleport_ground(task, SimpleNamespace(region="xysg", x=1., y=2., located=True, mounted=True))
        self.assertIsNone(vars(task).get("_summon_held"))

    def test_mounting_from_the_ground_without_a_teleport_starts_a_new_height(self):
        """段尾掉下坐骑、下一段起点就在旁边：没有传送，人站在地上召唤。接着用上一段空中的高度，会一路贴着地面拖。"""
        for mounted, pending, marked in ((False, False, True), (False, True, False), (None, False, False), (True, False, False)):
            with self.subTest(mounted=mounted, pending=pending):
                fix = SimpleNamespace(mounted=mounted)
                task = Mock(_state=Mock(return_value=fix), _flight=SimpleNamespace(teleport_pending=pending))
                order = Mock()
                order.attach_mock(task._mark_teleport_ground, "mark")
                order.attach_mock(task._mount, "mount")
                self.assertIs(task._mount.return_value, KiboRouteTask._mount_up(task))
                self.assertEqual(["mark", "mount"] if marked else ["mount"], [name for name, *_ in order.mock_calls])
                if marked:
                    task._mark_teleport_ground.assert_called_once_with(fix)

    def test_mounting_before_any_flight_exists(self):
        task = Mock(spec=["_mount", "_state"], _state=Mock(return_value=SimpleNamespace(mounted=False)))
        KiboRouteTask._mount_up(task)
        task._mount.assert_called_once_with()

    def test_old_heights_do_not_cross_teleport(self):
        task,flight = self.arrival(True)
        task._coverage_break.assert_called_once_with()
        self.assertEqual(task._report_heights,[])
        self.assertEqual(task._vh_log,[])
        self.assertFalse(flight.visual_high)
        for old in (task._vh_dir, task._vh_last, task._report_height, flight.visual_median,
                    flight.visual_recent, flight.last_anchor, flight.anchor_time):
            self.assertIsNone(old)
        for window in (flight.visual_samples, flight.replay_samples, flight.visual_window):
            self.assertEqual(window,())
        flight.record_replay_height(10.1,45.,None)
        self.assertIsNone(flight.visual_recent)

    def test_on_foot_still_needs_location(self):
        task,flight = self.arrival(False)
        self.assertEqual((flight.grounded,flight.ground_time,flight.bound.height),(4,10.,0.))
        task._ground_scan.assert_called_once()
        for kwargs in (dict(located=False),dict(x=float("nan"))):
            task,flight = self.arrival(False, **kwargs)
            self.assertIsNone(flight.bound.height)
            self.assertIsNone(flight.ground_time)
            task._ground_scan.assert_not_called()

    def test_hunting_does_not_stand_still_for_the_scan_book(self):
        """打群落从地上起飞：高度照样从脚下算起，扫图账那一秒半不站。"""
        task, flight = self.arrival(False, scan=False)
        self.assertEqual((4, 10., 0.), (flight.grounded, flight.ground_time, flight.bound.height))
        task._ground_scan.assert_not_called()

    def test_before_there_is_a_route_there_is_no_book_to_break(self):
        """捡蛋从站着的地方出发，这时还没有路线：没有账可断，脚下是地面照样记下。2026-12-22 实跑一开始就停了。"""
        route, books, flight = None, {}, FlightHeight(height=68.)
        task = SimpleNamespace(_flight=flight, _observe_landing=Mock())
        KiboRouteTask._book_hooks(task, lambda: route, lambda region: books.setdefault(region, Mock()), flight, "定位")
        foot = SimpleNamespace(region="xysg", x=100., y=90., located=True, mounted=False)
        with patch("src.tasks.KiboRouteTask.flight_zones", return_value=None):
            KiboRouteTask._mark_teleport_ground(task, foot)
            task._coverage_ascent(5.)
            self.assertEqual(({}, 0.), (books, flight.bound.height))
            route = Route("第 1 个蛋", "xysg", [])
            KiboRouteTask._mark_teleport_ground(task, foot)
            task._coverage_ascent(6.)
            books["xysg"].interrupt.assert_called_once()
            books["xysg"].invalidate_carry.assert_called_once_with(6.)
            task._observe_landing.assert_called_once_with(books["xysg"], flight, "xysg", "定位", True)
            foot.region = "fls"                                          # 落在别的图上：这条路线的账不记，下限也不算数
            KiboRouteTask._mark_teleport_ground(task, foot)
            task._observe_landing.assert_called_once()
            self.assertIsNone(flight.bound.height)

    def test_transfer_before_flight_creation_and_deferred_full_map(self):
        for mounted in (True,None,False):
            task,_ = self.arrival(mounted,initialized=False)
            for now,region in ((11.,None),(9.,"xysg"),(41.,"xysg"),(12.,"fls")):
                flight = FlightHeight(height=40.)
                _resume_transfer(task,flight,now,region)
                self.assertFalse(flight.teleport_pending)
                self.assertEqual(flight.height,40.)
            flight = FlightHeight(height=40.)
            _resume_transfer(task,flight,12.,"xysg")
            self.assertTrue(flight.teleport_pending)
            self.assertEqual(flight.height,0.)
            self.assertEqual(flight.ground_time,10. if mounted is False else None)
            self.assertEqual(flight.grounded,int(mounted is False))
