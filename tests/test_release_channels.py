"""发布渠道静态回归，不执行任何发布命令。"""
from fnmatch import fnmatchcase
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1] / ".github/workflows"


class FrontPageTests(unittest.TestCase):
    def test_the_pictures_are_really_there(self):
        """2026-12-23 查出来的：说明开头那张大图指着 docs/images/ok-kibo.svg，仓库里没有，推上去就是一张裂图。"""
        root, seen = ROOT.parents[1], 0
        for page in sorted(root.glob("README*.md")):
            text, tags = page.read_text("utf8"), []
            reader = HTMLParser()
            reader.handle_starttag = lambda tag, attrs: tags.extend(value for name, value in attrs if name in ("src", "srcset") and value)
            reader.feed(text)
            for path in (*re.findall(r"!\[[^\]]*\]\(<?([^)\s>]+)", text), *(part.split()[0] for value in tags for part in value.split(","))):
                seen += 1
                if re.match(r"\w+:", path):                              # 网上的只认自己的网站和徽章：首页的大图都放在 gh-pages 上
                    self.assertRegex(path, r"https://(kacarl19\.github\.io/ok-kibo/media/|img\.shields\.io/)", page.name)
                    continue
                self.assertTrue((root / path.partition("#")[0].partition("?")[0]).is_file(), f"{page.name} 引用的图不在：{path}")
        self.assertGreaterEqual(seen, 2, "两份说明开头都有一张大图，一张都没认出来就是上面认漏了")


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
        runs = [line.strip() for line in self.steps["Run tests"].splitlines() if "run_tests.py" in line]
        self.assertEqual(2, len(runs), "主测试和地图那套都要跑")
        self.assertNotIn("--only", " ".join(runs))
        self.assertIn("--root apmap", runs[1])
        self.assertIn("__file__", self.steps["Verify bundled packages"])

    def test_stable_only(self):
        for name in ("Sync Repositories", "Release"):
            self.assertIn("if: steps.channel.outputs.name == 'stable'", self.steps[name])
        self.assertEqual(2, self.steps["Run tests"].count("if ($LASTEXITCODE -ne 0) { throw"))

    def test_draft_only(self):
        build = self.steps["Build with PyAppify Action"]
        for option in ("use_git_url", "package_update"):
            self.assertIn(option + ": ${{ steps.channel.outputs.name == 'stable' }}", build)
        self.assertIn("if: steps.channel.outputs.name == 'preview'", self.steps["Prepare preview snapshot"])
        preview = self.steps["Preview draft"]
        for line in ("if: steps.channel.outputs.name == 'preview'", "draft: true", "prerelease: true", "make_latest: 'false'",
                     "pyappify_dist/ok-kibo-setup-*.exe", "pyappify_dist/ok-kibo-portable-*.7z"):
            self.assertIn(line, preview)
        self.assertNotIn("steps.sync", preview)

    def test_preview_is_a_separate_app(self):
        app = (ROOT.parents[1] / "pyappify.yml").read_text("utf8")
        self.assertEqual(1, app.count('\n  - name: "Global"'), "打测试版时要照这一行切掉第二套设置；正式版还要给装着 Global 的人出更新包")
        self.assertTrue(app.startswith('name: "ok-kibo"\n'), "正式版的名字不能动，打测试版时要照这一行改名")
        self.assertIn("""text.replace('name: "ok-kibo"', 'name: "ok-kibo-beta"', 1)""", self.steps["Prepare preview snapshot"],
                      "同名会装进正式版的文件夹，盖掉别人的正式版")

    def test_installer_and_portable_on_both_channels(self):
        build, check = self.steps["Build with PyAppify Action"], self.steps["Check and name release files"]
        for option in ("package_zip: true", "build_setup: true"):
            self.assertIn(option, build)
        self.assertNotIn("\n        if:", check, "正式版、测试版都要核对")
        for name in ('"ok-kibo-setup-$version.exe"', '"ok-kibo-portable-$version.7z"', "foreach ($file in $setup, $portable)"):
            self.assertIn(name, check)
        for name in ("Preview draft", "Release"):
            self.assertLess(self.build.index("- name: Check and name release files"), self.build.index(f"- name: {name}\n"))
        # 老用户的更新包一样不能少：少了 update.json，软件里就看不到新版本
        self.assertIn("foreach ($p in 'China', 'Global')", check)
        self.assertIn('"$app-win32-$p-update.json"', check)
        self.assertIn("python tools/flat_update_zip.py --repo $env:STAGED_REPO ", check, "少了它，安装版就不能在软件里从 Mirror酱 更新")
        self.assertIn("files: pyappify_dist/*", self.steps["Release"])
        for file in ("ok-kibo-setup-", "ok-kibo-portable-"):
            self.assertIn(f"/{file}${{{{ env.APP_VERSION }}}}.", self.steps["Release"], "下载链接要和文件名对得上")

    def test_nothing_is_public_before_everything_passed(self):
        """更新库推上去、发布变公开，都要等测试、打包、核对、真装真开全过。以前是先推更新库再打包。"""
        names = list(self.steps)
        order = ["Run tests", "Stage update repository", "Sync Repositories", "Package from the staged update repository", "Build with PyAppify Action",
                 "Check and name release files", "Open the packages like a new user", "Release", "Wait for the live check", "Publish", "Trigger MirrorChyanUploading"]
        self.assertEqual(order, sorted(order, key=names.index))
        wait = self.steps["Wait for the live check"]
        self.assertIn("steps.channel.outputs.name == 'stable'", wait)
        self.assertIn("exit 1", wait, "没等到就停在草稿")
        self.assertNotIn("continue-on-error", self.build)
        self.assertNotIn("always()", self.build)
        self.assertIn("repos: ${{ env.STAGED_REPO }}", self.steps["Sync Repositories"], "同步只写进打包机上的那一份")
        pushes = [name for name, step in self.steps.items() if " push " in step and "OK_GH" in step]
        self.assertEqual(["Stage update repository", "Publish"], pushes)
        self.assertIn("push --dry-run", self.steps["Stage update repository"])
        self.assertIn("draft: true", self.steps["Release"])
        publish = self.steps["Publish"]
        self.assertLess(publish.index("push --atomic"), publish.index("--draft=false"))
        self.assertEqual(publish.count("throw"), 4)
        self.assertNotIn("if:", self.steps["Open the packages like a new user"].split("run: |")[0], "正式版、测试版都要真装真开")

    def test_front_pages_are_finished(self):
        """README 跟着进安装包和更新库，标签推出去就改不了。没填的地方写成 @@名字@@，留着一个都不许打包；还在教人下旧文件名的，是拿错了 1.0 那份。"""
        for name in ("README.md", "README_en.md"):
            text = (ROOT.parents[1]/name).read_text("utf8")
            with self.subTest(name=name):
                self.assertEqual([], re.findall("@@.*?@@|China-setup|Global-setup", text))
                for file in ("ok-kibo-setup", "ok-kibo-portable"):
                    self.assertIn(file, text)
        self.assertNotIn("@@", self.steps["Release"], "发布页的正文")

    def test_mirror_both_entrypoints(self):
        self.assertIn("id: publish\n", self.steps["Publish"])
        trigger = self.steps["Trigger MirrorChyanUploading"]
        self.assertIn("if: steps.publish.outcome == 'success'", trigger, "测试版没有公开这一步，不能传给 Mirror酱；还是草稿的时候它也取不到")
        for path, tag in (("mirrorchyan_uploading.yml", "tag: ${{ inputs.tag }}"),
                          ("mirrorchyan_release_note.yml", "version_name: ${{ inputs.tag || github.event.release.tag_name }}")):
            s = (ROOT/path).read_text(encoding="utf8")
            self.assertIn(tag, s)
            self.assertIn(f"{path} -f tag=${{{{ github.ref_name }}}}", trigger)

    def test_mirror_takes_the_files_the_release_really_has(self):
        """Mirror酱 按文件名去发布页拿。名字对不上，它就传不成，从那边下载的人一直停在旧版。"""
        check, files = self.steps["Check and name release files"], []
        for name in ("ok-kibo-setup-$version.exe", "ok-kibo-portable-$version.7z", "$app-win32-$p-full-$env:GITHUB_REF_NAME.zip", "$app-win32-$p-update.json"):
            self.assertIn(f'"{name}"', check)
            name = name.replace("$version", "1.1.0").replace("$env:GITHUB_REF_NAME", "v1.1.0").replace("$app", "ok-kibo")
            files += dict.fromkeys(name.replace("$p", profile) for profile in ("China", "Global"))
        rows = re.findall(r"arch: (\S+)\n +filename: '(\S+)'", (ROOT/"mirrorchyan_uploading.yml").read_text("utf8"))
        got = {arch: [name for name in files if fnmatchcase(name, pattern)] for arch, pattern in rows}
        self.assertEqual({"x64": ["ok-kibo-setup-1.1.0.exe"], "''": ["ok-kibo-win32-China-full-v1.1.0.zip"]}, got)

    def test_updates_ask_github_first(self):
        """查新版只问头一个答得上来的。Mirror酱 上没传到新版时，它排前面大家就都看不到新版。"""
        china, abroad = (ROOT.parents[1]/"pyappify.yml").read_text("utf8").split('\n  - name: "Global"')
        self.assertEqual(["github", "mirrorchyan"], re.findall(r"- type: (\w+)", china))
        self.assertIn("rid: ok-kibo\n          os: win\n", china)
        self.assertEqual(["github"], re.findall(r"- type: (\w+)", abroad))
