"""界面测试用的那份源码副本：一份源码留一份，反复用，每次只拷变了的几个文件。

以前每跑一次就新拷四百多个、用完再删，两套杀毒软件挨个扫。同一台电脑上游戏正飞着，画面就断（2026-12-23 量过，空闲优先级也没用）。
副本在临时文件夹里，叫 kibo-box-…。一个进程锁住一份，几个一起跑就各用各的；进程没了，锁自己开。
源码以外的（configs、user_data、日志）每次都从没有开始，碰不到主人的，也碰不到上一个测试写的。
"""
from hashlib import sha1
import msvcrt
import os
from pathlib import Path
import shutil
import time

NAME, LOCK, FROM = "kibo-box-", "lock", "from.txt"
FLYING = "正在实飞.txt"             # 临时文件夹里有它，就是正在实飞：不新拷，也不成批删
MOST = 40                           # 实飞时最多动这么多个文件，再多就和新拷一样卡
WAITS = .2, .5, 1., 2.              # 杀毒软件正看着刚写的文件、源码正存到一半：原地等一等再来
_held = []                          # 锁攥到进程结束


def take(repo: Path, parts: dict, root: Path) -> Path:
    """锁住一份，弄成和 repo 现在一样，返回它在哪。parts 是 要拷的文件夹 → 里面不拷什么（shutil.ignore_patterns 那样的）。"""
    flying, failed = (root / FLYING).exists(), 0
    if not flying:
        sweep(root)
    own = NAME + sha1(os.path.normcase(repo).encode()).hexdigest()[:8]
    for n in range(1, 100):
        box = root / f"{own}-{n}"
        if flying and not box.exists():
            raise SystemExit(f"正在实飞（有 {root / FLYING}），这份源码没有现成能用的副本，现在拷会卡住游戏。等它没了再跑。")
        if (hold := _lock(box)) is None:
            continue
        for wait in (*WAITS, None):
            try:
                if _refresh(repo, parts, box, MOST if flying else None):
                    _held.append(hold)
                    return box
                break
            except OSError:
                if wait is not None:
                    time.sleep(wait)
                    continue
                failed += 1                                 # 上一个测试开的程序还没退，占着里面的文件：换一份
                if failed == 3:
                    raise
        hold.close()
    raise SystemExit(f"在 {root} 里建不了测试用的副本，看看那里写不写得进去。")


def sweep(root: Path) -> None:
    """源码已经不在了的（临时的项目副本用完删掉了），它那份也收掉。锁不住的是还有人在用，不碰。"""
    for box in root.glob(NAME + "*"):
        try:
            if Path((box / FROM).read_text("utf-8")).is_dir():
                continue
        except OSError:                                     # 没写着是谁的：刚建到一半就断了
            pass
        if hold := _lock(box):
            hold.close()
            shutil.rmtree(box, ignore_errors=True)


def _link(path) -> bool:
    """联接点、符号链接：它指着的是别人的东西，只能去掉它自己，不能进去，也不能顺着写。"""
    return path.is_symlink() or path.is_junction()


def _lock(box: Path):
    """锁得住就返回攥着的文件，别的进程正用着返回 None。"""
    if _link(box):
        return None
    try:
        box.mkdir(exist_ok=True)
        hold = open(box / LOCK, "ab")
    except OSError:
        return None
    try:
        msvcrt.locking(hold.fileno(), msvcrt.LK_NBLCK, 1)
        return hold
    except OSError:
        hold.close()
        return None


def _refresh(repo: Path, parts: dict, box: Path, most) -> bool:
    """清掉上一个测试写的，源码弄成和 repo 一样。源码要动的比 most 多，就一个都不动，返回 False。"""
    todo = [(repo / name, box / name, *_differs(repo / name, box / name, skip)) for name, skip in parts.items()]
    if most is not None and sum(len(gone) + len(new) for *_, gone, new in todo) > most:
        return False
    for left in sorted(box.iterdir(), key=Path.is_dir):     # 先文件后文件夹：借用这一份的子进程一直开着它的屏幕配置，碰到了就停手，别的都还没动
        if _link(left):
            left.unlink()
        elif left.name not in (*parts, LOCK, FROM):
            shutil.rmtree(left) if left.is_dir() else left.unlink()
    (box / FROM).write_text(str(repo), "utf-8")
    for source, target, gone, new in todo:
        for name in gone:
            (target / name).unlink()
        for folder, _folders, _names in os.walk(target, topdown=False):         # 空的先收掉再拷：只改了大小写、换成了同名文件的，才会照新的建
            if not os.listdir(folder):
                os.rmdir(folder)
        for name in new:
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source / name, target / name)
    return True


def _differs(source: Path, target: Path, skip) -> tuple:
    """(副本里要去掉的, 要拷过去的)。大小、改的时间都一样的就当没变，连打开都不用。"""
    want, have = _listed(source, skip), {} if _link(target) or not target.is_dir() else _listed(target, None)
    gone = [name for name, about in have.items() if about is None or name not in want]
    return gone, [name for name, about in want.items() if name in gone or about != have.get(name)]


def _listed(root: Path, skip, at: str = "") -> dict:
    """{里面的每个文件: (多大, 几时改的)}。skip 是 None 的是副本那边：一个都不漏，联接点只记它自己，写成 None。"""
    found, rows = {}, list(os.scandir(root / at))
    skipped = skip(at, [row.name for row in rows]) if skip else ()
    for row in rows:
        name = os.path.join(at, row.name)
        if row.name in skipped:
            continue
        if skip is None and _link(row):
            found[name] = None
        elif row.is_dir():
            found |= _listed(root, skip, name)
        else:
            about = row.stat()
            found[name] = about.st_size, about.st_mtime_ns
    return found
