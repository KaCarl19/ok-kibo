import unittest
from tools.compare_rc_source import normalized, restore_version, patch_for


class CandidateSourceTests(unittest.TestCase):
    def test_only_exact_version_line(self):
        base = b'# version = "dev"\nversion = "dev"\n'
        new = b'# version = "dev"\nversion = "1.0.9-rc.1"\n'
        self.assertEqual(restore_version(base, new, "1.0.9-rc.1"), base)
        with self.assertRaises(ValueError):
            restore_version(base, new+b"extra = True\n", "1.0.9-rc.1")

    def test_ambiguous_version(self):
        with self.assertRaises(ValueError):
            restore_version(b'version = "dev"\n'*2, b"", "1.0.9-rc.1")

    def test_binary_unchanged(self):
        self.assertEqual(normalized("data.png", b"\r\n"), b"\r\n")
        self.assertEqual(normalized("file.py", b"\r\n"), b"\n")

    def test_new_test_file(self):
        self.assertTrue(patch_for("tests/test_new.py", b"", b"pass\n").startswith(b"--- /dev/null\n"))
        with self.assertRaises(ValueError):
            patch_for("same.py", b"pass\n", b"pass\n")
