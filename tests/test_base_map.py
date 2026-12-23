"""换底图的两个工具：切块、对齐、找不同、抽样、判定位对错。全用编造的小图和假日志。"""
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from tools import build_base_map as B
from tools import compare_base_map as C

mapdata, loc = C.mapdata, C.loc


def scenery(size, seed=1):
    """大小纹理都有的假地图。只有细纹理时，缩小八倍就什么都不剩了。"""
    rng = np.random.default_rng(seed)
    image = np.full((size, size, 3), 128., np.float32)
    for sigma, gain in ((2, 60), (9, 300), (40, 1500)):
        image += cv2.GaussianBlur(rng.normal(0, 1, (size, size, 3)).astype(np.float32), (0, 0), sigma) * gain
    return np.clip(image, 0, 255).astype(np.uint8)


def few_colours(image):
    """仿照现在的瓦片：颜色压到几十种，留下色块。"""
    return (image // 12 * 12 + 6).astype(np.uint8)


def minimap(canvas, x, y, scale=1.74):
    """站在 (x, y) 时屏幕上的小地图：圆里是地图，圆边一圈亮线。"""
    width, height = loc.FRAME_SIZE
    cx, cy = loc.CENTER
    view = np.float32([[scale, 0, x - cx * scale], [0, scale, y - cy * scale]])
    frame = cv2.warpAffine(canvas, view, (width, height), flags=cv2.INTER_AREA | cv2.WARP_INVERSE_MAP)
    disc = np.zeros((height, width), np.uint8)
    cv2.circle(disc, (cx, cy), loc.RADIUS, 1, -1)
    frame[disc == 0] = 70
    cv2.circle(frame, (cx, cy), loc.RADIUS, (235, 235, 235), 2, cv2.LINE_AA)
    return frame


class Folder(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def save(self, name, image):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        mapdata.imwrite_any(path, image)
        return path


class Cutting(Folder):
    def test_numbering_and_picture_survive(self):
        image = scenery(512)
        info = B.build(self.save("full.png", image), self.root / "out", size=512)
        names = sorted(p.name for p in (self.root / "out").iterdir())
        self.assertEqual(names, ["-1_-1.webp", "-1_0.webp", "0_-1.webp", "0_0.webp"])
        self.assertEqual((info["tiles"], info["bytes"]),
                         (4, sum(p.stat().st_size for p in (self.root / "out").iterdir())))
        corner = mapdata.read_image(self.root / "out" / "0_-1.webp")     # 横着数第 0 块、竖着数第 -1 块：右上角
        self.assertLess(cv2.absdiff(corner, image[:256, 256:]).mean(), 4)
        self.assertLess(cv2.absdiff(C.read_canvas(self.root / "out", size=512), image).mean(), 4)

    def test_almost_opaque_is_fine_but_holes_are_not(self):
        """游戏贴图的透明度是 254 到 255，丢掉就行；真有透明的地方就不是整幅底图。"""
        solid = np.dstack([scenery(512), np.full((512, 512), 254, np.uint8)])
        self.assertEqual(B.build(self.save("solid.png", solid), self.root / "a", size=512)["tiles"], 4)
        solid[100:140, 100:140, 3] = 0
        for name, image in (("hole.png", solid), ("small.png", scenery(300))):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                B.build(self.save(name, image), self.root / "b", size=512)
        self.assertFalse((self.root / "b").exists())

    def test_both_kinds_in_one_folder(self):
        """换图时两种瓦片放在同一个文件夹里，各读各的；少一块就报出来。"""
        old, new = np.full((512, 512, 3), 40, np.uint8), np.full((512, 512, 3), 200, np.uint8)
        for x, y, tile in B.cut(old):
            self.save(f"t/{x}_{y}.png", tile)
        self.assertEqual(C.read_canvas(self.root / "t", ".webp", 512).mean(), 40)
        B.build(self.save("new.png", new), self.root / "t", size=512)
        self.assertEqual(round(C.read_canvas(self.root / "t", ".png", 512).mean()), 40)
        self.assertEqual(round(C.read_canvas(self.root / "t", ".webp", 512).mean()), 200)
        for path in (self.root / "t").glob("0_0.*"):
            path.unlink()
        with self.assertRaises(SystemExit):
            C.read_canvas(self.root / "t", ".png", 512)


class Comparing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = scenery(1536)

    def moved(self, scale=1., dx=0., dy=0.):
        half = 768
        view = np.float32([[scale, 0, half - half*scale + dx], [0, scale, half - half*scale + dy]])
        return cv2.warpAffine(self.image, view, (1536, 1536), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT)

    def test_same_picture(self):
        got = C.fit(C.blocks(self.image, few_colours(self.image)))
        self.assertLess(abs(got["dx"]) + abs(got["dy"]), .05)
        self.assertAlmostEqual(got["scale"], 1, delta=2e-4)
        self.assertLess(got["worst"], .3)

    def test_shift_and_scale_are_told_apart(self):
        got = C.fit(C.blocks(self.image, self.moved(dx=3, dy=-2)))
        self.assertAlmostEqual(got["dx"], 3, delta=.1)
        self.assertAlmostEqual(got["dy"], -2, delta=.1)
        self.assertAlmostEqual(got["scale"], 1, delta=3e-4)
        got = C.fit(C.blocks(self.image, self.moved(scale=1.004)))
        self.assertAlmostEqual(got["scale"], 1.004, delta=5e-4)
        self.assertLess(abs(got["dx"]) + abs(got["dy"]), .15)

    def test_only_real_changes_count(self):
        """压颜色留下的色块不算不同；换了一块内容、或整块变了颜色才算。"""
        self.assertEqual(C.odd_cells(self.image, few_colours(self.image)), [])
        other = self.image.copy()
        other[512:704, 256:448] = scenery(192, seed=9)
        other[1024:1152, 1024:1152] = np.clip(other[1024:1152, 1024:1152].astype(int) + 40, 0, 255)
        boxes = C.odd_cells(self.image, other)
        self.assertEqual(len(boxes), 2)
        for (left, top, width, height), (x, y) in zip(sorted(boxes), ((352, 608), (1088, 1088))):
            self.assertTrue(left <= x < left + width and top <= y < top + height)


    def test_flipped_decisions_are_counted(self):
        """随包路线和群落点上，障碍、水面的判断翻了几处；结果要能存成 json。"""
        from src.kibo.obstacles import Obstacles
        clear, flooded = np.zeros((2048, 2048), bool), np.ones((2048, 2048), bool)
        fake = {"旧": (Obstacles(clear, .25), clear), "新": (Obstacles(clear, .25), flooded)}
        with patch.object(C, "decisions", lambda canvas, region: fake[canvas]):
            got = json.loads(json.dumps(C.changed_decisions("旧", "新", "xysg"), allow_nan=False))
        self.assertEqual((got["障碍"]["变了"], got["水面"]["变了"], got["水面"]["重合"]), (0, 1, 0))
        flips = [v for v in got.values() if isinstance(v, int)]
        self.assertEqual(flips[:2], [0, 0])
        self.assertGreater(flips[2], 100)          # 每个点下面都变成了水


class Colours(Folder):
    def test_quarter_is_what_obstacles_see(self):
        """单独存的那张颜色图，必须和避障现在从缓存里算出来的一模一样。"""
        from src.kibo import obstacles
        canvas = few_colours(scenery(1024))
        cache = "apmap/maps/cache/xysg_z7_d2"
        self.save(cache + ".png", cv2.resize(canvas, (512, 512), interpolation=cv2.INTER_AREA))
        self.save(cache + "_mask.png", np.full((512, 512), 255, np.uint8))
        with patch.object(obstacles, "ROOT", self.root):
            np.testing.assert_array_equal(obstacles.raster("xysg")[0], C.quarter(canvas))


class Sampling(Folder):
    def rows(self, count, terrain="水面", region="xysg", run="a"):
        return [dict(run=run, file=f"{run}/{terrain}{i}.jpg", region=region, terrain=terrain, x=i * 20., y=0.)
                for i in range(count)]

    def test_spread_ignores_order_and_repeats(self):
        rows = self.rows(40)
        got = C.spread(rows)
        self.assertEqual(got, C.spread(rows[::-1]))
        self.assertEqual(len({r["x"] // C.CELL_PX for r in got}), len(got))
        self.assertNotEqual([r["x"] for r in got], sorted(r["x"] for r in got))   # 不是从头挨着取
        self.assertEqual(len(C.spread(rows + self.rows(40, run="b"))), 2 * len(got))   # 另一趟飞过同一处，光线朝向都不同

    def test_terrain_name(self):
        name = C.terrain_name
        self.assertEqual(name({"城区": .15, "雪山": .9, "水面": .9, "森林": .9}), "城区")
        self.assertEqual(name({"城区": 0, "雪山": .3, "水面": .5, "森林": 0}), "雪山")
        self.assertEqual(name({"城区": 0, "雪山": 0, "水面": .4, "森林": .6}), "水面")
        self.assertEqual(name({"城区": 0, "雪山": 0, "水面": .3, "森林": .5}), "森林")
        self.assertEqual(name({"城区": 0, "雪山": 0, "水面": .3, "森林": .3}), "其他")

    def test_terrain_share_from_colour(self):
        canvas = np.zeros((1024, 1024, 3), np.uint8)
        canvas[:, :512] = (150, 140, 40)       # 青蓝：水
        canvas[:, 512:] = (50, 100, 60)        # 深绿：林
        shares = C.terrain_shares(canvas, "xysg")
        self.assertEqual([C.terrain_name({k: v[64, j] for k, v in shares.items()}) for j in (30, 98)], ["水面", "森林"])

    def test_positions_from_log(self):
        """原尺寸画面没记坐标，用前后两拍插值；丢定位那几张也一样，隔得越久放得越宽。"""
        fix = dict(located=True, region="xysg")
        log = [dict(t=1, frame=0, x=100, y=100, **fix), dict(t=2, probe_frame="probe_0001.jpg"),
               dict(t=3, type="flight", region="xysg", located_fix=True, x=140, y=100),
               dict(t=4, still="loss_map_01"), dict(t=5, still="recovery_x"),
               dict(t=6, frame=1, x=200, y=100, **fix),
               dict(t=7, probe_burst="probe_0001_burst", frames=[
                   dict(t=6.5, x=210, y=100, file="0000.jpg", **fix), dict(t=6.6, located=False, file="0001.jpg")]),
               dict(t=8, frame=2, located=False, region=None, x=None, y=None),
               dict(t=99, probe_frame="probe_0002.jpg")]
        for name in ("frames/000000.jpg", "frames/000001.jpg", "frames/000002.jpg", "probe_0001.jpg", "probe_0002.jpg",
                     "loss_map_01.jpg", "recovery_x.jpg", "probe_0001_burst/0000.jpg", "probe_0001_burst/0001.jpg"):
            self.save(f"run/{name}", np.zeros((4, 4, 3), np.uint8))
        (self.root / "run" / "log.jsonl").write_text(
            "\n".join(json.dumps(r) for r in log) + '\n{"t": 100, "fra', encoding="utf-8")   # 尾行没写完也要能读
        got = {r["file"]: (r["kind"], r["x"], r["y"], r["slack"]) for r in C.frames_in(self.root / "run")}
        self.assertEqual(got, {
            "run/frames/000000.jpg": ("缩小", 100, 100, 0), "run/frames/000001.jpg": ("缩小", 200, 100, 0),
            "run/probe_0001.jpg": ("原尺寸", 120, 100, 20), "run/loss_map_01.jpg": ("丢定位", 160, 100, 30),
            "run/probe_0001_burst/0000.jpg": ("密帧", 210, 100, 0)})

    def test_bigmap_shots_belong_to_where_we_landed(self):
        log = [dict(t=1, frame=0, located=True, region="fls", x=1, y=1), dict(t=2, still="teleport_drag_00"),
               dict(t=3, still="teleport_drag_01"), dict(t=9, frame=1, located=True, region="xysg", x=5, y=5),
               dict(t=20, still="teleport_drag_00"), dict(t=21, still="recovery_a"),
               dict(t=29, frame=2, located=True, region="fls", x=5, y=5), dict(t=30, still="teleport_drag_02")]
        for name in ("teleport_drag_00", "teleport_drag_01", "teleport_drag_02", "recovery_a"):
            self.save(f"run/{name}.jpg", np.zeros((4, 4, 3), np.uint8))
        (self.root / "run" / "log.jsonl").write_text("\n".join(map(json.dumps, log)), encoding="utf-8")
        self.assertEqual({p.stem: region for p, region in C.shots_in(self.root / "run")},
                         {"teleport_drag_00": "fls", "teleport_drag_01": "xysg"})

    def test_player_settings_are_never_read(self):
        """几个线程一起裁图时也不许读到玩家的设置。"""
        def forbidden(*_):
            raise AssertionError("读了玩家的设置")
        with patch.object(C.capture, "load", forbidden), ThreadPoolExecutor(8) as pool:
            self.assertEqual(list(pool.map(lambda _: C.grab(np.zeros((360, 640, 3), np.uint8)), range(200))), [None] * 200)

    def test_lost_crop_goes_back_to_the_same_circle(self):
        disc = np.zeros((184, 184, 3), np.uint8)
        cv2.circle(disc, (92, 92), 6, (255, 255, 255), -1)
        frame = C.whole_minimap(disc)
        self.assertEqual(frame.shape[1::-1], loc.FRAME_SIZE)
        y, x = np.nonzero(frame[:, :, 0] > 128)
        self.assertLess(np.hypot(x.mean() - loc.CENTER[0], y.mean() - loc.CENTER[1]), 1.5)


class Locating(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.image = image = scenery(1024, seed=3)
        with patch.object(mapdata, "SIZE", 1024):
            cls.matchers = {name: loc.Matcher({"xysg": C.base(canvas)})
                            for name, canvas in (("现用", few_colours(image)), ("原版", image))}
        cls.frame = minimap(image, 480, 560)
        cls.sample = dict(region="xysg", x=486., y=552., slack=0)

    def test_both_maps_find_the_same_place(self):
        self.assertTrue(loc.minimap_visible(self.frame))
        for name, matcher in self.matchers.items():
            with self.subTest(name=name):
                got = C.locate(matcher, self.frame, self.sample, None)
                self.assertEqual(C.judge(got["vote"], self.sample), "命中")
                self.assertLess(np.hypot(got["vote"][1] - 480, got["vote"][2] - 560), 5)
                self.assertLess(np.hypot(got["near"][0] - 480, got["near"][1] - 560), 5)
                self.assertGreater(got["near"][2], loc.TRACK_SCORE)
                self.assertGreater(got["detail"], .5)
                json.dumps(got, allow_nan=False)

    def test_replay_follows_a_flight(self):
        """从已认准的位置起，每秒 5 张往东飞；两套底图都要一路跟住，中间黑一张也能接回来。"""
        with patch.object(mapdata, "SIZE", 1024):
            frames = [(i * .2, minimap(self.image, 400 + 10 * i, 560)) for i in range(8)]
        frames[4] = (.8, np.zeros_like(self.frame))
        for name, matcher in self.matchers.items():
            with self.subTest(name=name):
                path = C.replay(matcher, frames, "xysg", loc.Fix("xysg", 400, 560, 1.74, .8, .2))
                self.assertIsNone(path[4])
                for i in (0, 1, 2, 3, 5, 6, 7):
                    self.assertLess(np.hypot(path[i][0] - 400 - 10 * i, path[i][1] - 560), 5)

    def test_judge(self):
        def vote(x, y, region="xysg"):
            return [region, x, y, 1.74, .8, .2]
        for answer, value in (("没认出", None), ("命中", vote(486, 590)), ("偏了", vote(486, 600)),
                              ("认错", vote(486, 700)), ("认错", vote(486, 552, "fls"))):
            with self.subTest(answer=answer):
                self.assertEqual(C.judge(value, self.sample), answer)
        self.assertEqual(C.judge(vote(486, 600), dict(self.sample, slack=30)), "命中")

    def test_summary_counts_each_map_and_names_the_flips(self):
        good, bad = ["xysg", 486, 552, 1.74, .8, .2], ["xysg", 900, 900, 1.74, .6, .06]
        samples = [dict(self.sample, id=i, terrain="水面", kind="缩小") for i in range(4)]
        rows = [dict(id=i, set=name, vote=vote, near=[486, 552, near], detail=.7, ms=100., near_ms=9.)
                for name, votes in (("现用", (good, good, bad, None)), ("原版", (good, None, good, None)))
                for i, (vote, near) in enumerate(zip(votes, (.8, .4, .8, .8)))]
        (row,), flips = C.summarize(samples, rows)
        self.assertEqual((row["region"], row["terrain"], row["count"]), ("xysg", "水面", 4))
        self.assertEqual((row["现用"]["hit"], row["原版"]["hit"]), (2, 2))
        self.assertEqual((row["现用"]["sure"], row["现用"]["wrong"], row["原版"]["wrong"]), (2, 1, 0))
        self.assertEqual((row["现用"]["track"], row["apart"]), (3, 0))
        self.assertEqual(flips, [(1, "命中", "没认出"), (2, "认错", "命中")])


@unittest.skipUnless(hasattr(mapdata, "TILE_SUFFIXES"), "读底图那边还没有接上两种瓦片")
class Switching(Folder):
    """同一格两种瓦片都在时先用哪种，由 mapdata.TILE_SUFFIXES 决定。2026-12-22 起默认用新的 webp。"""
    def setUp(self):
        super().setUp()
        for name, value in (("0_0.png", 40), ("0_0.webp", 200), ("1_0.webp", 200)):
            self.save(f"tiles/xysg/{name}", np.full((256, 256, 3), value, np.uint8))
        self.addCleanup(mapdata.clear_tiles)
        mapdata.clear_tiles()

    def read(self):
        mapdata.clear_tiles()
        names = [p.name for _, _, p in mapdata.tile_paths(self.root, "xysg")]
        return names, [round(mapdata.read_tile(self.root / "tiles/xysg" / f"{x}_0.png").mean()) for x in (0, 1)]

    def test_new_tiles_come_first(self):
        self.assertEqual(self.read(), (["0_0.webp", "1_0.webp"], [200, 200]))

    def test_switching_back_rebuilds_the_cache(self):
        mapdata.build_maps(self.root, regions=["xysg"])
        before = (self.root / "cache/xysg.json").read_bytes()
        with patch.object(mapdata, "TILE_SUFFIXES", (".png", ".webp")):
            self.assertEqual(self.read(), (["0_0.png", "1_0.webp"], [40, 200]))
            mapdata.build_maps(self.root, regions=["xysg"])
            data = mapdata.MapData("xysg", self.root / "cache")
        self.assertNotEqual((self.root / "cache/xysg.json").read_bytes(), before)
        self.assertEqual(round(data.display[2][2048 + 60, 2048 + 60].mean()), 40)


if __name__ == "__main__":
    unittest.main()
