"""占多少内存：底图从磁盘上用到哪读到哪，识字引擎不攒用不着的代码。都用合成数据，量的是自己进程的提交量。"""
import gc
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import cv2
import numpy as np
import psutil

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "apmap"))
from bsm import mapdata                                      # noqa: E402
from bsm.lan import encode_tile                              # noqa: E402
from bsm.locator import SCALES, Matcher, features            # noqa: E402

MB = 1 << 20


def private():
    gc.collect()
    return psutil.Process().memory_info().private / MB


def picture(side, seed):
    """像地图一样有大有小的花纹，又压得很快。"""
    rng = np.random.default_rng(seed)
    rough = cv2.resize(rng.integers(0, 255, (side // 32, side // 32, 3), np.uint8), (side, side), interpolation=cv2.INTER_CUBIC)
    return cv2.add(rough, cv2.resize(rng.integers(0, 60, (side // 8, side // 8, 3), np.uint8), (side, side), interpolation=cv2.INTER_NEAREST))


class Cache:
    """一份底图缓存。hole：没有底图的一块（左上角起几分之几）；inner：只有正中这么宽有底图。"""

    def __init__(self, folder, size, *, hole=0, inner=0):
        self.folder = Path(folder) / "cache"
        self.folder.mkdir()
        self.size = size
        self.cover = np.full((size // 2, size // 2), 255, np.uint8)
        if hole:
            self.cover[:size // hole, :size // hole] = 0
        if inner:
            edge = (size // 2 - inner) // 2
            self.cover[:] = 0
            self.cover[edge:edge + inner, edge:edge + inner] = 255
        self.draw(1)

    def draw(self, seed):
        self.colour = picture(self.size // 2, seed)
        self.colour[self.cover == 0] = 0
        for factor in mapdata.LEVELS:
            small = lambda a: cv2.resize(a, None, fx=2 / factor, fy=2 / factor, interpolation=cv2.INTER_NEAREST) if factor > 2 else a
            for path, array in zip(mapdata.cache_paths(self.folder, "fls", factor), (small(self.colour), small(self.cover))):
                mapdata.imwrite_any(path, array, [cv2.IMWRITE_PNG_COMPRESSION, 1])

    def plain(self):
        return sorted(self.folder.glob("*.npy"))


def in_memory(data):
    """以前的装法：彩色、遮罩、灰度都整份放在内存里。"""
    old = mapdata.MapData.__new__(mapdata.MapData)
    old.levels = {}
    for factor in mapdata.LEVELS:
        image, mask = (mapdata.read_image(p, cv2.IMREAD_UNCHANGED) for p in mapdata.cache_paths(data.cache, data.region, factor))
        x, y, w, h = cv2.boundingRect(mask)
        old.levels[factor] = image[y:y+h, x:x+w], mask[y:y+h, x:x+w], x, y
    return old


class BaseMap(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.addCleanup(gc.collect)
        self.root = Path(folder.name)

    def small(self, size=2048, **shape):
        self.enterContext(patch.object(mapdata, "SIZE", size))
        return Cache(self.root, size, **shape)

    def test_a_real_sized_map_costs_almost_nothing(self):
        cache = Cache(self.root, mapdata.SIZE)
        mapdata.MapData("fls", cache.folder)                 # 头一次要解 png、存一份
        before = private()
        data = mapdata.MapData("fls", cache.folder)
        matcher = Matcher({"fls": data})
        used = private() - before
        self.assertLess(used, 15, "以前一张图要 84 MB")
        self.assertEqual((4096, 4096), matcher.levels["fls"][2][0].shape)

    def test_every_pixel_is_the_same(self):
        for shape in ({}, {"hole": 8}, {"inner": 512}):
            with self.subTest(shape), TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(mapdata, "SIZE", 2048):
                cache = Cache(folder, 2048, **shape)
                for _ in range(2):                           # 头一次是现存的，第二次是直接打开的
                    data = mapdata.MapData("fls", cache.folder)
                    np.testing.assert_array_equal(data.display[2], cache.colour)
                    old = in_memory(data)
                    new, was = Matcher({"fls": data}).levels["fls"], Matcher({"fls": old}).levels["fls"]
                    for factor in mapdata.LEVELS:
                        self.assertEqual(new[factor][2:], was[factor][2:])
                        for mine, theirs, colour in zip(new[factor][:2], was[factor][:2], (old.levels[factor][0], None)):
                            np.testing.assert_array_equal(mine, theirs)
                            self.assertEqual(mine.dtype, theirs.dtype)
                        np.testing.assert_array_equal(new[factor][0], features(old.levels[factor][0], "gray"))
                del data, new, was

    def test_finds_the_same_places_with_the_same_scores(self):
        cache = self.small(4096, hole=6)
        data = mapdata.MapData("fls", cache.folder)
        new, old = Matcher({"fls": data}), Matcher({"fls": in_memory(data)})
        for left, top in ((900, 1200), (1500, 700), (300, 1500), (200, 200)):      # 最后一处在没有底图的那一块里
            side = round(310 * SCALES[1] / 2)
            view = cv2.resize(cache.colour[top:top + side, left:left + side], (310, 310))[:290]
            clean = np.ones((290, 310), np.uint8)
            clean[(np.arange(290)[:, None] - 145) ** 2 + (np.arange(310) - 153) ** 2 > 113 ** 2] = 0
            a, b = (m._global_peaks(view, SCALES, ["fls"], True, clean)[0] for m in (new, old))
            self.assertEqual(a, b)
            self.assertEqual((left, top) != (200, 200), bool(a), (left, top))
            self.assertEqual(new.global_search(view, SCALES, "fls", clean=clean), old.global_search(view, SCALES, "fls", clean=clean))

    def test_tiles_for_the_phone_still_draw(self):
        cache = self.small()
        data = mapdata.MapData("fls", cache.folder)
        tile = encode_tile(data, 1, 0, 0)
        self.assertTrue(tile)

    def test_a_new_picture_is_never_mixed_up_with_the_old_one(self):
        cache = self.small()
        first = mapdata.MapData("fls", cache.folder)
        old = cache.plain()
        self.assertEqual(2, len(old))
        shown = first.display[2][:8, :8].copy()
        time.sleep(.02)
        cache.draw(2)
        second = mapdata.MapData("fls", cache.folder)        # 旧的还开着，删不掉也不能出错
        np.testing.assert_array_equal(second.display[2], cache.colour)
        np.testing.assert_array_equal(first.display[2][:8, :8], shown)
        del first
        gc.collect()
        time.sleep(.02)
        cache.draw(3)
        third = mapdata.MapData("fls", cache.folder)
        np.testing.assert_array_equal(third.display[2], cache.colour)
        self.assertFalse(set(old) & set(cache.plain()), "没人开着的旧文件要删掉")

    def test_a_broken_file_is_made_again(self):
        cache = self.small()
        want = np.array(mapdata.MapData("fls", cache.folder).display[2])
        gc.collect()
        for spoil in (lambda p: p.write_bytes(p.read_bytes()[:5000]), lambda p: p.write_bytes(b""), lambda p: p.write_bytes(b"x" * 90000)):
            for path in cache.plain():
                spoil(path)
            data = mapdata.MapData("fls", cache.folder)
            np.testing.assert_array_equal(data.display[2], want)
            np.testing.assert_array_equal(data.gray[2], cv2.cvtColor(want, cv2.COLOR_BGR2GRAY))
            del data
            gc.collect()
            self.assertEqual({(1024, 1024, 3), (1024, 1024)}, {np.load(p, mmap_mode="r").shape for p in cache.plain()})

    def test_works_when_nothing_can_be_saved(self):
        cache = self.small()
        with patch.object(mapdata, "NamedTemporaryFile", side_effect=OSError("盘满了")), self.assertLogs(level="WARNING"):
            data = mapdata.MapData("fls", cache.folder)
        self.assertEqual([], cache.plain())
        np.testing.assert_array_equal(data.display[2], cache.colour)
        np.testing.assert_array_equal(data.gray[2], cv2.cvtColor(cache.colour, cv2.COLOR_BGR2GRAY))
        self.assertEqual([], list(cache.folder.glob("*.tmp")))


# 一个只有几层的小模型，像识字那样喂各种大小的图。打印提交量涨了多少 MB，和所有结果的指纹。
GROW = """
import gc, hashlib, json, os, sys
os.environ.update(OPENBLAS_NUM_THREADS="1")
import numpy as np, psutil, openvino as ov
from openvino import opset13 as op
used = lambda: (gc.collect(), psutil.Process().memory_info().private / (1 << 20))[1]
rng = np.random.default_rng(1)
x = net = op.parameter([-1, 8, -1, -1], np.float32, name="x")
for size in (3, 3, 5, 3) * 2:
    net = op.relu(op.convolution(net, op.constant(rng.normal(0, .1, (8, 8, size, size)).astype(np.float32)), [1, 1], [1, 1], [1, 1], [1, 1]))
core = ov.Core()
model = core.compile_model(ov.Model([net], [x]), "CPU", {"CPU_RUNTIME_CACHE_CAPACITY": "4", "INFERENCE_NUM_THREADS": 2})
ask, seen, mark = model.create_infer_request(), hashlib.sha256(), 0
for k in range(150):
    if k == 10:
        mark = used()
    seen.update(ask.infer({0: rng.random((1, 8, 24, 24 + 2 * k)).astype(np.float32)})[0].tobytes())
print(json.dumps([used() - mark, seen.hexdigest()]))
"""


# 真的识字引擎。画面是画出来的，有大有小，字行有长有短。打印两个模型各用几个线程，和每张图认出来的 [框, 字, 分数]。
READ = """
import json, logging, sys
sys.modules.setdefault("openvino_telemetry", None)
import cv2, numpy as np
from onnxocr.onnx_paddleocr import ONNXPaddleOcr
if sys.argv[1]:
    from src.ui.ok_patches import ocr_on_few_threads
    ocr_on_few_threads(); ocr_on_few_threads()
quiet = logging.getLogger("quiet"); quiet.setLevel(logging.ERROR)
engine = ONNXPaddleOcr(use_angle_cls=False, use_npu=False, use_openvino=True, logger=quiet)
rng, seen = np.random.default_rng(3), []
for n, (w, h) in enumerate(((1920, 1080), (1280, 720), (640, 360), (400, 120), (1600, 200), (1920, 1080))):
    image = np.full((h, w, 3), (60, 50, 40), np.uint8)
    for row in range(1, h // 60):
        text = f"RIDE {12 + n * row} " + "ABCDEFG 0123456789 MAP "[:int(rng.integers(0, 23))]
        cv2.putText(image, text, (20 + 7 * row, 60 * row), cv2.FONT_HERSHEY_SIMPLEX, .8 + row % 3 * .3, (250, 250, 250), 2, cv2.LINE_AA)
    found = engine.ocr(image, cls=False)[0] or []
    seen.append([[np.asarray(box).tolist(), text, float(score)] for box, (text, score) in found])
threads = [int(part.session.get_property("INFERENCE_NUM_THREADS")) for part in (engine.text_detector, engine.text_recognizer)]
print(json.dumps([threads, seen]))
"""


class Shaded(unittest.TestCase):
    """大地图上把图外描暗的那一份：一份 48 MB，只留正看着的那张图。"""

    def test_only_the_map_on_screen_is_kept(self):
        from bsm import render
        self.addCleanup(render.clear_region_render_cache)
        render.clear_region_render_cache()
        made = []

        def shade(source, geometry, factor, left, top, theme):
            made.append((geometry, factor))
            return source.copy()
        maps = {name: type("Map", (), {"display": {f: np.full((4, 4, 3), n, np.uint8) for f in (2, 8)}})() for n, name in enumerate("甲乙")}
        look = lambda name, factor: render._shaded_display(maps[name], name, factor, "dark")
        with patch.object(render, "_shade_source", shade):
            for name, factor in (("甲", 2), ("甲", 8), ("甲", 2), ("甲", 8), ("乙", 2), ("乙", 2), ("甲", 8), ("甲", 2)):
                np.testing.assert_array_equal(maps[name].display[factor], look(name, factor))
        self.assertEqual([("甲", 2), ("甲", 8), ("乙", 2), ("甲", 2)], made)


class Matrices(unittest.TestCase):
    def test_one_thread_is_set_before_numpy_comes_in(self):
        """一个核心 32 MB，装 numpy 的时候就要走了，晚一句都不管用。"""
        for name in ("main.py", "main_debug.py"):
            with self.subTest(name):
                text = (ROOT / name).read_text("utf-8")
                self.assertLess(text.index('os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")'), min(
                    text.index(line) for line in ("\nimport ok\n", "\n    import ok\n") if line in text))
                self.assertTrue(text.replace("\r", "").startswith("import os\n"))


class Reading(unittest.TestCase):
    def grow(self, **more):
        env = {k: v for k, v in os.environ.items() if k != "ONEDNN_PRIMITIVE_CACHE_CAPACITY"}
        done = subprocess.run([sys.executable, "-X", "utf8", "-c", GROW], capture_output=True, text=True, encoding="utf-8",
                              env={**env, **more}, creationflags=0x08000000 | subprocess.IDLE_PRIORITY_CLASS, timeout=120)
        self.assertEqual(0, done.returncode, done.stderr)
        return json.loads(done.stdout.splitlines()[-1])

    def test_old_code_does_not_pile_up(self):
        kept, same = self.grow()
        less, answer = self.grow(ONEDNN_PRIMITIVE_CACHE_CAPACITY="256")
        self.assertEqual(same, answer, "算出来的要逐位一样")
        self.assertGreater(kept, 1.5 * less, "不设的话会攒到 1024 份：换了版本、已经不攒了，这一条和 config.py 里那句都可以删")

    def read(self, cache, few):
        """真的识字引擎，读几张画出来的画面。返回 (用了几个线程, 每张图认出来的框、字、分数)。"""
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            env = {**os.environ, "ONEDNN_PRIMITIVE_CACHE_CAPACITY": cache, "PYTHONPATH": str(ROOT)}
            done = subprocess.run([sys.executable, "-X", "utf8", "-c", READ, few], capture_output=True, text=True, encoding="utf-8", cwd=folder,
                                  env=env, creationflags=0x08000000 | subprocess.IDLE_PRIORITY_CLASS, timeout=300)
        self.assertEqual(0, done.returncode, done.stderr[-2000:])
        return json.loads(done.stdout.splitlines()[-1])

    def test_words_boxes_and_scores_are_the_same(self):
        (_, was), (threads, now) = self.read("512", ""), self.read("256", "few")
        self.assertEqual([4, 4] if (os.cpu_count() or 8) >= 8 else [max(1, (os.cpu_count() or 8) // 2)] * 2, threads, "两个模型都要收着")
        self.assertGreater(sum(map(len, was)), 40, "要真的认出字来才算比过")
        self.assertIn("RIDE 12", json.dumps(was))
        for n, (a, b) in enumerate(zip(was, now, strict=True)):
            self.assertEqual(a, b, f"第 {n} 张")

    def test_how_many_threads(self):
        from src.ui.ok_patches import ocr_threads
        self.assertEqual([1, 1, 2, 3, 4, 4, 4], [ocr_threads(n) for n in (1, 2, 4, 6, 8, 16, 32)])

    def test_set_before_anything_is_loaded(self):
        lines = [line for line in (ROOT / "src/config.py").read_text("utf-8").splitlines() if line and not line.startswith("#")]
        self.assertEqual(["import os", 'os.environ.setdefault("ONEDNN_PRIMITIVE_CACHE_CAPACITY", "256")'], lines[:2])


if __name__ == "__main__":
    unittest.main()
