"""把更好的地图里画的线搬过来（src/kibo/line_import.py）。样本都用旧软件自己的代码做，放临时目录，不碰主人的旧软件和存档。"""
import hashlib
import json
import math
import os
import unittest
from contextlib import chdir
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from apmap.bsm import store as old
from apmap.bsm.drawing import new_stroke
from src.kibo import line_import as bring, line_route, line_store
from src.kibo.line_import import Bad
from src.kibo.line_store import Line
from tests.test_line_route import P, line
from tests.test_line_store import drawn, named


def stroke(*corners, wave=0.):
    """在旧软件里拿笔画一笔，存下来是什么样。"""
    points = [(x, y + wave * math.sin(x / 40)) for x, y in line(*corners, step=4.)]
    return new_stroke(points, old.DRAW_COLORS[1], 1.)


FAR = stroke((150, 512), (650, 512), wave=30.)
UP = stroke((200, 300), (200, 700))
DOWN = stroke((800, 300), (800, 700))


def digest(folder):
    """文件夹里每个文件的内容和改动时间。"""
    return {str(p.relative_to(folder)): (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in sorted(folder.rglob("*")) if p.is_file()}


class ImportCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True))).resolve()
        self.home, self.folder = self.root / "APbetterMap", self.root / "line_routes"

    def install(self, home=None, drawings=None, saved=()):
        """一份旧软件：照它自己的办法存。saved：[(图, 名字, 几笔)]。"""
        kept = old.UserStore((home or self.home) / "data" / "user.json")
        kept.data["drawings"] = {"xysg": [FAR], "fls": [UP]} if drawings is None else drawings
        for region, name, strokes in saved:
            old.save_route_snapshot(kept.data, region, name, strokes)
        kept.save()
        return home or self.home

    def file(self, data, name="路线.apbroute.json"):
        path = self.root / name
        path.write_bytes(data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode())
        return path

    def route(self, strokes=(FAR,), region="xysg", **more):
        return dict(app="APbetterMap", kind="route", version=2, region=region, strokes=list(strokes), **more)

    def refused(self, data, word, name="路线.apbroute.json"):
        with self.assertRaises(Bad) as caught:
            bring.from_file(self.file(data, name))
        self.assertIn(word, str(caught.exception))


class SourceTests(ImportCase):
    def test_a_whole_old_folder(self):
        """画着的、存过的都在，点和旧软件存的一个不差；旧软件的文件一个字节都没动。"""
        self.install(saved=[("fls", "上山", [DOWN])])
        before = digest(self.home)
        found, same, _ = bring.from_folder(self.home)
        self.assertEqual({"xysg": 1, "fls": 2}, {region: sum(one.region == region for one in found) for region in ("xysg", "fls")})
        self.assertEqual(0, same)
        self.assertEqual({"上山"}, {one.name for one in found if one.points == tuple(map(tuple, DOWN["points"]))})
        self.assertEqual([tuple(map(tuple, FAR["points"]))], [one.points for one in found if one.region == "xysg"])
        self.assertFalse(any(one.why for one in found))
        self.assertEqual(before, digest(self.home))

    def test_any_folder_near_it_will_do(self):
        """他可能点进了 data，也可能只点到外面一层。直接点 user.json 也行。"""
        self.install()
        want = bring.from_folder(self.home)
        self.assertEqual(want, bring.from_folder(self.home / "data"))
        self.assertEqual(want, bring.from_folder(self.root))
        self.assertEqual(want, bring.from_file(self.home / "data" / "user.json"))

    def test_a_broken_save_falls_back_to_its_own_copy(self):
        """旧软件自己也是这样：存档坏了就用旁边的备份。两份都坏才说坏了。"""
        self.install()
        self.install()                                              # 存第二次才有备份
        (self.home / "data" / "user.json").write_text("{坏", "utf-8")
        self.assertEqual(2, len(bring.from_folder(self.home)[0]))
        (self.home / "data" / "user.json.bak").write_text("{坏", "utf-8")
        with self.assertRaisesRegex(Bad, "坏了"):
            bring.from_folder(self.home)

    def test_a_save_that_is_not_a_save_falls_back_too(self):
        """存档里只剩一个 null：旧软件照样改用备份。用了备份要说一声，它可能旧一点。"""
        self.install()
        self.install(drawings={"xysg": [FAR]})                      # 备份里是上一次的
        self.assertFalse(bring.from_folder(self.home).spare)
        for text in ("null", "[]", "3"):
            (self.home / "data" / "user.json").write_text(text, "utf-8")
            took = bring.from_folder(self.home)
            self.assertEqual((2, True), (len(took.lines), took.spare))
            self.assertEqual({"xysg": 1, "fls": 1}, {region: len(rows) for region, rows in old.UserStore(self.home / "data" / "user.json").data["drawings"].items() if rows})
        (self.home / "data" / "user.json").write_text("null", "utf-8")
        (self.home / "data" / "user.json.bak").unlink()
        with self.assertRaisesRegex(Bad, "不是更好的地图"):
            bring.from_folder(self.home)

    def test_the_wrong_folder(self):
        (self.root / "别的").mkdir()
        with self.assertRaisesRegex(Bad, "没有找到"):
            bring.from_folder(self.root / "别的")

    def test_a_route_file(self):
        path = self.root / "给你.apbroute.json"
        old.write_route_file(path, "fls", [FAR, UP], name="上山")
        found, *_ = bring.from_file(path)
        self.assertEqual([("上山 1", "fls"), ("上山 2", "fls")], [(one.name, one.region) for one in found])
        self.assertEqual([tuple(map(tuple, each["points"])) for each in (FAR, UP)], [one.points for one in found])

    def test_a_file_without_a_name_is_called_after_the_file(self):
        for data in (dict(self.route(), version=1), self.route(name="")):
            self.assertEqual(["我画的"], [one.name for one in bring.from_file(self.file(data, "我画的.apbroute.json"))[0]])

    def test_the_routes_that_came_with_the_old_app(self):
        """旧软件自带的七份，它自己的标号跟着走。"""
        shipped = sorted((Path(old.__file__).parents[1] / "assets" / "routes").glob("*.json"))
        self.assertEqual(7, len(shipped))
        for path in shipped:
            data = json.loads(path.read_text("utf-8"))
            found, *_ = bring.from_file(path)
            self.assertEqual([each["points"] for each in data["strokes"]], [[list(p) for p in one.points] for one in found])
            self.assertFalse([one for one in found if one.why])
        self.assertTrue(any(one.name.endswith(" B2") for one in bring.from_file(shipped[2])[0]))

    def test_a_progress_export(self):
        self.install(saved=[("fls", "上山", [DOWN])])
        out = self.root / "进度.json"
        old.UserStore(self.home / "data" / "user.json").export_to(out)
        self.assertEqual(bring.from_folder(self.home), bring.from_file(out))

    def test_a_share_code(self):
        """分享码里的点是旧软件自己解出来的那一份。从评论里连着别的话一起复制也认。"""
        code = old.encode_share_code("xysg", [FAR, UP], name="上山")
        want = old.decode_share_code(code)["xysg"]
        for text in (code, f"  {code}\n", f"新芽的线：{code}，拿去用"):
            found, *_ = bring.from_code(text)
            self.assertEqual(["上山 1", "上山 2"], [one.name for one in found])
            self.assertEqual([tuple(map(tuple, each["points"])) for each in want], [one.points for one in found])
        path = self.file(code.encode(), "码.txt")
        self.assertEqual(bring.from_code(code), bring.from_file(path))
        self.assertEqual(3, len(bring.from_code(code + " " + old.encode_share_code("fls", [DOWN]))[0]))

    def test_the_same_line_is_listed_once(self):
        """旧软件「存一份」是把图上的线照抄一遍：两份只列有名字的那份。"""
        self.install(saved=[("xysg", "上山", [FAR])])
        found, same, _ = bring.from_folder(self.home)
        self.assertEqual(["上山"], [one.name for one in found if one.region == "xysg"])
        self.assertEqual(1, same)

    def test_a_save_copied_many_times_is_still_small(self):
        """画了 60 条、存过 20 份：一样的先并掉再数，还是 60 条。去不了的图也一样。"""
        for region in ("xysg", "xll"):
            strokes = [stroke((100 + 5 * k, 200), (300 + 5 * k, 600)) for k in range(60)]
            home = self.install(self.root / region, {region: strokes}, [(region, f"第 {k} 份", strokes) for k in range(20)])
            found, same, _ = bring.from_folder(home)
            self.assertEqual((60, 1200), (len(found), same))

    def test_the_strokes_of_one_route_are_marked(self):
        """几笔画成一条的，搬过来是几条：清单要说一声。没起名字的，本来就是一笔一笔画的，不用说。"""
        self.install(drawings={"xysg": [FAR, UP]}, saved=[("fls", "上山", [UP, DOWN]), ("fls", "下山", [FAR])])
        self.assertEqual({"上山 1", "上山 2"}, {one.name for one in bring.from_folder(self.home).lines if one.part})

    def test_a_line_without_a_name_says_where_it_starts(self):
        """画了几十条都没起名字：名字里带上起点旁边的传送点，才分得出哪条是哪条。"""
        with patch.object(bring.place_text, "beside", lambda region, x, y: {"xysg": "唤雷遗迹", "fls": "很长" * 20}[region]):
            found = bring.from_file(self.file(self.route([FAR, UP]), "a.apbroute.json")).lines
            self.assertEqual(["a 1", "a 2"], [one.name for one in found])
            found = bring.from_code(old.encode_share_code("xysg", [FAR, UP])).lines
            self.assertEqual(["旧地图的线 1（唤雷遗迹一带）", "旧地图的线 2（唤雷遗迹一带）"], [one.name for one in found])
            self.assertEqual(["旧地图的线"], [one.name for one in bring.from_code(old.encode_share_code("fls", [FAR])).lines])


class BadTests(ImportCase):
    def test_not_a_route_at_all(self):
        self.refused(b"\x00\xff\x00", "坏了")
        self.refused(b"", "坏了")
        self.refused(b'{"a":', "坏了")
        self.refused(b"[" * 200000, "坏了")
        self.refused(b'{"a": ' + b"9" * 5000 + b"}", "坏了")
        for data in ([], 3, None, "字", {}, {"name": "别的软件"}, {"app": "别的", "kind": "route", "version": 2, "strokes": []}):
            self.refused(data, "不是更好的地图")
        self.refused(dict(kind=old.MARKER_KIND, version=1, region="xysg", markers=[]), "标点")
        self.refused(b"\xff\xfe", "坏了", "码.txt")

    def test_a_newer_format(self):
        """认不出的新格式不猜，叫他先更新。"""
        self.refused(dict(self.route(), version=3), "新版本")
        self.refused(dict(kind=old.EXPORT_KIND, version=2, drawings={}), "新版本")
        for version in ("2", None, True, 2.0, -1):
            self.refused(dict(self.route(), version=version), "不是更好的地图")
        with self.assertRaisesRegex(Bad, "新版本"):
            bring.from_code("APBR2:abcd")

    def test_a_huge_file_is_never_read_in(self):
        path = self.root / "大.json"
        with path.open("wb") as out:
            out.truncate(60 << 20)
        with patch.object(bring.json, "loads") as parse, self.assertRaisesRegex(Bad, "太大.*60 MB"):
            bring.from_file(path)
        parse.assert_not_called()

    def test_too_many_lines(self):
        strokes = [dict(FAR, points=[[k, 1], [k, 900]]) for k in range(bring.MAX_LINES + 1)]
        self.refused(self.route(strokes), f"一次最多 {bring.MAX_LINES} 条")
        self.assertEqual(bring.MAX_LINES, len(bring.from_file(self.file(self.route(strokes[1:])))[0]))

    def test_a_flood_stops_early(self):
        """故意塞了几百万条的：数到上限就停，不等全看完。"""
        with patch.object(bring, "_one", wraps=bring._one) as one:
            self.refused(dict(saved_routes={"xysg": [0] * 10 ** 6}), "一次最多", "存档.json")
            self.refused(dict(drawings={"xysg": [dict(UP, points=[[1, 2], [3, 900]])] * 100000}), "一次最多", "存档.json")
        self.assertLess(one.call_count, 60000)

    def test_a_flood_of_codes(self):
        """几百个字一段的码能解出两三百条线：一段段数着来，超了马上停。一样的码只解一次。"""
        codes = [old.encode_share_code("xysg", [dict(UP, id=f"{k}-{n}", points=[[k, n], [k, n + 900]]) for n in range(200)]) for k in range(8)]
        with patch.object(old, "decode_share_route", wraps=old.decode_share_route) as decode:
            self.assertEqual(200, len(bring.from_code(" ".join(codes[:1] * 200)).lines))
            self.assertEqual(1, decode.call_count)
            with self.assertRaisesRegex(Bad, "一次最多"):
                bring.from_code(" ".join(codes * 20))
            self.assertEqual(1 + 6, decode.call_count)
            with self.assertRaisesRegex(Bad, f"一次最多 {bring.MAX_CODES} 段"):
                bring.from_code(" ".join(f"APBR1:{k}" for k in range(bring.MAX_CODES + 1)))
            self.assertEqual(1 + 6, decode.call_count)

    def test_codes_full_of_points(self):
        """点多的也要停：几十段码能解出几百万个点。"""
        long = [dict(UP, id=str(n), points=[[n, n], [n, n + 1]] * 1500) for n in range(5)]
        codes = [old.encode_share_code("xysg", [dict(each, points=[[x + k, y] for x, y in each["points"]]) for each in long]) for k in range(20)]
        with patch.object(old, "decode_share_route", wraps=old.decode_share_route) as decode, self.assertRaisesRegex(Bad, "点太多"):
            bring.from_code(" ".join(codes))
        self.assertEqual(bring.MAX_CODE_POINTS // 15000 + 1, decode.call_count)

    def test_a_text_file_is_small(self):
        """分享码一段不到一千个字，存成 .txt 也没多大。"""
        self.refused(b"x" * (bring.MAX_TEXT + 1), f"最多收 {bring.MAX_TEXT >> 20} MB", "码.txt")

    def test_every_bad_line_says_why_and_the_good_one_stays(self):
        """一条条核对，哪条不行说哪条，别的照样能用。"""
        big = [[k % 100, k // 100] for k in range(bring.MAX_POINTS + 1)]
        long = [[(k % 2) * 8000, k] for k in range(100)]
        cases = {"读不出来": ([[1, 2], [3]], [[1, 2], [3, "4"]], [[1, 2], [3, True]], [[1, 2], None], "字", None, [[1, 2], [3, float("nan")]], [[1, 2], [3, float("inf")]], [[1, 2], [10 ** 400, 3]]),
                 "地图外面": ([[1, 2], [8192.5, 3]], [[-1, 2], [3, 4]], [[1, 2], [3, 10 ** 300]]),
                 "只有一个点": ([], [[1, 2]], [[5, 5], [5, 5]]), "点太多": (big,), "太长": (long,)}
        for word, samples in cases.items():
            for points in samples:
                with self.subTest(word, points=str(points)[:60]):
                    good, bad = bring.from_file(self.file(self.route([FAR, dict(UP, points=points)])))[0]
                    self.assertEqual("", good.why)
                    self.assertIn(word, bad.why)
        for each in (None, 3, [], {}):
            self.assertIn("读不出来", bring.from_file(self.file(self.route([FAR, each])))[0][1].why)

    def test_the_very_edge_is_still_on_the_map(self):
        """旧软件画到边上会夹在 8192，新软件只收到 8192 以内：挪一丝，不说人家画在外面。"""
        one, = bring.from_file(self.file(self.route([dict(FAR, points=[[0, 0], [8192, 8192.0]])])))[0]
        self.assertEqual("", one.why)
        self.assertLess(math.dist(one.points[1], (8192, 8192)), .1)
        self.assertTrue(all(0 <= v < 8192 for p in one.points for v in p))

    def test_maps_it_cannot_fly(self):
        self.assertIn("夏露露村", bring.from_file(self.file(self.route(region="xll")))[0][0].why)
        for region in ("新地图", "../../外面", 3, None, []):
            one, = bring.from_file(self.file(self.route(region=region)))[0]
            self.assertIn("哪张图", one.why)
        self.install(drawings={"xysg": [FAR]})
        path = self.home / "data" / "user.json"
        data = json.loads(path.read_text("utf-8"))
        data["drawings"].update({"新地图": [UP], "fls": "坏的"})
        path.write_text(json.dumps(data), "utf-8")
        found = bring.from_folder(self.home)[0]
        self.assertEqual({"xysg": 0, "新地图": 1, "fls": 1}, {one.region: bool(one.why) for one in found})

    def test_nothing_drawn(self):
        self.install(drawings={})
        with self.assertRaisesRegex(Bad, "没有画过"):
            bring.from_folder(self.home)
        self.refused(self.route([]), "没有画过")
        self.refused(dict(self.route(), strokes=None), "读不出来")

    def test_codes_that_do_not_work(self):
        code = old.encode_share_code("xysg", [FAR])
        for text, word in (("", "APBR1"), ("你好", "APBR1"), (code[:-9], "没复制全"), ("APBR1:!!", "没复制全"), ("APBM1:abc", "标点"), (code + "x" * 2000, "没复制全")):
            with self.subTest(text[:12]), self.assertRaisesRegex(Bad, word):
                bring.from_code(text)
        with self.assertRaises(Bad):
            bring.from_code("字" * 10 ** 6)

    def test_a_locked_or_missing_file(self):
        with self.assertRaisesRegex(Bad, "读不了"):
            bring.from_file(self.root / "没有.json")
        path = self.file(self.route())
        with patch.object(Path, "open", side_effect=PermissionError(13, "拒绝访问")), self.assertRaisesRegex(Bad, "读不了"):
            bring.from_file(path)

    def test_names_from_strangers(self):
        """名字会变成文件名：路径、控制符、倒着写的字都去掉，剩下的一定存得了。"""
        for name in ("..\\..\\外面", "C:/Windows/x", "con", "a\x00b\u202eexe.\u200b", "." * 50, "字" * 500, "x.track", "<img src=x>", 3, None, "\ud800", "  ", "nul.txt"):
            with self.subTest(repr(name)):
                one, = bring.from_file(self.file(json.dumps(self.route(name=name)).encode(), "它.apbroute.json"))[0]
                self.assertEqual("", line_store.wrong_name(one.name))
                self.assertEqual(one.name, Path(one.name).name)
                self.assertTrue(one.name.isprintable())

    def test_marks_from_strangers(self):
        """一笔的标号也会进名字：旧软件自己最多 8 个字，长的截掉，原来的名字还看得见。"""
        for mark in ("标" * 40, "标" * 39, "a.track", "上.keysxxx", "../..", "con", "x\x00y", "\ud800", 3, None):
            with self.subTest(repr(mark)):
                first, second = bring.from_file(self.file(json.dumps(self.route([dict(FAR, label=mark), UP], name="名" * 40)).encode())).lines
                for one in (first, second):
                    self.assertEqual("", line_store.wrong_name(one.name))
                    self.assertTrue(one.name.startswith("名" * 30))
        self.assertTrue(bring.from_file(self.file(self.route([dict(FAR, label="标" * 40), UP], name="上山"))).lines[0].name.endswith("上山 " + "标" * 8))


class FindTests(ImportCase):
    def test_only_looks_for_that_one_file(self):
        """只看有没有旧软件的存档：一份存档都不打开，别的文件夹也不翻。"""
        self.install()
        deep = self.root / "别的" / "里面" / "APbetterMap"
        self.install(deep)
        with patch.object(bring, "_parents", lambda: [self.root, self.root, self.root / "没有"]), patch.object(bring, "_installed", lambda: [self.home]), \
                patch.object(Path, "open", side_effect=AssertionError("不该打开")):
            self.assertEqual([self.home], bring.find())

    def test_folders_that_were_renamed_or_unzipped(self):
        for name in ("APbetterMap-v1.8.1-win64", "蓝原更好的地图", "别的"):
            self.install(self.root / name)
        self.install(self.root / "APbetterMap-v1.7.9-win64-full" / "APbetterMap")      # 压缩包里自己套着一层，「全部解压」出来就是这样
        with patch.object(bring, "_parents", lambda: [self.root]), patch.object(bring, "_installed", lambda: []):
            self.assertEqual({"APbetterMap-v1.8.1-win64", "蓝原更好的地图", "APbetterMap-v1.7.9-win64-full/APbetterMap"},
                             {path.relative_to(self.root).as_posix() for path in bring.find()})

    def test_the_usual_places_can_be_asked(self):
        """真去问这台电脑有哪些常见的地方，不往里看。"""
        self.assertTrue(all(isinstance(path, Path) for path in (*bring._parents(), *bring._installed())))


class KnownTests(ImportCase):
    def test_brought_twice(self):
        """导过的认得出来，改了名也认得；从分享码来的同一条也认得。"""
        found, *_ = bring.from_file(self.file(self.route([FAR, UP], name="上山")))
        self.assertEqual(["", ""], bring.known(self.folder, found))
        line_store.save_all(self.folder, [Line(line_route.from_line(named(), found[0].points), found[0].points, name="改过名")])
        self.assertEqual(["改过名", ""], bring.known(self.folder, found))
        again, *_ = bring.from_code(old.encode_share_code("xysg", [FAR, UP]))
        self.assertEqual(["改过名", ""], bring.known(self.folder, again))
        other, *_ = bring.from_file(self.file(self.route([FAR], "fls")))
        self.assertEqual([""], bring.known(self.folder, other), "同样的点，另一张图")


class SaveTests(ImportCase):
    def lines(self, *names, region="xysg"):
        return [Line(drawn(region).route, drawn(region).drawn, name=name) for name in names]

    def test_same_name_gets_a_number(self):
        line_store.save(self.folder, drawn(), "上山")
        kept = line_store.save_all(self.folder, [*self.lines("上山", "上山", "字" * 40, "字" * 40), *self.lines("上山", region="fls")])
        self.assertEqual(["上山 2", "上山 3", "字" * 40, "字" * 38 + " 2", "上山"], [each.name for each in kept])
        self.assertEqual({"上山", "上山 2", "上山 3", "字" * 40, "字" * 38 + " 2"}, {each.name for each in line_store.lines(self.folder, "xysg")[0]})
        self.assertEqual(set(kept), {each for region in ("xysg", "fls") for each in line_store.lines(self.folder, region)[0]} - {each for each in line_store.lines(self.folder, "xysg")[0] if each.name == "上山"})

    def test_a_recording_keeps_its_name(self):
        for suffix in (".keys.json", ".track.json"):
            path = self.folder / "xysg" / f"录的{suffix}"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("录制", "utf-8")
        self.assertEqual("录的 2", line_store.save_all(self.folder, self.lines("录的"))[0].name)
        self.assertEqual("录制", (self.folder / "xysg" / "录的.track.json").read_text("utf-8"))

    def test_all_or_nothing(self):
        """写到一半满了、换上去的时候出错了：一条都不留，原来的一字节没变。"""
        line_store.save(self.folder, drawn(), "上山")
        before = digest(self.folder)
        for where in ("write", "replace_file"):
            real, calls = getattr(line_store, where), []

            def full(*what, **how):
                calls.append(what)
                if len(calls) == (3 if where == "write" else 3 * 2 + 4):
                    raise OSError(28, "磁盘空间不足")
                return real(*what, **how)
            with self.subTest(where), patch.object(line_store, where, full), self.assertRaises(OSError):
                line_store.save_all(self.folder, self.lines("一", "二", "三"))
            self.assertEqual(before, digest(self.folder))
            self.assertEqual(["上山"], [each.name for each in line_store.lines(self.folder, "xysg")[0]])

    def test_undoing_goes_on_when_one_file_is_stuck(self):
        """退回时有一个被别的软件占着：先等一等，还是不行也接着删别的，并且说清楚留下了哪条。"""
        line_store.save(self.folder, drawn(), "上山")
        before = digest(self.folder)
        real, unlink, moves = line_store.replace_file, Path.unlink, []

        def refused(source, target):
            moves.append(target)
            if len(moves) == 3 * 2 + 5:
                raise PermissionError(13, "拒绝访问")
            return real(source, target)
        for free_after in (2, 10 ** 9):
            moves.clear()
            tries = []

            def stuck(path, *how, **more):
                if path.name == "一.json" and path.parent.parent == self.folder:
                    tries.append(path)
                    if len(tries) <= free_after:
                        raise PermissionError(32, "另一个程序正在使用此文件")
                return unlink(path, *how, **more)
            with self.subTest(free_after), patch.object(line_store, "replace_file", refused), patch.object(Path, "unlink", stuck), \
                    patch.object(line_store, "sleep") as nap, self.assertRaises(OSError) as caught:
                line_store.save_all(self.folder, self.lines("一", "二", "三"))
            self.assertTrue(nap.called)
            if free_after == 2:
                self.assertEqual(13, caught.exception.errno)
                self.assertEqual(before, digest(self.folder))
            else:
                self.assertIsInstance(caught.exception, line_store.Stuck)
                self.assertEqual((["一"], 13), (caught.exception.names, caught.exception.__cause__.errno))
                self.assertEqual({"上山", "一"}, {each.name for each in line_store.lines(self.folder, "xysg")[0]})

    def test_the_run_can_fly_it(self):
        from src.kibo.route import Route
        kept, = line_store.save_all(self.folder, self.lines("上山"))
        path = line_store.path_of(self.folder, kept)
        self.assertEqual("xysg", Route.load(path).region)
        self.assertTrue(path.with_suffix(".track.json").exists())
        self.assertRegex(kept.made, r"^\d{4}-\d\d-\d\dT")


if __name__ == "__main__":
    unittest.main()
