"""提交前的检查：漏了文件、漏了名字要说出来，没漏的不要乱说。"""
import ast
import unittest
from pathlib import Path

from tools import check_commit as c


def trees(**files):
    return {Path(name.replace("__", "/") + ".py"): ast.parse(text) for name, text in files.items()}


class CheckCommitTests(unittest.TestCase):
    def test_a_module_or_a_name_that_was_left_out(self):
        found = c.problems(trees(src__a="from src.box import lid\nfrom src import gone\nimport src.lost\ndef f():\n    from src.nowhere import x",
                                 src__box="def other(): pass"))
        self.assertEqual([row.split(" ", 1)[1] for row in found],
                         ["要 src.box 里的 lid，提交里没有", "要 src 里的 gone，提交里没有", "要 src.lost，提交里没有", "要 src.nowhere，提交里没有"])

    def test_nothing_is_missing(self):
        self.assertEqual(c.problems(trees(
            src__a="from src.box import lid, size, late, spare\nfrom src import box\nimport src.box\nfrom os import path\nfrom src.open import anything",
            src__box="try:\n    import json as lid\nexcept ImportError:\n    spare = None\nsize, _ = 1, 2\nif size:\n    def late(): pass",
            src__open="def __getattr__(name): return name")), [])


if __name__ == "__main__":
    unittest.main()
