"""提交前看一眼：暂存区里的代码单独拿出来，自家的 import 是不是都找得到。

几个人在同一个目录里各改各的，挑着文件提交时很容易漏掉一个新文件：本机什么都在，测试全过，换个干净目录就打不开
（2026-12-22 就漏过一次，给 AI 的通道和作业因此都没起来）。用法：git add 之后、git commit 之前跑
    .venv/Scripts/python.exe tools/check_commit.py
有问题逐条写出来，退出码 1。
"""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OURS = ("src", "apmap", "tools", "tests")


def staged():
    """暂存区里的代码：路径 → 语法树。直接从 git 里读，不写到硬盘上：上千个小文件写一遍要几分钟。"""
    def git(*args, **more):
        return subprocess.run(["git", *args], cwd=ROOT, check=True, capture_output=True, creationflags=0x08000000, **more).stdout
    rows = [row.split(b"\t", 1) for row in git("ls-files", "-s", "-z", "--", *(f"{top}/*.py" for top in OURS)).split(b"\0") if row]
    data, trees = git("cat-file", "--batch", input=b"".join(info.split()[1] + b"\n" for info, _ in rows)), {}
    at = 0
    for _, path in rows:
        line = data.index(b"\n", at)
        size = int(data[at:line].split()[2])
        trees[Path(path.decode("utf-8"))] = ast.parse(data[line + 1:line + 1 + size].decode("utf-8-sig"))
        at = line + size + 2
    return trees


def names_in(tree):
    """模块最外层（连同 if、try、with 里面）绑定的名字；有 import * 或 __getattr__ 的说不清，返回 None。"""
    found = set()

    def walk(body):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                found.add(node.name)
                continue
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                found.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
            found.update(part.id for part in ast.walk(node) if isinstance(part, ast.Name) and isinstance(part.ctx, ast.Store))
            for field in ("body", "orelse", "finalbody", "handlers"):
                walk(child for child in getattr(node, field, ()) if isinstance(child, ast.stmt))
            for handler in getattr(node, "handlers", ()):
                walk(handler.body)
    walk(tree.body)
    return None if found & {"*", "__getattr__"} else found


def problems(trees):
    """缺的东西，一条一句。trees 是 路径 → 语法树。"""
    names, missing, folders = {}, [], {folder for path in trees for folder in path.parents}

    def place(module):
        path = Path(*module.split("."))
        return next((where for where in (path.with_suffix(".py"), path / "__init__.py") if where in trees), None)

    def there(module):
        return place(module) is not None or Path(*module.split(".")) in folders         # 没有 __init__.py 的文件夹也能 import
    for path, tree in trees.items():
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                missing += [f"{path.as_posix()}:{node.lineno} 要 {alias.name}，提交里没有" for alias in node.names
                            if alias.name.split(".")[0] in OURS and not there(alias.name)]
            elif isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] in OURS:
                if not there(node.module):
                    missing.append(f"{path.as_posix()}:{node.lineno} 要 {node.module}，提交里没有")
                    continue
                where = place(node.module)
                if where not in names:
                    names[where] = names_in(trees[where]) if where is not None else set()
                missing += [f"{path.as_posix()}:{node.lineno} 要 {node.module} 里的 {alias.name}，提交里没有" for alias in node.names
                            if names[where] is not None and alias.name != "*" and alias.name not in names[where]
                            and not there(f"{node.module}.{alias.name}")]
    return missing


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    found = problems(staged())
    print("\n".join(found) if found else "暂存区里的 import 都找得到")
    return bool(found)


if __name__ == "__main__":
    sys.exit(main())
