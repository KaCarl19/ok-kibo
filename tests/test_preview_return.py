"""预览开图失败后，只有新的独立关图核验可用。所有设备、画面和命令均为测试替身。"""
import time
import unittest
from types import SimpleNamespace as Box
from unittest.mock import patch

import numpy as np
from src.kibo import ai_control, mesh_station as station

if __package__:
    from . import test_pan_preview as pan
else:
    import test_pan_preview as pan


def label(name, x, y, width, height, score=.99):
    return Box(name=name, x=x, y=y, width=width, height=height, confidence=score)


def title(scale=1, prefix=False):
    boxes = [label("冒险地图", 48, 12, 100, 24), label("世界地图", 1100, 655, 98, 24)]
    if prefix:
        boxes.insert(0, label("例", 24, 12, 20, 24))
    for b in boxes:
        for key in ("x", "y", "width", "height"):
            setattr(b, key, round(getattr(b, key)*scale))
    return boxes


def map_frame(height=720):
    frame = pan.plain(height)
    yy, xx = np.indices((height//10, height//3))
    frame[:height//10, :height//3] = np.where((xx+yy)%5 < 3, 205, 100)[:, :, None]
    return frame


def supplemental(image):
    h, w = image.shape[:2]
    if h > 200:
        return title(w/1280)
    return [label("冒险地图" if w > 300 and w/h > 4 else "世界地图", 5, 4, 80, 18)]


def rejected():
    return dict(id=194, ok=False, guard_phase="post_review", msg="冒险地图标题不完整",
                preview_review_v1=True)


class ReturnEvidence(unittest.TestCase):
    def test_full_signature_remains_strict_at_both_scales(self):
        for height in (720, 1080, 1440):
            image = map_frame(height)
            row = title(height/720, True)
            with self.assertRaisesRegex(station.Hold, "冒险地图标题不完整"):
                station.map_page_signature(image, row)
            prior = station.return_observation(image, row, supplemental)
            with self.assertRaises(station.Hold):
                station.return_observation(image, row, supplemental, prior)
            image[-1, -1] = 44
            for cleaned in (False, True):
                station.return_observation(image, title(height/720, not cleaned), supplemental, prior)
            image[round(20*height/720), round(30*height/720)] = 33
            with self.assertRaises(station.Hold):
                station.return_observation(image, row, supplemental, prior)

    def test_only_precise_title_error_and_full_home_are_eligible(self):
        image = map_frame()
        for prefix in ("", "确定", "消", "确", "返", "→", "1", "卖出"):
            rows = title(1, True)
            rows[0].name = prefix
            with self.subTest(prefix=prefix), self.assertRaises(station.Hold):
                station.return_observation(image, rows, supplemental)
        for name in ("确认", "选中传送", "详情", "购买", "1层", "对决邀请", "切换星结卡", "重试", "附近有特殊奇波"):
            extra = label(name, 83, 155, 90, 30)
            with self.subTest(name=name), self.assertRaises(station.Hold):
                station.return_observation(image, [*title(1, True), extra], supplemental)
        for i, attribute, val in ((1,"confidence",.9699), (1,"confidence",True), (1,"confidence",float("nan")),
                                  (0,"x",30), (0,"x",1), (0,"y",40), (0,"x",-1), (1,"name","冒险地图·新芽山谷"),
                                  (2,"x",400), (2,"name","世界地"), (1, "width", 420)):
            rows = title(1, True)
            setattr(rows[i], attribute, val)
            with self.subTest(i=i, attr=attribute, value=val), self.assertRaises(station.Hold):
                station.return_observation(image, rows, supplemental)
        with self.assertRaises(station.Hold):
            station.return_observation(image, title(), supplemental)
        for bad in (np.full_like(image, 100), image[:,:-1]):
            with self.assertRaises(station.Hold):
                station.return_observation(bad, title(1,True), supplemental)
        image[92:610, 970:] = 208
        image[647:690, 970:] = 65
        with self.assertRaises(station.Hold):
            station.return_observation(image, title(1,True), supplemental)

    def test_conflicting_scaled_frame_or_corner_never_overrules_other_rows(self):
        image = map_frame()
        for scaled in ([], title(1,True), [*title(.75), label("确定", 280, 200, 55, 20)],
                       [*title(.75), label("支付", 280, 200, 55, 20)]):
            with self.assertRaises(station.Hold):
                station.return_observation(image, title(1,True), lambda img: scaled)
        for failure in (1, 2):
            for attr, value in (("name","其他地图"), ("confidence",.849), ("confidence",True)):
                rows = [title(.75), [label("冒险地图", 5, 4, 80, 18)], [label("世界地图", 5, 4, 80, 18)]]
                setattr(rows[failure][0], attr, value)
                with self.assertRaises(station.Hold):
                    station.return_observation(image, title(1,True), lambda img: rows.pop(0))

    def test_no_other_intent_or_argument_can_use_the_id(self):
        bound = Box(window=(17,1280,720), session=2, source=(72,3.5))
        frame = map_frame()
        proof = station.proof(bound, frame, 20., "exit_map")
        args = dict(key="esc", duration=.065)
        self.assertEqual(station.validate(dict(proof, preview_return_v1=1), "key", args, 21.), "exit_map")
        for invalid in (0, -1, True, False, "1", 1.0, None, 2**128):
            with self.assertRaises(station.Hold):
                station.validate(dict(proof, preview_return_v1=invalid), "key", args, 21.)
        for intent in ("exit_cards", "open_map", "open_cards", "select", "transfer", "pan", "card_hover"):
            with self.assertRaises(station.Hold):
                station.validate(dict(proof, intent=intent, preview_return_v1=2), "key", args, 21.)


class ReturnServer(unittest.TestCase):
    issue = pan.PreviewServer.issue
    moves = pan.PreviewServer.moves

    def setUp(self):
        pan.PreviewServer.setUp(self)
        self.image = map_frame()
        self.ocr = title(1, True)
        self.task.ocr.side_effect = lambda frame, threshold=None: (
            self.ocr if threshold is None else supplemental(frame))
        if self._testMethodName != "test_new_envelope_fresh_pair_then_original_world_review":
            # 其余用例省略等待动画，仍保留原真实的读帧、识字和绑定。
            def post(proof, binding):
                self.task._guard_phase = "post_review"
                frame, _, stamp, _ = binding.read()
                return frame, stamp
            self.task._post_frame = post

    def fail_open(self):
        self.opening = self.issue("open_map")
        self.assertFalse(self.opening["ok"], self.opening)
        self.assertEqual(self.opening["guard_phase"], "post_review")
        self.assertEqual(self.opening["msg"], "冒险地图标题不完整")
        self.assertIs(self.opening.get("preview_review_v1"), True, self.opening)
        self.assertIsNone(self.task._preview_page)
        self.assertIsNone(self.task._preview_grant)
        self.assertEqual(self.agent.frame.call_count, 2)
        self.assertEqual(self.moves(), ["tap"])

    def check_exit(self, prior=None, stamp=None):
        time.sleep(.018)
        proof = station.proof(self.bound, self.image, time.monotonic() if stamp is None else stamp, "exit_map")
        proof["preview_return_v1"] = self.opening["id"] if prior is None else prior
        return pan.guard_data.GuardTest.request(self, child_guard=proof)

    def assert_consumed(self):
        self.assertIsNone(vars(self.task).get("_preview_return"))
        self.assertNotIn("_claimed_return", vars(self.task))
        self.assertFalse(self.check_exit()["ok"])
        self.assertEqual(self.moves(), ["tap"])

    def test_new_envelope_fresh_pair_then_original_world_review(self):
        self.fail_open()
        self.ocr = title()
        result = self.check_exit()
        self.assertTrue(result["ok"], result)
        self.assertIs(result["preview_return_v1"], True)
        self.assertNotIn("preview_review_v1", result)
        self.assertEqual(self.agent.frame.call_count, 6)
        self.assertIsNone(self.task._preview_binding)
        self.assertEqual(self.world.call_count, 3)
        self.assertFalse(self.check_exit()["ok"])
        self.assertEqual(self.moves(), ["tap","tap"])
        self.assertEqual([a["key"] for op,a in self.commands if op=="tap"], ["m","esc"])

    def test_unchanged_glyph_is_accepted_only_for_fresh_exit(self):
        self.fail_open()
        answer = self.check_exit()
        self.assertTrue(answer["ok"], answer)
        self.assertEqual(self.moves(), ["tap","tap"])

    def test_normal_exit_is_never_promoted(self):
        self.fail_open()
        self.ocr = title()
        self.assertFalse(self.issue("exit_map",marker=False)["ok"])
        self.assert_consumed()

    def test_pan_after_failed_open_is_not_allowed(self):
        self.fail_open()
        self.ocr = title()
        self.assertFalse(self.issue("pan")["ok"])
        self.assert_consumed()

    def test_consume_on_wrong_id(self):
        self.fail_open()
        self.assertFalse(self.check_exit(prior=194)["ok"])
        self.assert_consumed()

    def test_expired_clocks_cannot_be_refreshed_by_a_new_proof(self):
        self.fail_open()
        ident, clocks, sample = self.task._preview_return
        self.task._preview_return = ident, tuple(t-601. for t in clocks), sample
        self.assertFalse(self.check_exit()["ok"])
        self.assert_consumed()

    def test_switching_connection_invalidates_even_a_correct_title(self):
        self.fail_open()
        self.task._ai_child.sock = object()
        self.assertFalse(self.check_exit()["ok"])
        self.assert_consumed()

    def test_failed_or_empty_intervening_message_spends_review(self):
        self.fail_open()
        self.inbox.write_bytes(b"")
        self.task.ai_serve()
        self.assert_consumed()

    def test_stale_earlier_proof_rejected(self):
        self.fail_open()
        self.assertFalse(self.check_exit(stamp=self.task._preview_return[1][2])["ok"])
        self.assert_consumed()

    def test_changed_second_frame_is_not_an_exit(self):
        self.fail_open()
        raw = self.agent.frame.side_effect
        def read():
            image = raw()
            if self.agent.frame.call_count == 4:
                image[20,30] = 20
            return image
        self.agent.frame.side_effect = read
        self.assertFalse(self.check_exit()["ok"])
        self.assert_consumed()

    def test_conflict_only_on_second_fresh_frame(self):
        self.fail_open()
        first = self.task.ocr.side_effect
        def second(frame, threshold=None):
            if threshold is None and self.agent.frame.call_count == 4:
                return [*self.ocr, label("购买", 400, 300, 60, 24)]
            return first(frame, threshold)
        self.task.ocr.side_effect = second
        self.assertFalse(self.check_exit()["ok"])
        self.assert_consumed()

    def test_failed_diagnostics_do_not_change_original_error(self):
        self.task.ocr.side_effect = lambda frame,threshold=None: self.ocr if threshold is None else []
        result = self.issue("open_map")
        self.assertFalse(result["ok"])
        self.assertEqual(result["msg"],"冒险地图标题不完整")
        self.assertNotIn("preview_review_v1",result)
        self.assertEqual(self.agent.frame.call_count,2)

    def test_failure_closing_the_reader_cancels_review(self):
        self.agent.close.side_effect = RuntimeError("fake")
        result = self.issue("open_map")
        self.assertNotIn("preview_review_v1",result)
        self.assertIsNone(vars(self.task).get("_preview_return"))

    def test_response_write_failure_cancels_review(self):
        raw = ai_control.write_json
        def broken(path, data):
            if path == self.receipt:
                raise OSError("test")
            return raw(path, data)
        with patch.object(ai_control,"write_json",side_effect=broken), self.assertRaises(FileNotFoundError):
            self.issue("open_map")
        self.assertIsNone(vars(self.task).get("_preview_return"))

    def test_explicit_field_on_nonpreview_is_rejected(self):
        self.ocr = title()
        self.assertFalse(self.check_exit(prior=89)["ok"])
        self.assertEqual(self.moves(),[])


class ReturnClient(unittest.TestCase):
    def setUp(self):
        pan.PreviewClient.setUp(self)
        self.menu.state = "map"
        self.result["preview_return_v1"] = True

    def test_independent_envelope_contains_only_exit(self):
        self.menu.close_menu(failed_preview=rejected())
        self.assertEqual(self.channel.send.call_count,1)
        proof = self.channel.send.call_args.kwargs["child_guard"]
        self.assertEqual(proof["intent"], "exit_map")
        self.assertEqual(proof["preview_return_v1"], 194)
        self.assertNotIn("pan_preview_v1",proof)
        self.assertTrue(self.menu.report["world"])

    def test_original_pending_request_cannot_be_reused(self):
        self.menu.pending = True
        with self.assertRaises(station.Hold):
            self.menu.close_menu(failed_preview=rejected())
        self.channel.send.assert_not_called()

    def test_missing_or_wrong_failure_is_not_authority(self):
        with self.assertRaises(station.Hold):
            self.menu.close_menu(failed_preview=dict(rejected(), preview_review_v1=1))
        with self.assertRaises(station.Hold):
            self.menu.close_menu(failed_preview=rejected())
        self.channel.send.assert_not_called()

    def test_missing_echo_does_not_retry(self):
        self.result.pop("preview_return_v1")
        with self.assertRaises(station.Hold):
            self.menu.close_menu(failed_preview=rejected())
        with self.assertRaises(station.Hold):
            self.menu.close_menu()
        self.assertEqual(self.channel.send.call_count, 1)
