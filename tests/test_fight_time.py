"""只使用手写的假记录。"""
import io
import json
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from tools import fight_time as ft


def lines(*rows):
    return [json.dumps(row).encode() for row in rows]


class FightTimeTests(unittest.TestCase):
    def split(self, fight):
        parts, why = fight.split()
        self.assertEqual(fight.stop - fight.start, parts.total())
        self.assertEqual(parts["tail"], why.total())
        return parts, why

    def test_new_rows_are_anonymous_and_keep_the_whole_fight(self):
        fights, bad = ft.read_run(lines(
            dict(t=1, say="外层记录"),
            dict(t=3, fight=23, fight_trace=1),
            dict(t=4.002, fight=23, press="attack", down_t=1., source="companion", idle=True, distance_m=13.1),
            dict(t=5, fight=23, fell=1),
            dict(t=5, fight=23, tail_reason="combat"),
            dict(t=6, fight=23, press="command_kibo"),
            dict(t=7, fight=23, fell=2),
            dict(t=7.5, fight=23, press="attack", source="defense", distance_m=12),
            dict(t=7.2, fight=23, tail_reason="sweep"),  # 镜头转完才写
            dict(t=8.125, fight=23, tail_reason="probe"),
            dict(t=9, fight=23, end="won", kills=2),
            dict(t=12, fight=23, away=True),
        ))
        self.assertEqual(0, bad)
        f, = fights
        self.assertTrue(f.complete)
        self.assertEqual({"defense": 1, "companion": 1}, f.clicks)
        self.assertEqual({"companion": 1}, f.far)
        self.assertEqual(2, f.measured)
        self.assertEqual((1, 1, 0), (f.idle, f.commands, f.inferred))
        parts, why = self.split(f)
        self.assertEqual(dict(before=1000, first=1000, between=2000, tail=2000), parts)
        self.assertEqual(dict(combat=200, sweep=925, probe=875), why)

    def test_legacy_inference_is_scoped_to_a_pending_click_in_one_fight(self):
        rows = lines(
            dict(t=0, look={"phase": "fight"}),
            dict(t=1, fight=1, want="attack", why="让自己的奇波去打它"),
            dict(t=1.01, fight=1, press="pet"),
            dict(t=1.1, fight=1, press="attack"),
            dict(t=1.2, fight=1, want="attack", why="没有别的可放"),
            dict(t=1.3, fight=1, press="attack"),
            dict(t=1.4, fight=1, want="attack", why="让自己的奇波去打它"),
            dict(t=1.5, fight=1, want="dodge"),
            dict(t=1.6, fight=1, press="attack"),
            dict(t=2, fight=1, fell=1),
            dict(t=3, fight=1, end="won", kills=1),
            dict(t=4, look={"phase": "guard"}),
            dict(t=5, fight=2, want="attack"),
            dict(t=5.2, fight=2, press="attack"),
            dict(t=6, fight=2, press="heavy_attack"),
        )
        (a, b), bad = ft.read_run(rows)
        self.assertEqual(0, bad)
        self.assertEqual((2, 1, 1), (a.inferred, b.inferred, b.heavy))
        self.assertEqual(dict(normal=1, companion=1, unknown=1), a.clicks)
        self.assertEqual(dict(defense=1), b.clicks)
        self.assertEqual(dict(unknown=1000), self.split(a)[1])
        self.assertEqual(dict(before=200, no_kill=800), self.split(b)[0])
        self.assertFalse(b.complete)

    def test_rollback_partial_batch_and_final_count(self):
        (f,), _ = ft.read_run(lines(
            dict(t=0, fight_trace=1), dict(t=1, fell=2), dict(t=2, fell=3),
            dict(t=2.5, tail_reason="loot"), dict(t=3, fell=1), dict(t=4, fell=2),
            dict(t=5, end="won", kills=1),
        ))
        parts, why = self.split(f)
        self.assertEqual(1, f.kills)
        self.assertEqual(dict(without_click=1000, between=0, tail=4000), parts)
        self.assertEqual(dict(unknown=1500, loot=2500), why)

    def test_cancel_and_missing_rows_do_not_transfer_the_previous_source(self):
        for key in ("late", "cancel", "refused"):
            (f,), _ = ft.read_run(lines(
                dict(t=0, want="attack", why="让自己的奇波去打它"),
                {"t": 1, key: "attack"}, dict(t=2, press="attack"),
                dict(t=3, want="attack", action_id=4, source="defense"),
                dict(t=4, press="attack", action_id=5),
            ))
            self.assertEqual(dict(unknown=2), f.clicks)
            self.assertEqual(dict(before=2000, no_kill=2000), self.split(f)[0])

    def test_incomplete_standalone_without_a_click(self):
        (f,), _ = ft.read_run(lines(dict(t=0, fight_trace=1), dict(t=.27, hp=[])))
        self.assertFalse(f.complete)
        self.assertEqual(dict(empty=270), self.split(f)[0])

    def test_no_kills_no_clicks_early_kill_unknown_time_and_broken_lines(self):
        fights, bad = ft.read_run(lines(
            dict(t=0, fight=1, hp=[]), dict(t=2, fight=1, end="none", kills=0),
            dict(t=3, fight=2, hp=[]), dict(t=3.5, fight=2, fell=1),
            dict(t=4, fight=2, press="attack"), dict(t=5, fight=2, trace_stop=True),
            dict(t=7, fight=3, hp=[]), dict(t=9, fight=3, end="won", kills=2),
            dict(t=10, fight=4, press="attack"), dict(t=12, fight=4, fell=1),
            dict(t=13, fight=4, fell=0), dict(t=14, fight=4, end="miss", kills=0),
            dict(t=float("nan"), fight=5), [], dict(t=7, fight=[]),
        ) + [b'{"half":', b"\xff"])
        self.assertEqual(5, bad)
        self.assertEqual([dict(empty=2000), dict(without_click=500, between=0, tail=1500),
                          dict(undated=2000), dict(before=0, no_kill=4000)],
                         [self.split(f)[0] for f in fights])
        self.assertFalse(fights[1].complete)

    def test_no_untrusted_text_or_paths_even_on_errors(self):
        out = io.StringIO()
        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "private-player"
            folder.mkdir()
            file = folder / "log.jsonl"
            file.write_bytes(b"\n".join(lines(
                dict(t=0, fight=987654, uid=987654, name="private-player"),
                dict(t=1, fight=987654, press="attack", source="private-player"),
                dict(t=2, fight=987654, fell=1, tail_reason="private-player"),
                dict(t=4, fight=987654, end="private-player", kills=1),
            )))
            with redirect_stdout(out):
                self.assertEqual(1, ft.main([folder, file, folder / "missing"]))
        printed = out.getvalue()
        for secret in ("987654", "private-player", tmp, "missing"):
            self.assertNotIn(secret, printed)
        for metric in ("来源未知=1", "末杀后合计秒=2.000", "未记录或不明=2.000", "分段合计秒=4.000"):
            self.assertEqual(2, printed.count(metric))
        self.assertIn("无法读取记录", printed)
