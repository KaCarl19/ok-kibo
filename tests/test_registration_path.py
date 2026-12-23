import ast
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]


class RegistrationPathTests(unittest.TestCase):
    def test_ai_reader_uses_registration_helper_without_resolve(self):
        from src.tasks.AIControlTask import AIControlMixin

        logical = str(ROOT)
        shared = NS(project_dir=logical)
        agent = Mock()
        with (patch("src.kibo.map_service._child_project_dir", return_value=logical),
              patch("ok.child_session.client.AgentClient", return_value=agent) as factory):
            result = AIControlMixin._new_reader(object(), shared)
        self.assertIs(result, agent)
        factory.assert_called_once_with(logical)

    def test_ai_reader_rejects_different_logical_path(self):
        from src.tasks.AIControlTask import AIControlMixin

        with patch("src.kibo.map_service._child_project_dir", return_value=str(ROOT)):
            with self.assertRaises(ValueError):
                AIControlMixin._new_reader(object(), NS(project_dir=str(ROOT / "other")))

    def test_agent_client_construction_has_no_resolve_call(self):
        for relative in ("src/tasks/AIControlTask.py", "src/kibo/camera.py"):
            source = (ROOT / relative).read_text(encoding="utf-8")
            tree = ast.parse(source)
            calls = [node for node in ast.walk(tree)
                     if isinstance(node, ast.Call)
                     and isinstance(node.func, ast.Name)
                     and node.func.id == "AgentClient"]
            self.assertTrue(calls, relative)
            for call in calls:
                snippet = ast.get_source_segment(source, call)
                self.assertNotIn("resolve(", snippet, relative)
