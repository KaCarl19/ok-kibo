"""在对应模块仓库外运行。只给审过的干净仓库制包。"""
from __future__ import annotations

import argparse
import io
from pathlib import Path
import subprocess
import sys
import zipfile

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.kibo import modules as m


def _run(repo, *command):
    return subprocess.run(command, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=180)


def _git(repo, *args):
    result = _run(repo, "git", *args)
    m._require(not result.returncode, "请指定功能仓库的根目录。")
    return result.stdout


def _clean(repo):
    m._require(not _git(repo, "rev-parse", "--show-prefix").strip(), "请指定仓库根目录。")
    m._require(not _git(repo, "status", "--porcelain", "-z", "--untracked-files=all"),
               "请先提交仓库里的改动。")
    return _git(repo, "rev-parse", "HEAD")


def _privacy(repo):
    # 使用该仓库原来的检查，缺少、跳过、没找到用例都不能出包。
    check = """
import sys, unittest
sys.path.insert(0, '.')
suite = unittest.defaultTestLoader.discover('tests', pattern='test_no_game_data.py')
result = unittest.TextTestRunner().run(suite)
sys.exit(0 if result.testsRun and result.wasSuccessful() and not result.skipped else 1)
"""
    result = _run(repo, sys.executable, "-I", "-B", "-X", "utf8", "-c", check)
    m._require(result.returncode == 0, "仓库的资料检查未通过，不能打包。")


def _collect(repo, paths, name):
    files = {}
    for path in sorted(paths):
        first = path.partition("/")[0]
        m._require(first.lower() not in {"out", "local", "packs"}, "仓库里有不该发布的资料。")
        if first not in ("ok_kibo_"+name, "combos", "models"):
            continue
        m._file(name, path)
        src = repo/path
        for folder in src.relative_to(repo).parents:
            m._real(repo/folder)
        raw = m._read(src, m.MAX_TOTAL)
        files[path] = {"size": len(raw), "sha256": m._hash(raw)}
    return files


@m._public
def build(repo, out):
    repo, out = Path(repo).resolve(), Path(out).resolve()
    revision = _clean(repo)
    paths = set(_git(repo, "ls-files", "-z").decode("utf8").split("\0")) - {""}
    names = [n for n in m.NAMES if f"ok_kibo_{n}/__init__.py" in paths]
    m._require(len(names) == 1, "仓库里应当只有一项功能。")
    name = names[0]
    m._require("tests/test_no_game_data.py" in paths, "仓库里没有资料检查。")
    files = _collect(repo, paths, name)
    options = {}
    if "module.json" in paths:
        options = m._json(m._read(repo/"module.json", m.MAX_MANIFEST))
        m._require(type(options) is dict and set(options) <=
                   {"name", "version", "API", "min_app", "needs", "needs_game_data", "game_version"})
        m._require(options.get("name", name) == name)
    card = dict(name=name, version="0.0.0+"+m._hash(m.encode(files))[:16], API=m.API,
                min_app="0.0.0", needs_game_data=False, game_version="", files=files)
    card.update(options)
    m._manifest(card, compatibility=False)
    filename = m._identity(name, card["version"])
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_STORED) as z:
        for path in sorted([*files, "module.json"]):
            info = zipfile.ZipInfo(path, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            raw = m.encode(card) if path == "module.json" else m._read(repo/path, files[path]["size"])
            z.writestr(info, raw)
    blob = stream.getvalue()
    m._zip(blob, filename, compatibility=False)
    m._require(revision == _clean(repo), "打包时仓库有改动，请重新提交。")
    _privacy(repo)
    m._require(revision == _clean(repo), "检查时仓库有改动，请重新提交。")
    out.mkdir(parents=True, exist_ok=True)
    m._atomic(out / filename, blob)
    return out / filename


def check_session(repo, out):
    """只给开发时单独启动的制包进程使用。四项功能都用临时空资料。"""
    from filecmp import cmp
    from numpy import uint8, zeros
    from tempfile import TemporaryDirectory
    from unittest.mock import patch

    with TemporaryDirectory(dir=out) as folder:
        tmp = Path(folder)
        first = build(repo, tmp/"first")
        again = build(repo, tmp/"again")
        m._require(first.name == again.name and cmp(first, again, shallow=False),
                   "相同内容做出的两个包不同。")
        with zipfile.ZipFile(first) as z:
            card = m._json(z.read("module.json"))
        name = card["name"]
        empty = tmp/"empty"
        empty.mkdir()
        data = m.encode(dict(entries=[], map="empty", game="empty"))
        (empty/"map.json").write_bytes(data)
        (empty/"manifest.json").write_bytes(m.encode(dict(
            format=1, api=m.API, game="empty", map="empty", sha256=m._hash(data))))
        options = {
            "battle": dict(team=(None,)*3, enemies=(), where="wild", server="zh-CN",
                           data=None, combos=None, log=lambda text: None),
            "explore": dict(map="empty", game="empty", pack=empty),
            "daily": {},
            "events": dict(data=empty, book=empty, wants={}, server="zh-CN"),
        }
        with patch.multiple(m, ROOT=tmp/"modules", READY=True, SWITCHES={name: True},
                            APP_VERSION=card["min_app"], GAME_VERSION=card["game_version"],
                            _active={}, _disabled=set()):
            try:
                m._place(first, first.read_bytes())       # 临时目录中试验未发布的包
                handle = m.load(name)
                m._require(handle.version == card["version"] and handle.api == m.API)
                info = handle.info()
                base = m.ROOT / name / handle.version
                m._require(info["size"] == sum(p.stat().st_size for p in base.rglob("*") if p.is_file()))
                m._require(info["installed_at"].endswith("+08:00"))
                session = handle.make(options[name])
                # 真的给它一张空画面：交回来的东西主程序认不认，做包时就要知道。
                if name != "battle":
                    session.next(handle.part("State")("world"))
                session.see(handle.part("View")(zeros((90, 160, 3), uint8), 1., ()))
                session.report()
                session.close()
                m._require(m.stuck(name) == 0.)
            finally:
                m.release_all()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="仓库根目录")
    parser.add_argument("out", type=Path, help="输出目录")
    parser.add_argument("--check", action="store_true", help="在已有的临时目录中做两次包并试开，不保留文件")
    args = parser.parse_args()
    try:
        if args.check:
            check_session(args.repo, args.out)
        else:
            build(args.repo, args.out)
    except m.Trouble as exc:
        where = getattr(exc, "location", None)      # 是哪个文件第几行，只在做包时说
        parser.error(str(exc) + ("（%s 第 %d 行）" % where if where else ""))
    print("两次做出的包相同，试开成功。" if args.check else "功能包已做好。")
