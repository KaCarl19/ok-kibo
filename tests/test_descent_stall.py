import unittest
import numpy as np
from src.kibo.descent_stall import DescentStall


def scene(offset, h=360, w=640):
    rng = np.random.default_rng(1)
    base = rng.integers(0, 255, (h + 400, w), dtype=np.uint8)
    base = np.repeat(np.repeat(base[::4, ::4], 4, 0), 4, 1)[:h + 400, :w]
    img = base[200 + offset:200 + offset + h]
    return np.dstack([img] * 3)


class DescentStallTests(unittest.TestCase):
    def test_detects_stop_after_motion(self):
        d = DescentStall()
        t, off, hits = 0., 0, []
        for i in range(40):
            if i < 15:
                off -= 6  # 下降：背景上移
            hits.append(d.update(scene(off), t))
            t += .12
        self.assertFalse(any(hits[:16]))
        self.assertTrue(hits[-1])

    def test_no_stall_without_prior_motion(self):
        d = DescentStall()
        self.assertFalse(any(d.update(scene(0), i * .12) for i in range(20)))


class StaticStartTests(unittest.TestCase):
    def test_static_start_only_when_allowed(self):
        d = DescentStall(static_ok=True)
        self.assertTrue(any(d.update(scene(0), i * .12) for i in range(20)))
