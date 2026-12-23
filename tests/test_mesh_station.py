"""同区地图与站点承诺，使用构造的窗口、文字与几何。"""
import unittest
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import patch

import numpy as np

from src.kibo import mesh_station as m
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold


def screen(detail=False):
    frame = np.zeros((450, 800, 3), np.uint8)
    if detail:
        frame[50:365, 602:] = 200
    return frame


def proof(intent, image=None):
    bound = NS(session=2, window=(17, 800, 450), source=(72, 3.5))
    return m.proof(bound, screen() if image is None else image, 9., intent,
                   "花园·模拟节点" if intent == "transfer" else "")


def box(text, x=12, y=10):
    return NS(name=text, x=x, y=y, width=14, height=6)


def station(**kw):
    return NS(**dict(dict(sid="A", region="xysg", name="花园·模拟节点",
                          x=100., y=180., category="transfer", sub="subTransfer"), **kw))


class Station(unittest.TestCase):
    def test_home_diagnostics_describe_the_rejected_frame_only(self):
        head, toggle = box("冒险地图"), box("世界地图", 720, 409)
        for detail, boxes, flags in (
            (False, [box("模拟标识")], ()),
            (True, [head, toggle], ("left", "title", "switch", "panel")),
            (False, [head, box("切换星结卡")], ("left", "title", "cards")),
            (False, [head, box("传送", 695, 412)], ("left", "title", "transfer")),
            (True, [box("冒检地扫克大风车")], ("left", "panel")),
        ):
            with self.subTest(flags=flags):
                with self.assertRaisesRegex(Hold, "开图后未确认冒险地图首页") as caught:
                    m.check_opened("open_map", screen(detail), boxes, review_index=2)
                signal = caught.exception.map_page_v1
                expect = {k: k in flags for k in ("left", "title", "switch", "cards", "panel", "transfer")}
                self.assertEqual(signal, dict(frame=2, **expect))
                self.assertTrue(all(type(signal[k]) is bool for k in expect))

    def test_bad_home_diagnostic_never_changes_rejection(self):
        for index in (None, True, 1.0, 0, 3, 1):
            with patch.object(m, "panel", side_effect=OSError("模拟错误")), self.assertRaisesRegex(
                    Hold, "开图后未确认冒险地图首页") as caught:
                m.check_opened("open_map", screen(), [box("模拟标识")], review_index=index)
            self.assertNotIn("map_page_v1", vars(caught.exception))
        for intent, boxes in (("open_map", [box("购买")]), ("open_cards", [box("冒险地图")])):
            with self.assertRaises(Hold) as caught:
                m.check_opened(intent, screen(), boxes, review_index=1)
            self.assertNotIn("map_page_v1", vars(caught.exception))

    def test_patch_overlay_cannot_become_a_menu_or_game_confirmation(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        ok = [(name,.95) for name in ("开启骑乘轮盘","星结奇波","唤回奇波","动作表情")]
        for message in ("需要更新", "资源下载", "本地资 源需 要更 新", "修复中", "发现新版本"):
            with self.subTest(message=message):
                self.assertFalse(m.allowed(message))
                self.assertFalse(m.cards_page("切换星结卡"+message))
                with self.assertRaises(Hold):
                    m.world(image, "开启骑乘轮盘星结奇波"+message)
                with self.assertRaises(Hold):
                    m._action_bar(image, lambda _:ok+[(message[:1],.9),(message[1:],.9)])
        self.assertFalse(m.cards_page("切换星结卡确定"))
        self.assertFalse(m.cards_page("取消切换星结卡"))
        self.assertTrue(m.cards_page("切换星结卡"))
    def test_long_press_caption_requires_a_single_identical_label_in_both_views(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        common = [(s, .95) for s in ("星结奇波", "唤回奇波", "动作表情")]
        good = common+[("开启骑乘轮盘 长按", .90)]
        m._action_bar(image, lambda _: good)
        for bad in (common+[("开启骑乘轮盘", .96)], good+[("开启骑乘轮盘", .94)],
                    common+[("开启骑乘轮盘长按", .899)], common+[("开启骑乘轮盘长按提示", .99)],
                    common+[("禁止开启骑乘轮盘长按", .99)], common+[("长按开启骑乘轮盘", 1.)]):
            for first, second in ((good, bad), (bad, good)):
                with self.assertRaises(Hold):
                    m._action_bar(image, lambda _, reads=iter((first, second)): next(reads))

    def test_action_bar_only_fills_a_missing_word_with_two_high_quality_views(self):
        image = np.zeros((720, 1280, 3), np.uint8)
        prompt = [(name, .90) for name in ("开启骑乘轮盘", "动作表情", "唤回奇波", "星结奇波")]
        calls = []
        def good(crop):
            calls.append(crop.shape[:2])
            return prompt
        m._action_bar(image, good)
        self.assertEqual(calls, [(266,324), (532,648)])
        for bad in (prompt[:-1], prompt[:-1]+[("星结奇波", .89)], prompt*2,
                    prompt[:-1]+[("无法星结奇波", .99)], prompt[:-1]+[("星结奇波星结奇波", .99)],
                    prompt+[("教程", .9)],prompt+[("失败", .5)],
                    prompt+[("星结", None)], prompt+[("支付", .5)], prompt+[("退出骑乘", .6)],
                    prompt+[("确认", .8)], prompt+[("起飞", .96)], prompt+[("切换星结卡", .98)]):
            for first, second in ((bad, prompt), (prompt, bad)):
                series = iter((first, second))
                with self.assertRaises(Hold):
                    m._action_bar(image, lambda crop: next(series))
        with self.assertRaises(Hold):
            m._action_bar(image[:600], good)
        for blocked in ("确认购买", "切换星结卡", "退出游戏", "世界地图", "取消", "冒险地图"):
            with self.assertRaises(Hold):
                m.world(image, "开启骑乘轮盘"+blocked, recognize=good)
        self.assertEqual(len(calls), 2)

    def test_corrupt_missing_or_mixed_area_layers_stop_global_search(self):
        with patch.object(m.teleport, "SIZE", 256):
            small = np.full((32, 32, 3), 120, np.uint8)
            small[:15] = 50
            large = np.repeat(np.repeat(small, 4, axis=0), 4, axis=1)
            atlas = NS(region="fls", display={2:large, 8:small.copy()})
            atlas.display[8][0, 0, 0] += 1
            m.check_atlas(atlas, "fls")
            atlas.display[8][0, 0, 0] += 1
            for display in (atlas.display, {2:large}, {8:small}, {8:small, 2:large[1:]},
                            {8:small.astype(float), 2:large}, {8:small[:,:-1], 2:large},
                            {2:large*0, 8:small*0}, {2:large*0+1, 8:small*0+1}):
                with self.assertRaisesRegex(Hold, "配准底图"):
                    m.check_atlas(NS(region="fls", display=display), "fls")
            with self.assertRaises(Hold):
                m.check_atlas(atlas, "xysg")

    def test_closing_cards_requires_same_title_guards_as_open(self):
        frame = screen()
        evidence = proof("exit_cards", frame)
        for suffix in ("切换星结卡", "冒险地图", "世界地图", "骑乘轮盘", "确认使用", "购买", "冒险地"):
            with self.subTest(suffix=suffix), self.assertRaises(Hold):
                m.check_screen(evidence, frame, [box(suffix), box("切换星结卡", 412, 270)])

    def test_open_requires_expected_menu_without_conflicting_layouts(self):
        good_map, good_card = box("冒险地图"), box("切换星结卡")
        m.check_opened("open_cards", screen(), [good_card])
        m.check_opened("open_map", screen(), [good_map])
        m.check_opened("open_map", screen(), [box("世界地图", 720, 409)])
        for intent, good in (("open_cards", good_card), ("open_map", good_map)):
            for wrong in ([], [box("设置")], [good_map, good_card], [good, box("骑乘轮盘")],
                          [good, box("支付")], [good, box("网络异常")], [good_card, good_card]):
                with self.subTest(intent=intent), self.assertRaises(Hold):
                    m.check_opened(intent, screen(), wrong)
        with self.assertRaises(Hold):
            m.check_opened("open_map", screen(True), [good_map])
        with self.assertRaises(Hold):
            m.check_opened("open_map", screen(), [good_map, box("传送", 695, 412)])
        for word in ("无法", "禁止", "不能", "失败", "暂不可", "未开放", "教程"):
            for intent, title in (("open_cards","切换星结卡"), ("open_map","冒险地图")):
                for label in (word + title, title + word):
                    with self.assertRaises(Hold):
                        m.check_opened(intent, screen(), [box(label)])

    def test_reject_ambiguous_points_and_scene_border(self):
        target = station()
        call = lambda extra: m.station(NS(points=[target, *extra]), target.region, target.sid)
        self.assertIs(call([]), target)
        for other in (station(name="另一地点"), station(region="fls", name="花园模拟节点"),
                      station(sid="B", name="出口", x=250, sub="sceneBorderTransfer")):
            with self.assertRaises(Hold):
                call([other])
        self.assertIs(call([station(sid="B", name="出口", x=250.01, sub="sceneBorderTransfer")]), target)
        for point in (station(name=""), station(sub="sceneBorderTransfer"), station(y=float("nan"))):
            with self.assertRaises(Hold):
                m.station(NS(points=[point]), "xysg", point.sid)

    def test_menu_identity_and_cost(self):
        good = ["花园·模拟节点", "花园模拟节点", "传 送", "地图"]
        m.free_panel(*good)
        for i, bad in ((1, "园模拟节点"), (1, "花园·模拟节点甲"), (1, "花园的模拟节点"), (1, ""),
                       (2, "确认传送"), (2, "传送1"), (2, "确定"), (3, ""), (3, "付费"), (3, "￥10"),
                       (3, "5 元"), (3, "未解锁"), (3, "复活"), (3, "确认消费"), (3, "战斗中")):
            edited = good[:]
            edited[i] = bad
            with self.subTest(case=i, bad=bad), self.assertRaises(Hold):
                m.free_panel(*edited)

    def test_action_shapes(self):
        valid = [
            ("open_map", "key", dict(key="m", duration=.065)),
            ("open_cards", "key", dict(key="g", duration=.065)),
            ("exit_map", "key", dict(key="esc", duration=.065)),
            ("exit_cards", "key", dict(key="esc", duration=.065)),
            ("pan", "drag", dict(x1=.2, y1=.3, x2=.6, y2=.5, duration=.48)),
            ("select", "click", dict(x=.5, y=.5)),
            ("transfer", "click", dict(x=.87, y=.92))]
        for label, op, args in valid:
            evidence = proof(label)
            self.assertEqual(m.validate(evidence, op, args, 11.), label)
            for edited in (dict(session=True), dict(window=[8, 800, 0]), dict(source=[23, float("nan")]),
                           dict(stamp=8.999), dict(stamp=12), dict(view=[]), dict(view=[2**128, 1]),
                           dict(session=0), dict(intent="any"), dict(noise=False)):
                with self.subTest(intent=label, field=tuple(edited)), self.assertRaises(Hold):
                    m.validate(dict(evidence, **edited), op, args, 11.)
            with self.assertRaises(Hold):
                m.validate(evidence, op, dict(args, extra=1), 10.)
        for i, args in ((0, dict(key="w")), (1, dict(duration=.01)), (2, dict(key="g")),
                        (4, dict(x1=.75)), (4, dict(x1=.1, y2=.89, y1=.09)),
                        (5, dict(x=640)), (5, dict(y=1.)), (6, dict(x=.69)), (6, dict(y=float("inf")))):
            label, op, good = valid[i]
            with self.assertRaises(Hold):
                m.validate(proof(label), op, dict(good, **args), 10.)

    def test_server_rechecks_new_frame_and_rejects_partial_panels(self):
        frame = screen(True)
        evidence = proof("transfer", frame)
        labels = [box("冒险地图"), box("花园模拟节点", 688, 25), box("传送", 695, 412)]
        m.check_screen(evidence, frame, labels)
        for bad in (labels[1:], labels[:-1], labels+[box("消耗")], labels+[labels[-1]],
                    [labels[0], box("花园模拟节点", 530, 25), labels[-1]]):
            with self.assertRaises(Hold):
                m.check_screen(evidence, frame, bad)
        with self.assertRaises(Hold):
            m.check_screen(proof("select", frame), frame, labels)
        with self.assertRaises(Hold):
            m.check_screen(evidence, screen(), labels)
        with self.assertRaises(Hold):
            m.check_screen(evidence, frame[:300], labels)
        with self.assertRaises(Hold):
            m.same_view(dict(evidence, view=[2**128-1, 1]), frame)
        with self.assertRaises(Hold):
            m.check_screen(proof("exit_cards"), screen(), [box("设置")])
        m.check_screen(proof("exit_cards"), screen(), [box("切换星结卡")])

    def test_pan_search_requires_prior_zoom_and_rechecks_motion(self):
        frame = screen()
        center = (2000., 2000.)
        with patch.object(m.teleport, "register", return_value=(1., center, .64)) as match:
            got = m.Placement.resolve(frame, None, center, scale=1.)
            self.assertEqual(match.call_args.args[-1], (1.,))
            self.assertEqual(got.center, center)
            for other in (0., .9, float("nan"), float("inf")):
                with self.assertRaises(Hold):
                    m.Placement.resolve(frame, None, center, scale=other)
            with self.assertRaises(Hold):
                m.Placement.resolve(frame, None, center, got, scale=.8)

    def test_only_two_agreeing_map_matches(self):
        frame = screen()
        center = (2000., 2000.)
        a = m.Placement(1., center, .6)
        with patch.object(m.teleport, "register", return_value=(1., center, .6)):
            self.assertEqual(m.Placement.resolve(frame, None, center, a), a)
        for result in (None, (.9, center, .7), (1., (2007., 2000.), .6),
                       (1., center, .519), (1., center, float("nan"))):
            with patch.object(m.teleport, "register", return_value=result), self.assertRaises(Hold):
                m.Placement.resolve(frame, None, center, a)
        selected = a.action(frame, station(x=2000., y=2000.))
        self.assertEqual(selected, ("select", dict(x=.5, y=.5), None))
        kind, args, approx = a.action(frame, station(x=4000., y=2000.))
        self.assertEqual(kind, "pan")
        self.assertGreater(approx[0], 2000.)
        m.validate(proof(kind), "drag", args, 10.)

    def test_generation_distance_and_clock(self):
        before = Capture(1, 9.1, 9., "xysg", (50., 180.), .5, True, False)
        after = replace(before, generation=2, xy=(104., 180.), frame=12., received=12.1)
        check = lambda a, b: m.arrived(a, b, 10., 12.2, station(), .5)
        self.assertEqual(check(before, after), 2.)
        for bad in (dict(generation=1), dict(generation=True), dict(valid=False), dict(frame=10.),
                    dict(region="fls"), dict(scale=.4), dict(xy=(131., 180.)), dict(xy=before.xy),
                    dict(frame=11.), dict(received=12.3), dict(xy=(float("nan"), 180.))):
            with self.assertRaises(Hold):
                check(before, replace(after, **bad))
        with self.assertRaises(Hold):
            check(replace(before, xy=(51., 180.)), after)
