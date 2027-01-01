"""扫描范围跟着游戏变：有准数用准数；没有的，自己看出来变大了只说一声、不改（GROW 开着才改）；玩家自己填过的以他的为准。"""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import game_version, range_watch, scan_auto, scan_range

OLD, NEW = 35614636, 37000000


def told(*rows):
    return {"schema": 1, "rows": [{"game": game, "metres": metres} for game, metres in rows]}


grows = patch.object(scan_auto, "GROW", True)                   # 大范围飞过以后要打开的那个开关：以前那一套照旧要对


class AutoTests(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(scan_auto, "FILE", folder / "auto.json"))
        self.enterContext(patch.object(range_watch, "FILE", folder / "seen.json"))
        self.enterContext(patch.object(scan_range, "PATH", folder / "mine.json"))
        self.enterContext(patch.multiple(scan_range, _mine=None, _read=True, _follow=None))
        self.enterContext(patch.object(scan_auto, "_said", {}))
        self.game = NEW
        self.enterContext(patch.object(game_version, "server", return_value="zh-CN"))
        self.enterContext(patch.object(game_version, "last_seen", side_effect=lambda store=None, lang="zh-CN": self.game))

    def seen(self, *far, game=NEW):
        range_watch.FILE.write_text(json.dumps([{"run": "一趟", "far": list(far), "game": game}]), encoding="utf-8")

    def web(self, *rows):
        return scan_auto.fetch(lambda url: told(*rows))

    def test_nothing_known_stays_as_it_was(self):
        self.assertEqual((None, ""), scan_auto.settle())
        self.assertEqual(100., scan_range.metres())
        self.game = None                                        # 还没看过游戏是哪一版
        self.seen(180, 190, 200)
        self.assertEqual((None, ""), scan_auto.settle())

    @grows
    def test_it_grows_only_to_what_it_has_really_seen(self):
        """第三远的那一回，凑成整十往小里取。只有一两回的多半是认错了。"""
        self.seen(196, 188)
        self.assertEqual("", scan_auto.learn())
        self.seen(196, 188, 174, 172, 95, 60)
        self.assertIn("170 米", scan_auto.learn())
        self.assertEqual(170., scan_range.metres())
        self.assertEqual("", scan_auto.learn(), "说过一次就不再说")

    def test_it_only_says_so_and_changes_nothing(self):
        """没有准数的新版本，自己看出来变大了也不改：大范围那套还没上过实机。只说一声，写清楚看到多远、在哪改、有什么不好。"""
        self.seen(196, 188, 174, 172)
        said = scan_auto.learn()
        for words in ("在 170 米远", "没有自己改", "照 100 米飞", "「进阶」", "「自动跑图」", "「路线和高度」", "「扫一次能看多远」改成 170", "还没在真游戏里飞过", "也会当成看过了"):
            self.assertIn(words, said)
        self.assertEqual((None, ""), scan_auto.settle())
        self.assertEqual((None, ""), scan_auto.settle(now=True))
        self.assertEqual((100., 100, 100, None), (scan_range.metres(), scan_range.game(), scan_range.sure(), scan_range.chosen()))
        self.assertEqual("", scan_auto.learn(), "说过一次就不再说，不然每趟弹一回")
        self.seen(196, 195, 194)
        self.assertIn("190 米", scan_auto.learn(), "看到更远的再说一次")
        self.seen(196, 188, 174)
        self.assertEqual("", scan_auto.learn())
        self.assertEqual(100., scan_range.metres())

    def test_it_says_nothing_when_checked_or_when_he_chose(self):
        self.seen(196, 188, 174)
        with patch.object(scan_range, "_mine", 150):
            self.assertEqual("", scan_auto.learn())
        self.web((NEW, 100))
        self.assertEqual("", scan_auto.learn(), "查过这一版还是 100 米的，不拿看错的几个蛋去劝他改")

    def test_the_exact_number_is_still_followed(self):
        """自己改的那个开关关着，准数照用；这一版没查过的照上一版的。"""
        self.web((OLD, 100), (NEW, 300))
        self.assertEqual((300, "told"), scan_auto.settle())
        self.assertEqual(300., scan_range.metres())
        self.web((OLD, 100), (NEW - 5, 300))
        self.seen(480, 420, 410)
        said = scan_auto.learn()
        self.assertTrue("410 米" in said and "照 300 米飞" in said, said)
        self.assertEqual((300., 300), (scan_range.metres(), scan_range.sure()))

    def test_a_row_this_software_is_too_old_for_is_left_alone(self):
        """以后写 400 米的那一行要会分骑着、站着的软件才用得对。1.3.0 看到不认得的级别就当没有这一行：照 100 米飞，大家的统计也照 100 米的。"""
        old = {"game": OLD, "metres": 100}
        for need in (2, 99, 0, -1, "2", "mount", True, None, 1.0, [1], {}):
            rows = [old, {"game": NEW, "metres": 400, "need": need}]
            self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": rows}), need)
            self.assertEqual({OLD: 100}, scan_auto._told(), need)
            self.assertEqual((None, ""), scan_auto.settle(), need)
            self.assertEqual((100., 100), (scan_range.metres(), scan_range.sure()), need)
            self.assertFalse(scan_auto.exact())
        self.assertFalse(scan_auto.fetch(lambda url: {"schema": 1, "rows": rows[1:]}), "一行能用的都没有，照手上旧的")
        self.assertEqual({OLD: 100}, scan_auto._told())
        rows = [old, {"game": NEW, "metres": 300, "need": 1}]
        self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": rows}))
        self.assertEqual((300, "told"), scan_auto.settle(), "这一版会的级别照用")

    def test_later_software_takes_the_row_meant_for_it(self):
        """同一版游戏写两行：老的用 100 那行，新的用 400 那行，谁写在前面都一样。装回老版以后，手上存的那行也不用。"""
        rows = [{"game": NEW, "metres": 400, "need": 2}, {"game": NEW, "metres": 100}]
        for order in (rows, rows[::-1]):
            with patch.object(scan_auto, "LEVEL", 2):
                self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": order}))
                self.assertEqual((400, "told"), scan_auto.settle())
            self.assertEqual((100, "told"), scan_auto.settle())
            self.assertEqual((100., 100), (scan_range.metres(), scan_range.sure()))

    def test_what_an_older_game_showed_does_not_count(self):
        self.seen(196, 188, 174, game=OLD)
        self.assertEqual("", scan_auto.learn())
        range_watch.FILE.write_text(json.dumps([{"run": "以前的", "far": [196, 188, 174]}]), encoding="utf-8")          # 没写是哪一版
        self.assertEqual("", scan_auto.learn())

    @grows
    def test_the_exact_number_wins_over_what_it_saw(self):
        self.seen(196, 188, 174)
        self.assertTrue(self.web((OLD, 100), (NEW, 300)))
        self.assertEqual((300, "told"), scan_auto.settle())
        self.assertEqual(300., scan_range.metres())
        self.assertTrue(self.web((OLD, 100), (NEW, 100)))
        self.assertEqual((100, "told"), scan_auto.settle(), "查过这一版还是 100 米的，自己看出来的不算")

    @grows
    def test_a_version_nobody_has_checked_goes_on_from_the_last_one(self):
        self.web((OLD, 100), (NEW - 5, 300))
        self.assertEqual((300, "told"), scan_auto.settle())
        self.seen(480, 420, 410)
        self.assertEqual((410, "seen"), scan_auto.settle())
        self.assertEqual(300, scan_range.sure(), "自己看出来的不算准数：大家的统计照准数的")
        self.web((NEW, 410))
        self.assertEqual(410, scan_range.sure())

    @grows
    def test_the_number_this_software_was_built_for(self):
        """新版软件写着游戏改成了 200 米，手上那份网上的还是旧的：以前照旧的 100 米飞。"""
        self.web((OLD, 100))
        with patch.object(scan_range, "GAME_M", 200), patch.dict(scan_range.GAME_FOR, {"zh-CN": NEW - 5}):
            self.assertEqual(200., (scan_auto.settle(), scan_range.metres())[1])
            self.game = NEW - 5
            self.seen(300, 300, 300, game=NEW - 5)
            self.assertEqual(200., (scan_auto.settle(), scan_range.metres())[1], "写软件时查过的这一版，自己看出来的不算")

    def test_each_server_has_its_own_numbers(self):
        """不同服的版本号不能比大小：国服先改成 200 米，日服号更大、可是还是 100 米。"""
        rows = [{"game": OLD, "metres": 100}, {"game": NEW - 5, "metres": 200}, {"game": NEW - 9, "metres": 150, "server": "ja"}, {"game": NEW, "metres": 900, "server": "火星"}]
        self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": rows}))
        self.assertEqual((200, "told"), scan_auto.settle())
        for server, want in (("zh-TW", (None, "")), ("ja", (150, "told"))):
            with patch.object(game_version, "server", return_value=server):
                self.assertEqual(want, scan_auto.settle(), server)
        self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": rows[2:3]}), "只有外服那一行的也算看得懂")

    @grows
    def test_a_run_keeps_the_number_it_started_with(self):
        """开跑以后网上那份才到：这一趟的段数、账本都照 100 米的，半路变了，最后一段会出错停下。停下来才换。"""
        with scan_range.steady():
            self.web((NEW, 300))
            self.assertEqual((100., 100), (scan_range.metres(), scan_range.game()))
        self.assertEqual(300., scan_range.metres())
        self.web((NEW - 5, 300))
        self.seen(480, 420, 410)
        with scan_range.steady():
            self.assertIn("410 米", scan_auto.learn(), "跑完了看到更远的，当场就说，下一趟才照它")
            self.assertEqual(300., scan_range.metres())
        self.assertEqual(410., scan_range.metres())

    def test_a_server_nobody_has_checked_stays_at_the_smallest(self):
        """写软件时只查过国服。以后国服先改成 200 米，日服、繁中服没查过的不能跟着算 200：没看到的地方会当成看过了。"""
        with patch.object(scan_range, "GAME_M", 200):
            for server, version, want in (("ja", NEW, 100.), ("zh-TW", None, 100.), ("zh-CN", NEW, 200.), ("zh-CN", None, 200.)):
                self.game = version
                with patch.object(game_version, "server", return_value=server), self.subTest(server=server, version=version):
                    scan_auto.settle()
                    self.assertEqual((want, want), (scan_range.metres(), scan_range.sure()))

    def test_known_only_after_the_game_is_open(self):
        """软件自己打开的游戏，进去以后才知道是哪个服、更新过没有。以前开跑那一刻就定死了，更新后的头一趟还照旧的飞。"""
        from types import SimpleNamespace
        from src.tasks.KiboRouteTask import KiboRouteTask
        self.web((OLD, 100), (NEW, 300))
        self.game, seen = OLD, []

        def run(task):
            seen.append(scan_range.metres())
            self.game = NEW                                     # 进了游戏，是新的那一版
            scan_auto.settle()
            seen.append(scan_range.metres())
            scan_auto.settle(now=True)
            seen.append(scan_range.metres())
            self.web((NEW, 500))
            seen.append(scan_range.metres())
        task = SimpleNamespace(info_set=lambda *a: None, config={}, log_info=lambda *a, **k: None)
        with patch.object(KiboRouteTask, "_run_route", run), patch.object(KiboRouteTask, "_mind_pause", return_value=lambda: None), \
                patch.object(KiboRouteTask, "_stand"), patch("src.kibo.stall_watch.StallWatch"):
            KiboRouteTask._run_watched(task)
        self.assertEqual([100., 100., 300., 300.], seen, "认出是哪一版以后换一次，段数数好了就不再变")
        self.assertEqual(500., scan_range.metres(), "停下来才照网上新来的")

    @grows
    def test_going_back_down_is_not_announced(self):
        self.seen(188, 186, 183)
        self.assertIn("180 米", scan_auto.learn())
        self.seen(164, 163, 161)
        self.assertEqual("", scan_auto.learn(), "「在 160 米远就看到了，比以前的 180 米远」")
        self.assertEqual(160., scan_range.metres())

    def test_his_own_number_wins(self):
        with patch.object(scan_range, "_mine", 150):
            self.seen(300, 300, 300)
            self.assertFalse(scan_auto.exact())
            self.assertEqual("", scan_auto.learn())
            self.web((NEW, 500))
            self.assertTrue(scan_auto.exact())
            self.assertEqual(150., scan_range.metres())
        self.assertEqual((500., 500), (scan_range.metres(), scan_range.game()))

    def test_a_bad_answer_or_no_network_changes_nothing(self):
        self.web((NEW, 300))
        for answer in ({}, [], None, "坏了", {"schema": 2, "rows": [{"game": NEW, "metres": 500}]}, told((NEW, 5)), told((NEW, 100000)), told(("37000000", 500)), {"schema": 1, "rows": "x"}):
            self.assertFalse(scan_auto.fetch(lambda url: answer), answer)
            self.assertEqual(300., scan_range.metres())

        def broken(url):
            raise OSError("断网")
        self.assertFalse(scan_auto.fetch(broken))
        self.assertEqual(300., scan_range.metres())
        scan_range.follow(None)
        scan_auto.settle()
        self.assertEqual(300., scan_range.metres(), "存下来了，下次打开不用等网络")

    def test_one_bad_row_does_not_spoil_the_rest(self):
        self.assertTrue(scan_auto.fetch(lambda url: {"schema": 1, "rows": [{"game": NEW, "metres": 300}, {"game": OLD}, 7, {"game": True, "metres": 200}]}))
        self.assertEqual({NEW: 300}, scan_auto._rows(json.loads(scan_auto.FILE.read_text(encoding="utf-8"))["told"]))

    def test_it_only_downloads_and_never_asks_for_much(self):
        """只取一个小文件，什么都不带上去。"""
        asked = []

        class Reply(io.BytesIO):
            def read(self, most=-1):
                asked.append(most)
                return super().read(most)

        def open_(request, timeout):
            asked.append((request.full_url, request.get_method(), request.data, dict(request.header_items()), timeout))
            return Reply(json.dumps(told((NEW, 300))).encode())
        with patch("urllib.request.urlopen", open_):
            self.assertTrue(scan_auto.fetch())
        self.assertEqual((scan_auto.URL, "GET", None, {"User-agent": "ok-kibo"}, scan_auto.WAIT_S), asked[0])
        self.assertEqual(scan_auto.MOST, asked[1])
        self.assertTrue(scan_auto.URL.startswith("https://"))

    @grows
    def test_switched_off_it_never_moves(self):
        self.seen(300, 300, 300)
        self.web((NEW, 500))
        with patch.object(scan_auto, "AUTO", False):
            self.assertEqual((None, ""), scan_auto.settle())
            self.assertEqual(100., scan_range.metres())


if __name__ == "__main__":
    unittest.main()
