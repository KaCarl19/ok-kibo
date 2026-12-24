"""有没有接着手柄、在不在动：只读、出错当没有、两秒看一次。系统的回答全是假的，没插过真手柄。"""
import ctypes
from pathlib import Path
import re
import unittest
from unittest.mock import patch

from src.kibo import pads
from src.kibo.pads import DEAD, EVERY_S, OLD_S, Pads, Stick, listed, sticks       # 后两个别的测试会换成假的，这里先拿住真的

XBOX, SONY = r"\\?\HID#VID_045E&PID_02FF&IG_00#8&1#{x}", r"\\?\HID#VID_054C&PID_0CE6&MI_03#8&2#{x}"
STILL = Stick(7, False, 0)


class PadsTests(unittest.TestCase):
    def setUp(self):
        self.names, self.hold, self.looks, self.clock = [], {}, 0, 100.
        self.enterContext(patch.object(pads, "listed", self._listed))
        self.enterContext(patch.object(pads, "sticks", lambda: self.hold))
        self.pads = Pads()

    def _listed(self):
        self.looks += 1
        return self.names

    def look(self, hold=None, seconds=EVERY_S):
        self.clock += seconds
        self.hold = self.hold if hold is None else hold
        return self.pads(self.clock)

    def test_nothing_plugged_in(self):
        self.assertEqual("", self.look())

    def test_plugged_in_and_left_alone(self):
        self.names = [XBOX]
        for hold in ({0: STILL}, {0: STILL}, {0: Stick(99, False, DEAD - 1)}, {0: Stick(100, False, 0)}):
            self.assertEqual("on", self.look(hold), "没碰，或者摇杆自己抖一点点，不算在动")

    def test_moving(self):
        self.names = [XBOX]
        self.assertEqual("on", self.look({0: Stick(7, True, 0)}), "头一眼没得比")
        self.assertEqual("on", self.look({0: Stick(7, True, 0)}), "一直没变：卡住的、斜放着的")
        self.assertEqual("move", self.look({0: Stick(8, True, 0)}))
        self.assertEqual("move", self.look({0: Stick(9, False, DEAD + 1)}))
        self.assertEqual("on", self.look({0: Stick(10, False, 0)}), "全是零当没动：读不到的时候就是这样")

    def test_what_was_seen_long_ago_is_not_compared(self):
        """中间换成自己的桌面跑过，好久没看。"""
        self.names = [XBOX]
        self.look({0: STILL})
        self.assertEqual("on", self.look({0: Stick(900, True, 0)}, OLD_S + 1))
        self.assertEqual("move", self.look({0: Stick(901, True, 0)}))

    def test_some_can_only_be_seen_plugged_in(self):
        """PS 手柄这类，读不到它在不在动。"""
        self.names = [SONY]
        self.assertEqual("blind", self.look())
        self.names = [XBOX, SONY]
        self.assertEqual("blind", self.look({0: STILL}))
        self.assertEqual("move", self.look({0: Stick(8, True, 0)}))
        self.names = [XBOX]
        self.assertEqual("blind", self.look({}), "名单里有，状态却一个都读不到")

    def test_only_one_of_the_two_ways_sees_it(self):
        self.assertEqual("on", self.look({2: STILL}))

    def test_looks_every_two_seconds(self):
        self.look()
        self.names = [XBOX]
        self.assertEqual("", self.look(seconds=.5))
        self.assertEqual(1, self.looks)
        self.assertNotEqual("", self.look(seconds=EVERY_S))
        self.assertEqual(2, self.looks)

    def test_an_error_means_none(self):
        def broken():
            raise OSError("坏了")
        with patch.object(pads, "listed", broken), patch.object(pads, "sticks", broken), self.assertLogs(pads.logger, "WARNING") as said:
            self.assertEqual("", self.look())
            self.assertEqual("", self.look())
        self.assertEqual(2, len(said.output), "两样各记一次，不刷屏")
        with patch.object(pads, "listed", broken):
            self.assertEqual("on", self.look({0: STILL}), "一样坏了，另一样照看")


class FakeUser32:
    """GetRawInputDeviceList 和 GetRawInputDeviceInfoW。devices：(种类, 用途页, 用途, 名字)。"""

    def __init__(self, devices, fails=False):
        self.devices, self.fails = devices, fails

    def GetRawInputDeviceList(self, rows, count, size):
        assert size == ctypes.sizeof(pads._Device)
        if self.fails:
            return 0xFFFFFFFF
        count = count._obj
        if rows is None:
            count.value = len(self.devices)
            return 0
        for i, (kind, *_rest) in enumerate(self.devices):
            rows[i].handle, rows[i].kind = i + 1, kind
        return len(self.devices)

    def GetRawInputDeviceInfoW(self, handle, what, into, size):
        kind, page, usage, name = self.devices[handle - 1]
        if what == pads.NAME:
            into.value = name
            return len(name) + 1
        info = into._obj
        assert info.size == size._obj.value == 32
        info.kind, info.page, info.usage = kind, page, usage
        return 32


class FakeXInput:
    def __init__(self, slots):
        self.slots = slots

    def XInputGetState(self, slot, into):
        if slot not in self.slots:
            return 1167
        state = into._obj
        for name, value in self.slots[slot].items():
            setattr(state, name, value)
        return 0


class SystemTests(unittest.TestCase):
    def test_only_pads_and_joysticks_are_listed(self):
        rows = [(0, 1, 2, "鼠标"), (1, 1, 6, "键盘"), (2, 1, 5, XBOX), (2, 1, 4, SONY), (2, 12, 1, "音量键"), (2, 1, 6, "带键盘的"), (2, 13, 5, "触摸板")]
        with patch.object(pads, "_user32", lambda: FakeUser32(rows)):
            self.assertEqual([XBOX, SONY], listed())
        with patch.object(pads, "_user32", lambda: FakeUser32([])):
            self.assertEqual([], listed())
        with patch.object(pads, "_user32", lambda: FakeUser32([], True)), self.assertRaises(OSError):
            listed()

    def test_state_of_each_slot(self):
        slots = {0: dict(packet=5), 1: dict(packet=6, buttons=0x1000), 3: dict(packet=7, ly=-32768, right=10)}
        with patch.object(pads, "_xinput", lambda: FakeXInput(slots)):
            self.assertEqual({0: Stick(5, False, 0), 1: Stick(6, True, 0), 3: Stick(7, False, 32768)}, sticks())
        with patch.object(pads, "_xinput", lambda: FakeXInput({0: dict(packet=1, left=200)})):
            self.assertEqual({0: Stick(1, True, 0)}, sticks(), "扳机扣下去算按着")

    def test_the_real_system_answers(self):
        """真的问一次这台电脑：不报错，花不到几毫秒。插没插手柄都行。"""
        import time
        listed(), sticks()
        begun = time.perf_counter()
        self.assertIsInstance(listed(), list)
        self.assertLessEqual(set(sticks()), {0, 1, 2, 3})
        self.assertLess(time.perf_counter() - begun, .05)

    def test_reads_only(self):
        """只许叫这三个系统函数：不震动、不登记收按键、不发按键。"""
        source = Path(pads.__file__).read_text(encoding="utf-8")
        self.assertEqual({"GetRawInputDeviceList", "GetRawInputDeviceInfoW", "XInputGetState"},
                         set(re.findall(r"\b(?:GetRaw|XInput[A-Z]|Register|Send|Set|Post|keybd|mouse_)\w*", source)))


if __name__ == "__main__":
    unittest.main()
