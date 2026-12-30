"""仓库整理几个测试共用的假资料和假奇波。物种、因子、工种的名字全是编的，不是游戏里的。"""
from contextlib import closing
from pathlib import Path
import random
import sqlite3

NOW = 1_800_000_000.            # 随便定的「现在」；北京时间 2027-01-15 16:00
VERSION = "90000001"
LABOUR = {1: "搬石头", 2: "编篮子", 3: "看炉子"}
ELEMENT = {1: "沙", 2: "雾"}
ROLE = {2001: "打手", 2002: "帮手"}


def species(sid, name, **more):
    return {"id": sid, "name": name, "line": sid, "stage": 1, "next": 0, "rarity": 2, "codex": True,
            "element": 1, "role": 2001, "good": [71, 72, 73], "labour": [[1, 20, 40]]} | more


def raw(extra=()):
    """一份小资料：三段进化的石头一系、单独的几种，再加一批凑数的。"""
    rows = [species(11, "石一", line=5, stage=1, next=12, also=["花石一"]),
            species(12, "石二", line=5, stage=2, next=13, labour=[[1, 30, 50]]),
            species(13, "石三", line=5, stage=3, labour=[[1, 40, 60], [2, 10, 20]]),
            species(21, "布团", element=2, role=2002, labour=[[2, 25, 45]]),
            species(22, "布团", element=2, role=2002, labour=[[2, 25, 45]]),        # 同名的另一种
            species(31, "剧情石", unique=True),
            species(32, "搬不走的石", releasable=False),
            species(33, "图鉴外的石", codex=False)]
    rows += [species(100 + n, f"凑数{n}", element=1 + n % 2, role=2001 + n % 2, rarity=1 + n % 4,
                     stage=1 + n % 3, labour=[[1 + n % 3, 10 + n, 30 + n]]) for n in range(20)]
    tiers = {f"{stage}|{rare}": [k * 100 * (4 + rare) for k in range(9)] for stage in (1, 2, 3) for rare in (1, 2, 3, 4)}
    return {"schema": 1, "version": VERSION, "boxes": 20, "per_box": 30, "species": rows + list(extra), "tiers": tiers,
            "labels": {"labour": {str(k): v for k, v in LABOUR.items()}, "element": {str(k): v for k, v in ELEMENT.items()},
                       "role": {str(k): v for k, v in ROLE.items()}, "hobby": {"1": "晒太阳", "2": "数星星"},
                       "aptitude": {str(k): f"第{k}档" for k in range(1, 6)},
                       "talent": {"601": "力气大 1 级"}, "factor": {"71": "硬壳", "72": "快手", "73": "长腿", "81": "打瞌睡"}}}


def facts(extra=(), wild=None):
    """wild：野外抓得到的那几种，不给就是都抓得到。"""
    from src.kibo.petbox import data
    rows = raw(extra)
    return data.Book(rows, [row["id"] for row in rows["species"]] if wild is None else wild)


def library(folder, extra=()):
    """旁边的资料库里写上：这份小资料里的，野外都抓得到。"""
    with closing(sqlite3.connect(Path(folder) / "knowledge.sqlite")) as file, file:
        file.execute("CREATE TABLE IF NOT EXISTS habitat(pet INTEGER, phase INTEGER, hidden INTEGER)")
        file.executemany("INSERT INTO habitat(pet, phase, hidden) VALUES(?, 0, 0)", [(row["id"],) for row in raw(extra)["species"]])


def ready(**more):
    """家园已经换好了，可以挑放生了。"""
    from src.kibo.petbox.rules import Needs
    return Needs(first="", **more)


PLAIN = {"species": 11, "special": 0, "nickname": "", "level": 10, "grade": 2, "aptitude": 1,
         "potentials": [3, 3, 3, 3, 3, 3], "factors": [81], "hobby": 1, "labour": [[1, 22, 30]], "talents": [601],
         "locked": False, "duty": "idle", "trained": False}
GRID = ("species", "special", "level", "grade", "aptitude", "locked", "duty")   # 只看格子就读得到的几项


def sight(box, slot, sure=.99, only=None, **change):
    """读到的一只：默认是一只什么都普通、看得清清楚楚的奇波。only 给了就只留那几项。"""
    from src.kibo.petbox.store import Sight
    values = PLAIN | change
    if only is not None:
        values = {k: v for k, v in values.items() if k in only or k in change}
    return Sight(box, slot, {k: (v, sure) for k, v in values.items()})


def pet(pid, sure=.99, at=NOW, box=1, slot=None, doubt="", mine=None, blank=(), **change):
    """清单里的一只，不经过文件。mine 是用户改过的几项；blank 是没读到的几项。"""
    from src.kibo.petbox.store import Cell, Pet
    cells = {k: Cell(v, sure, at) for k, v in (PLAIN | change).items() if k not in blank}
    for name, value in (mine or {}).items():
        old = cells.get(name, Cell())
        cells[name] = Cell(old.read, old.sure, old.at, value)
    return Pet(pid, box, pid if slot is None else slot, doubt=doubt, first=at, last=at, cells=cells)


def snapshot(*pets, **more):
    from src.kibo.petbox.store import Snapshot
    return Snapshot(tuple(pets), **({"shown": len(pets)} | more))


def open_store(case, facts_=None, now=NOW, path=":memory:"):
    from src.kibo.petbox.store import Store
    box = Store(path, facts_ or facts(), clock=lambda: now)
    case.addCleanup(box.close)
    return box


def fill(box, *sights, total=None, at=None):
    """把这些读数当成一次完整的读仓库收下来。总数默认对得上。"""
    boxes = {}
    for s in sights:
        boxes.setdefault(s.box, []).append(s)
    return box.take(boxes, len(sights) if total is None else total, at)


def anyone(rng, sids):
    """随便长的一只：各项都随机，但都合规矩。"""
    now = rng.randint(1, 60)
    return {"species": rng.choice(sids), "special": rng.choice((0,) * 12 + (1, 2, 3, 4, 5)),
            "nickname": rng.choice(("",) * 9 + ("团团",)), "level": rng.randint(1, 60), "grade": rng.randint(1, 9),
            "aptitude": rng.randint(1, 5), "potentials": [rng.randint(1, 9) for _ in range(6)],
            "factors": sorted(rng.sample((71, 72, 73, 81, 82, 83), rng.randint(0, 3))), "hobby": rng.randint(1, 2),
            "labour": [[rng.randint(1, 3), now, now + rng.randint(0, 20)]], "talents": rng.sample((601, 602, 603), rng.randint(0, 2)),
            "locked": rng.random() < .15, "duty": rng.choice(("idle",) * 9 + ("team", "wheel", "ride", "puzzle", "show", "home", "tour")),
            "trained": rng.random() < .1}


def rng(seed):
    return random.Random(seed)
