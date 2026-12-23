from contextlib import ExitStack, nullcontext
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.kibo.camera import check_card_selection
from src.kibo.patrol_mesh.apc_flight import Hold
from src.kibo.capture_cards import Card
if __package__:
    from .card_fixtures import inventory
else:
    from card_fixtures import inventory
from src.kibo.card_menu import MenuRead, expanded_row, expected_rows, inspect_menu, row_read, small_digit, stable_menu


def box(east, south, text, score=1., scale=1):
    return [[(east+dx)*scale, (south+dy)*scale] for dx,dy in ((-3,-6),(3,-6),(3,6),(-3,6))], (text, score)


def distinct(*readings):
    return [replace(item, fingerprint=bytes([index])*16) for index, item in enumerate(readings, 1)]


class MenuTests(TestCase):
    def test_expanded_row_requires_consistent_spacing_and_unique_highlight(self):
        for selected in range(1, 6):
            rows = expected_rows(selected)
            frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
            self.assertIsNone(expanded_row(frame, rows))
            top = rows[selected-1]
            frame[top-30:top+30, (100, 165)] = 255
            self.assertEqual(expanded_row(frame, rows), selected)
            self.assertIsNone(expanded_row(frame, expected_rows(3 if selected != 3 else 2)))
            other = rows[selected % 5]
            frame[other-30:other+30, (100, 165)] = 255
            self.assertIsNone(expanded_row(frame, rows))

    def test_menu_agreement_rejects_fluctuation(self):
        first = MenuRead((True,)*5, (15, 28, 4, None, None), 1, expected_rows(1))
        frames = distinct(first, first, first)
        self.assertEqual(stable_menu(frames), frames[0])
        self.assertIsNone(stable_menu([frames[0]]*3))
        self.assertIsNone(stable_menu([first]*3))
        self.assertIsNone(stable_menu([first]*2))
        for fields in (dict(counts=(10, 28, 4, None, None)), dict(selected=2), dict(selected=True),
                       dict(rows=expected_rows(3)), dict(slots=(False,)*5)):
            self.assertIsNone(stable_menu(distinct(first, replace(first, **fields), first)))

    def test_slot_is_never_inventory(self):
        key = box(23, 80, "3")
        self.assertEqual(row_read([key], 1, 3), (True, None))
        for value in ("3?", "-1", "０", "5.2", "", "000", "100000"):
            self.assertEqual(row_read([key, box(104, 115, value)], 1, 3), (True, None))
        self.assertEqual(row_read([key, box(104, 115, "12", .75)], 1, 3), (True, None))
        self.assertEqual(row_read([key, box(104, 115, "12"), box(110, 115, "9")], 1, 3), (True, None))

    def test_shape_and_marker(self):
        recognize = Mock(return_value=[[box(30, 30, "骑乘轮盘")]])
        for shape in ((640, 640, 3), (720, 1280, 3), (1080, 1920, 4)):
            with self.assertRaises(ValueError):
                inspect_menu(np.zeros(shape, np.uint8), recognize)

    def test_incomplete_and_conflicting_evidence(self):
        def recognize(image, *, cls, det=True):
            if not det:
                return [[("", 0.)]*12]
            if image.shape[0] == 1080:
                return [[box(10, 15, "切换星结卡")]]
            scale = image.shape[0]//163
            index = int(image[0, 0, 0])
            return [[box(23, 80, str(index), scale=scale),
                     box(105, 116, str(20 if index != 2 else scale), scale=scale)]]

        image = np.zeros((1080, 1920, 3), np.uint8)
        for index, top in enumerate((333, 473, 585, 697), 1):
            image[top-80:top-70] = index
        result = inspect_menu(image, recognize)
        self.assertEqual(result.counts, (20, None, 20, 20, None))
        self.assertIn("禁止投掷", result.summary())

    def test_small_digit_requires_consensus(self):
        patch = np.zeros((24, 56, 3), np.uint8)
        votes = [("7", .99)]*10
        self.assertEqual(small_digit(patch, Mock(return_value=[votes])), 7)
        self.assertIsNone(small_digit(patch, Mock(return_value=[votes+[("1", .99)]])))
        self.assertIsNone(small_digit(patch, Mock(return_value=[votes[:7]])))


class CardProbeTests(TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(TemporaryDirectory()))
        (self.root/"configs").mkdir()
        self.settings = self.root/"configs"/"AIControlTask.json"
        self.settings.write_text(json.dumps({"我已了解键鼠模拟的封号风险": True, "允许操作氪金内容": False}))
        self.info = dict(hwnd=0, allow_paid=False, supports_ttl=True)
        self.screen = "world"
        self.keys = []
        self.channel = Mock(directory=self.root)
        self.channel.state.return_value = dict(ok=True, heading=20., m_per_px=.25, x=20., y=30., region="fls")
        self.channel.ocr.side_effect = self.ocr
        self.channel.key.side_effect = self.key
        wheel = inventory((Card("甲", "standard", 1, 10), Card("乙", "standard", 2, 20),
                           Card("丙", "standard", 3, 3), Card("金", "gold", 4, 0),
                           Card("彩", "rainbow", 5, 0)), "甲")
        self.first = MenuRead((True,)*5, (10, 20, 3, 0, 0), 1, expected_rows(1), wheel=wheel,
                              identities=("甲", "乙", "丙", "金", "彩"), verified_counts=(True,)*5)
        self.second = replace(self.first, selected=2, rows=expected_rows(2), wheel=inventory(wheel.cards, "乙"))
        frame = np.zeros((1080, 1920, 3), np.uint8)
        frames = Mock(read=Mock(side_effect=lambda: (frame, 0., __import__("time").monotonic(), .01)))
        for path, value in (("tools.kibo_ctl.session_info", self.info), ("tools.kibo_ctl.Client", self.channel),
                            ("ok.child_session.client.AgentClient", Mock()),
                            ("ok.child_session.win_api.child_session_id", 3),
                            ("ok.child_session.win_api.current_session_id", 1),
                            ("onnxocr.onnx_paddleocr.ONNXPaddleOcr", Mock()),
                            ("src.kibo.ai_control.lock", nullcontext()),
                            ("src.kibo.patrol_mesh.apc_observer.BoundFrames", frames),
                            ("src.kibo.map_service._child_project_dir", str(self.root))):
            stack.enter_context(patch(path, return_value=value))
        stack.enter_context(patch("time.sleep"))
        self.inspect = stack.enter_context(patch("src.kibo.card_menu.inspect_menu"))

    def ocr(self, **kwargs):
        return dict(ok=True, boxes=[dict(text={"world": "开启骑乘轮盘 星结", "menu": "切换星结卡",
                                               "paid": "购买 确认使用"}[self.screen])])

    def key(self, key, duration, *, front):
        self.assertFalse(front)
        self.keys.append(key)
        self.screen = "world" if key == "esc" else "menu"
        return dict(ok=True, msg="完成")

    def test_roundtrip(self):
        self.inspect.side_effect = distinct(*([self.first]*3+[self.second]*3+[self.first]*3))
        with patch("src.kibo.card_menu.expanded_row", side_effect=[1, 2]):
            result = check_card_selection(self.root, switch=True)
        self.assertTrue(result["world"] and result["switched"] and result["restored"])
        self.assertEqual(self.keys, ["g", "2", "1", "esc"])

    def toggle(self, key, duration, *, front):
        self.assertEqual(key, "g")
        self.assertFalse(front)
        self.keys.append(key)
        self.screen = "world" if self.screen == "menu" else "menu"
        return dict(ok=True, msg="完成")

    def test_sample_writes_three_frames_and_only_toggles_g(self):
        self.channel.key.side_effect = self.toggle
        self.channel.ocr.side_effect = lambda **kw: dict(ok=True, boxes=[
            dict(text="切换星结卡"), dict(text="退出星结模式")]) if self.screen == "menu" else self.ocr()
        self.channel.mouse.return_value = dict(ok=True, msg="完成")
        self.inspect.side_effect = distinct(*[replace(self.first, diagnostic=True)]*3)
        result = check_card_selection(self.root, sample_view=-1)
        self.assertEqual(self.keys, ["g", "g"])
        self.assertEqual([c.args for c in self.channel.mouse.call_args_list], [(0, -120), (0, 120)])
        self.assertTrue(result["world"])
        self.assertFalse(result["switched"] or result["confirmed"])
        self.assertEqual(len(list((self.root/"user_data"/"card_samples").glob("*/*.png"))), 3)

    def test_menu_exit_hint_never_covers_a_second_exit_control(self):
        self.channel.key.side_effect = self.toggle
        self.channel.ocr.side_effect = lambda **kw: dict(ok=True, boxes=[
            dict(text="切换星结卡"), dict(text="退出星结模式"), dict(text="退出")]) if self.screen == "menu" else self.ocr()
        with self.assertRaises(ValueError):
            check_card_selection(self.root, sample_view=0)
        self.assertEqual(self.keys, ["g"])
        self.assertFalse((self.root/"user_data").exists())

    def test_sample_never_combines_with_switch_or_unknown_pitch(self):
        for options in (dict(sample_view=0, switch=True), dict(sample_view=True), dict(sample_view=2)):
            with self.assertRaises(ValueError):
                check_card_selection(self.root, **options)
        self.assertFalse(self.keys)
        self.channel.mouse.assert_not_called()

    def test_sample_receipt_loss_does_not_toggle_again(self):
        def lost(*args, **kwargs):
            self.toggle(*args, **kwargs)
            return {}
        self.channel.key.side_effect = lost
        with self.assertRaisesRegex(ValueError, "按键结果不明确"):
            check_card_selection(self.root, sample_view=0)
        self.assertEqual(self.keys, ["g"])
        self.assertFalse((self.root/"user_data").exists())

    def test_sample_stops_on_transient_payment_even_if_menu_returns(self):
        self.channel.key.side_effect = self.toggle
        pages = iter(["world"]*3 + ["menu", "paid", "menu", "menu", "world"])
        def transient(**kw):
            self.screen = next(pages)
            return self.ocr()
        self.channel.ocr.side_effect = transient
        with self.assertRaises(ValueError):
            check_card_selection(self.root, sample_view=0)
        self.assertEqual(self.keys, ["g"])

    def test_sensitive_overlay_blocks_sample_and_pitch(self):
        for word in ("购买", "更新游戏", "验证码", "确认", "登录"):
            self.channel.ocr.side_effect = None
            self.channel.ocr.return_value = dict(ok=True, boxes=[dict(text="开启骑乘轮盘 星结"+word)])
            with self.assertRaises(ValueError):
                check_card_selection(self.root, sample_view=1)
        self.assertFalse(self.keys)
        self.channel.mouse.assert_not_called()

    def test_missing_identity_does_not_switch(self):
        self.inspect.side_effect = distinct(*[replace(self.first, wheel=None)]*3)
        result = check_card_selection(self.root, switch=True)
        self.assertTrue(result["confirmed"])
        self.assertFalse(result["switched"])
        self.assertEqual(self.keys, ["g", "esc"])

    def test_excluded_or_inconsistent_cards_never_grant_switch(self):
        allowed = replace(self.first, excluded_rows=(False, False, False, False, True))
        for mask in ((True, False, False, False, True), (False, True, False, False, True),
                     (False,)*4, (0, 0, 0, 0, 1), None):
            blocked = replace(allowed, excluded_rows=mask)
            with self.subTest(mask=mask):
                self.assertIsNone(stable_menu(distinct(allowed, blocked, allowed)))
                self.assertFalse(blocked.can_probe(1))

    def test_unconfirmed_switch_does_not_force_first_card(self):
        self.inspect.side_effect = distinct(*[self.first]*6)
        with patch("src.kibo.card_menu.expanded_row", return_value=1):
            result = check_card_selection(self.root, switch=True)
        self.assertFalse(result["restored"])
        self.assertEqual(self.keys, ["g", "2", "esc"])

    def test_uncertain_open_receipt_only_closes_proven_menu(self):
        def uncertain(key, duration, *, front):
            response = self.key(key, duration, front=front)
            return {} if key == "g" else response

        self.channel.key.side_effect = uncertain
        with self.assertRaisesRegex(ValueError, "按键结果不明确"):
            check_card_selection(self.root)
        self.assertEqual(self.keys, ["g", "esc"])

    def test_unknown_selection_only_exits(self):
        self.inspect.return_value = replace(self.first, selected=None)
        result = check_card_selection(self.root, switch=True)
        self.assertFalse(result["confirmed"])
        self.assertEqual(self.keys, ["g", "esc"])

    def test_registration_path_mismatch_stops_before_client(self):
        self.inspect.return_value = self.first
        with patch("src.kibo.map_service._child_project_dir", return_value=str(self.root / "other")):
            with self.assertRaisesRegex(Hold, "原生代理登记路径不匹配"):
                check_card_selection(self.root, switch=True)
        self.assertEqual(self.keys, [])

    def test_guards_reject_before_input(self):
        for reason in ("paid", "settings", "changed"):
            if reason == "paid":
                self.screen = "paid"
            elif reason == "settings":
                self.screen = "world"
                self.settings.write_text("{}")
            else:
                self.info["allow_paid"] = True
            with self.assertRaises(ValueError):
                check_card_selection(self.root, switch=True)
            self.assertFalse(self.keys)
