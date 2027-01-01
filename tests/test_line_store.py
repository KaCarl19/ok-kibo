"""存下来的线和画到一半的草稿（src/kibo/line_store.py）。假地图、临时目录，不碰主人存的东西。"""
import os
import copy
import json
import math
import unittest
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src.kibo import line_route, line_store as store, swept
from src.kibo.line_store import Line
from src.kibo.mesh_sketch import Drafts
from src.kibo.route import Route
from tests.test_line_route import P, line, world


@lru_cache(maxsize=None)
def named(region="xysg", **options):
    """tests.test_line_route 的假地图，换成真的图名。找路用的格子建一次要半秒，同一种只建一次。"""
    made = copy.copy(world(**options))
    made.region = region
    return made


TWO = dict(stations=((100, 512), (800, 560)))                            # 两个传送点
WALL = dict(TWO, zones=((300, 60, 650, 960),))                           # 中间隔着一大片禁飞区，要传送过去


@lru_cache(maxsize=None)
def drawn(region="xysg", to=650, **options):
    points = tuple(line((150, 512), (to, 512)))
    return Line(line_route.from_line(named(region, **options), points), points)


def older(path, **route):
    """把存好的一条改成 1.1.1 存的样子：没有离地多高这一项。route 是另外要换掉的。返回里面的路线。"""
    data = json.loads(path.read_text("utf-8"))
    del data["line"]["route"]["clearance"]
    data["line"]["route"].update(route)
    path.write_text(json.dumps(data), "utf-8")
    return data["line"]["route"]


class StoreCase(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))) / "line_routes"

    def names(self, region="xysg"):
        return [each.name for each in store.lines(self.folder, region)[0]]

    def files(self, region="xysg"):
        return {path.name for path in (self.folder / region).iterdir()}


class SavedTests(StoreCase):
    def test_a_saved_line_comes_back_exactly(self):
        """打开就能显示：画的点、路线、哪里不一样、能扫到什么，一样不少，不用重算。"""
        for name, made in (("绕开首领", drawn(bosses=((400, 512, 60, "巨兽"),), targets=((300, 520), (600, 500)))), ("传送过去", drawn(to=950, **WALL))):
            with self.subTest(name):
                self.assertTrue(made.route.changes)
                kept = store.save(self.folder, made, name)
                self.assertEqual(replace(made, name=name, made=kept.made), kept)
                self.assertRegex(kept.made, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")
                self.assertIn(kept, store.lines(self.folder, "xysg")[0])

    def test_the_height_is_kept(self):
        store.save(self.folder, drawn(clearance=50.), "飞高一点")
        self.assertEqual([50.], [each.route.clearance for each in store.lines(self.folder, "xysg")[0]])

    def test_lines_from_an_older_version_are_never_trusted(self):
        """1.1.1 和更早存下来的没写离地多高，看到几处也是照地表算的，会多报：还列得出来，可是要重新算。没有地形数据的，那时和现在算的一样。"""
        for bare in (False, True):
            with self.subTest(bare=bare):
                old = older(store.path_of(self.folder, store.save(self.folder, drawn(bare=bare), "以前的")))
                (kept,), bad = store.lines(self.folder, "xysg")
                self.assertEqual(("以前的", 0, old["seen"]), (kept.name, bad, list(kept.route.seen)))
                self.assertEqual(bare, store.still_flies(named(bare=bare), kept.route))

    def test_a_framed_area_comes_back_too(self):
        w = named(targets=((300, 300), (320, 700), (700, 320)))
        made = Line(line_route.over_targets(w, w.targets), box=(*P(200, 200), *P(800, 800)))
        kept = store.save(self.folder, made, "一片")
        self.assertEqual([kept], store.lines(self.folder, "xysg")[0])
        self.assertEqual(made.box, kept.box)
        self.assertEqual((), kept.drawn)

    def test_the_run_can_fly_the_saved_file(self):
        from src.kibo import player_replay
        made = drawn(to=950, **WALL)
        path = store.path_of(self.folder, store.save(self.folder, made, "传送过去"))
        route = Route.load(path)
        self.assertEqual(("传送过去", "xysg", "drawn", True), (route.name, route.region, route.source, route.replay))
        region, parts = player_replay.build(path, log=lambda text: None)
        self.assertEqual(("xysg", 2), (region, len(parts)))
        for part, block in zip(parts, made.route.blocks):
            self.assertEqual([tuple(p) for p in block.points], [(p.x, p.y) for p in Route.load(part).waypoints])

    def test_two_neighbouring_points_are_never_the_same(self):
        """从传送点的落脚处开画，补出来的点会叠在一起：跑图当成坏路线，整趟停下；并掉以后不够三个点，回放又不收。"""
        from src.kibo import player_replay
        for far in (45, 300):
            with self.subTest(far):
                points = P(100, 512), P(100 + far, 512)
                made = Line(line_route.from_line(named(), points), points)
                path = store.path_of(self.folder, store.save(self.folder, made, f"开画 {far}"))
                rows = [(p["x"], p["y"]) for p in json.loads(path.read_text(encoding="utf-8"))["waypoints"]]
                self.assertGreater(min(map(math.dist, rows, rows[1:])), .01)
                self.assertLess(math.dist(points[-1], rows[-1]), .01)
                self.assertEqual(1, len(player_replay.build(path, log=lambda text: None)[1]))

    def test_stopping_twice_in_one_place_is_one_stop(self):
        """框一片排出来的走法，偶尔同一格连着停两次。"""
        w = named(targets=((300, 300),))
        twice = [P(300, 300), P(300, 300), P(500, 300), P(500, 300)]
        rows = line_route._blocks(w, twice, line_route.Options(), line_route._Spots(w, w.targets, swept.rule_now()))
        flat = [p for row in rows for p in row[1]]
        self.assertGreater(min(map(math.dist, flat, flat[1:])), .01)

    def test_each_map_keeps_its_own(self):
        store.save(self.folder, drawn(), "去山顶")
        store.save(self.folder, drawn("fls"), "去城里")
        (self.folder / "20261222").mkdir()                               # 本来就在这里的别的东西，不认也不动
        (self.folder / "20261222" / "fls-直线.json").write_text("{}", encoding="utf-8")
        self.assertEqual((["去山顶"], ["去城里"]), (self.names(), self.names("fls")))
        self.assertTrue((self.folder / "20261222" / "fls-直线.json").exists())

    def test_nothing_saved_yet(self):
        self.assertEqual(([], 0), store.lines(self.folder, "xysg"))
        self.assertFalse(self.folder.exists())

    def test_newest_first(self):
        for day, name in ((3, "第三天"), (1, "第一天"), (2, "第二天")):
            store.write(self.folder / "xysg" / f"{name}.json", replace(drawn(), name=name, made=f"2026-12-0{day}T08:00:00+08:00"))
        self.assertEqual(["第三天", "第二天", "第一天"], self.names())

    def test_a_batch_is_listed_in_order(self):
        """一起导进来的时间一样：按名字里的数字排，10 在 2 后面。"""
        names = [f"旧地图的线 {k}" for k in range(1, 13)] + ["旧地图的线 12 2", "旧地图的线 B2", "上山"]
        store.save_all(self.folder, [replace(drawn(), name=name) for name in reversed(names)])
        self.assertEqual([names[-1], *names[:-1]], self.names())

    def test_broken_files_never_hide_the_others(self):
        good = store.path_of(self.folder, store.save(self.folder, drawn(), "好的")).read_text(encoding="utf-8")
        data = json.loads(good)

        def broken(**route):
            return json.dumps({**data, "line": {**data["line"], "route": {**data["line"]["route"], **route}}})
        block = data["line"]["route"]["blocks"][0]
        texts = {"空的": "", "半截": good[:len(good) // 2], "不是线": "[]", "别的软件的": '{"name": "x", "region": "xysg", "waypoints": []}',
                 "别的图": broken(region="fls"), "没有路": broken(blocks=[]), "数不对": broken(blocks=[{**block, "seconds": float("nan")}]),
                 "跑到图外": broken(blocks=[{**block, "points": [[1, 1], [99999, 1]]}]), "套娃": "[" * 100000}
        for name, text in texts.items():
            (self.folder / "xysg" / f"{name}.json").write_text(text, encoding="utf-8")
        (self.folder / "xysg" / "乱码.json").write_bytes(b"\xff\xfe\x00\x81")
        (self.folder / "xysg" / "是个文件夹.json").mkdir()
        self.assertEqual((["好的"], len(texts) + 2), (self.names(), store.lines(self.folder, "xysg")[1]))

    def test_a_file_changed_outside_is_read_again(self):
        path = store.path_of(self.folder, store.save(self.folder, drawn(), "线"))
        self.assertEqual(["线"], self.names())
        same = path.stat()
        path.write_text("坏了", encoding="utf-8")
        os.utime(path, ns=(same.st_atime_ns, same.st_mtime_ns))          # 紧接着改的，两回时间会一样
        self.assertEqual(([], 1), store.lines(self.folder, "xysg"))


class NameTests(StoreCase):
    def test_names_windows_cannot_store_are_refused(self):
        for name in ("", "   ", "a/b", "a\\b", "几点:几分", "真的?", "*", '"引号"', "<左", "右>", "竖|线", "换\n行", "点结尾.", "CON", "nul.1", "com1",
                     "字" * 41, "假轨迹.track", "假按键.KEYS", ".藏起来的"):
            with self.subTest(name):
                self.assertTrue(store.wrong_name(name))
        for name in ("去山顶", "1.5 公里", "绕一圈（二）", "from A to B", "コース", "comet", "全角：可以？"):
            with self.subTest(name):
                self.assertEqual("", store.wrong_name(name))
                self.assertEqual(name, store.save(self.folder, drawn(), name).name)
                self.assertIn(name, self.names())

    def test_same_name_is_noticed_whatever_the_case(self):
        store.save(self.folder, drawn(), "Home")
        for name, taken in (("Home", True), ("HOME", True), ("Hom", False)):
            self.assertEqual(taken, store.taken(self.folder, "xysg", name))
        self.assertFalse(store.taken(self.folder, "fls", "Home"))

    def test_rename_moves_everything(self):
        from src.kibo import player_replay
        old = store.save(self.folder, drawn(), "旧的")
        player_replay.build(store.path_of(self.folder, old), log=lambda text: None)
        self.assertEqual({"旧的.json", "旧的.track.json", "旧的.replay"}, self.files())
        new = store.rename(self.folder, old, "新的")
        self.assertEqual(replace(old, name="新的"), new)                  # 什么时候存的不变，列表里还在原来的位置
        self.assertEqual({"新的.json", "新的.track.json"}, self.files())
        self.assertEqual("新的", Route.load(store.path_of(self.folder, new)).name)

    def test_changing_only_the_case_does_not_lose_the_line(self):
        """Windows 上这是同一个文件：存完新名字再删旧名字，会把刚存的删掉。"""
        new = store.rename(self.folder, store.save(self.folder, drawn(), "home"), "Home")
        self.assertEqual(1, len(self.names()))
        self.assertEqual(new.route, store.lines(self.folder, "xysg")[0][0].route)

    def test_remove_takes_only_that_one(self):
        from src.kibo import player_replay
        gone, stays = (store.save(self.folder, drawn(), name) for name in ("去山顶", "去山顶二"))
        for each in (gone, stays):
            player_replay.build(store.path_of(self.folder, each), log=lambda text: None)
        store.remove(self.folder, gone)
        self.assertEqual({"去山顶二.json", "去山顶二.track.json", "去山顶二.replay"}, self.files())
        store.remove(self.folder, gone)                                  # 已经没有了，再删一次也不出错

    def test_a_recording_with_the_same_name_is_left_alone(self):
        (self.folder / "xysg").mkdir(parents=True)
        for suffix in (".json", ".keys.json"):
            (self.folder / "xysg" / f"我录的{suffix}").write_text("录制", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "录制"):
            store.save(self.folder, drawn(), "我录的")
        self.assertEqual({"我录的.json", "我录的.keys.json"}, self.files())
        self.assertEqual("录制", (self.folder / "xysg" / "我录的.json").read_text(encoding="utf-8"))

    def test_a_failed_overwrite_keeps_the_old_line(self):
        old = store.save(self.folder, drawn(), "线")
        with patch.object(store, "replace_file", side_effect=PermissionError("占着")), self.assertRaises(OSError):
            store.save(self.folder, drawn(to=900), "线")
        self.assertEqual([old], store.lines(self.folder, "xysg")[0])
        self.assertEqual({"线.json", "线.track.json"}, self.files())      # 写到一半的也收拾干净

    def test_a_line_that_cannot_fly_is_not_saved(self):
        bad = Line(line_route.from_line(named(), [P(150, 512)]), (P(150, 512),))
        with self.assertRaises(ValueError):
            store.save(self.folder, bad, "飞不了")
        self.assertEqual([], self.names())


class FlyTests(StoreCase):
    def test_a_line_without_a_name_goes_to_its_own_place(self):
        """没起名字就点了「飞这条」：存一份给跑图用，不混进存下来的列表里。"""
        from src.kibo import player_replay
        first, second = drawn(), drawn(to=900)
        path = store.to_fly(self.folder, first)
        player_replay.build(path, log=lambda text: None)
        self.assertEqual(path, store.to_fly(self.folder, second))
        self.assertEqual(({"xysg", "fls"}.isdisjoint({path.parent.name})), True)
        self.assertEqual({path.name, path.with_suffix(".track.json").name}, {f.name for f in path.parent.iterdir()})     # 上一条转出来的回放一起清掉，不越攒越多
        self.assertEqual([], self.names())
        self.assertEqual(second.route.blocks[-1].points[-1], (Route.load(path).waypoints[-1].x, Route.load(path).waypoints[-1].y))

    def test_a_saved_line_flies_its_own_file(self):
        kept = store.save(self.folder, drawn(), "去山顶")
        again = replace(kept, route=drawn(to=900).route)                 # 飞之前重新算过：照新的飞，文件也跟着换
        self.assertEqual(store.path_of(self.folder, kept), store.to_fly(self.folder, again))
        self.assertEqual([again], store.lines(self.folder, "xysg")[0])


class CheckTests(unittest.TestCase):
    """存下来以后，禁飞区、首领领地、地形都可能更新过。"""

    def test_nothing_changed(self):
        for options in ({}, WALL, dict(bosses=((400, 512, 60, "巨兽"),)), dict(stations=((100, 512), (560, 540), (900, 512)))):
            with self.subTest(options):
                made = drawn(to=950, **options)
                self.assertTrue(store.still_flies(named(**options), made.route))

    def test_long_lines_cut_at_a_station_are_fine(self):
        w = named(stations=tuple((x, 540) for x in range(100, 1000, 220)))
        made = line_route.from_line(w, line((120, 512), (960, 512), (960, 700), (120, 700)))
        self.assertTrue(any(not block.jump for block in made.blocks))
        self.assertTrue(store.still_flies(w, made))

    def test_something_new_in_the_way(self):
        made = drawn()
        for why, options in (("新的禁飞区", dict(zones=((300, 400, 400, 600),))), ("首领领地变大了", dict(bosses=((400, 560, 90, "巨兽"),))),
                             ("红线挪了", dict(edge=(20, 20, 500, 1004)))):
            with self.subTest(why):
                self.assertFalse(store.still_flies(named(**options), made.route))

    def test_the_station_moved_or_can_no_longer_be_reached(self):
        made = drawn()
        self.assertFalse(store.still_flies(named(stations=((130, 540),)), made.route))
        self.assertFalse(store.still_flies(named(zones=((105, 400, 125, 600),)), made.route))

    def test_terrain_data_arrived_or_went_missing(self):
        """当时没有地形数据、后来装上了（或者反过来）：山和用时都得重新算，也不能一直挂着「没有地形数据」。"""
        self.assertFalse(store.still_flies(named(), drawn(bare=True).route))
        self.assertFalse(store.still_flies(named(bare=True), drawn().route))
        self.assertTrue(store.still_flies(named(bare=True), drawn(bare=True).route))

    def test_another_height_above_the_ground(self):
        """用户改过「离地多高」：看得到哪些、要飞多久都变了，得重新算。没有地形数据的不看高度，不然每次都要重算。"""
        self.assertFalse(store.still_flies(named(clearance=50.), drawn().route))
        self.assertFalse(store.still_flies(named(), drawn(clearance=50.).route))
        self.assertTrue(store.still_flies(named(clearance=50.), drawn(clearance=50.).route))
        self.assertTrue(store.still_flies(named(bare=True, clearance=50.), drawn(bare=True).route))

    def test_an_empty_route_never_passes(self):
        self.assertFalse(store.still_flies(named(), line_route.from_line(named(), [])))


class DraftTests(StoreCase):
    def draft(self):
        drafts = Drafts()
        drafts.commit("xysg", [(100., 100.), (200., 100.)])
        drafts.commit("xysg", [(200., 300.)])
        drafts.commit("fls", [(4000.123456, 4000.), (4100., 4000.)])
        return drafts

    def test_both_maps_come_back_stroke_by_stroke(self):
        store.keep_draft(self.folder, self.draft())
        back = Drafts()
        store.recall_draft(self.folder, back)
        self.assertEqual(((100., 100.), (200., 100.), (200., 300.)), back.snapshot("xysg").points)
        back.undo("xysg")                                                # 还是一笔一笔的，撤销只退最后一笔
        self.assertEqual(((100., 100.), (200., 100.)), back.snapshot("xysg").points)
        self.assertAlmostEqual(4000.123456, back.snapshot("fls").points[0][0], delta=.01)

    def test_clearing_everything_leaves_nothing_behind(self):
        drafts = self.draft()
        store.keep_draft(self.folder, drafts)
        for region in ("xysg", "fls"):
            drafts.undo(region, True)
        store.keep_draft(self.folder, drafts)
        store.keep_draft(self.folder, drafts)
        back = Drafts()
        store.recall_draft(self.folder, back)
        self.assertEqual({}, back.strokes)
        self.assertEqual([], [f.name for f in self.folder.iterdir()])

    def test_a_line_already_on_the_map_wins(self):
        store.keep_draft(self.folder, self.draft())
        now = Drafts()
        now.commit("xysg", [(1., 1.), (9., 9.)])
        store.recall_draft(self.folder, now)
        self.assertEqual(((1., 1.), (9., 9.)), now.snapshot("xysg").points)
        self.assertTrue(now.snapshot("fls").points)

    def test_a_broken_draft_is_the_same_as_none(self):
        self.folder.mkdir()
        for text in ("", "[]", "半截{", "[" * 100000, '{"xysg": 5}', '{"xysg": [[1, 2]]}', '{"xysg": [[[NaN, 1], [99999, 1]]]}', '{"xysg": [[["a", "b"]]]}'):
            with self.subTest(text), self.assertNoLogs(level="ERROR"):
                (self.folder / store.DRAFT).write_text(text, encoding="utf-8")
                back = Drafts()
                store.recall_draft(self.folder, back)
                self.assertEqual((), back.snapshot("xysg").points)

    def test_no_draft_yet(self):
        back = Drafts()
        store.recall_draft(self.folder, back)
        self.assertEqual({}, back.strokes)


if __name__ == "__main__":
    unittest.main()
