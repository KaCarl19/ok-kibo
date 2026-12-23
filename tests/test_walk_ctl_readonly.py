"""步行控制脚本的只读边界测试。"""
from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.kibo import foot_approach, foot_walk, susu
from src.kibo.patrol_mesh import apc_remote
from tools import foot_walk_ctl

ARGS = ("--dir", "mock-channel", "--terrain", "mock-terrain")


class WalkControlReadOnlyTests(unittest.TestCase):
    def test_go_is_rejected_before_required_arguments_or_channel_import(self) -> None:
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            result = foot_walk_ctl.main(("--go",))
        self.assertEqual(result, 2)
        self.assertIn("--go 已停用", error.getvalue())
        self.assertIn("核对现场", error.getvalue())
        self.assertIn("试走往返", error.getvalue())

    def test_go_assignment_is_rejected_before_required_arguments(self) -> None:
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            result = foot_walk_ctl.main(("--go=true",))
        self.assertEqual(result, 2)
        self.assertIn("--go 已停用", error.getvalue())

    def test_full_go_command_never_opens_channel(self) -> None:
        with patch("tools.kibo_ctl.Client") as client, contextlib.redirect_stderr(io.StringIO()):
            for args in ((*ARGS, "--go"), ("--help", "--go"), ("--go", *ARGS, "--go")):
                self.assertEqual(foot_walk_ctl.main(args), 2)
            client.assert_not_called()
        for name in ("Channel", "Client", "foot_walk", "walk"):
            self.assertFalse(hasattr(foot_walk_ctl, name))

    def test_wrong_region_stops_before_terrain(self) -> None:
        with (patch("tools.kibo_ctl.Client") as client, patch.object(susu, "load") as load,
              contextlib.redirect_stdout(io.StringIO())):
            client.return_value.send.return_value = {"ok": True, "region": "fls"}
            self.assertEqual(foot_walk_ctl.main(ARGS), 2)
            client.return_value.send.assert_called_once_with("state", front=False)
            load.assert_not_called()

    def test_readonly_candidate_keeps_old_output_and_log(self) -> None:
        zero = (0., 0., 0.)
        line = foot_approach.FootLine("site", "模拟", (zero, (3., 0., 0.), zero),
                                      0., 3., 20., 21., 0., 0., .2, False)
        with (TemporaryDirectory() as folder, patch("tools.kibo_ctl.Client") as client,
              patch.object(susu, "load"), patch.object(apc_remote, "load_local", return_value=(1, 2)),
              patch.object(foot_approach, "prepare"), patch.object(foot_approach, "diagnose") as diagnose,
              patch.object(foot_walk, "walk") as walk, contextlib.redirect_stdout(io.StringIO()) as output):
            log = Path(folder) / "walks.jsonl"
            log.write_bytes(b'{"code":"done"}\n')
            client.return_value.send.return_value = {"ok": True, "region": "xysg", "x": 1, "y": 2}
            diagnose.return_value = foot_approach.FootReport("candidate", None, line)
            self.assertEqual(foot_walk_ctl.main((*ARGS, "--log", folder)), 0)
            client.return_value.send.assert_called_once_with("state", front=False)
            self.assertIs(diagnose.call_args.kwargs["paired"], True)
            self.assertIn("终点 东 3.00 北 0.00 米，方位 90.0°", output.getvalue())
            walk.assert_not_called()
            self.assertEqual(log.read_bytes(), b'{"code":"done"}\n')


if __name__ == "__main__":
    unittest.main()
