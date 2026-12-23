"""传送落地、人站着不动也要认得出来，而且绝不能认错。全部用合成地形，不读截图、设置和玩家数据。"""
from dataclasses import replace
import math
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from src.kibo import map_service
from src.kibo.map_service import MapService
from bsm import locator as loc
from apmap.tests.test_night_locator import minimap

HOME = (600, 640)       # 传送前站的地方（底图像素）
SPOT = (1400, 1360)     # 登记的落点


def world(seed=5):
    rng = np.random.default_rng(seed)

    def noise(sigma):
        field = cv2.GaussianBlur(rng.normal(size=(1024, 1024)).astype(np.float32), (0, 0), sigma)
        return field / field.std()

    return np.clip(118 + 26 * noise(24) + 16 * noise(3), 20, 205).astype(np.uint8)


def chart(gray):
    levels = {}
    for factor in (2, 8):
        side = gray.shape[0] * 2 // factor
        image = cv2.resize(gray, (side, side), interpolation=cv2.INTER_AREA)
        levels[factor] = cv2.cvtColor(image, cv2.COLOR_GRAY2BGR), np.full_like(image, 255), 0, 0
    return SimpleNamespace(levels=levels)


def look(gray, x, y, *, scale=1.70, fog=0, seed=None):
    """站在 (x, y) 时小地图的样子。fog 是左边多少列被未探索区域盖住。"""
    left, top = round(x / 2) - 256, round(y / 2) - 256
    frame = minimap(gray[top:top+512, left:left+512], scale=scale)
    if seed is not None:                                # 截屏每帧都有一点点噪声
        jitter = np.random.default_rng(seed).integers(-2, 3, frame.shape)
        frame = np.clip(frame.astype(int) + jitter, 0, 255).astype(np.uint8)
    if fog:
        frame[:, :fog] = 30
        cv2.circle(frame, loc.CENTER, loc.RADIUS, (205, 205, 205), 2)
    return frame


def fix(xy, scale=1.70, **more):
    return loc.Fix("xysg", *xy, scale, .9, .3, **more)


class StandingLandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.gray = world()
        cls.matcher = loc.Matcher({"xysg": chart(cls.gray)})

    def tracker(self, matcher=None, spot=SPOT, before=HOME, start=10.):
        tracker = loc.Tracker(matcher or self.matcher, "xysg")
        self.assertTrue(tracker.set_landing_prior(*spot, start, fix(before)))
        return tracker

    def play(self, tracker, frames, *, start=10., hz=5, pending=False):
        """逐拍喂画面，返回 [(秒, 结果, 状态)]。这里不跑全图搜索，等于全图搜索一直没结果。"""
        return [(i / hz, *tracker.step(frame, start + i / hz, pending_global=pending)[:2])
                for i, frame in enumerate(frames)]

    def never(self, tracker, frames, **more):
        seen = self.play(tracker, frames, **more)
        self.assertEqual([row for row in seen if row[1] is not None], [])
        self.assertIsNone(tracker.anchor)
        self.assertIsNone(tracker.confirmed_fix)

    # ---- 六种情况 ----

    def test_arrived_and_standing_still(self):
        for hz in (5, 8):
            with self.subTest(hz=hz):
                tracker = self.tracker()
                seen = self.play(tracker, [look(self.gray, *SPOT, seed=i) for i in range(2 * hz)], hz=hz)
                first = next(row for row in seen if row[1])
                self.assertEqual(first[2], "临时定位")           # 先只算临时
                self.assertTrue(first[1].provisional)
                self.assertGreaterEqual(first[0], loc.SPOT_SPAN)     # 一两帧不算数
                sure = next(row for row in seen if row[2] == "已定位")
                self.assertLessEqual(sure[0], 1.5)
                self.assertFalse(sure[1].provisional)
                self.assertIsNotNone(tracker.confirmed_fix)
                for _, hit, _ in seen:
                    if hit:
                        self.assertLessEqual(math.dist((hit.x, hit.y), SPOT), 4)

    def test_teleport_never_happened(self):
        self.never(self.tracker(), [look(self.gray, *HOME, seed=i) for i in range(70)])

    def test_teleport_never_happened_and_both_places_look_the_same(self):
        # 落点四周和原地一模一样：分数、细节、稳定全都满分，只有旧位置能说明人没走。
        gray = self.gray.copy()
        (hx, hy), (sx, sy) = [(x // 2, y // 2) for x, y in (HOME, SPOT)]
        gray[sy-150:sy+150, sx-150:sx+150] = gray[hy-150:hy+150, hx-150:hx+150]
        matcher = loc.Matcher({"xysg": chart(gray)})
        self.never(self.tracker(matcher), [look(gray, *HOME, seed=i) for i in range(70)])
        # 同一张图、同样的画面，旧位置在别处时才认：证明拦住它的确实是旧位置。
        elsewhere = self.play(self.tracker(matcher, before=(1400, 640)), [look(gray, *SPOT)] * 10)
        self.assertIsNotNone(elsewhere[-1][1])

    def test_landed_at_a_neighbouring_station(self):
        for dx, dy in ((24, 0), (0, -40), (70, 70), (-140, 30), (0, 200), (-300, -260)):
            with self.subTest(offset=(dx, dy)):
                there = SPOT[0] + dx, SPOT[1] + dy
                self.never(self.tracker(), [look(self.gray, *there, seed=i) for i in range(12)])

    def test_look_alike_nearby(self):
        # 地形每 100 像素重复一次，每处只差一点点：落点仍是第一名，但和旁边分不开，就不认。
        tile = np.tile(self.gray[300:350, 300:350], (21, 21))[:1024, :1024]
        for own, reason in ((.12, "附近有相似的地方"), (.5, None)):
            with self.subTest(own=own):
                gray = cv2.addWeighted(tile, 1 - own, self.gray, own, 0)
                matcher, frame = loc.Matcher({"xysg": chart(gray)}), look(gray, *SPOT)
                self.assertEqual(matcher.landing_spot(frame, fix(SPOT), clean=loc.base_mask())[1], reason)
                if reason:
                    self.never(self.tracker(matcher), [frame] * 12)

    def test_fog(self):
        seen = self.play(self.tracker(), [look(self.gray, *SPOT, fog=140, seed=i) for i in range(10)])
        self.assertEqual(seen[-1][2], "已定位")                 # 盖住四成多，剩下的够认
        self.assertLessEqual(math.dist((seen[-1][1].x, seen[-1][1].y), SPOT), 4)
        self.never(self.tracker(), [look(self.gray, *HOME, fog=140, seed=i) for i in range(12)])
        self.never(self.tracker(), [look(self.gray, *SPOT, fog=190)] * 12)   # 几乎全盖住

    def test_moving_right_after_landing(self):
        for speed in (12, 30, 60):                              # 像素/秒，走路到冲刺
            with self.subTest(speed=speed):
                tracker = self.tracker()
                for i in range(15):
                    x = SPOT[0] + 2 * round(speed * i / 5 / 2)
                    hit = tracker.step(look(self.gray, x, SPOT[1], seed=i), 10. + i / 5)[0]
                    if hit:                                     # 认出来也只能是此刻的位置，不能是登记点
                        self.assertLessEqual(math.dist((hit.x, hit.y), (x, SPOT[1])), 6)

    # ---- 转正、否决和期限 ----

    def test_smooth_place_is_confirmed_by_the_whole_map_search(self):
        # 沙滩、湖边这类缓变地形，10 像素外分数只差一点，正常跟踪永远说不唯一。全图第一名就在这里时可以转正。
        frame = look(self.gray, *SPOT)
        for first, sure in ((fix(SPOT), True), (fix((900, 900)), False), (None, False)):
            with self.subTest(first=first), patch.object(self.matcher, "detail_unique", return_value=False):
                tracker = self.tracker()
                self.play(tracker, [frame] * 5)
                self.assertTrue(tracker.provisional)
                vote = first and replace(first, score=.89, margin=.01)       # 分差小，按原来的规则不算数
                self.assertIsNone(tracker.verify_search(vote, frame, 11., 10.9, "xysg"))
                states = [row[2] for row in self.play(tracker, [frame] * 4, start=11.2)]
                self.assertEqual("已定位" in states, sure)

    def test_never_confirms_while_a_whole_map_search_is_running(self):
        tracker = self.tracker()
        seen = self.play(tracker, [look(self.gray, *SPOT)] * 15, pending=True)
        self.assertEqual(seen[-1][2], "临时定位")
        self.assertIsNone(tracker.confirmed_fix)

    def test_credible_vote_elsewhere_wins(self):
        frame = look(self.gray, *SPOT)
        far = loc.Fix("xysg", 900, 900, 1.70, .60, .07)
        tracker = self.tracker()                                # 先有别处的合格票，再凑够三拍
        self.play(tracker, [frame] * 2)
        tracker.offer_global(far, 10.3)
        self.assertEqual({row[1] for row in self.play(tracker, [frame] * 10, start=10.4)}, {None})
        tracker = self.tracker()                                # 先锁成临时，再来别处的合格票
        self.play(tracker, [frame] * 4)
        self.assertTrue(tracker.provisional)
        tracker.offer_global(far, 10.8)
        self.assertIsNone(tracker.anchor)

    def test_gives_up_when_the_window_is_over(self):
        late = 25.                                              # 请求后 15 秒：不再搜，也不再认
        tracker = self.tracker()
        with patch.object(self.matcher, "landing_spot") as search:
            self.never(tracker, [look(self.gray, *SPOT)] * 10, start=late)
        search.assert_not_called()
        self.assertIsNone(tracker.landing_prior)
        tracker = self.tracker()                                # 临时的一直没转正，到点也要放手
        self.play(tracker, [look(self.gray, *SPOT)] * 6, pending=True)
        self.assertIsNotNone(tracker.anchor)
        self.assertIsNone(tracker.step(look(self.gray, *SPOT), late)[0])
        self.assertIsNone(tracker.anchor)

    def test_repeated_or_interrupted_samples_do_not_add_up(self):
        frame = look(self.gray, *SPOT)
        tracker = self.tracker()
        for _ in range(8):                                      # 同一时刻的画面反复送来只算一拍
            self.assertIsNone(tracker.step(frame, 10.2)[0])
        for image, now in ((frame, 10.4), (None, 10.6), (frame, 10.8), (frame, 11.), (frame, 11.2), (frame, 13.), (frame, 13.2)):
            self.assertIsNone(tracker.step(image, now)[0])       # 中间丢一帧、断档一秒多，都重新数
        self.assertIsNone(tracker.anchor)

    def test_other_screen_scale_is_found_without_a_hint(self):
        # 别的分辨率比例会差几个百分点。传送前跟踪用的比例优先，不对再轮着试。
        for truth, hint in ((1.78, 1.78), (1.78, 1.70), (1.70, 1.78)):
            with self.subTest(truth=truth, hint=hint):
                tracker = loc.Tracker(self.matcher, "xysg")
                tracker.set_landing_prior(*SPOT, 10., fix(HOME, hint))
                seen = self.play(tracker, [look(self.gray, *SPOT, scale=truth)] * 12)
                self.assertEqual(seen[-1][2], "已定位")
                self.assertLessEqual(math.dist((seen[-1][1].x, seen[-1][1].y), SPOT), 4)

    def test_search_stays_small(self):
        # 定位线程是共用的：认落点时每拍只搜一次小范围（不超过 120 像素），转正时加上正常跟踪也只有两次。
        frame, real, calls = look(self.gray, *SPOT), cv2.matchTemplate, []

        def count(source, *args, **kw):
            calls.append(source.shape[:2])
            return real(source, *args, **kw)

        tracker = self.tracker()
        limit = 2 * (120 // 2 + 100) + 1
        for i in range(12):
            calls.clear()
            voting = tracker.landing_prior is not None
            with patch.object(loc.cv2, "matchTemplate", side_effect=count):
                tracker.step(frame, 10. + i / 5)
            self.assertLessEqual(len(calls), 1 if voting else 2, i)
            self.assertTrue(all(max(shape) <= limit for shape in calls))
        self.assertIsNotNone(tracker.confirmed_fix)

    def test_log_tells_which_step_failed(self):
        # 第一次实机全靠这几行日志判断卡在哪一关；坐标不写进日志。
        frame, away = look(self.gray, *SPOT), look(self.gray, *HOME)
        with self.assertLogs("ok.apmap", "INFO") as logs:
            self.play(self.tracker(), [frame] * 8)
            self.play(self.tracker(), [away] * 70)
            tracker = self.tracker()
            self.play(tracker, [frame] * 8, pending=True)
            tracker.step(frame, 25.)
        said = [line.split("登记落点：")[1] for line in logs.output if "登记落点：" in line]
        for part, line in zip(("锁定为临时", "转正", "到时间仍没认出", "锁定为临时", "到时间没能转正"), said, strict=True):
            self.assertIn(part, line)
        self.assertRegex(said[2], r"(地形细节对不上|不在登记的落点上)=\d+")
        self.assertNotRegex("".join(said), "1400|1360|600")

    def test_without_an_exact_spot_the_old_rule_still_needs_motion(self):
        tracker = loc.Tracker(self.matcher, "xysg")
        self.assertTrue(tracker.set_landing_prior(*SPOT, 10.))
        self.never(tracker, [look(self.gray, *SPOT)] * 20)


class ServiceTests(unittest.TestCase):
    def service(self, place=(1402., 1361.), before=fix(HOME)):
        service = MapService(Mock())
        service.worker = Mock()
        service.set_locator_region("xysg")
        service.worker.selection.put.reset_mock()
        service._sure = before
        self.enterContext(patch.object(map_service, "landing_place", return_value=place))
        return service

    def test_exact_spot_and_previous_position_go_to_the_tracker(self):
        service = self.service()
        generation = service.generation
        service.fix = object()
        self.assertTrue(service.request_landing_prior("xysg", 1370, 1340))
        (message,), _ = service.worker.selection.put.call_args
        self.assertEqual(message[:3], (generation + 1, "xysg", True))   # 换代，传送前在途的结果全部作废
        x, y, issued, before = message[3]
        self.assertEqual((x, y, before), (1402., 1361., fix(HOME)))
        self.assertGreater(issued, 0)
        self.assertIsNone(service.fix)
        service.worker.request_landing_prior.assert_not_called()
        tracker = loc.Tracker(loc.Matcher({}), "xysg")                 # 定位线程原样展开这四项
        self.assertTrue(tracker.set_landing_prior(*message[3]))

    def test_unknown_spot_or_unknown_previous_position_keeps_the_old_rule(self):
        for place, before in ((None, fix(HOME)), ((1402., 1361.), None)):
            with self.subTest(place=place, before=before):
                service = self.service(place, before)
                self.assertTrue(service.request_landing_prior("xysg", 1370, 1340))
                service.worker.request_landing_prior.assert_called_once_with(service.generation, "xysg", 1370, 1340)
                service.worker.selection.put.assert_not_called()
                self.assertEqual(map_service.landing_place.called, before is not None)    # 用不上就不读数据包

    def test_only_confirmed_positions_count_as_previous(self):
        service = MapService(Mock())
        service.worker = SimpleNamespace(include_frame_source=True)

        def frame(hit, state="已定位"):
            service._apply("frame", (service.generation, hit, state, 1., 8., 0.))

        frame(fix(HOME))
        frame(fix((900, 900), provisional=True))            # 旧位置附近误抓的临时锁不能顶替
        frame(None, "搜索中")
        self.assertEqual(service._sure, fix(HOME))
        service._next_generation()                          # 换代清掉当前位置，但要记得传送前在哪
        self.assertIsNone(service.fix)
        self.assertEqual(service._sure, fix(HOME))

    def test_place_is_the_registered_spot_next_to_the_icon(self):
        data = SimpleNamespace(scale=.25, places=(SimpleNamespace(x=0, z=0), SimpleNamespace(x=100, z=0)),
                               pixel=lambda x, z: (2000 + 4 * x, 3000 - 4 * z))
        with patch("src.kibo.game_data.load", return_value=data):
            self.assertEqual(map_service.landing_place("xysg", 2050, 3020), (2000, 3000))
            self.assertEqual(map_service.landing_place("xysg", 2360, 3000), (2400, 3000))
            self.assertIsNone(map_service.landing_place("xysg", 2200, 3000))     # 两边都有 50 米
        with patch("src.kibo.game_data.load", return_value=None):
            self.assertIsNone(map_service.landing_place("xysg", 2000, 3000))
        with patch("src.kibo.game_data.load", side_effect=OSError("坏了")), self.assertLogs(map_service.logger, "WARNING"):
            self.assertIsNone(map_service.landing_place("xysg", 2000, 3000))

    def test_end_to_end_through_the_locating_thread(self):
        """真的定位线程、真的匹配、全图搜索一直排不出第一名：以前永远在等，现在两秒内认出来。"""
        from tests.test_manual_region import simulate
        gray = world()
        matcher = loc.Matcher({"xysg": chart(gray)})
        frames = [look(gray, *SPOT, seed=i) for i in range(10)]
        real = MapService.request_landing_prior
        for sure, located in ((None, False), (fix(HOME), True)):
            def request(service, *args, sure=sure):
                service._sure = sure
                with patch.object(map_service.time, "perf_counter", return_value=0.):   # 模拟线程的时钟从 0 开始
                    return real(service, *args)

            with (self.subTest(before=sure), patch.object(matcher, "global_search", return_value=None),
                  patch.object(map_service, "landing_place", return_value=SPOT),
                  patch.object(MapService, "request_landing_prior", request)):
                service, _, events = simulate(frames, matcher=matcher, route="xysg", landing=(1370, 1340))
            self.assertEqual(service.state().located, located)
            shown = [p[1] for _, name, p in events if name == "frame" and p[1]]
            self.assertFalse(any(hit.provisional for hit in shown))      # 临时的不发给跑图任务
            if located:
                self.assertLessEqual(math.dist((service.state().x, service.state().y), SPOT), 4)


if __name__ == "__main__":
    unittest.main()
