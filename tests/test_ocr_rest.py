"""认字歇下来以后还内存：什么时候还、正在认的时候怎么办、出错不影响认字。"""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import ocr_rest
from src.kibo.ocr_rest import AGAIN_S, REST_S, Rest

BIG, SMALL = np.zeros((1080, 1920, 3), np.uint8), np.zeros((40, 300, 3), np.uint8)
BUSY = RuntimeError("Attempt to call release_memory() on a compiled model in a busy state.")


class Engine:
    """和 onnxocr 的引擎一个样子：两个部分，各有一个 session。"""

    def __init__(self, *sessions):
        self.text_detector, self.text_recognizer = (SimpleNamespace(session=s) for s in sessions or (Mock(), Mock()))

    def __call__(self, image, cls=True):
        return "认出来的字", cls

    def ocr(self, image, cls=True):
        return self.__call__(image, cls)


class RestTests(unittest.TestCase):
    def setUp(self):
        self.now, self.free = 0., Mock(return_value=True)
        self.rest = Rest(lambda: self.now, self.free)
        self.rest._thread = object()              # 不真的起线程，一步一步叫
        self.engine = Engine()

    def test_only_after_a_quiet_while(self):
        self.assertIsNone(self.rest.step())
        self.rest.used(self.engine, BIG)
        self.now = REST_S - 5
        self.assertEqual(5, self.rest.step())
        self.rest.used(self.engine, BIG)          # 又看了一张，重新等
        self.now += 6
        self.assertEqual(REST_S - 6, self.rest.step())
        self.free.assert_not_called()
        self.now += REST_S
        with self.assertLogs(ocr_rest.logger, "INFO"):
            self.assertIsNone(self.rest.step())
        self.free.assert_called_once_with(self.engine)
        self.assertIsNone(self.rest.step(), "还过了，没再看大图就不再还")

    def test_small_pictures_do_not_put_it_off(self):
        """认号的那条线几秒看一小块，不能让它永远歇不下来。很宽的一条要算。"""
        self.rest.used(self.engine, SMALL)
        self.assertIsNone(self.rest.step())
        self.rest.used(self.engine, BIG)
        self.now = REST_S - 1
        self.rest.used(self.engine, SMALL)
        self.assertEqual(1, self.rest.step())
        self.rest.used(self.engine, np.zeros((60, 1500, 3), np.uint8))
        self.assertEqual(REST_S, self.rest.step())

    def test_tries_again_when_busy_and_gives_up_on_anything_else(self):
        self.rest.used(self.engine, BIG)
        self.now, self.free.return_value = REST_S, False
        self.assertEqual(AGAIN_S, self.rest.step())
        self.now += AGAIN_S
        self.free.side_effect = OSError("别的毛病")
        with self.assertLogs(ocr_rest.logger, "WARNING"):
            self.assertIsNone(self.rest.step())

    def test_an_engine_that_is_gone_is_not_kept(self):
        self.rest.used(self.engine, BIG)
        self.engine, self.now = None, REST_S
        self.assertIsNone(self.rest.step())
        self.free.assert_not_called()

    def test_frees_both_parts_and_knows_busy(self):
        self.assertTrue(ocr_rest.free(self.engine))
        for part in (self.engine.text_detector, self.engine.text_recognizer):
            part.session.release_memory.assert_called_once_with()
        self.assertFalse(ocr_rest.free(Engine(Mock(release_memory=Mock(side_effect=BUSY)), Mock())))
        with self.assertRaises(RuntimeError):
            ocr_rest.free(Engine(Mock(release_memory=Mock(side_effect=RuntimeError("坏了"))), Mock()))
        self.assertTrue(ocr_rest.free(Engine(object(), object())), "没有这个本事的引擎照样能用")

    def test_watching_changes_nothing_in_the_answer(self):
        class Mine(Engine):
            pass
        rest, engine = Mock(), Mine()
        self.assertIs(engine, ocr_rest.watch(engine, rest))
        ocr_rest.watch(Mine(), rest)              # 再造一个，不会包两层
        self.assertEqual(("认出来的字", False), engine.ocr(BIG, cls=False))
        rest.used.assert_called_once_with(engine, BIG)
        other = object()
        self.assertIs(other, ocr_rest.watch(other, rest))

    def test_the_thread_does_it_by_itself(self):
        self.enterContext(patch.object(ocr_rest, "REST_S", .05))
        rest = Rest(free=self.free)
        for turn in (1, 2):
            rest.used(self.engine, BIG)
            end = time.monotonic() + 5
            while self.free.call_count < turn and time.monotonic() < end:
                time.sleep(.01)
            self.assertEqual(turn, self.free.call_count)
            while rest._due is not None and time.monotonic() < end:
                time.sleep(.01)


if __name__ == "__main__":
    unittest.main()
