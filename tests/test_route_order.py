"""停在老路线半路的那一趟，段号和现在的对不上，要从头跑（run_index.BEFORE）。"""
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.kibo import run_index
from src.kibo.route import Route

HOME = Path(__file__).resolve().parents[1] / "assets" / "routes" / "designed"


class OrderTests(unittest.TestCase):
    def resumed(self, region, name, seg, total, points):
        """停在第 seg 段的一趟，日志里写着飞过 name，下次从第几段起：(首页的「接着跑」, 今天这张图飞到哪)。"""
        folder = Path(self.enterContext(TemporaryDirectory()))
        index = run_index.RunIndex(folder)
        run = run_index.Run("20261226_120000", "2026-12-26", "2026-12-26 12:00:00", "2026-12-26 12:20:00", "", (region,), seg=seg, total=total, ended="stopped")
        (folder / run.id).mkdir()
        (folder / run.id / "log.jsonl").write_text(json.dumps({"t": 1, "event": f"某图 第 {seg}/{total} 段：{name}.json，{points} 个点"}, ensure_ascii=False) + "\n", encoding="utf-8")
        index.append(run)
        with patch.object(run_index.RunIndex, "recent", lambda self, n: (run,)):
            return index.last_map().seg, index.flown(region, "2026-12-26").seg

    def test_a_run_stopped_on_the_old_lines_starts_over(self):
        self.assertEqual((1, 1), self.resumed("xysg", "full-xysg-05", 5, 9, 24))
        self.assertEqual((1, 1), self.resumed("fls", "full-fls-07", 7, 11, 19))

    def test_the_button_on_the_home_page_starts_over_too(self):
        """真的走一遍首页：停在老路线第 5 段，不能写「接着上次跑（从第 5 段）」。新线上停的照旧接着。"""
        from dataclasses import replace
        from src.ui.ui_state import Tracker, view
        from tests.test_ui_state import NOW, Raw
        files = sorted(HOME.glob("full-xysg-*.json"))
        new = files[2].stem, 3, len(files), len(Route.load(files[2]).waypoints)
        for (name, seg, total, points), want in ((("full-xysg-05", 5, 9, 24), ("start_run", None)), (new, ("resume_run", 3))):
            index = run_index.RunIndex(Path(self.enterContext(TemporaryDirectory())))
            clock = NOW.strftime(run_index.TIME)
            run = run_index.Run("20990101_120000", run_index.day_of(NOW), clock, clock, "新芽山谷", ("xysg",), seg=seg, total=total, ended="stopped")
            (index.root / run.id).mkdir()
            (index.root / run.id / "log.jsonl").write_text(f"第 {seg}/{total} 段：{name}.json，{points} 个点", encoding="utf-8")
            index.append(run)
            main = view(Tracker(index).update(Raw(1000., NOW, risk=True, choice="新芽山谷", back=True, game=True, region="xysg", here=(4000, 4000), hotkey="F9"))).main
            self.assertEqual(want, (main.do, main.arg), name)

    def test_anything_else_goes_on_where_it_stopped(self):
        for region, name, seg, total, points in (("xysg", "full-xysg-02", 2, 3, 200), ("xysg", "full-xysg-05", 5, 9, 25), ("fls", "full-fls-04", 4, 5, 90)):
            self.assertEqual((seg, seg), self.resumed(region, name, seg, total, points), name)

    def test_the_new_lines_are_not_taken_for_the_old_ones(self):
        for region in run_index.BEFORE:
            files = sorted(HOME.glob(f"full-{region}-*.json"))
            for k, path in enumerate(files[1:], 2):
                self.assertEqual((k, k), self.resumed(region, path.stem, k, len(files), len(Route.load(path).waypoints)), path.stem)


if __name__ == "__main__":
    unittest.main()
