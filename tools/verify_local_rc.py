"""本机 RC ZIP 离线复核。只读取归档，按已知源码和运行环境双向核对。"""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import subprocess
from zipfile import ZipFile


def digest(stream):
    return hashlib.file_digest(stream, "sha256").hexdigest()


def expected_files(source, installed, revision):
    roots = (source/"deploy.txt").read_text(encoding="utf8").splitlines()
    raw = subprocess.check_output(
        ["git", "ls-tree", "-r", "-z", "--name-only", revision, "--", *roots],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    files = {}
    for entry in raw.decode().split("\0"):
        if not entry:
            continue
        if entry.startswith(("apmap/data/", "apmap/samples/", "apmap/logs/", "apmap/config.json")):
            raise ValueError("清单包含本机地图数据")
        files[entry] = source/entry
    for name, folder in (("runtime", installed/"python"), ("ok", installed/"working/ok"),
                         ("pyappify", installed/"working/pyappify")):
        if not folder.is_dir():
            raise ValueError("运行环境不完整")
        for path, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for leaf in names:
                if leaf.endswith((".pyc", ".log")) or leaf == "__install__.json":
                    continue
                p = Path(path)/leaf
                files[name+"/"+p.relative_to(folder).as_posix()] = p
    return files


def verify(archive, expected, version, checksum):
    root = "ok-kibo-" + version
    with archive.open("rb") as stream:
        if digest(stream) != checksum:
            raise ValueError("压缩包校验值不符")
    seen = set()
    required = set(expected) | {"ok-kibo.cmd", "候选版说明.txt"}
    if not {"main.py", "src/config.py", "runtime/pythonw.exe", "ok/__init__.py",
            "pyappify/__init__.py"} <= required:
        raise ValueError("缺少必要的运行组件")
    with ZipFile(archive) as z:
        for item in z.infolist():
            name = item.filename
            parts = name.split("/")
            if (parts[0] != root or len(parts) < 2 or name != item.orig_filename
                    or any(not part or part.endswith((" ", ".")) for part in parts)
                    or ":" in name or chr(92) in name or stat.S_ISLNK(item.external_attr >> 16)):
                raise ValueError("包内路径不符合便携版布局")
            rel = "/".join(parts[1:])
            if rel.casefold() in seen:
                raise ValueError("包内有 Windows 重名文件")
            seen.add(rel.casefold())
            if rel not in required:
                raise ValueError("发现清单外文件")
            required.remove(rel)
            if rel in expected:
                ref = expected[rel]
                if item.file_size != ref.stat().st_size:
                    raise ValueError("文件长度不一致")
                with z.open(item) as left, ref.open("rb") as right:
                    if digest(left) != digest(right):
                        raise ValueError("文件内容不一致")
            elif item.file_size > 65536:
                raise ValueError("附加说明或入口过大")
            if rel == "ok-kibo.cmd":
                lines = z.read(item).decode("ascii").rstrip("\r\n").splitlines()
                if lines != ["@echo off", "setlocal", f'set "PYAPPIFY_APP_VERSION={version}"',
                              'cd /d "%~dp0"', 'set "PYTHONHOME="', 'set "PYTHONPATH="',
                              'set "PYTHONNOUSERSITE=1"',
                              r'start "" "%~dp0runtime\pythonw.exe" "%~dp0main.py"']:
                    raise ValueError("启动脚本与预期不符")
            elif rel == "候选版说明.txt":
                if version not in z.read(item).decode("utf-8-sig"):
                    raise ValueError("候选版说明版本不符")
            elif rel == "src/config.py":
                if f'version = "{version}"' not in z.read(item).decode("utf-8-sig").splitlines():
                    raise ValueError("应用版本不符")
    if required:
        raise ValueError(f"清单中有 {len(required)} 个文件未打包")
    return len(seen)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("archive", "source", "installed"):
        parser.add_argument(field, type=Path)
    for field in ("revision", "version", "checksum"):
        parser.add_argument(field)
    args = parser.parse_args()
    files = expected_files(args.source, args.installed, args.revision)
    print("源码与运行环境比对通过，含启动脚本和说明共",
          verify(args.archive, files, args.version, args.checksum), "项")
