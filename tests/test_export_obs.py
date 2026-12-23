"""导出给云端用的匿名记录（tools/export_obs.py）。记录是现编的，里面故意放了各种不该带出去的东西。"""
import contextlib
import csv
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.kibo import snap, stats_local as stats, swept
from src.kibo.records import RecordBook
from src.kibo.swept import MISSED, SURE
from tests.test_snap import table
from tests.test_stats_local import ROWS, book
from tools import export_obs

SECRETS = ("123456789", "小明", "C:\\Users", "kibo_shots", "路线甲", "12:34", "abcdef")


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        (self.root / "runs/20261222_120000").mkdir(parents=True)
        self.out = self.root / "导出.csv"
        self.book = RecordBook(self.root / "book.jsonl")
        self.book.add("xysg", 4096., 4096., "路线甲", "test", note="玩家 小明 UID 123456789", screenshot=r"C:\Users\小明\kibo_shots\1.jpg",
                      now=1797914040, mark_id="abcdef", kind="异色", snap={"id": 1, "version": "1"})
        self.enterContext(patch.object(snap, "table_for", side_effect=lambda region, *_: table(*ROWS) if region == "xysg" else None))
        self.enterContext(patch.object(swept, "open_day", side_effect=lambda day, region, *_: book(p1=SURE, p2=SURE, p3=MISSED)))

    def run_tool(self, *args):
        text = io.StringIO()
        with contextlib.redirect_stdout(text), contextlib.redirect_stderr(text):
            code = export_obs.main([str(self.out), "--records", str(self.book.path), "--runs", str(self.root / "runs"),
                                    "--swept", str(self.root / "swept"), *args])
        return code, text.getvalue()

    def rows(self):
        return list(csv.DictReader(io.StringIO(self.out.read_text(encoding="utf-8"))))

    def test_only_the_agreed_columns(self):
        code, said = self.run_tool()
        self.assertEqual(0, code)
        self.assertEqual(["version", "day", "map", "point", "kind", "looks"], list(self.rows()[0]))
        self.assertEqual([("1", "异色", "1"), ("2", "", "1")], [(r["point"], r["kind"], r["looks"]) for r in self.rows()])
        self.assertEqual({"2026-12-22"}, {r["day"] for r in self.rows()})
        self.assertIn("没有上传", said)

    def test_nothing_personal_gets_out(self):
        self.run_tool()
        text = self.out.read_bytes().decode("utf-8")
        for secret in SECRETS:
            self.assertNotIn(secret, text)

    def test_a_bad_value_stops_the_whole_file(self):
        for bad in (("1", "2026-12-22 12:34", "xysg", 1, "", 1), ("1", "2026-12-22", "小明", 1, "", 1), ("1", "2026-12-22", "xysg", "abc", "", 1),
                    ("1", "2026-12-22", "xysg", 1, "UID 123", 1), ("1", "2026-12-22", "xysg", 1, "", 3), ("1.0.8", "2026-12-22", "xysg", 1, "", 1),
                    ("1", "2026-12-22", "xysg", 1, "", 1, "多一列")):
            with self.subTest(bad), patch.object(stats, "observations", return_value=[bad]):
                code, said = self.run_tool()
                self.assertEqual(1, code)
                self.assertFalse(self.out.exists())
                self.assertIn("没有写", said)

    def test_does_not_overwrite_unless_told(self):
        self.out.write_text("原来的", encoding="utf-8")
        self.assertEqual(1, self.run_tool()[0])
        self.assertEqual("原来的", self.out.read_text(encoding="utf-8"))
        self.assertEqual(0, self.run_tool("--replace")[0])
        self.assertTrue(self.rows())

    def test_folder_must_exist(self):
        self.out = self.root / "没有这个文件夹" / "导出.csv"
        code, said = self.run_tool()
        self.assertEqual(1, code)
        self.assertIn("没有这个文件夹", said)

    def test_days_can_be_limited(self):
        self.assertEqual(1, self.run_tool("--since", "2026-12-23")[0])       # 没有可导出的
        self.assertFalse(self.out.exists())
        self.assertEqual(0, self.run_tool("--since", "2026-12-22", "--until", "2026-12-22")[0])

    def test_output_file_must_be_given(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            export_obs.main([])


if __name__ == "__main__":
    unittest.main()
