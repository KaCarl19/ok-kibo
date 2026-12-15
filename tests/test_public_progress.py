import unittest
from tools.public_progress import GROUPS, render, totals


def sample():
    return "## 看板任务清单\n" + "\n".join(
        f"| T{i} | {group} | INTERNAL | INTERNAL | P1 | 实机观察 | 2026-12-15 10:00 | INTERNAL | INTERNAL | INTERNAL | P:INTERNAL |"
        for i, group in enumerate(GROUPS))


class PublicProgressTests(unittest.TestCase):
    def test_only_fixed_groups_and_counts(self):
        counts = totals(sample(), "")
        self.assertEqual(list(counts.values()), [[1, 1, 1, 0]] * 5)
        page = render(counts)
        self.assertNotIn("INTERNAL", page)
        self.assertNotIn("T0", page)
        self.assertIn("正式验收　0/5", page)
        self.assertEqual(page.count("<progress"), 6)
        self.assertNotIn("<script", page)

    def test_bad_acceptance_no_evidence(self):
        with self.assertRaises(ValueError):
            totals(sample().replace("实机观察", "实机已验收", 1), "")

    def test_exact_proof_and_nonpublic_text(self):
        task = sample().replace("实机观察", "实机已验收", 1).replace("P:INTERNAL", "H:INTERNAL", 1)
        evidence = "### 2026-12-15 10:00 UTC+8 · Opus · T0 实机验收通过 · INTERNAL"
        with self.assertRaises(ValueError):
            totals(task, evidence.replace("10:00", "10:01"))
        result = render(totals(task, evidence))
        self.assertIn("正式验收　1/5", result)
        self.assertNotIn("INTERNAL", result)

    def test_missing_and_duplicate(self):
        for broken in (sample().replace("T1", "T0"), sample().rsplit("\n", 1)[0]):
            with self.assertRaises(ValueError):
                totals(broken, "")
