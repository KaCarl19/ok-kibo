"""发布渠道静态回归，不执行任何发布命令。"""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / ".github/workflows"


class ChannelTests(unittest.TestCase):
    def setUp(self):
        self.build = (ROOT/"build.yml").read_text(encoding="utf8")
        self.steps = {s.splitlines()[0].split(" #")[0]: s for s in
                      self.build.split("      - name: ")[1:]}

    def test_scan_project_before_copying_framework(self):
        names = list(self.steps)
        order = [names.index(n) for n in ("Run tests", "inline_ok_requirements",
                                         "Verify bundled packages", "Sync Repositories")]
        self.assertEqual(order, sorted(order))
        self.assertIn('discover -s tests -p "test_*.py"', self.steps["Run tests"])
        self.assertIn("__file__", self.steps["Verify bundled packages"])

    def test_stable_only(self):
        for name in ("Sync Repositories", "Release"):
            self.assertIn("if: steps.channel.outputs.name == 'stable'", self.steps[name])
        self.assertIn("if ($LASTEXITCODE -ne 0)", self.steps["Run tests"])

    def test_draft_only(self):
        build = self.steps["Build with PyAppify Action"]
        for option in ("use_git_url", "build_setup", "package_update"):
            self.assertIn(option + ": ${{ steps.channel.outputs.name == 'stable' }}", build)
        for name in ("Prepare preview snapshot", "Check preview archives"):
            self.assertIn("if: steps.channel.outputs.name == 'preview'", self.steps[name])
            self.assertLess(self.build.index(name), self.build.index("Preview draft"))
        preview = self.steps["Preview draft"]
        for line in ("if: steps.channel.outputs.name == 'preview'", "draft: true",
                     "prerelease: true", "make_latest: 'false'", "files: pyappify_dist/*.7z"):
            self.assertIn(line, preview)
        self.assertNotIn("steps.sync", preview)

    def test_mirror_both_entrypoints(self):
        self.assertIn("id: release", self.steps["Release"])
        self.assertIn("if: steps.release.outcome == 'success'", self.steps["Trigger MirrorChyanUploading"])
        for path, tag in (("mirrorchyan_uploading.yml", "tag: ${{ inputs.tag }}"),
                          ("mirrorchyan_release_note.yml", "version_name: ${{ inputs.tag || github.event.release.tag_name }}")):
            s = (ROOT/path).read_text(encoding="utf8")
            self.assertIn(tag, s)
            self.assertNotIn("prerelease", s)
            self.assertNotIn("channel:", s)
