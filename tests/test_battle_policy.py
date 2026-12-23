"""战斗策略参数：默认值能用，乱填会被挡下并说清楚能填什么。"""
import json
from dataclasses import FrozenInstanceError, asdict, fields
from unittest import TestCase, main

from src.kibo.battle import policy as po


class PolicyTests(TestCase):
    def test_default_is_the_careful_preset(self):
        self.assertEqual(po.Policy(), po.preset("稳妥"))
        self.assertTrue(po.Policy().counter and po.Policy().dodge)

    def test_bold_preset_holds_on_longer(self):
        safe, bold = po.preset("稳妥"), po.preset("进取")
        self.assertLess(bold.retreat_hp, safe.retreat_hp)
        self.assertLess(bold.swap_hp, safe.swap_hp)
        self.assertGreaterEqual(bold.stop_downs, safe.stop_downs)
        with self.assertRaisesRegex(ValueError, "稳妥.*进取"):
            po.preset("拼命")

    def test_an_ai_can_change_some_of_it(self):
        got = po.change({"target": "血少的", "retreat_hp": 30, "ultimate": "不放", "swap_every_s": 10}, po.preset("进取"))
        self.assertEqual((got.target, got.retreat_hp, got.ultimate, got.swap_every_s), ("血少的", 30, "不放", 10))
        self.assertEqual(got.swap_hp, po.preset("进取").swap_hp, "没提到的保持原样")
        self.assertEqual(po.change({}), po.Policy())

    def test_every_mistake_is_reported_at_once_with_what_is_allowed(self):
        with self.assertRaises(ValueError) as caught:
            po.change({"target": "随便", "retreat_hp": 120, "counter": "是", "stop_downs": True, "飞": 1})
        text = str(caught.exception)
        for part in ("先打谁", "血少的", "撤退线", "0 到 90", "反制", "是或否", "倒下几个", "没有「飞」"):
            self.assertIn(part, text)

    def test_wrong_kinds_are_refused(self):
        for bad in ({"retreat_hp": "25"}, {"retreat_hp": None}, {"retreat_hp": float("nan")}, {"dodge": 1}, {"stop_downs": 1.5},
                    {"lag_ms": -1}, {"target": ["当前"]}):
            with self.subTest(bad), self.assertRaises(ValueError):
                po.change(bad)
        with self.assertRaises(ValueError):
            po.Policy(retreat_hp=500)
        with self.assertRaises(ValueError):
            po.change([])

    def test_cannot_be_changed_in_place(self):
        with self.assertRaises(FrozenInstanceError):
            po.Policy().retreat_hp = 1

    def test_description_covers_everything_and_is_plain_json(self):
        rows = po.describe()
        self.assertEqual({r["name"] for r in rows}, {f.name for f in fields(po.Policy)})
        self.assertEqual(json.loads(json.dumps(rows, ensure_ascii=False)), rows)
        self.assertEqual({r["name"]: r["default"] for r in rows}, asdict(po.Policy()))
        for r in rows:
            self.assertRegex(r["label"], "[一-龥]")
            self.assertTrue(r["allowed"])


if __name__ == "__main__":
    main()
