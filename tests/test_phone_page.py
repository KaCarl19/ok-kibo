"""手机上那个网页（assets/phone）：用到的每句话都有，写了的每句话都用得上，不连外网，不把软件给的字当网页代码。"""
from pathlib import Path
import re
import shutil
import subprocess
import unittest

from src.kibo.phone import server
from src.ui.texts import SIMPLE, TEXTS

PAGE = Path(__file__).resolve().parents[1] / "assets" / "phone"
HTML, SCRIPT, SHEET = ((PAGE / name).read_text("utf-8") for name in ("index.html", "app.js", "app.css"))
CODE = re.sub(r"(?m)(^|\s)//.*$", "", SCRIPT)
WORDS = {key.removeprefix("web."): text for key, text in TEXTS.items() if key.startswith("web.")}
SERVER_SAYS = {"pc_" + name for name in "front risk first cards tested hotkey admin out help list remote nod other".split()} | {"plan", "plan_part", "update", "nothing", "count", "changed", "no_reply", "slow", "broken", "once_more"}


class Page(unittest.TestCase):
    def used(self):
        said = set(re.findall(r"say\('(\w+)'", CODE)) | set(re.findall(r"\['(hunt_\w+)'", CODE))
        for pair in re.findall(r"say\(\w[^()']*\? '(\w+)' : '(\w+)'", CODE):
            said |= set(pair)
        said = {name for name in said if not name.endswith("_")} | set(re.findall(r"\['[\w-]+', '(\w+)'\]", re.search(r"of \[(\[.*\])\]\) write", CODE)[1]))        # 开门时一口气写上的那几句
        said |= {"pair_" + state for state in ("old", "no", "bad", "full")} | {"live", "linking", "lost", "off", "stuck", "cut"} | {name + "_line" for name in ("lost", "off", "stuck")}
        return said

    def test_every_word_is_there(self):
        self.assertEqual(set(), self.used() - set(WORDS))

    def test_no_word_is_left_over(self):
        self.assertEqual(set(), set(WORDS) - self.used() - SERVER_SAYS)

    def test_simple_words(self):
        for name in WORDS:
            self.assertIn(f"web.{name}", SIMPLE)

    def test_only_talks_to_the_computer(self):
        for text in (HTML, CODE, SHEET):
            self.assertEqual([], re.findall(r"(?:https?:|wss?:)?//[\w.]+", text))
            self.assertNotIn("@import", text)
            self.assertNotIn("url(", text)
        for path in re.findall(r"call\('(/[\w/.]+)", CODE):
            self.assertTrue(path in server.DOORS or path in ("/words.json", server.MAP), path)

    def test_never_treats_words_as_code(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "Function(", "setAttribute('on", "setAttribute('href", "setAttribute('src", ".cookie"):
            self.assertNotIn(bad, CODE)

    def test_no_script_or_style_inside_the_page(self):
        """内容规则只放行文件，写在网页里头的脚本和样式浏览器都不认。"""
        self.assertEqual([], re.findall(r"<style|\sstyle=|\son\w+=|javascript:", HTML))
        self.assertEqual(['<script src="/app.js" defer>'], re.findall(r"<script[^>]*>", HTML))

    def test_only_the_five_orders(self):
        self.assertEqual(set(), set(re.findall(r"do: '(\w+)'", CODE)) - set(server.COMMANDS))

    def test_the_key_never_goes_into_an_address(self):
        self.assertEqual(1, len(re.findall(r"Bearer", CODE)))
        self.assertNotRegex(CODE, r"'/[^']*'\s*\+\s*key")
        self.assertNotIn("location", CODE)

    def test_every_id_is_on_the_page(self):
        ids = set(re.findall(r'id="([\w-]+)"', HTML))
        self.assertEqual(set(), set(re.findall(r"\$\('([\w-]+)'\)", CODE)) - ids)
        self.assertEqual(set(), set(re.findall(r"tell\('([\w-]+)'", CODE)) - ids)

    def test_colours_come_from_the_software(self):
        from src.ui import look
        self.assertEqual(set(), set(re.findall(r"var\(--(\w+)\)", SHEET)) - set(look.COLORS))
        self.assertEqual([], re.findall(r"#[0-9A-Fa-f]{3,8}\b(?=[;} ])", re.sub(r"(?m)^#.*?\{|\}#.*?\{|,#[\w-]+", "{", SHEET)))

    def test_buttons_are_big_enough(self):
        self.assertIn("min-height:56px", SHEET)
        for column in ("#hello .key", "#ask-options .key"):
            self.assertIn(column + "{flex:none;", SHEET, "竖着排的，不写这一句会被拉成一大块")
        for low in re.findall(r"(?:min-)?height:(\d+)px", "".join(re.findall(r"(?:#map-keys button|\.key|#finds \.see)\{[^}]*\}", SHEET))):
            self.assertGreaterEqual(int(low), 44)

    @unittest.skipUnless(shutil.which("node"), "这台电脑没有 node")
    def test_script_is_well_formed(self):
        done = subprocess.run(["node", "--check", str(PAGE / "app.js")], capture_output=True, text=True, encoding="utf-8", creationflags=0x08000000)
        self.assertEqual(0, done.returncode, done.stderr)


if __name__ == "__main__":
    unittest.main()
