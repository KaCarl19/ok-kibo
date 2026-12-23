"""双图蛋点只读清单与模拟交互。禁止使用玩家记录。"""
import json
import unittest
from dataclasses import replace
from math import inf, nan
from types import SimpleNamespace

from src.kibo import egg_patrol as egg, susu
from src.kibo.patrol import Hold, PROJECTIONS, VERSION

NEST = susu.SusuPoint("eggNest.1", "神秘的蛋", "eggNest", "神秘的蛋", None, "xysg", 100., 110., None)
NAMED = replace(NEST, name="柔风鹰蛋", sub="柔风鹰蛋", region="fls")
FRAME = egg.EggFrame(VERSION, NEST.region, NEST.sid, 7, 3, 10., 10.01, (NEST.x, NEST.y), 20., .1,
                     (NEST.name,), 2, landed=True, same_layer=True, clear=True)
AUTH = dict(authorized=True, exclusive=True, completed_ok=True)


def directory(*points):
    return egg.catalog(SimpleNamespace(points=points))


def frame(t=10., **kw):
    return replace(replace(FRAME, frame=t, seen=t+.01), **kw)


def trial(*points):
    return egg.Rehearsal(directory(NEST, NAMED, *points), NEST.region, NEST.sid, ground=20.)


def ready():
    t = trial()
    t.observe(frame())
    t.observe(frame(10.1))
    return t


def pending():
    t = ready()
    t.simulate_once(10.15, 10.2, **AUTH)
    return t


def receipt(t=10.3, **kw):
    return frame(t, **dict(dict(prompts=(), count=3, obtained=True), **kw))


class DirectoryTests(unittest.TestCase):
    def test_renewable_double_question_label_needs_a_full_match(self):
        t = trial()
        t.observe(frame(prompts=("神秘的蛋？？",)))
        self.assertEqual(t.observe(frame(10.1, prompts=("神秘的蛋??",))).status, "ready")
        for label in ("神秘的蛋？", "神秘的蛋???", "神秘的蛋？？购买", "神秘的蛋 ？？", "获得!"):
            self.assertEqual(trial().observe(frame(prompts=(label,))).status, "blocked")
        named = egg.Rehearsal(directory(NAMED), NAMED.region, NAMED.sid, ground=20.)
        self.assertEqual(named.observe(frame(region=NAMED.region, prompts=("神秘的蛋？？",))).status, "blocked")

    def test_original_points_region_and_site(self):
        d = directory(NEST, NAMED, replace(NEST, category="boss"), replace(NEST, region="xll"))
        self.assertEqual(d.points, (NEST, NAMED))
        self.assertIs(d.in_region("xysg")[0], NEST)
        self.assertIs(d.get("fls", NEST.sid), NAMED)
        self.assertIsNone(d.get("fls", "missing"))
        self.assertTrue(egg.renewable(NEST))
        self.assertFalse(egg.renewable(NAMED))
        self.assertIn("会刷新的蛋窝 1 个，固定蛋点 1 个", d.summary())
        self.assertIn("弗利斯城邦共 1 个蛋点", d.summary("fls"))
        self.assertIn("未拾取", d.summary("xysg"))
        self.assertRaises(Hold, d.in_region, "xll")
        self.assertRaises(Hold, d.summary, "")
        self.assertRaises(Hold, d.get, None, "bad")

    def test_empty_duplicate_bad_metadata(self):
        self.assertRaises(Hold, egg.catalog, None)
        self.assertRaises(Hold, directory)
        self.assertRaises(Hold, directory, NEST, NEST)
        self.assertRaises(Hold, directory, NEST, replace(NEST, x=180.))
        self.assertRaises(Hold, directory, NEST, replace(NEST, region=None))
        for key, value in (("x", nan), ("y", 8192.), ("x", True), ("sid", ""),
                           ("name", " "), ("sub", "其他蛋"), ("sid", "eggNest.1\n")):
            with self.subTest(key=key, value=value):
                self.assertRaises(Hold, directory, replace(NEST, **{key: value}))
        self.assertRaises(Hold, egg.Rehearsal, directory(NEST), "fls", NEST.sid, ground=20.)
        self.assertRaises(Hold, egg.Rehearsal, directory(NEST), "xysg", NEST.sid, ground=nan)

    def test_markers_only_unique_in_same_region(self):
        other = replace(NEST, sid="eggNest.2", x=NEST.x+8)
        d = directory(NEST, other, NAMED)
        handle = ("xysg", (NEST.x, NEST.y))
        self.assertEqual(d.priorities("xysg", [handle]), ((), 1))
        self.assertEqual(d.priorities("fls", [handle]), ((), 1))
        self.assertEqual(d.priorities("fls", [("fls", handle[1])]*2), ((NAMED,), 0))
        self.assertEqual(d.priorities("fls", [("fls", (nan, 100)), ("fls", (1, 2))]), ((), 2))
        self.assertEqual(d.points, (NEST, other, NAMED))

    @unittest.skipUnless(susu.MAP_FILE.is_file(), "缺少公开素素地图目录")
    def test_public_catalog_matches_original_ids_and_refresh_sources(self):
        source = susu.load()
        d = egg.catalog(source)
        raw = json.loads(susu.MAP_FILE.read_text("utf-8"))
        rows = {r["sid"]: r for r in susu._rows(raw["spots"]["eggNest"])}
        points = [p for p in source.points if p.category == "eggNest" and p.region in PROJECTIONS]
        self.assertEqual(list(d.points), points)
        self.assertEqual(set(p.region for p in points), set(PROJECTIONS))
        for p in points:
            self.assertIs(d.get(p.region, p.sid), p)
            self.assertEqual(egg.renewable(p), rows[p.sid]["src"] == "reborn")
        self.assertEqual(sum(len(d.in_region(r)) for r in PROJECTIONS), len(points))


class RehearsalTests(unittest.TestCase):
    def test_two_prompts_plus_independent_receipt(self):
        t = trial()
        self.assertEqual(t.observe(frame()).status, "observing")
        self.assertEqual(t.observe(frame(10.1)).status, "ready")
        self.assertEqual(t.simulate_once(10.15, 10.2, **AUTH).status, "pending")
        result = t.observe(receipt())
        self.assertEqual(result.status, "simulated")
        self.assertIn("未实际拾取", result.summary())
        self.assertFalse(result.executable)
        self.assertEqual(result.picked, 0)
        self.assertIs(t.simulate_once(11., 11.2, **AUTH), result)
        self.assertIs(t.observe(receipt(11.3)), result)
        self.assertIs(t.finish(), result)

    def test_empty_only_for_refreshable_after_continuous_observation(self):
        d = directory(NEST, NAMED)
        for p, state in ((NEST, "empty"), (NAMED, "unknown")):
            t = egg.Rehearsal(d, p.region, p.sid, ground=20.)
            for i in range(6):
                event = t.observe(frame(10.+i*.5, prompts=(), region=p.region))
                self.assertEqual(event.status, state if i == 5 else "observing")
            self.assertIs(t.observe(frame(12.6)), event)
        t = trial()
        t.observe(frame(prompts=()))
        self.assertEqual(t.finish().status, "blocked")

    def test_ambiguous_or_expired_observation_is_terminal(self):
        for key, bad in (("landed", False), ("landed", 1), ("same_layer", False), ("clear", False),
                         ("sid", "eggNest.2"), ("region", "fls"), ("version", "old"), ("session", True),
                         ("session", 8), ("epoch", 0), ("epoch", 4), ("count", True), ("count", 3),
                         ("seen", 10.9), ("frame", 10.), ("seen", 10.), ("obtained", True),
                         ("prompts", ("奇波蛋", NEST.name)), ("prompts", ("奇波蛋",)),
                         ("prompts", ("打开",)), ("prompts", ()), ("prompts", ["神秘的蛋"]),
                         ("ground", 20.401), ("ground", nan), ("error", -.1), ("error", inf),
                         ("xy", (nan, 110.)), ("xy", (100., 133.))):
            with self.subTest(key=key, value=bad):
                t = trial()
                t.observe(frame())
                result = t.observe(replace(frame(10.1), **{key: bad}))
                self.assertEqual(result.status, "blocked")
                self.assertIs(t.simulate_once(10.2, 10.3, **AUTH), result)

    def test_metric_distance_and_other_site(self):
        scale = PROJECTIONS[NEST.region][2]/8192
        # 单看平面及垂直分量各合格，三维距离与误差合计超过一米。
        self.assertEqual(trial().observe(frame(xy=(NEST.x+.88/scale, NEST.y),
                                              ground=20.3)).status, "blocked")
        other = replace(NEST, sid="eggNest.2", x=NEST.x+.9/scale)
        self.assertEqual(trial(other).observe(frame()).status, "blocked")
        self.assertEqual(trial().observe(frame(ground=20.25, error=.25)).status, "observing")

    def test_never_submit_without_two_fresh_prompts_and_authority(self):
        t = trial()
        t.observe(frame())
        self.assertEqual(t.simulate_once(10.1, 10.2, **AUTH).status, "blocked")
        for opts in (dict(authorized=False), dict(exclusive=1)):
            self.assertEqual(ready().simulate_once(10.15, 10.2, **(AUTH | opts)).status, "blocked")
        for sent in (nan, False, 10.1, 10.36):
            self.assertEqual(ready().simulate_once(sent, 10.4, **AUTH).status, "blocked")
        for completed in (10.1, 15.15, inf, False):
            self.assertEqual(ready().simulate_once(10.15, completed, **AUTH).status, "unresolved")
        self.assertEqual(ready().simulate_once(10.15, 10.2, **(AUTH | dict(completed_ok=False))).status,
                         "unresolved")

    def test_invalid_receipt_cannot_be_repaired_or_retried(self):
        for late in (receipt(10.18), receipt(10.2), receipt(10.65), receipt(16.), receipt(count=4),
                     receipt(count=1), receipt(sid="wrong"), receipt(epoch=5), receipt(session=8),
                     receipt(ground=19.4), receipt(landed=False), receipt(prompts=("交易",))):
            with self.subTest(late=late):
                t = pending()
                result = t.observe(late)
                self.assertEqual(result.status, "unresolved")
                self.assertIs(t.simulate_once(10.5, 10.6, **AUTH), result)
                self.assertIs(t.observe(receipt(10.4)), result)

    def test_inventory_alone_hint_alone_and_prompt_not_gone(self):
        for event in (receipt(obtained=False), receipt(count=2), receipt(prompts=(NEST.name,))):
            t = pending()
            self.assertEqual(t.observe(event).status, "pending")
            self.assertEqual(t.finish().status, "unresolved")
        t = pending()
        t.observe(receipt(obtained=False))
        self.assertEqual(t.observe(receipt(10.4, count=2)).status, "unresolved")

    def test_repeated_submit_does_not_extend_window(self):
        t = pending()
        first = t.result
        self.assertIs(t.simulate_once(10.21, 10.4, **AUTH), first)
        self.assertEqual(t.observe(receipt(10.3)).status, "simulated")
        t = pending()
        for i in range(10):
            self.assertEqual(t.observe(receipt(10.3+i*.5, obtained=False)).status, "pending")
        self.assertEqual(t.observe(receipt(15.15)).status, "unresolved")

    def test_named_point_and_exact_label(self):
        d = directory(NEST, NAMED)
        site = dict(region=NAMED.region, sid=NAMED.sid)
        t = egg.Rehearsal(d, NAMED.region, NAMED.sid, ground=20.)
        self.assertEqual(t.observe(frame(**site)).status, "blocked")
        t = egg.Rehearsal(d, NAMED.region, NAMED.sid, ground=20.)
        for at in (10., 10.1):
            t.observe(frame(at, **site, prompts=(NAMED.name,)))
        self.assertEqual(t.simulate_once(10.15, 10.2, **AUTH).status, "pending")
        self.assertEqual(t.observe(receipt(**site)).status, "simulated")

    def test_dropped_samples_do_not_indicate_empty_or_success(self):
        t = trial()
        t.observe(frame(prompts=()))
        self.assertEqual(t.observe(frame(12.5, prompts=())).status, "blocked")
        t = pending()
        t.observe(receipt(obtained=False))
        self.assertEqual(t.observe(receipt(11.)).status, "unresolved")
        self.assertEqual(t.result.picked, 0)
