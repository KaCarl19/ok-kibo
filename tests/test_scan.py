import unittest

from src.kibo.scan import ScanCycler


class ScanTests(unittest.TestCase):
    def test_rotates_on_interval(self):
        c = ScanCycler(interval=4, clock=lambda: 0)
        self.assertEqual(c.tick(0), [("switch", "1")])
        self.assertEqual(c.tick(3.9), [])
        self.assertEqual(c.tick(4), [("switch", "2")])
        self.assertEqual(c.tick(8.5), [("switch", "3")])
        self.assertEqual(c.tick(12.5), [("switch", "1")])

    def test_custom_keys_and_validation(self):
        c = ScanCycler(["2", " 3 ", "2"], interval=1)
        self.assertEqual(c.keys, ("2", "3"))
        with self.assertRaises(ValueError):
            ScanCycler(["1"], interval=4)
        with self.assertRaises(ValueError):
            ScanCycler(interval=0)


if __name__ == "__main__":
    unittest.main()
