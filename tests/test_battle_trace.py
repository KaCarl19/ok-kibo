"""第一包只加记录。假钟、假手、假画面，不碰玩家数据。"""
import unittest
from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

from src.kibo.battle import play
from src.kibo.battle.controller import Intent
from tests.test_battle_play import Desk, Eyes, Watch, foe


def make(trace=True, *, scene=lambda t: ({}, True), seed=1, **kw):
    rows = []
    diary = SimpleNamespace(row=lambda **row: rows.append(row), folder=None, clip=lambda *args: None,
                            picture=lambda *args: None, close=lambda: None)
    port = Desk(scene)
    with patch.object(play, "TRACE_FIGHT", trace):
        one = play.Play(port, *play.careful(), reader=Eyes(), lookout=Watch(), diary=diary,
                        seed=seed, minutes=.25, **kw)
    port.ui_at = port.t
    return one, port, rows


def events(rows, key):
    return [row for row in rows if key in row]


class TraceTests(unittest.TestCase):
    def check_pairs(self, rows):
        ids = [row["action_id"] for row in events(rows, "want")]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))
        ends = [row["action_id"] for row in rows if any(k in row for k in ("cancel", "refused", "late", "press"))
                and row.get("press") != "pet"]
        self.assertEqual(Counter(ids), Counter(ends))

    def test_companion_is_bound_to_accepted_order_not_recent_pet_or_reason(self):
        one, port, rows = make(pet=True)
        one.foes = (foe(locked=True),)
        one.near = True
        self.assertTrue(one._goad(port.t, False))
        one.pet = False
        port.t += .09
        one.fingers.tick()
        click, = events(rows, "press")
        self.assertEqual(("attack", "companion", True, True, True, "bar"),
                         tuple(click[k] for k in ("press", "source", "pet", "near", "locked", "distance_by")))
        self.assertIsInstance(click["distance_m"], float)
        self.assertEqual((0., .091), (click["shot_t"], click["down_t"]))
        port.t += 2.
        port.ui_at = port.t
        one.fingers.tick()
        one.pet = None
        one.fingers.take(Intent("attack", "让自己的奇波去打它"), port.t)
        one._goad(port.t, False)  # 已排了普通左键，不会另排一道命令
        port.t += .09
        one.fingers.tick()
        click = events(rows, "press")[-1]
        self.assertEqual("normal", click["source"])
        self.assertIsNone(click["pet"])
        self.check_pairs(rows)

    def test_roused_and_idle_are_still_clicks(self):
        one, port, rows = make(roused=True)
        one.brain.pressed = lambda intent, now: False
        one.fingers.take(Intent("attack", "随便什么字"), port.t)
        port.t += .09
        one.fingers.tick()
        click, = events(rows, "press")
        self.assertEqual(("defense", True, None), (click["source"], click["idle"], click["distance_m"]))
        self.assertEqual(0, one.fingers.count)
        self.check_pairs(rows)

    def test_cancellation_preemption_lock_late_and_refusal(self):
        one, port, rows = make()
        f = one.fingers
        for cancel in (f.hush, f.drop, f.halt, lambda: f.take(Intent("wait", ""), port.t),
                       lambda: one._lock(port.t, "再锁一次"),
                       lambda: f.take(Intent("dodge", "", hit=port.t + .1), port.t)):
            f.take(Intent("attack", ""), port.t)
            cancel()
            f.drop()
        self.assertEqual(6, sum(r["cancel"] == "attack" for r in events(rows, "cancel")))
        f.take(Intent("attack", "", until=port.t - .01), port.t)
        f.tick()
        port.wary = lambda t: True
        f.take(Intent("attack", ""), port.t)
        port.t += .1
        f.tick()
        self.assertEqual((1, 1, 0), tuple(len(events(rows, k)) for k in ("refused", "late", "press")))
        self.check_pairs(rows)

    def test_report_only_on_change_and_only_after_a_kill(self):
        one, port, rows = make()
        one._trace.tail("sweep")
        self.assertFalse(events(rows, "tail_reason"))
        one.tally.kills = 2
        one.foreign = 1
        one._trace.tail("sweep")
        one._trace.tail("sweep")
        one._trace.tail("probe")
        tail = events(rows, "tail_reason")
        self.assertEqual(["sweep", "probe"], [r["tail_reason"] for r in tail])
        self.assertEqual((2, 1), (tail[-1]["counted"], tail[-1]["foreign"]))

    def test_search_uses_the_existing_answer_then_releases_on_frame_loss(self):
        one, port, rows = make(count=2, exact=True)
        one.tally.kills, one.seen_t, one.fell_at, one.turn_at = 1, port.t, port.t, port.t + 1.
        with patch.object(one, "_on_us", return_value="自己还在掉血") as check:
            one._search(port.t, True)
            one._trace.report()
            check.assert_called_once_with(port.t)
        one.fingers.take(Intent("attack", ""), port.t)
        port.t += .09
        one.fingers.tick()
        self.assertIn("attack", port.held)
        one.fingers.take(Intent("attack", ""), port.t)
        port.t += play.STALE
        one._dark(None)
        self.assertFalse(port.held)
        one.release()
        self.assertEqual(["bitten", "blind"], [r["tail_reason"] for r in events(rows, "tail_reason")])
        self.assertEqual(1, len(events(rows, "trace_stop")))
        self.check_pairs(rows)

    def test_same_actions_times_and_frame_requests_for_200_fights(self):
        def run(seed, trace):
            def scene(t):
                bars = (foe(hp=max(0., 100 - 12 * (t - 2)), locked=bool(seed % 2)),) if t < 9 else ()
                return dict(foes=bars, in_battle=t < 13), True

            one, port, rows = make(trace, scene=scene, seed=seed, count=1, exact=True, pet=seed % 3 == 1)
            if seed % 5 == 1:
                port.stop_at = 2.85
            elif seed % 5 == 2:
                port.dark_from = 4.12
            elif seed % 5 == 3:
                one.lookout.says = lambda t: play.MAYBE if 3. < t < 4. else play.NONE
            calls = []
            shot = port.shot

            def record(after, wait):
                calls.append((after, wait))
                return shot(after, wait)

            port.shot = record
            end = one.run()
            self.assertFalse(port.held)
            if trace:
                self.check_pairs(rows)
                self.assertEqual(1, len(events(rows, "fight_trace")))
            else:
                self.assertFalse(any("action_id" in row or "tail_reason" in row or "fight_trace" in row for row in rows))
            return (end, port.sent, port.turned, calls, port.t), rows

        clicks = tails = 0
        for seed in range(200):
            old, _ = run(seed, False)
            new, rows = run(seed, True)
            self.assertEqual(old, new, seed)
            clicks += sum(r["press"] == "attack" for r in events(rows, "press"))
            tails += len(events(rows, "tail_reason"))
        self.assertGreater(clicks, 0)
        self.assertGreater(tails, 0)
