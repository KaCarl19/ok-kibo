"""同一个文件里，顶层的数、一个类里的做法，名字不许用两回：后面的会悄悄盖掉前面的（2026-12-31 两处，一处把「转镜头时不信方向」盖没了）。"""
import ast
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


def twice(source):
    """盖掉了前面、又没用到前面那个的。在自己身上接着算的（X = f(X)）不算。"""
    out = []
    def walk(body, where):
        seen = {}
        for node in body:
            names = [node.name] if where and isinstance(node, ast.FunctionDef) and not node.decorator_list else [
                one.id for target in getattr(node, "targets", ()) for one in (target.elts if isinstance(target, ast.Tuple) else (target,)) if isinstance(one, ast.Name)]
            used = {one.id for one in ast.walk(getattr(node, "value", None) or ast.Pass()) if isinstance(one, ast.Name)}
            for name in names:
                if name in seen and name not in used and name != "_":
                    out.append((where, name, seen[name], node.lineno))
                seen[name] = node.lineno
            if isinstance(node, ast.ClassDef):
                walk(node.body, node.name)
    walk(ast.parse(source).body, "")
    return out


class ShadowTests(unittest.TestCase):
    def test_nothing_is_named_twice(self):
        bad = {str(path.relative_to(ROOT)): found for path in sorted((ROOT / "src").rglob("*.py")) if (found := twice(path.read_text("utf-8-sig")))}
        self.assertEqual({}, bad)

    def test_it_would_be_caught(self):
        self.assertEqual([("", "A", 1, 2)], twice("A, B = 1, 2\nA = 3\nB = B + 1\n"))
        self.assertEqual([("C", "f", 2, 3)], twice("class C:\n    def f(self): pass\n    def f(self): pass\n"))


if __name__ == "__main__":
    unittest.main()
