"""旁路实测工具：只读、不锁、不写进那一趟；出错互不影响；跟不上跳画面；省着用处理器。"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from src.kibo.game_data import Grid
from src.kibo.records import BEIJING
from tests.test_channel_state import M, atlas
from tools import shadow_run as R

ROOT = Path(__file__).resolve().parents[1]
NAME = "20261222_015718"
START = datetime(2026, 12, 22, 1, 57, 18, tzinfo=BEIJING).timestamp()


def nav(t, x=4000., y=4000., **more):
    row = dict(t=t, type="flight", region="xysg", located_fix=True, x=x, y=y, observed_heading=45., floor_agl_m=20.,
               exact_z=120., exact_sigma=1.5, height_integral=20.)
    return {**row, **more}


def shot(t, number, **more):
    return {**dict(t=t, frame=number, located=True, region="xysg", x=4000., y=4000., heading=45., mounted=True,
                   seg="新芽山谷 第 1/3 段", target=10), **more}


class Wall:
    """假钟：sleep 就是把时间往前拨。"""

    def __init__(self, now=0.):
        self.t = now

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += max(seconds, .01)


class Notes:
    """什么都记下来的旁观者。"""
    name, wants_frame = "记事", True

    def __init__(self):
        self.seen = []

    def watch(self, row, frame):
        self.seen.append((row, None if frame is None else frame.shape))


class Temp(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name)
        self.run_folder, self.out = self.root / "runs" / NAME, self.root / "shadow" / NAME
        (self.run_folder / "frames").mkdir(parents=True)
        self.log = self.run_folder / "log.jsonl"

    def write(self, *rows, mode="w"):
        with self.log.open(mode, encoding="utf-8", newline="\n") as stream:
            stream.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)

    def picture(self, number):
        data = cv2.imencode(".jpg", np.full((36, 64, 3), 90, np.uint8))[1].tobytes()
        (self.run_folder / "frames" / f"{number:06d}.jpg").write_bytes(data)

    def shadow(self, watchers, live=False, **kw):
        wall = kw.pop("wall", Wall(START + 10_000))
        view = R.RunView(START)
        pace = R.Pace(cpu=lambda: 0., wall=wall, sleep=wall.sleep)
        return R.Shadow(self.run_folder, watchers, self.out, view, pace=pace, now=wall, sleep=wall.sleep, live=live), wall

    def lines(self, name):
        return [json.loads(x) for x in (self.out / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()]


class ReadOnly(Temp):
    def test_open_file_can_still_be_written_renamed_and_deleted(self):
        self.write(nav(0.))
        with R.open_shared(self.log) as stream:
            with self.log.open("a", encoding="utf-8") as writer:
                writer.write("{}\n")
            os.replace(self.log, self.log.with_suffix(".old"))
            self.log.with_suffix(".old").unlink()
            self.assertTrue(stream.read())

    def test_run_folder_is_left_untouched(self):
        self.picture(0)
        self.write(nav(0.), shot(1., 0), {"t": 5., "event": "# 跑图总结"})
        before = {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.run_folder.rglob("*")}
        shadow, _ = self.shadow([Notes(), R.StateWatcher(R.RunView(START), atlas())])
        shadow.run()
        self.assertEqual(before, {p: (p.stat().st_mtime_ns, p.stat().st_size) for p in self.run_folder.rglob("*")})

    def test_refuses_to_write_into_the_run(self):
        self.write(nav(0.))
        with self.assertRaises(ValueError):
            R.Shadow(self.run_folder, [], self.run_folder / "shadow", R.RunView(START))

    def test_never_talks_to_the_program(self):
        source = "".join((ROOT / p).read_text(encoding="utf-8") for p in
                         ("tools/shadow_run.py", "src/kibo/channel/state.py", "src/kibo/channel/events.py"))
        for word in ("8765", "socket", "urllib", "http", "requests", "ok_mcp", "APMapClient", "MapService"):
            self.assertNotIn(word, source)

    def test_whole_tool_stays_light_and_loads_no_automation(self):
        code = ("import sys; sys.argv=['x']; import tools.shadow_run as R; "
                "bad=[m for m in ('ok','PySide6','win32api','src.tasks.KiboRouteTask','src.kibo.camera') if m in sys.modules]; "
                "print(bad, R.memory_mb() < 300)")
        out = subprocess.run([sys.executable, "-X", "utf8", "-c", code], cwd=ROOT, capture_output=True, text=True,
                             encoding="utf-8", timeout=60, creationflags=0x08000000 if os.name == "nt" else 0)
        self.assertEqual(out.stdout.strip(), "[] True", out.stderr)


class Tailing(Temp):
    def test_half_written_line_waits_for_the_rest(self):
        self.write(nav(0.))
        tail = R.Tail(self.log)
        self.addCleanup(tail.close)
        self.assertEqual(len(tail.read()), 1)
        whole = json.dumps({"t": 1., "event": "起飞爬升开始"}, ensure_ascii=False).encode() + b"\n"
        for part, count in ((whole[:25], 0), (whole[25:], 1), (b"broken\n[1]\n", 0)):
            with self.log.open("ab") as stream:
                stream.write(part)
            self.assertEqual(len(tail.read()), count)
        self.assertEqual(tail.bad, 2)

    def test_every_second_gets_a_tick_even_when_the_log_is_silent(self):
        self.write(nav(0.), nav(12.3))
        notes = Notes()
        shadow, _ = self.shadow([notes])
        shadow.run()
        order = [(r["t"], r.get("type")) for r, _ in notes.seen]
        self.assertEqual([t for t, kind in order if kind == "tick"], [float(i) for i in range(14)])
        self.assertEqual(order, sorted(order, key=lambda v: v[0]))

    def test_follows_a_run_that_is_still_being_written(self):
        """真的边写边读：另一个线程一行行写，这边跟着，直到总结出现。"""
        now = time.time()
        folder = self.run_folder.parent / datetime.fromtimestamp(now, BEIJING).strftime("%Y%m%d_%H%M%S")
        (folder / "frames").mkdir(parents=True)
        notes, gaps = Notes(), []

        def write():
            with (folder / "log.jsonl").open("a", encoding="utf-8") as stream:
                last = time.perf_counter()
                for i in range(40):
                    stream.write(json.dumps(nav(round(time.time() - now, 2)), ensure_ascii=False) + "\n")
                    stream.flush()
                    time.sleep(.05)
                    gaps.append(time.perf_counter() - last)
                    last = time.perf_counter()
                stream.write(json.dumps({"t": round(time.time() - now, 2), "event": "# 跑图总结"}, ensure_ascii=False) + "\n")
        (folder / "log.jsonl").touch()
        writer = threading.Thread(target=write)
        writer.start()
        shadow = R.Shadow(folder, [notes], self.out, R.RunView(now), live=True)
        text = shadow.run(minutes=.2)
        writer.join()
        self.assertEqual(sum("located_fix" in r for r, _ in notes.seen), 40)
        self.assertIn("跟着实飞", text)
        self.assertLess(max(gaps), 1.)


    def test_stops_itself_when_it_should(self):
        self.write(nav(0.), nav(99.))
        for why, kw, memory in (("到了设定的 1 分钟", dict(minutes=1), 50), ("180 秒没有新行", {}, 50), ("内存超过 600 MB", {}, 700)):
            with patch.object(R, "memory_mb", lambda: memory):
                shadow, _ = self.shadow([Notes()], live=True, wall=Wall(START + 100))
                self.assertIn(why, shadow.run(**kw))


class Frames(Temp):
    def test_picture_arrives_with_its_row(self):
        self.picture(7)
        self.write(shot(1., 7), shot(2., 8))
        notes = Notes()
        shadow, _ = self.shadow([notes])
        text = shadow.run()
        self.assertEqual([size for r, size in notes.seen if "frame" in r], [(36, 64, 3), None])
        self.assertIn("看了 1 张画面", text)
        self.assertIn("读不出 1 张", text)

    def test_old_pictures_are_skipped_and_counted_when_behind(self):
        for i in range(5):
            self.picture(i)
        self.write(*(shot(float(t), i) for i, t in enumerate((10, 20, 30, 97, 99))))
        notes = Notes()
        shadow, _ = self.shadow([notes], live=True, wall=Wall(START + 100))
        text = shadow.run(minutes=.05)
        self.assertEqual([size is not None for r, size in notes.seen if "frame" in r], [False, False, False, True, True])
        self.assertIn("接上之前的 3 张没看", text)

    def test_nobody_wants_pictures_nobody_reads_them(self):
        self.write(shot(1., 7))
        notes = Notes()
        notes.wants_frame = False
        shadow, _ = self.shadow([notes])
        self.assertNotIn("画面", shadow.run())
        self.assertEqual(shadow.lost, 0)


class Isolation(Temp):
    def test_one_failing_watcher_does_not_hurt_the_others(self):
        class Bad:
            name = "坏的"

            def watch(self, row, frame):
                raise RuntimeError("算不出来")
        self.write(*(nav(float(t)) for t in range(100)))
        notes = Notes()
        shadow, _ = self.shadow([Bad(), notes])
        text = shadow.run()
        self.assertEqual(sum("located_fix" in r for r, _ in notes.seen), 100)
        bad = self.lines("坏的")
        self.assertEqual(len(bad), 1)              # 同一个错只记一笔
        self.assertIn("算不出来", bad[0]["error"])
        self.assertIn("后面没再叫它", text)

    def test_a_row_of_the_wrong_shape_does_not_stop_the_tool(self):
        self.write(nav(0.), {"t": 1., "located": True}, {"t": 2., "event": 5}, nav(3.))
        notes = Notes()
        shadow, _ = self.shadow([notes])
        text = shadow.run()
        self.assertEqual(len([r for r, _ in notes.seen if r.get("type") != "tick"]), 4)
        self.assertIn("2 行长得和说好的不一样", text)

    def test_the_last_state_knows_the_run_is_over(self):
        self.write(nav(0.), {"t": 5.2, "event": "跑完了：新芽山谷，用时 1 分钟。"}, {"t": 5.3, "event": "# 跑图总结"})
        view = R.RunView(START)
        shadow = R.Shadow(self.run_folder, [R.StateWatcher(view, atlas())], self.out, view, live=False)
        shadow.run()
        self.assertIn("已完成：跑图", self.lines("世界状态")[-1]["brief"])

    def test_results_and_summary_go_to_the_shadow_folder(self):
        class Two:
            name = "两行"

            def watch(self, row, frame):
                return [{"n": 1}, {"n": 2}] if "located_fix" in row else None

            def summary(self):
                return "写完了。"
        self.write(nav(3.))
        shadow, _ = self.shadow([Two()])
        shadow.run()
        self.assertEqual(self.lines("两行"), [{"t": 3., "n": 1}, {"t": 3., "n": 2}])
        self.assertIn("写完了。", (self.out / "小结.md").read_text(encoding="utf-8"))

    def test_later_modules_join_when_ready_and_are_skipped_when_not(self):
        ready, broken, empty = (types.ModuleType(n) for n in ("later_ready", "later_broken", "later_empty"))
        ready.shadow_watcher = lambda view: Notes()
        broken.shadow_watcher = lambda view: 1 / 0
        names = ("later_ready", "later_broken", "later_empty", "later_not_written")
        with patch.dict(sys.modules, dict(zip(names, (ready, broken, empty)))), patch.object(R, "LATER", names):
            watchers, notes = R.make_watchers(R.RunView(START))
        self.assertEqual([w.name for w in watchers], ["世界状态", "扫描覆盖", "地名", "记事"])
        self.assertEqual([n.split()[0] for n in notes], ["later_broken", "later_empty", "later_not_written"])
        self.assertTrue(all("跳过" in n for n in notes))

    def test_only_the_named_ones(self):
        self.assertEqual([w.name for w in R.make_watchers(R.RunView(START), {"地名"})[0]], ["地名"])


class Sparing(unittest.TestCase):
    def test_steps_aside_before_loading_anything_heavy(self):
        source = (ROOT / "tools/shadow_run.py").read_text(encoding="utf-8")
        self.assertLess(source.index("    step_aside()"), source.index("import cv2"))
        self.assertLess(source.index("OPENBLAS_NUM_THREADS"), source.index("import numpy"))

    def test_pays_back_and_saves_nothing_up(self):
        wall, used = Wall(), [0.]
        pace = R.Pace(.25, cpu=lambda: used[0], wall=wall, sleep=wall.sleep)
        wall.t += 1000                              # 闲了很久，也不能攒着以后猛用
        pace.rest()
        before = wall.t
        used[0] += 1.
        pace.rest()
        self.assertAlmostEqual(wall.t - before, 4., places=1)


class View(unittest.TestCase):
    def setUp(self):
        self.view = R.RunView(START)

    def at(self, t, *rows):
        for row in rows:
            self.view.take(row)
        return self.view.observation(t)

    def test_navigation_row(self):
        obs = self.at(1., shot(.5, 0), nav(1.))
        self.assertEqual((obs.region, obs.x, obs.above, obs.above_err, obs.altitude), ("xysg", 4000., 20., 3., 120.))
        self.assertEqual((obs.mounted, obs.airborne, obs.page, obs.combat), (True, True, "world", False))
        self.assertEqual(obs.now, START + 1)

    def test_silence_means_unknown(self):
        self.assertEqual((self.at(4., nav(1.)).page, self.at(4.).airborne), ("world", True))
        obs = self.at(7.)
        self.assertEqual((obs.page, obs.combat, obs.airborne, obs.fix_at), (None, None, None, START + 1))

    def test_just_after_teleport_it_is_on_the_ground(self):
        obs = self.at(1., nav(1., floor_agl_m=None, exact_z=None, exact_sigma=None, height_integral=0.))
        self.assertIs(obs.airborne, False)
        self.assertIs(self.view.observation(30.).airborne, False)       # 站在地上会一直站着，不用一直有新消息

    def test_no_special_kibo_needs_evidence(self):
        """当天见过的再见到时日志不写，所以「日志没写」不等于「画面上没有」。"""
        self.assertIsNone(self.at(1., nav(1.)).specials)
        self.assertEqual(self.at(2., {"t": 2., "event": "特殊奇波未命中，检测分数 0.444"}).specials, ())
        self.assertIsNone(self.at(30., nav(30.)).specials)

    def test_teleport_forgets_the_old_height(self):
        obs = self.at(3., nav(1.), {"t": 2., "still": "teleport_drag_00"})
        self.assertEqual((obs.page, obs.above, obs.airborne), ("map", None, None))

    def test_mount_prompt_is_read_the_right_way_round(self):
        self.assertIs(self.at(1., {"t": 1., "event": "召回提示 T 退出骑乘→骑乘 0.69 秒"}).mounted, False)
        self.assertIs(self.at(2., {"t": 2., "event": "召回提示 T 骑乘→退出骑乘 0.66 秒"}).mounted, True)

    def test_backfill_and_finish_are_said_in_plain_words(self):
        obs = self.at(2., shot(1., 0, seg="新芽山谷 补飞 扫描目标 kiboHabitat.6101691~500035~-318.96~621.38"))
        self.assertEqual((obs.job.name, obs.job.detail, obs.job.progress), ("补飞", "飞去没扫到的群落", None))
        job = self.at(3., {"t": 3., "event": "跑完了：新芽山谷，用时 38 分钟，3/3 段到了终点，发现特殊奇波 2 只。去「大地图」看位置。"}).job
        self.assertEqual(job.state, "done")
        self.assertIn("发现特殊奇波 2 只", job.result)

    def test_a_fight_nobody_closed_does_not_last_forever(self):
        self.assertIs(self.at(2., nav(1.), {"t": 1., "event": "进入首领战斗，背离首领跑开脱战"}).combat, True)
        self.assertIs(self.at(60., nav(60.)).combat, False)

    def test_fight_special_and_job(self):
        obs = self.at(3., {"t": 0., "event": "新芽山谷 第 1/3 段：full-xysg-01.json，40 个点"}, shot(1., 0), nav(2.),
                      {"t": 2.1, "event": "进入首领战斗，背离首领跑开脱战"},
                      {"t": 2.2, "event": "发现特殊奇波 @ (4100, 4000)，已记录"})
        self.assertIs(obs.combat, True)
        self.assertEqual(obs.job.detail, "第 1/3 段")           # 哪张图，位置那句已经说了
        self.assertAlmostEqual(obs.job.progress, .25 / 3)       # 第 1 段飞了四分之一，算到整趟里
        self.assertEqual((obs.specials[0].x, obs.specials[0].at), (4100., START + 2.2))
        self.assertIs(self.at(4., nav(4.), {"t": 4., "event": "已脱战，继续跑图"}).combat, False)


class Coverage(unittest.TestCase):
    """群落在 (30 米东, 30 米北)，地面 100 米高。"""

    def watcher(self, ground=100.):
        flat = Grid(-3000., -3000., 6000., np.full((1, 1), round(ground / .02), np.int16))
        return R.CoverageWatcher(None, atlas(), lambda region: flat)

    def fly(self, watcher, high, seconds=4, step=1., speed=5.):
        out = []
        for i in range(int(seconds / step) + 1):
            out += watcher.watch(nav(i * step, 4000 + i * step * speed * M, exact_z=high), None) or []
        return out

    def test_low_enough_and_long_enough(self):
        found = self.fly(self.watcher(), 130.)
        self.assertEqual([f["name"] for f in found], ["猪古力、拉加野猪"])
        self.assertLess(found[0]["near_m"], 60)

    def test_height_counts(self):
        watcher = self.watcher()
        self.assertEqual(self.fly(watcher, 215.), [])      # 平面上只有 42 米，但高出 115 米
        self.assertIn("没算扫到的还有 2 个", watcher.summary())

    def test_a_glimpse_is_not_enough(self):
        self.assertEqual(self.fly(self.watcher(), 130., seconds=1), [])

    def test_a_long_gap_breaks_the_count(self):
        watcher = self.watcher()
        self.assertEqual([watcher.watch(nav(t, exact_z=130.), None) for t in (0., 1., 20., 21.)], [None, [], None, []])

    def test_says_how_the_height_was_known(self):
        watcher = self.watcher()
        self.fly(watcher, 130.)
        watcher.watch(nav(9., exact_z=None), None)
        watcher.watch(nav(10., exact_z=None, floor_agl_m=None), None)
        self.assertIn("高度按真实地形记的 5 行，靠离地高度倒推的 1 行，不知道高度没算的 1 行", watcher.summary())

    def test_program_numbers_are_kept_side_by_side(self):
        watcher = self.watcher()
        self.fly(watcher, 130.)
        row = watcher.watch({"t": 9., "event": "全图 767 个目标，估计覆盖 147 个（上界确认 131，仅估计 16）。"}, None)
        # 软件按「一种奇波一个登记点」数，这一处登记了两种，要数成 2 才能和它比
        self.assertEqual((row["program"], row["confirmed"], row["shadow"]), (147, 131, 2))
        self.assertIn("旁路算出 2 个", watcher.summary())


if __name__ == "__main__":
    unittest.main()
