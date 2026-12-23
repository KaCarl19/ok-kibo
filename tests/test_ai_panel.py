"""AI 页的五块：五步接上自己的 AI、现成的问题、花了多少、发出去过什么；给外面 AI 程序的通道、等用户点头的事。

对方全是自己开在 127.0.0.1 上、照剧本说话的假服务，不联网。资料全是编的。
口令是一串好认的假话，放在假的凭据管理器里，绝不碰真的那个，每条跑完到处搜一遍。
"""
from dataclasses import replace
from datetime import datetime
import http.client
import json
import logging
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import MagicMock, patch
from urllib.parse import quote

from tests import _floating_env as env      # 要排在 src 前面：它先换好工作目录
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QPlainTextEdit, QScrollArea
from shiboken6 import isValid
from tests import test_petbox_kit as kit
from tests.test_ai_profile import NICK, room
if env.OWN:                                 # 上面那份样本用到造资料的工具，它会把仓库排到最前面。马上换回来，不然后面导入的是仓库里那份，写的就是主人的东西
    sys.path.insert(0, str(env.BOX))
from tests.test_ai_providers import KEY, FakeAI, fail, hang, say
from tests.test_home_panels import clipped, inside, words
from tests.test_secret_store import fake_cred
from tests.test_set_panel import RIDE, RISK, Panels, only_in_the_sandbox
from tests.test_shell import Shelled
from tests.test_ui_texts import JARGON

load_tests = env.own_process(__name__)
AUTO = "程序打开时自动打开 AI 通道"
FINE = "先带阿扇去，这一队最稳。"
PIECES = ("myai", "aicost", "aisent", "gateway", "nods")


def later(event, reply):
    """等 event 亮了才回话。"""
    def act(handler):
        event.wait(30)
        handler.send(200, json.dumps(reply, ensure_ascii=False))
    return act


def row() -> tuple:
    """登记表里的 AI 那一行。首席接上以前先用这一份，接上以后就用登记表里的。"""
    from src.ui.panels import registry
    if hasattr(registry, "AI"):
        return registry.AI
    from src.ui.panels import p_ai
    page, panel, only = registry.PageSpec, registry.PanelSpec, registry.ADVANCED
    return registry._new(
        page("ai", "nav_adv.ai", "chat", modes=only, group="back",
             wide=((5, ("myai",)), (3, ("aicost", "aisent")), (4, ("gateway", "nods"))),
             narrow=((5, ("myai", "aicost", "aisent")), (4, ("gateway", "nods")))),
        panel("myai", "ai.title", p_ai.MinePanel, modes=only, min_w=480, min_h=480, max_h=640 + 38, grow=True, label="send"),
        panel("aicost", "ai.cost", p_ai.CostPanel, modes=only, tall=122 + 38),
        panel("aisent", "ai.sent", p_ai.SentPanel, modes=only, min_w=360, min_h=210, max_h=460, grow=True),
        panel("gateway", "door.title", p_ai.DoorPanel, modes=only, min_w=420, min_h=110, max_h=330 + 38, grow=True, label="move"),
        panel("nods", "nod.title", p_ai.NodPanel, modes=only, min_h=100, max_h=260 + 38, grow=True, label="move"))


class World:
    """假的资料、内存里的口令、假的 AI 服务；记账、同意、通道都是真的，写在临时目录里。"""
    box = gate = None

    def world(self):
        from src.kibo import consent
        from src.kibo.ai import host, profile, providers
        from src.kibo.channel import server_http, work
        from src.ui.panels import p_ai
        env.app()
        only_in_the_sandbox()
        outside = [name for name, module in list(sys.modules.items()) if name.split(".")[0] == "src" and not Path(getattr(module, "__file__", None) or env.BOX).resolve().is_relative_to(env.BOX.resolve())]
        self.assertEqual([], outside, "这几样是从仓库里导入的，会碰到主人的东西")
        shutil.rmtree("user_data/ai", ignore_errors=True)
        shutil.rmtree("user_data/ai_control", ignore_errors=True)
        self.a, self.host, self.providers, self.work = p_ai, host, providers, work
        self.root = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.desk = replace(room(self.root), home=work.saved_home)
        from tests.test_home_model import RAW_DATA
        (self.root / "packs" / "9" / "home.json").write_text(json.dumps(RAW_DATA, ensure_ascii=False), "utf-8")
        for name in ("growth", "petbox", "home"):                   # 去游戏里看要用的小图，只看在不在
            (self.root / "packs" / "9" / f"{name}_icons.npz").write_bytes(b"x")
        self.cred = fake_cred()
        for one in (patch.dict(sys.modules, win32cred=self.cred), patch.object(p_ai, "desk", lambda: self.desk), patch.object(p_ai, "_mind", None),
                    patch.object(work, "GROWTH_FILE", self.root / "now.json"), patch.object(work, "HOME_FILE", self.root / "home.json"),
                    patch.object(profile, "_machine", return_value={"shimizu-pc", "yamada", "山田太郎"}), patch.object(providers, "LOOP_S", .1)):
            self.enterContext(one)
        real = server_http.serve
        self.enterContext(patch.object(server_http, "serve", lambda channel: real(channel, self.root / "door")))
        self.consent, self.log = consent, []
        consent.reload()
        handler = logging.Handler()
        handler.emit = lambda record: self.log.append(record.getMessage() + str(record.exc_info or ""))
        logging.getLogger().addHandler(handler)
        logging.disable(logging.NOTSET)
        self.addCleanup(lambda: (logging.getLogger().removeHandler(handler), logging.disable(logging.WARNING)))
        self.addCleanup(self.finish)
        self.addCleanup(consent.reload)

    def tasks(self):
        """AI 操控任务收下的作业只记下来。"""
        self.asked = []
        self.ai.errand, self.ai.run_errand = None, lambda name, **more: self.asked.append((name, more)) or ""
        self.ai.offer_errand = lambda name, **more: self.ai.run_errand(name, **more)          # 外面的 AI 交代的走这一个
        self.ai.config.setdefault(AUTO, False)

    def finish(self):
        """在问的停掉、门关掉，等线程都走完，再看看口令有没有漏到哪里。"""
        mind = self.a._mind
        if mind is not None:
            mind.leave()
            for thread in list(mind.threads.values()):
                thread.join(10)
        if self.gate is not None:
            self.gate.close()
        env.pump()
        places = [path for folder in (Path("configs"), Path("user_data"), self.root) for path in folder.rglob("*") if path.is_file()]
        self.assertEqual([], [path.name for path in places if KEY.encode() in path.read_bytes()], "口令写进了文件")
        self.assertNotIn(KEY, "\n".join(self.log), "口令进了日志")
        self.assertEqual([], [line for line in self.log if "Uncaught" in line], "信号里出的错 Qt 只打印，不往外抛")

    # ---- 小工具 ----
    def until(self, ready, seconds=12.):
        """转着界面等一件事成了。"""
        end = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > end:
                self.fail("等太久了")
            env.pump(.01)
        env.pump()

    def quiet(self):
        """后台的活都做完了。"""
        self.until(lambda: not self.a.mind().busy)

    def panel(self, name, width=0, height=0):
        """像外壳那样装一块。宽不给就按最窄的来。返回里面的内容，外壳是 self.frame。"""
        from src.ui.panels.bench import Panel
        spec = next(one for one in row() if one.id == name)
        frame, body = Panel(spec, self.window), spec.make()
        frame.put(body)
        for _ in range(2):
            frame.setGeometry(0, 0, width or spec.min_w, height or max(frame.tall(width or spec.min_w), spec.least() if spec.grow else 0))
            frame.show()
            env.pump()
        self.addCleanup(lambda: isValid(frame) and (frame.hide(), frame.deleteLater()))
        self.frame, self.body = frame, body
        body.pressed.connect(self.shell.do)
        self.quiet()
        return body

    def fake(self, *script):
        """开一个假的 AI 服务。"""
        ai = FakeAI(*script)
        ai.over = threading.Event()
        self.addCleanup(ai.close)
        self.addCleanup(ai.over.set)
        return ai

    def connect(self, *script, price=None, model="假型号", key=KEY):
        """不走界面，直接当作五步都做完了。返回那个假服务，后面要说的话加在 script 里。"""
        ai, mind = self.fake(*script), self.a.mind()
        self.assertEqual("", mind.choose("own", ai.url, model))
        if key:
            self.assertEqual("", mind.save_key(key))
        self.consent.agree("send_ai_text", mind.who.name)
        mind.put(tested=dict(at="2026-12-21 10:00", ok=True, kind="", text="能用了。"), tools=True, price=price)
        mind.finish()
        self.quiet()
        self.assertEqual(0, mind.step())
        return ai

    def have(self, *what):
        """当作读过了：角色、背包、仓库、家园。"""
        what = what or ("roster", "bag", "box", "home")
        if "roster" in what:
            self.desk.roster.write_text(json.dumps({"characters": [{"id": n, "level": 60} for n in (1, 2, 3)]}), "utf-8")
        if "bag" in what:
            hero = dict(kind="角色", name="阿木", now={"level": 3, "rank": 1, "filled": 0})
            self.work.GROWTH_FILE.write_text(json.dumps({"goals": {"阿木": [hero]}, "stock": {"3:11": 2, "10:2": 500}}, ensure_ascii=False), "utf-8")
        if "box" in what:
            if World.box is None:                                  # 建一份要等硬盘好几回，所以只建一次，后面照抄
                from src.kibo.petbox import store
                book = store.Store(self.desk.box, kit.facts(), clock=lambda: kit.NOW)
                book.take({1: [kit.sight(1, 1, nickname=NICK), kit.sight(1, 2), kit.sight(1, 3, species=21)]}, 3)
                book.close()
                World.box = self.desk.box.read_bytes()
            self.desk.box.write_bytes(World.box)
        if "home" in what:
            from tests.test_home_model import small_home
            self.work.HOME_FILE.write_text(json.dumps({"home": small_home()}, ensure_ascii=False), "utf-8")

    def talk_over(self):
        self.until(lambda: not self.a.mind().asking())

    def step_shown(self) -> list:
        return [stage.state for stage in self.body.stages]

    def open(self):
        self.gate.turn(True)
        self.until(lambda: self.gate.service is not None and not self.gate.turning)
        self.addCleanup(self.gate.close)

    def outside(self, tool, args=None, who="Claude"):
        """外面的程序用一次。在别的线程里叫，界面这边照转。"""
        got, service = [], self.gate.service

        def work():
            line = http.client.HTTPConnection("127.0.0.1", int(service.url.rpartition(":")[2]), timeout=20)
            line.request("POST", "/call", json.dumps({"tool": tool, "args": args or {}}, ensure_ascii=False).encode("utf-8"),
                         {"Authorization": f"Bearer {service.token}", "X-Client": quote(who)})
            got.append(json.loads(line.getresponse().read()))
            line.close()
        thread = threading.Thread(target=work)
        thread.start()
        self.until(lambda: not thread.is_alive())
        return got[0]


class Ai(World, Panels):
    """一块一块单独摆着，不开主窗口。"""

    def setUp(self):
        super().setUp()
        from ok import og
        from src.ui.ai_door import Door
        self.world()
        self.tasks()
        self.gate = self.window._kibo_door = Door(self.window, task=lambda name: {"AIControlTask": self.ai, "KiboRouteTask": self.task}[name])
        self.enterContext(patch.object(og, "main_window", self.window, create=True))


class StepTests(Ai):
    """没接好时的五步。"""

    def test_steps_light_up_one_by_one_and_nothing_leaves_before_the_tick(self):
        ai = self.fake(say(calls=[("look_in_bag", {"name": "示例果子"})]), say("示例果子有 17 个。"))
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        self.assertEqual(["now"] + ["later"] * 4, self.step_shown())
        self.assertTrue(body.setup.isVisible() and not body.chat.isVisible())

        self.pick(body.kind, "自己填")
        self.assertTrue(body.url.isVisible() and body.model.isVisible())
        body.use.clicked.emit()
        self.assertEqual("还没填网址。", body.pick_wrong.text())
        body.url.setText(ai.url)
        body.use.clicked.emit()
        self.assertEqual("还没填型号。", body.pick_wrong.text())
        body.model.setText("假型号")
        body.use.clicked.emit()
        self.assertEqual(["done", "now", "later", "later", "later"], self.step_shown())
        self.assertIn("假型号", body.stages[0].said.text())

        self.assertEqual(QLineEdit.EchoMode.Password, body.key.echoMode())
        body.key_put.clicked.emit()
        self.assertEqual("口令是空的。", body.key_wrong.text())
        body.key.setText("复制错了 一段中文")
        body.key_put.clicked.emit()
        self.assertIn("这不像口令", body.key_wrong.text())
        body.key.setText(f" {KEY} ")
        body.key_put.clicked.emit()
        self.assertEqual("", body.key.text(), "存好了就从框里清掉")
        self.assertEqual(["done", "done", "now", "later", "later"], self.step_shown())
        self.assertIn(KEY[-4:], body.stages[1].said.text())
        self.assertNotIn(KEY[:-4], "".join(words(body)))

        self.quiet()
        self.assertFalse(body.try_go.isVisible(), "没打勾，试一下的按钮不该露出来")
        mind.try_out()                                             # 界面点不到，直接叫也不许发
        self.until(lambda: mind.tried is not None)
        self.assertEqual(self.providers.AGREE, mind.tried.kind)
        self.assertEqual("setup", mind.ask("问一句", lambda: ("在吗", "")))
        self.assertEqual([], ai.seen, "没同意就发出去了")

        self.assertIn("127.0.0.1", body.agree.text(), "同意的是发给谁，要写出来")
        self.flick(body.agree, True)
        self.assertEqual(["done"] * 3 + ["now", "later"], self.step_shown())
        self.assertEqual([], ai.seen)
        body.try_go.clicked.emit()
        self.until(lambda: mind.trying is None)
        self.assertEqual(["done"] * 4 + ["now"], self.step_shown())
        self.assertIn("能用了", body.stages[3].said.text())
        self.assertEqual(f"Bearer {KEY}", ai.seen[0].headers["Authorization"])
        self.assertNotIn("软件读出来的", ai.seen[0].raw.decode(), "试一下不发用户的资料")

        self.assertIn("只给建议", "".join(words(body)))
        body.start.clicked.emit()
        env.pump()
        self.assertTrue(body.chat.isVisible() and not body.setup.isVisible())
        self.assertIn("接上了", body.on.text())
        kept = self.on_disk("kibo_ai")
        self.assertEqual(("own", True), (kept["who"], kept["done"]))
        self.assertNotIn(KEY, json.dumps(kept))

    def at_test(self, *script):
        """走到第 4 步，还没试。"""
        ai, mind = self.connect(*script), self.a.mind()
        mind.saved["done"] = False
        mind.put(tested=None, tools=None)
        return ai

    def test_every_trouble_is_said_and_leads_to_the_right_step(self):
        p = self.providers
        ai, body, mind = self.at_test(), self.panel("myai", 480, 640), self.a.mind()
        hello = say("你好，我在。")
        with patch.object(self.host, "WAIT_S", .01):
            for kind, script, fix, step in ((p.KEY, [fail(401, "Incorrect API key provided")], "重新贴口令", 2), (p.MONEY, [fail(402, "Insufficient Balance")], "", 0),
                                            (p.MODEL, [fail(404, "The model does not exist")], "换型号", 1), (p.BUSY, [fail(429, "slow down")] * 2, "", 0),
                                            (p.FORMAT, [hello] * 2, "换型号", 1)):
                with self.subTest(kind):
                    ai.script[:] = script
                    body.try_go.clicked.emit()
                    self.until(lambda: mind.trying is None)
                    self.assertEqual((kind, p.SAYS[kind]), (mind.tried.kind, body.try_said.text()))
                    self.assertEqual(["done"] * 3 + ["now", "later"], self.step_shown())
                    self.assertEqual("再试一次", body.try_go.text())
                    self.assertEqual((bool(fix), fix), (body.try_fix.isVisible(), body.try_fix.text()))
                    self.assertEqual(kind == p.FORMAT, body.try_chat.isVisible())
                    if fix:
                        body.try_fix.clicked.emit()
                        self.assertEqual("now", self.step_shown()[step - 1])
                        self.assertTrue(step != 1 or body.model.isVisible())
                        self.assertTrue(body.back.isVisible(), "点错了要回得来")
                        body.back.clicked.emit()
                        self.assertEqual("now", self.step_shown()[3])
        ai.close()                                                 # 对方没开着
        body.try_go.clicked.emit()
        self.until(lambda: mind.trying is None)
        self.assertEqual(p.SAYS[p.OFFLINE], body.try_said.text())

    def test_slow_one_can_still_be_used(self):
        self.at_test(say(calls=[("look_in_bag", {"name": "示例果子"})]), say("有 17 个。"))
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        with patch.object(self.host, "SLOW_S", 0):
            body.try_go.clicked.emit()
            self.until(lambda: mind.trying is None)
        self.assertEqual("now", self.step_shown()[4])
        self.assertIn("讲方案没问题", body.stages[3].said.text())

    def test_one_that_can_only_chat(self):
        """不会用工具的点「就这样用」：现成的问题照样能问，就是一样工具都不给它，免得它乱写。"""
        self.have()
        ai = self.at_test(*[say("你好，我在。")] * 2)
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.try_go.clicked.emit()
        self.until(lambda: mind.trying is None)
        body.try_chat.clicked.emit()
        self.assertEqual("now", self.step_shown()[4])
        self.assertIn("只会聊天", body.stages[3].said.text())
        body.start.clicked.emit()
        self.quiet()
        ai.script[:], ai.seen[:] = [say(FINE)], []
        body.presets["home"].clicked.emit()
        self.talk_over()
        self.assertEqual(FINE, body.reply.said.text())
        self.assertNotIn("tools", ai.seen[0].body)
        self.assertNotIn("要用工具时", ai.seen[0].raw.decode())

    def test_stop_trying(self):
        self.at_test(hang())
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.try_go.clicked.emit()
        self.until(lambda: mind.trying.stop._line is not None)
        self.beat()
        self.assertIn("已经 0 秒", body.try_wait.text())
        self.assertFalse(body.use.isEnabled(), "正在试的时候不能换一家")
        self.assertEqual([False] * 3, [stage.redo.isEnabled() for stage in body.stages[:3]], "也不能换口令：试出来的就对不上了")
        at = time.monotonic()
        body.try_halt.clicked.emit()
        self.until(lambda: mind.trying is None)
        self.assertLess(time.monotonic() - at, 3)
        self.assertEqual(self.providers.SAYS[self.providers.STOPPED], body.try_said.text())

    def test_trying_again_later(self):
        """接好以后回来重新试一下：试成了自己回去，没成留在这里说为什么。"""
        self.connect(fail(402, "Insufficient Balance"), say(calls=[("look_in_bag", {"name": "示例果子"})]), say("有 17 个。"))
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.swap.clicked.emit()
        body.stages[3].redo.clicked.emit()
        for done in (False, True):
            body.try_go.clicked.emit()
            self.until(lambda: mind.trying is None)
            self.assertEqual(done, body.chat.isVisible())
        self.assertIn("能用了", self.said[-1])
        body.swap.clicked.emit()
        body.stages[3].redo.clicked.emit()
        self.assertTrue(body.try_go.isVisible(), "上回试成的不算，不能一点开就又回去了")
        self.consent.withdraw("send_ai_text", mind.who.name)       # 停在后面一步的时候，前面那步不算数了
        self.beat()
        self.assertEqual("now", self.step_shown()[2])

    def test_what_leaves_is_written_out_in_full(self):
        """左边那一栏多一样、少一样，都要把 consent.KINDS 里的 send_ai_text 加一，以前的同意才会重新问；然后再改这里。"""
        self.have()
        self.connect()
        self.consent.withdraw("send_ai_text", self.a.mind().who.name)
        body = self.panel("myai", 480, 640)
        said = body.yes.text().replace("· ", "").split("\n")
        for name, words_ in self.host.SENDS.items():
            self.assertTrue(not words_ or words_.replace("几屋", "几间") in said, name)
        self.assertEqual((1, ["你问它的那句话", "你有哪些角色、练到什么程度", "你有哪些奇波、在奇波小屋的第几间第几格、该留还是该放", "你手里哪几只奇波最会做某个工种",
                              "每种奇波有几只，最好那只的等级、评分和因子", "背包里的材料和数量", "家园里哪些岗位该换谁", "你想练谁、练到哪、还差什么", "用得到的游戏资料"]),
                         (self.consent.KINDS["send_ai_text"], said))
        self.assertIn("UID", body.no.text())
        self.assertIn("钱由对方直接向你收", "".join(words(body)))
        body.raw.head.setChecked(True)
        body.raw.head.clicked[bool].emit(True)
        self.quiet()
        from src.kibo.ai import profile
        self.assertEqual(profile.build(self.desk).text, body.paper.toPlainText())
        self.assertIn("阿扇", body.paper.toPlainText())
        self.assertNotIn(NICK, body.paper.toPlainText())

    def test_more_leaves_than_before_so_ask_again(self):
        self.connect()
        with patch.dict(self.consent.KINDS, send_ai_text=2):
            body = self.panel("myai", 480, 640)
            self.assertEqual("now", self.step_shown()[2])
            self.assertIn("重新看一遍", body.changed_note.text())
            self.assertFalse(body.agree.isChecked())
            self.flick(body.agree, True)
            self.assertTrue(body.chat.isVisible(), "别的都没变，看过了直接接着用")

    def test_consent_that_was_not_saved_does_not_count(self):
        self.connect()
        self.consent.withdraw("send_ai_text", self.a.mind().who.name)
        body = self.panel("myai", 480, 640)
        with patch.object(self.consent, "_save", return_value=False):
            self.flick(body.agree, True)
        self.assertIn("没存上", body.agree_wrong.text())
        self.assertEqual(("now", False), (self.step_shown()[2], body.agree.isChecked()))

    def test_key_that_windows_refuses(self):
        self.connect()
        body = self.panel("myai", 480, 640)
        body.turn(2)
        self.cred.CredWrite = MagicMock(side_effect=OSError)
        body.key.setText(KEY + "9")
        body.key_put.clicked.emit()
        self.assertIn("密码保管处", body.key_wrong.text())
        self.assertTrue(body.key.text(), "没存进去，框里的先留着，好再点一次")
        body.key.clear()

    def test_another_key_or_model_must_be_tried_again(self):
        self.connect()
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.turn(2)
        body.key.setText("sk-another-one-000000")
        body.key_put.clicked.emit()
        self.assertEqual(4, mind.step())
        mind.put(tested=dict(at="", ok=True, kind="", text="能用了。"))
        body.turn(1)
        body.model.setText("另一个型号")
        body.use.clicked.emit()
        self.assertEqual((4, "另一个型号"), (mind.step(), mind.who.model))
        self.assertTrue(mind.agreed(), "还是同一家，不用再同意一遍")

    def test_another_address_is_another_one(self):
        """换了网址就是换了一家：口令、同意都不能带过去。"""
        self.connect()
        other, mind = self.fake(), self.a.mind()
        self.assertEqual("", mind.choose("own", other.url, "假型号"))
        self.assertEqual((None, False, {}), (mind.tail, mind.agreed(), mind.tested()))
        self.assertEqual(2, mind.step())

    def test_looking_at_another_one_changes_nothing(self):
        self.connect()
        body, before = self.panel("myai", 480, 640), json.dumps(self.a.mind().saved)
        body.swap.clicked.emit()
        self.pick(body.kind, "DeepSeek")
        self.assertIn("还没有真的连过", body.pick_note.text())
        self.pick(body.kind, "这台电脑上自己跑的模型")
        self.assertIn("Ollama", body.pick_note.text())
        body.back.clicked.emit()
        self.assertTrue(body.chat.isVisible())
        self.assertEqual(before, json.dumps(self.a.mind().saved))

    def test_deepseek_only_needs_a_key(self):
        """网址、型号都带好了，用户只要拿口令。官网只用系统的浏览器打开。"""
        ai = self.fake()
        shop = replace(self.providers.SHOPS["deepseek"], url=ai.url)
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        with patch.dict(self.providers.SHOPS, deepseek=shop):
            self.assertFalse(body.url.isVisible() or body.model.isVisible())
            body.use.clicked.emit()
            self.assertEqual("now", self.step_shown()[1])
            self.assertFalse(body.key_none.isVisible(), "这一家一定要口令")
            with patch.object(self.a.QDesktopServices, "openUrl") as opened:
                body.site.clicked.emit()
            self.assertEqual(shop.site, opened.call_args[0][0].toString())
            self.assertEqual({"who": "deepseek", "shops": {"deepseek": {"url": "", "model": ""}}}, {key: value for key, value in mind.saved.items() if key != "version"})

    def test_model_on_this_computer_needs_no_key(self):
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        self.pick(body.kind, "这台电脑上自己跑的模型")
        body.use.clicked.emit()
        self.quiet()
        self.assertEqual(["done", "done", "now", "later", "later"], self.step_shown())
        self.assertEqual("不用口令", body.stages[1].said.text())
        self.assertIn("不出这台电脑", body.near.text())
        self.flick(body.agree, True)
        with patch.object(self.providers, "LOCAL_URLS", ("http://127.0.0.1:9/v1",)):
            body.try_go.clicked.emit()
            self.until(lambda: mind.trying is None)
        self.assertEqual(self.providers.SAYS[self.providers.LOCAL], body.try_said.text())

    def test_cut_takes_back_everything(self):
        self.connect()
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        name = mind.who.name
        body.cut.clicked.emit()
        self.assertTrue(body.ask.isVisible() and self.cred.rows)
        body.ask.no.clicked.emit()
        self.assertTrue(mind.agreed() and self.cred.rows, "说算了就什么都不动")
        body.cut.clicked.emit()
        body.ask.yes.clicked.emit()
        env.pump()
        self.assertEqual(({}, False), (self.cred.rows, self.consent.given("send_ai_text", name)))
        self.assertTrue(body.setup.isVisible())
        self.assertEqual(["断开了，口令也删掉了。"], self.said)
        self.assertEqual("setup", mind.ask("问一句", lambda: ("在吗", "")))

    def test_the_next_one_does_not_see_the_old_talk(self):
        self.have("home")
        self.connect(say(FINE))
        mind = self.a.mind()
        mind.ask("家园怎么摆", self.a._home)
        self.talk_over()
        mind.cut()
        self.connect()
        self.assertFalse(self.panel("myai", 480, 640).reply.isVisible())

    def test_cut_says_so_when_the_key_is_still_there(self):
        self.connect()
        body = self.panel("myai", 480, 640)
        self.cred.CredDelete = MagicMock(side_effect=OSError)
        body.cut.clicked.emit()
        body.ask.yes.clicked.emit()
        self.assertIn("凭据管理器", self.said[0])

    def test_broken_settings_start_over(self):
        for text in ("{", json.dumps({"version": 1, "who": "nobody", "shops": []}), json.dumps({"version": 1, "who": "own", "shops": {"own": {"url": 5, "price": "x"}}}),
                     json.dumps({"version": 1, "who": "own", "shops": {"own": {"url": "http://127.0.0.1:9/v1", "model": "甲", "price": {"sent": "x"}, "tested": 1}}}),
                     json.dumps({"version": 1, "who": ["own"], "month_yuan": float("inf"), "day_times": -1})):
            with self.subTest(text):
                self.a._mind = None
                Path("configs/kibo_ai.json").write_text(text, "utf-8")
                body = self.panel("myai", 480, 640)
                self.assertNotEqual("done", self.step_shown()[2])
                body.turn(1)
                self.pick(body.kind, "自己填")
                body.url.setText("http://127.0.0.1:9/v1")
                body.model.setText("甲")
                body.use.clicked.emit()
                self.assertEqual("now", self.step_shown()[1], "重新选一遍就过得去")
                self.panel("aicost")
                self.assertEqual((10., 50), (self.a.mind().book.month_yuan, self.a.mind().book.day_times))


PRICE = dict(sent=2., got=8., day="2026-12-20")


class ChatTests(Ai):
    """接好以后的一问一答。"""

    def setUp(self):
        super().setUp()
        self.have()

    def said_to(self, ai, n=-1) -> str:
        """发给对方的最后一段话。"""
        return ai.seen[n].body["messages"][-1]["content"]

    def test_our_own_sums_first_then_what_the_ai_says(self):
        go = threading.Event()
        ai = self.connect(later(go, say(FINE)), price=PRICE)
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        self.assertRegex(body.each.text(), "一次(约 .+ 元|不到 1 分钱)。$", "会花钱的，点之前先写大约多少")
        body.presets["team"].clicked.emit()
        self.assertEqual(["材料", "世界首领", "委托"], [body.first.itemText(i) for i in range(3)], "关卡少的那几类在前")
        self.pick(body.first, "委托")
        self.assertEqual(["电线杆子", "一堆木桩"], [body.second.itemText(i) for i in range(body.second.count())])
        self.pick(body.first, "材料")
        self.assertEqual("木桩大会", body.second.currentText())
        self.assertEqual([], ai.seen, "只是在选，还没问")
        body.explain.clicked.emit()
        self.until(lambda: ai.seen)
        self.beat()
        facts = mind.talk.facts
        self.assertIn("阿扇", facts)
        self.assertEqual((True, facts), (body.reply.facts.isVisible(), body.reply.facts.text()), "软件算好的不用等 AI")
        self.assertIn("正在等 http://127.0.0.1", body.reply.wait.text())
        self.assertEqual([False] * 4, [button.isEnabled() for button in body.presets.values()])
        self.assertIn(facts, self.said_to(ai))
        self.assertIn("材料·木桩大会", self.said_to(ai))
        self.assertNotIn(NICK, ai.seen[0].raw.decode())
        go.set()
        self.talk_over()
        self.assertEqual((FINE, "帮我配队：木桩大会"), (body.reply.said.text(), body.reply.title.text()))
        self.assertTrue(body.reply.sums.isVisible() and not body.reply.facts.isVisible(), "答好了就收起来，点开还能看")
        self.assertEqual("AI 写的，可能不准。数字以软件算的为准。", body.reply.unsure.text())
        self.assertIn("不到 1 分钱", body.reply.paid.text())
        self.assertFalse(body.reply.halt.isVisible() or body.reply.wait.isVisible() or body.reply.again.isVisible())
        self.assertIs(mind.talk, mind.said["帮我配队"], "别的页的「AI 说」从这里拿")

    def test_every_ready_question_has_something_to_say(self):
        """每一关、每一种目标都真的算得出来；带出去的没有用户起的名字。"""
        around = self.a.look_around(None, frozenset())
        self.assertEqual(({}, ("阿木",)), (around.lacks, around.heroes))
        for kind, names in around.stages.items():
            for name in names:
                with self.subTest(kind=kind, name=name):
                    question, facts = self.a._team(kind, name)
                    self.assertTrue(name in question and "阿扇" in facts, facts)
        for goal, want in (("ten", "等级 3→10"), ("rank", "石阶 1→2"), ("full", "第 3 阶赋予 5 个刻石")):
            question, facts = self.a._plan("阿木", goal)
            self.assertTrue("阿木" in question and want in facts, facts)
        saved = json.loads(self.work.GROWTH_FILE.read_text("utf-8"))
        saved["goals"]["阿木"][0]["now"] = {"rank": 2}               # 等级没看清
        self.work.GROWTH_FILE.write_text(json.dumps(saved, ensure_ascii=False), "utf-8")
        self.assertIn("等级 5→10", self.a._plan("阿木", "ten")[1])
        self.assertIn("一共 3 只", self.a._box()[1])
        self.assertIn("木工房", self.a._home()[1])
        self.assertIn("小二", self.work.HOME_FILE.read_text("utf-8"), "家园里有一只起过名字的")
        for _question, facts in (self.a._box(), self.a._home()):
            self.assertTrue(NICK not in facts and "小二" not in facts, facts)
            self.assertNotRegex(facts, "[a-z_]{3,}|user_data", "写给模型看的那几句要去掉")

    def test_data_that_came_later_is_only_looked_at_after_someone_was_here(self):
        """开软件时游戏数据才装好。没翻到过这一页的不看；正在看的看完再来一遍；看过的重看。"""
        mind, looks, go = self.a.mind(), [], threading.Event()
        with patch.object(self.a, "look_around", lambda *_: looks.append(1) or go.wait(10) and self.a.Around((), {}, {}, (), None)):
            mind.data_came()
            self.quiet()
            self.assertEqual(0, len(looks))
            mind.check()
            mind.data_came()
            go.set()
            self.quiet()
            self.assertEqual(2, len(looks))
            mind.data_came()
            self.quiet()
            self.assertEqual(3, len(looks))

    def test_plan_asks_who_and_how_far(self):
        ai = self.connect(say("先刷首领。"))
        body = self.panel("myai", 480, 640)
        body.presets["plan"].clicked.emit()
        self.assertEqual(("练谁", "练到哪", "阿木"), (body.first_line.name.text(), body.second_line.name.text(), body.first.currentText()))
        self.assertEqual(["再升 10 级", "再升一阶", "全部练满"], [body.second.itemText(i) for i in range(3)])
        body.never.clicked.emit()
        self.assertFalse(body.card.isVisible())
        body.presets["plan"].clicked.emit()
        self.pick(body.second, "全部练满")
        body.explain.clicked.emit()
        self.talk_over()
        self.assertIn("我想把「阿木」全部练满", self.said_to(ai))
        self.assertEqual("帮我定养成计划：阿木，全部练满", body.reply.title.text())

    def test_nothing_left_to_do_is_not_worth_asking(self):
        ai = self.connect(say(FINE))
        hero = dict(kind="角色", name="阿木", now={"level": 10, "rank": 3, "filled": 5})
        self.work.GROWTH_FILE.write_text(json.dumps({"goals": {"阿木": [hero]}, "stock": {}}, ensure_ascii=False), "utf-8")
        body = self.panel("myai", 480, 640)
        body.presets["plan"].clicked.emit()
        self.pick(body.second, "全部练满")
        body.explain.clicked.emit()
        self.talk_over()
        self.assertIn("什么都不用刷", body.reply.said.text())
        self.assertEqual([], ai.seen, "没什么可讲的，别花钱")
        self.assertFalse(body.reply.again.isVisible() or body.reply.unsure.isVisible())

    def test_missing_ones_are_grey_and_say_where_to_look(self):
        for path in (self.desk.roster, self.desk.box, self.work.GROWTH_FILE, self.work.HOME_FILE):
            path.unlink()
        self.connect()
        body = self.panel("myai", 480, 640)
        self.assertEqual([False] * 4, [button.isEnabled() for button in body.presets.values()])
        lines = [line for line in body.lacks if line.isVisible()]
        self.assertEqual(["「帮我配队」「帮我定养成计划」还用不了：还没看过你的角色和背包。", "「看看我的仓库」还用不了：还没看过你的奇波仓库。",
                          "「家园怎么摆」还用不了：还没看过你的家园。"], [line.words.text() for line in lines])
        lines[1].go.clicked.emit()
        self.assertTrue(body.trip.isVisible())
        self.assertIn("奇波仓库从头看一遍，只看不改", body.trip.text.text())
        self.assertFalse(body.trip.yes.isEnabled(), "没打勾不能动手")
        self.assertIn("封你的号", body.trip.danger.text())
        self.flick(body.trip.risk, True)
        self.assertTrue(self.ai.config[RISK])
        self.ai.run_errand = lambda name: "busy"
        body.trip.yes.clicked.emit()
        self.assertEqual("正在做别的事，等它做完再来。", self.said[-1])
        self.ai.run_errand = lambda name, **more: self.asked.append((name, more)) or ""
        lines[1].go.clicked.emit()
        self.assertFalse(body.trip.risk.isVisible(), "打过勾就不再问")
        body.trip.yes.clicked.emit()
        self.assertEqual([("warehouse_read", {})], self.asked)

    def test_without_the_pictures_there_is_no_button_to_go_and_look(self):
        """这台电脑上没有认图用的小图：去了也认不出来，不给「去看」，说清楚为什么。"""
        for path in (self.desk.roster, self.desk.box, self.work.GROWTH_FILE, self.work.HOME_FILE, *self.root.glob("packs/*/*_icons.npz")):
            path.unlink()
        self.connect()
        body = self.panel("myai", 480, 640)
        lines = [line for line in body.lacks if line.isVisible()]
        self.assertEqual(3, len(lines))
        for line in lines:
            self.assertRegex(line.words.text(), "还没看过.*没有认图用的小图")
            self.assertFalse(line.go.isVisible())

    def test_one_broken_file_does_not_grey_out_the_rest(self):
        self.work.GROWTH_FILE.write_text(json.dumps({"goals": {"阿木": 5}}), "utf-8")
        self.connect()
        body = self.panel("myai", 480, 640)
        self.assertEqual({"team": True, "plan": False, "box": True, "home": True}, {key: button.isEnabled() for key, button in body.presets.items()})
        line, = [line for line in body.lacks if line.isVisible()]
        self.assertIn("「帮我定养成计划」还用不了：软件这边出了错", line.words.text())

    def test_reading_on_the_users_own_desktop_counts_down(self):
        """用自己的桌面看：先说清楚，数 5 秒让人把手拿开，数的时候停得下来；没看成在原地说为什么。"""
        from src.ui.panels import Feed
        self.env.devices.capture = "WGC"
        self.desk.box.unlink()
        self.connect()
        self.ai.config[RISK] = True
        body, clock = self.panel("myai", 480, 640), [1000.]
        line, = [line for line in body.lacks if line.isVisible()]
        with patch.object(self.a.actions, "_now", lambda: clock[0]):
            for stop in (True, False):
                line.go.clicked.emit()
                self.assertIn("把手从鼠标键盘上拿开", body.trip.hands.text())
                self.assertTrue(body.trip.hands.isVisible())
                body.trip.yes.clicked.emit()
                self.beat()
                self.assertEqual("5 秒后开始，先别碰鼠标键盘", body.doing.text())
                self.assertEqual([], self.asked)
                if stop:
                    body.stop.clicked.emit()
                    clock[0] += 6
                    self.until(lambda: not self.a.actions.counting())
                    self.beat()
                    self.assertEqual(("", []), (body.doing.text(), self.asked), "数着的时候点了停止就不去了")
            clock[0] += 6
            self.until(lambda: self.asked)
        self.assertEqual([("warehouse_read", {})], self.asked)
        body.feed(Feed(facts=NS(chore=NS(key=1, title="看一遍奇波仓库", said="", ok=False, text="「看一遍奇波仓库」没做完，游戏没开。")), advanced=True))
        env.pump()
        self.assertEqual(("「看一遍奇波仓库」没做完，游戏没开。", "warn"), (body.doing.text(), body.doing.property("ink")))
        self.assertFalse(body.stop.isVisible())
        self.have("box")
        self.a.mind().check()
        self.quiet()
        body.feed(Feed(facts=NS(chore=NS(key=1, title="看一遍奇波仓库", said="", ok=False, text="没做完")), advanced=True))
        env.pump()
        self.assertEqual("", body.doing.text(), "已经不缺了，就不再提那一次")

    def test_someone_else_is_using_the_game(self):
        self.desk.box.unlink()
        self.connect()
        self.ai.config[RISK] = True
        body = self.panel("myai", 480, 640)
        next(line for line in body.lacks if line.isVisible()).go.clicked.emit()
        self.env.executor.exclusive_owner = object()
        body.trip.yes.clicked.emit()
        self.assertIn("别的程序正在操作", self.said[-1])
        self.assertEqual([], self.asked)

    def test_no_game_data_offers_no_button(self):
        """软件自己没带资料的，去游戏里看也没用，就不给按钮。"""
        self.desk = replace(self.desk, packs=self.root / "没有")
        self.connect()
        body = self.panel("myai", 480, 640)
        lines = [line for line in body.lacks if line.isVisible()]
        self.assertEqual(4, len(lines))
        self.assertTrue(all("这台电脑没有" in line.words.text() for line in lines))
        self.assertFalse(any(line.go.isVisible() for line in lines))
        self.assertTrue(body.words.isEnabled(), "自己问一句还是可以的")

    def test_a_pack_that_did_not_install_says_why_once(self):
        """软件带了资料、没装成：四样一起缺，真正的缘故只说一遍。"""
        from src.kibo import data_pack
        self.desk = replace(self.desk, packs=self.root / "没有")
        self.connect()
        with patch.object(data_pack, "why", lambda: "硬盘满了，游戏数据展开要 84 MB。腾出地方以后再找一次，或者重开软件。"):
            body = self.panel("myai", 480, 640)
            line, = [line for line in body.lacks if line.isVisible()]
        self.assertRegex(line.words.text(), "帮我配队.*帮我定养成计划.*还用不了：硬盘满了，游戏数据展开要 84 MB。")
        self.assertFalse(line.go.isVisible())

    def test_reading_in_the_game_shows_how_far_and_can_be_stopped(self):
        from src.ui.panels import Feed
        self.desk.box.unlink()
        self.connect()
        body = self.panel("myai", 480, 640)
        doing = NS(chore=NS(key=1, title="看一遍奇波仓库", said="翻到第 3 间", ok=None))
        body.feed(Feed(facts=doing, advanced=True))
        env.pump()
        self.assertEqual("正在看一遍奇波仓库：翻到第 3 间", body.doing.text())
        self.assertTrue(body.stop.isVisible())
        with patch.object(self.a.actions, "stop_all") as stopped:
            body.stop.clicked.emit()
        stopped.assert_called_once()
        self.have("box")
        body.feed(Feed(facts=NS(chore=NS(key=1, title="看一遍奇波仓库", said="", ok=True)), advanced=True))
        self.quiet()
        self.assertTrue(body.presets["box"].isEnabled(), "看完了自己就亮，不用再点")
        self.assertFalse(body.stop.isVisible())

    def test_own_question_with_what_it_looked_up(self):
        ai = self.connect(say(calls=[("suggest_team", {"stage": "木桩大会"})]), say("带**阿扇**去，在第 1 屋。"), price=PRICE)
        body = self.panel("myai", 480, 640)
        self.assertRegex(body.send.text(), "^问它（.*(元|分钱)）$")
        self.assertFalse(body.send.isEnabled(), "什么都没写")
        body.words.setText(" 打木桩带谁 ")
        body.send.clicked.emit()
        self.assertEqual("", body.words.text())
        self.talk_over()
        self.assertEqual("问它一句：打木桩带谁", body.reply.title.text())
        self.assertEqual("带阿扇去，在第 1 间。", body.reply.said.text())
        self.assertTrue(body.reply.basis.isVisible() and not body.reply.used.isVisible())
        body.reply.basis.head.setChecked(True)
        body.reply.basis.head.clicked[bool].emit(True)
        self.assertTrue(body.reply.used.isVisible())
        self.assertTrue(body.reply.used.text().startswith("配队（木桩大会）\n"), body.reply.used.text())
        self.assertNotIn("suggest_team", body.reply.used.text())
        self.assertEqual({"type": "function"}.items() & ai.seen[0].body["tools"][0].items(), {"type": "function"}.items())
        offered = {tool["function"]["name"] for tool in ai.seen[0].body["tools"]}
        self.assertEqual(set(self.host.SENDS), offered, "同意页上写的就是给它用的，一样不多")

    def test_numbers_it_made_up_are_marked(self):
        self.connect(say("先去打首领，要 90 体力。大概要刷 77 次。红石一够了。"))
        body = self.panel("myai", 480, 640)
        body.presets["plan"].clicked.emit()
        body.explain.clicked.emit()
        self.talk_over()
        from src.ui import look
        html = body.reply.said.text()
        self.assertRegex(html, f'先去打首领，要 90 体力。<span style="color:{look.color("warn")}[^>]*>大概要刷 77 次。</span>红石一够了。')
        self.assertIn("77", body.reply.odd.text())
        self.assertIn("别当真", body.reply.odd.text())

    def test_what_it_writes_is_only_text(self):
        """AI 写网页代码也只是照样显示出来，不会变成链接、图片，更不会去联网。"""
        self.connect(say('看这里<img src="http://x.invalid/x.png"><a href="http://x.invalid/">点我</a>\n先换木工房。'))
        body = self.panel("myai", 480, 640)
        body.presets["home"].clicked.emit()
        self.talk_over()
        self.assertIn("&lt;img", body.reply.said.text())
        self.assertNotIn("<img", body.reply.said.text())
        self.assertNotIn("<a ", body.reply.said.text())
        self.assertFalse(body.reply.said.openExternalLinks())

    def test_dear_ones_are_asked_twice(self):
        ai = self.connect(say(FINE), price=dict(sent=300., got=300., day="2026-12-20"))
        self.a.mind().set_cap("month_yuan", 100)
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stage == "price")
        self.assertRegex(body.price.text.text(), r"^这一次约 \d+\.\d\d 元，发吗？$")
        self.assertTrue(body.reply.facts.isVisible() and not body.reply.halt.isVisible())
        body.price.no.clicked.emit()
        self.assertEqual(("没有发，一分钱都没花。", []), (mind.talk.answer.text, ai.seen))
        self.assertFalse(body.price.isVisible())
        body.reply.again.clicked.emit()
        self.until(lambda: mind.talk.stage == "price")
        body.price.yes.clicked.emit()
        self.talk_over()
        self.assertEqual((FINE, 1), (body.reply.said.text(), len(ai.seen)))

    def test_not_waiting_any_longer(self):
        ai = self.connect(hang(), say(FINE))
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stop._line is not None and ai.seen)         # 对面还没收到就叫停的话，不说话的那一回会轮到下一问
        at = time.monotonic()
        body.reply.halt.clicked.emit()
        self.talk_over()
        self.assertLess(time.monotonic() - at, 3)
        self.assertEqual(self.providers.SAYS[self.providers.STOPPED], body.reply.said.text())
        self.assertIn("软件自己算的", body.reply.note.text())
        self.assertTrue(body.reply.facts.isVisible(), "没问成，软件算好的照样看得到")
        body.reply.again.clicked.emit()
        self.talk_over()
        self.assertEqual(FINE, body.reply.said.text())

    def test_quitting_does_not_leave_it_running(self):
        self.connect(hang())
        mind = self.a.mind()
        self.assertEqual("", mind.ask("问一句", lambda: ("在吗", "")))
        self.until(lambda: mind.talk.stop._line is not None)
        thread, at = mind.threads["talk"], time.monotonic()
        mind.leave()
        self.assertLess(time.monotonic() - at, 2)
        self.assertFalse(thread.is_alive())

    def test_asking_goes_on_while_the_page_is_away(self):
        """问到一半翻走、关掉、换主题、再打开，都接得上；答案来的时候页面不在也不会崩。"""
        from ok.ui.qt.kit.theme import Theme, theme
        go, again = threading.Event(), threading.Event()
        right = re.search(r"\d+", self.a._home()[1])[0]             # 一个都对不上的整份不用，所以掺一个真的
        self.connect(later(go, say(FINE)), later(again, say(f"木工房写的是 {right}。大概要刷 77 次。")))
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stage == "asking")
        self.frame.hide()
        self.frame.deleteLater()
        env.pump()
        go.set()
        self.talk_over()
        body = self.panel("myai", 480, 640)
        self.assertEqual(FINE, body.reply.said.text())
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stage == "asking")
        self.addCleanup(theme.set_theme, Theme.DARK)
        theme.set_theme(Theme.LIGHT)
        env.pump()
        self.assertTrue(body.reply.halt.isVisible())
        again.set()
        self.talk_over()
        light = body.reply.said.text()
        theme.set_theme(Theme.DARK)
        env.pump()
        self.assertTrue("<span" in light and light != body.reply.said.text(), "标黄的颜色要跟着主题换")

    def test_one_at_a_time(self):
        ai = self.connect(hang())
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.presets["home"].clicked.emit()
        body.words.setText("在吗")
        self.assertFalse(body.send.isEnabled())
        body.words.returnPressed.emit()
        self.assertIn("上一个还没答完", self.said[-1])
        self.assertEqual("在吗", body.words.text(), "没发出去，写好的字要留着")
        self.assertEqual("busy", mind.ask("别处问的", lambda: ("在吗", "")))
        self.assertLessEqual(len(ai.seen), 1)
        self.assertFalse(body.swap.isEnabled(), "问着的时候不能换一家")

    def test_trouble_while_asking_leads_to_the_step(self):
        self.connect(fail(401, "invalid api key"))
        body = self.panel("myai", 480, 640)
        body.presets["home"].clicked.emit()
        self.talk_over()
        self.assertEqual("重新贴口令", body.reply.fix.text())
        self.assertFalse(body.reply.paid.isVisible(), "没收钱就不提钱")
        body.reply.fix.clicked.emit()
        self.assertTrue(body.key.isVisible())
        body.back.clicked.emit()
        self.assertTrue(body.chat.isVisible())

    def test_limits_stop_it_before_anything_is_sent(self):
        ai, mind = self.connect(say(FINE), price=PRICE), self.a.mind()
        body = self.panel("myai", 480, 640)
        for key, word in (("day_times", "今天的次数用完了"), ("month_yuan", "这个月的上限到了")):
            with self.subTest(key):
                mind.set_cap(key, 0)
                body.presets["home"].clicked.emit()
                self.talk_over()
                self.assertIn(word, body.reply.said.text())
                mind.set_cap(key, 50)
        self.assertEqual([], ai.seen)

    def test_names_and_keys_in_the_question_stay_here(self):
        ai = self.connect(say("知道了。"))
        body = self.panel("myai", 480, 640)
        body.words.setText(f"{NICK}多少级了")
        body.send.clicked.emit()
        self.talk_over()
        self.assertEqual([], ai.seen)
        self.assertIn("你问的话", body.reply.said.text())
        body.words.setText(f"我的口令是 {KEY}")
        body.send.clicked.emit()
        self.talk_over()
        self.assertNotIn(KEY, "".join(seen.raw.decode() for seen in ai.seen))

    def test_taking_back_the_consent_elsewhere_stops_it(self):
        """在「我同意过的事」里收回：正在问的停下，这一页回到「看清会发什么」。"""
        self.connect(hang())
        body, mind = self.panel("myai", 480, 640), self.a.mind()
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stop._line is not None)
        self.consent.withdraw("send_ai_text", mind.who.name)
        mind.beat()                                                # 外壳每一拍叫
        self.talk_over()
        self.beat()
        self.assertEqual("now", self.step_shown()[2])
        self.assertTrue(body.setup.isVisible())

    def test_software_trouble_is_said_and_not_leaked(self):
        self.connect()
        mind = self.a.mind()
        self.assertEqual("", mind.ask("问一句", MagicMock(side_effect=RuntimeError(f"{NICK} 坏了"))))
        self.talk_over()
        self.assertIn("软件这边出了错", mind.talk.answer.text)
        self.assertNotIn(NICK, "\n".join(self.log))
        self.assertIn("RuntimeError", "\n".join(self.log))


class CostTests(Ai):
    """花了多少：知道单价才写钱数，两个上限随时能改。"""

    def spend(self, *script, price=None):
        """问一次，回来以后把这一块摆出来。"""
        self.have("home")
        ai, mind = self.connect(*script, price=price), self.a.mind()
        self.assertEqual("", mind.ask("家园怎么摆", self.a._home))
        self.talk_over()
        self.quiet()
        return ai

    def test_never_used(self):
        body = self.panel("aicost")
        self.assertEqual("这个月还没用过", body.big.text())
        self.assertEqual("每个月最多 10 元，到了就先不问了。", body.month.text())
        self.assertEqual("今天问了 0 次。一天最多 50 次。", body.today.text())
        self.assertFalse(body.priced.isVisible() or body.by.isVisible(), "还没选哪一家，填了单价也不知道是谁的")

    def test_money_with_the_day_of_the_price(self):
        self.spend(say(FINE, use=(200_000, 10_000)), price=PRICE)
        body = self.panel("aicost")
        self.assertEqual("约 0.48 元", body.big.text())
        self.assertIn("用了约 210000 字", body.month.text())
        self.assertIn("每个月最多 10 元", body.month.text())
        self.assertIn("约 0.48 元", body.today.text())
        self.assertRegex(body.by.text(), "^照( 12 月 20 日|昨天|今天)抄的单价估的，以那家的账单为准。$")

    def test_only_words_when_the_price_is_unknown(self):
        """没有单价不编钱数，也要说清每个月几元这个上限管不着它。"""
        ai = self.fake(say(FINE, use=(1000, 234)))
        self.have("home")
        with patch.dict(self.providers.SHOPS, deepseek=replace(self.providers.SHOPS["deepseek"], url=ai.url)):
            mind = self.a.mind()
            mind.choose("deepseek")
            mind.save_key(KEY)
            self.consent.agree("send_ai_text", "DeepSeek")
            mind.put(tested=dict(at="", ok=True, kind="", text=""))
            mind.finish()
            mind.ask("家园怎么摆", self.a._home)
            self.talk_over()
            self.quiet()
            body = self.panel("aicost")
            self.assertEqual("约 1234 字", body.big.text())
            self.assertIn("算不出几元", body.month.text())
            self.assertNotRegex("".join(words(body)), r"\d 元|分钱")
            self.assertEqual("填单价", body.priced.text())
            self.assertIn("算不出一次几元", self.panel("myai", 480, 640).each.text())
            self.assertIn("不知道单价", self.panel("myai", 480, 640).reply.paid.text())
            body = self.panel("aicost", height=420)
            body.priced.clicked.emit()
            env.pump()
            for sent, got in (("", ""), ("两块", "8"), ("-1", "8"), ("nan", "8")):
                body.sent.setText(sent)
                body.got.setText(got)
                next(button for button in body.prices.findChildren(QAbstractButton) if button.text() == "存好").clicked.emit()
                self.assertEqual("两格都要填数字，不能是负数。", body.wrong.text())
            body.sent.setText(" 2 ")
            body.got.setText("8")
            next(button for button in body.prices.findChildren(QAbstractButton) if button.text() == "存好").clicked.emit()
            env.pump()
            self.assertEqual((2., 8.), (mind.who.price.sent, mind.who.price.got))
            self.assertEqual(f"{datetime.now():%Y}", mind.who.price.day[:4])
            self.assertFalse(body.prices.isVisible())
            self.assertEqual("改单价", body.priced.text())
            self.assertTrue(mind.tested(), "填单价不用重新试")
            body.priced.clicked.emit()
            self.assertEqual("2", body.sent.text())
            body.drop.clicked.emit()
            self.assertIsNone(mind.who.price)

    def test_own_computer_costs_nothing(self):
        self.spend(say(FINE))
        body = self.panel("aicost")
        self.assertEqual("不花钱", body.big.text())
        self.assertNotIn("最多 10 元", body.month.text())

    def test_limits_are_kept_and_obeyed(self):
        body, mind = self.panel("aicost", height=420), self.a.mind()
        body.edit.clicked.emit()
        env.pump()
        self.assertTrue(body.caps.isVisible())
        body.month_cap.setValue(25)
        body.day_cap.setValue(0)
        env.pump()
        self.assertEqual((25, 0), (mind.book.month_yuan, mind.book.day_times))
        kept = self.on_disk("kibo_ai")
        self.assertEqual((25, 0), (kept["month_yuan"], kept["day_times"]))
        self.assertIn("每个月最多 25 元", body.month.text())
        self.a._mind = None                                        # 关了再打开
        self.assertEqual((25, 0), (self.a.mind().book.month_yuan, self.a.mind().book.day_times))

    def test_after_midnight_today_starts_again(self):
        self.spend(say(FINE), price=PRICE)
        body, mind = self.panel("aicost"), self.a.mind()
        self.assertIn("用了 1 次", body.today.text())
        mind.book._clock = lambda: time.time() + 86400
        mind.day = "2026-01-01"                                    # 上次数的是昨天
        self.beat()
        self.quiet()
        self.assertIn("今天问了 0 次", body.today.text())

    def test_books_that_cannot_be_read_are_said(self):
        self.spend(say(FINE), price=PRICE)
        from src.kibo.ai.ledger import Over
        with patch.object(self.a.mind().book, "month", side_effect=Over("花了多少的记录读不出来，先不问 AI 了。")):
            body = self.panel("aicost")
            self.assertEqual("花了多少的记录读不出来，先不问 AI 了。", body.month.text())
            self.assertFalse(body.big.isVisible(), "读不出来就别写一个数")


class SentTests(Ai):
    """发出去过什么：一次一行，原文一个字不改，能全部删掉。"""

    def talked(self):
        """一次查了一样再答，一次对方报错。"""
        self.have()
        ai, mind = self.connect(say(calls=[("suggest_team", {"stage": "木桩大会"})]), say(FINE), fail(402, "Insufficient Balance"), price=PRICE), self.a.mind()
        for why, make in (("问它一句", lambda: ("打木桩带谁", "")), ("家园怎么摆", self.a._home)):
            self.assertEqual("", mind.ask(why, make))
            self.talk_over()
        self.quiet()
        return ai

    def test_nothing_yet(self):
        body = self.panel("aisent")
        self.assertIn("还没发过", body.note.text())
        self.assertFalse(body.wipe.isVisible() or body.list.isVisible())

    def test_one_line_for_one_question(self):
        ai = self.talked()
        body = self.panel("aisent", 480, 400)
        self.assertEqual(["家园怎么摆", "问它一句"], [one.why for one in body.rows], "新的在前")
        self.assertEqual([1, 2], [len(one.rows) for one in body.rows])
        failed, asked = body.rows
        self.assertEqual(("没余额", ""), (failed.end, failed.cost), "对方报错的不收钱，就不写钱数")
        self.assertIn("分钱", asked.cost)
        self.assertRegex(body.list.rows.index(0, 0).data(Qt.ItemDataRole.AccessibleTextRole), "家园怎么摆，http.+没成：没余额")

        body.list.pressed_row.emit(asked)
        env.pump()
        self.assertTrue(body.reader.isVisible() and not body.front.isVisible())
        paper = body.paper.toPlainText()
        for word in ("软件定的规矩", "资料，和问的话", "打木桩带谁", "要查「配队」", "软件替它查到的", "另外告诉它"):
            self.assertIn(word, paper)
        self.assertNotIn('"role"', paper)
        body.how.clicked.emit()
        raw = body.paper.toPlainText()
        for seen in ai.seen[:2]:
            self.assertIn(seen.raw.decode("utf-8"), raw, "原文一个字都不改")
        body.sides.item("got").setChecked(True)
        env.pump()
        self.assertIn('"tool_calls"', body.paper.toPlainText())
        body.how.clicked.emit()
        self.assertIn(FINE, body.paper.toPlainText())
        self.assertNotIn(KEY, raw)

        self.beat()                                                # 又来了一拍，还停在这一次
        self.assertTrue(body.reader.isVisible())
        body.back.clicked.emit()
        self.assertTrue(body.front.isVisible())

    def test_new_ones_show_up_by_themselves(self):
        self.have("home")
        self.connect(say(FINE))
        body, mind = self.panel("aisent", 480, 400), self.a.mind()
        self.assertEqual([], body.rows)
        mind.ask("家园怎么摆", self.a._home)
        self.talk_over()
        self.quiet()
        self.assertEqual(["家园怎么摆"], [one.why for one in body.rows])

    def test_wipe_asks_first_and_keeps_the_bill(self):
        self.talked()
        body, mind = self.panel("aisent", 480, 400), self.a.mind()
        files = lambda: list(Path("user_data/ai").glob("sent-*"))
        body.wipe.clicked.emit()
        self.assertIn("找不回来", body.ask.text.text())
        body.ask.no.clicked.emit()
        self.assertTrue(files())
        body.wipe.clicked.emit()
        body.ask.yes.clicked.emit()
        self.quiet()
        self.assertEqual(([], []), (files(), body.rows))
        self.assertEqual("删干净了。", self.said[-1])
        self.assertEqual(2, mind.book.today().times, "花了多少照样记着")

    def test_wipe_that_failed_is_said(self):
        self.talked()
        body = self.panel("aisent", 480, 400)
        with patch.object(self.a.mind().book, "wipe", return_value=False):
            body.wipe.clicked.emit()
            body.ask.yes.clicked.emit()
        self.assertIn("有的没删掉", self.said[-1])

    def test_odd_rows_are_shown_as_they_are(self):
        """写坏的、别的版本写的，读不懂也照样给看，不能打不开。"""
        self.assertEqual([], self.a.talks([]))
        base = dict(talk="t", at="2026-12-21 10:00:00", use=[1, 1], yuan=None)
        for sent, got in (("{", "x"), ("[]", "[]"), ('{"messages": [{"role": "别的", "content": 5}]}', '{"choices": []}'), ('{"messages": 3}', "null"), ("", "")):
            with self.subTest(sent):
                one = self.a.talks([base | dict(sent=sent, got=got)])[0]
                for side, text in (("sent", sent), ("got", got)):
                    self.assertIn(text, self.a.neat_text(one, side))
                    self.assertIn(text, self.a.raw_text(one, side))


class Doors(Ai):
    """真的本机通道，外面的程序真的连进来。只有「真去动手」那一下是假的。"""

    def setUp(self):
        super().setUp()
        from src.kibo.channel import guard, pages
        self.gate.now = lambda: guard.Now(consent=self.ai.config[RISK] and self.task.config[RISK], playing=False, look=pages.Look(minimap=True, mounted=False))

    def unfold(self, fold):
        fold.head.setChecked(True)
        fold.head.clicked[bool].emit(True)
        env.pump()


class DoorTests(Doors):
    """通用 AI 通道。"""

    def test_closed_until_the_switch(self):
        body = self.panel("gateway")
        self.assertEqual("关着，谁都进不来。", body.line.note.text())
        self.assertFalse(body.more.isVisible() or body.boot_line.isVisible() or self.a.open_now())
        self.flick(body.switch, True)
        self.assertTrue(body.switch.isChecked())
        self.until(lambda: self.a.open_now() and not self.gate.turning)
        self.beat()
        self.assertIn("只有这台电脑上的程序连得进来", body.line.note.text())
        self.assertIn("半小时没人用就自己关", body.line.note.text())
        self.assertTrue(body.more.isVisible())
        self.assertIn("还没有程序连上来", body.guests.text())
        note = self.root / "door" / "http" / "session.json"
        self.assertTrue(note.exists())
        self.flick(body.switch, False)
        self.until(lambda: not self.gate.turning)
        self.beat()
        self.assertEqual((False, False, False), (note.exists(), self.a.open_now(), body.more.isVisible()))

    def test_before_the_software_is_ready(self):
        self.window._kibo_door = None
        body = self.panel("gateway")
        self.assertIn("再等几秒", body.line.note.text())
        self.assertFalse(body.switch.isEnabled())
        self.assertEqual("「通用 AI 通道」关着，没有谁会来问。", self.panel("nods").none.text())
        self.assertEqual((), self.a.alerts())
        self.a.mind().beat()

    def test_did_not_open(self):
        from src.kibo.channel import server_http
        body = self.panel("gateway")
        with patch.object(server_http, "serve", side_effect=OSError("占着")):
            self.flick(body.switch, True)
            self.until(lambda: not self.gate.turning)
        self.beat()
        self.assertEqual((False, "bad"), (body.switch.isChecked(), body.line.note.property("ink")))
        self.assertIn("没开起来", body.line.note.text())
        self.flick(body.switch, True)
        self.until(self.a.open_now)

    def test_who_came_and_what_they_did(self):
        self.open()
        body = self.panel("gateway", 480, 900)
        for n in range(12):
            self.outside("get_state")
        self.outside("lookup", {"name": "石一"}, "Cherry\nStudio" + "长" * 90)
        self.gate.channel.audit.write(self.host.WHO, "lookup", "查资料", {}, True, "found", "", .1)          # 用户自己问 AI 时查的
        self.gate.channel.audit.write("", "lookup", "查资料", {}, True, "found", "", .1)
        for n in range(12):
            self.outside("get_state")
        self.beat()
        said = body.guests.text().split("\n")
        self.assertRegex(said[0], r"^「Claude」连着，\d\d:\d\d 连上的。$")
        self.assertEqual(3, len(said))
        self.assertIn("没报名字的程序", said[1])
        self.assertLess(len(said[2]), 70)
        self.assertEqual("", body.did.text(), "没点开就不去读账本")
        self.unfold(body.done)
        lines = body.did.text().split("\n")
        self.assertEqual(20, len(lines))
        self.assertIn("Claude 用了「", lines[0])
        self.assertFalse(any(self.host.WHO in line for line in lines))
        self.assertTrue(any("石一" in line for line in lines))
        self.outside("lookup", {"name": "布团"})
        self.beat()
        self.assertIn("布团", body.did.text().split("\n")[0], "新的在最上面")
        for guest in self.gate.guests.values():
            guest.last -= 600
        self.beat()
        self.assertEqual("现在没有程序连着。「Claude」10 分钟前来过。", body.guests.text())

    def test_every_way_to_connect_is_spelled_out(self):
        self.open()
        body = self.panel("gateway", 420, 1100)
        self.unfold(body.how)
        for key, count in (("claude", 5), ("cherry", 4), ("other", 3)):
            with self.subTest(key):
                body.which.item(key).setChecked(True)
                env.pump()
                steps = [line.text() for line in body.steps if line.isVisible()]
                self.assertEqual([str(n) for n in range(1, count + 1)], [step.split(".")[0] for step in steps])
                kibo = json.loads(body.paper.toPlainText())["mcpServers"]["ok-kibo"]
                self.assertTrue(Path(kibo["command"]).is_file() and Path(kibo["args"][0]).is_file(), kibo)
                self.assertEqual("python.exe", Path(kibo["command"]).name)
                self.assertEqual(key == "other", body.apart.isVisible() and body.copy_key.isVisible() and body.new_key.isVisible())
                body.copy.clicked.emit()
                self.assertEqual(body.paper.toPlainText(), QApplication.clipboard().text())
        self.assertIn(kibo["command"], body.apart.toPlainText())
        self.assertNotIn(self.gate.service.token, "".join(words(body)) + body.paper.toPlainText(), "口令不摊在屏幕上")
        body.copy_key.clicked.emit()
        self.assertEqual(f"{self.gate.service.url}\n{self.gate.service.token}", QApplication.clipboard().text())
        token = self.gate.service.token
        body.new_key.clicked.emit()
        self.until(lambda: self.a.open_now() and not self.gate.turning)
        self.assertNotEqual(token, self.gate.service.token)

    def test_the_copied_words_really_work(self):
        """照贴出来的那一段把脚本拉起来：真的连得上，问得到，这边也看得到它来了。"""
        import anyio
        from mcp.client.client import Client
        from mcp.client.stdio import StdioServerParameters
        from mcp_types import Implementation
        self.open()
        body, got = self.panel("gateway", 480, 900), []
        kibo = json.loads(self.a.recipe())["mcpServers"]["ok-kibo"]
        script = StdioServerParameters(command=kibo["command"], args=[*kibo["args"], "--dir", str(self.root / "door")], cwd=self.root)

        async def main():
            async with Client(script, mode="legacy", client_info=Implementation(name="Claude 电脑版", version="1"), read_timeout_seconds=40) as client:
                got.append((await client.call_tool("get_state", {})).content[0].text)
        thread = threading.Thread(target=lambda: anyio.run(main))
        thread.start()
        self.until(lambda: not thread.is_alive(), 60)
        self.assertIn("软件没有在看游戏", got[0])
        self.beat()
        self.assertIn("「Claude 电脑版」连着", body.guests.text())

    def test_finds_python_in_both_kinds_of_install(self):
        """装好的版本是用 pythonw.exe 开的，它没有标准输入输出，要旁边那个 python.exe；源码版在 .venv 里。"""
        place = self.root / "装好的" / "apps" / "ok-kibo"
        for name in ("python/pythonw.exe", "python/python.exe", "working/src/kibo/channel/server_mcp.py"):
            (place / name).parent.mkdir(parents=True, exist_ok=True)
            (place / name).write_bytes(b"")
        with patch.object(sys, "executable", str(place / "python/pythonw.exe")):
            self.assertEqual(place / "python/python.exe", self.a.python())
        with patch.object(sys, "executable", ""), patch.object(sys, "prefix", str(self.root / "没有")), patch.object(self.a, "ROOT", place / "working"):
            self.assertEqual(place / "python/python.exe", self.a.python())
            (place / "python/python.exe").unlink()
            self.assertIsNone(self.a.python())
            self.assertEqual("", self.a.recipe())
            self.open()
            body = self.panel("gateway", 480, 900)
            self.unfold(body.how)
            self.assertIn("python.exe", body.missing.text())
            self.assertFalse(body.paper.isVisible() or body.copy.isVisible())
        with patch.object(self.a, "SCRIPT", self.root / "没有.py"):
            self.assertEqual("", self.a.recipe())

    def test_both_ticks_are_needed_and_can_be_taken_back(self):
        self.open()
        body = self.panel("gateway", 480, 900)
        self.assertIn("只能看情况", body.can.text())
        self.assertIn("鼠标", body.danger.text())
        self.flick(body.risk, True)
        self.assertTrue(self.ai.config[RISK] and not self.task.config[RISK], "两个勾是分开的")
        self.assertIn("还差一个勾", body.can.text())
        body.go_risk.clicked.emit()
        self.assertEqual("show_risk", self.shell.do.call_args[0][0].do)
        self.task.config[RISK] = True
        self.beat()
        self.assertIn("跑图、去某个地方、捡蛋、打群落、替用户回话、去看一遍、换世界等级、停下", body.can.text())
        self.assertFalse(body.go_risk.isVisible())
        self.env.devices.capture = "WGC"                           # 用自己的桌面跑
        self.beat()
        self.assertIn("只能看", body.can.text())
        self.env.devices.capture = "ChildSession"
        self.task.config[RIDE], self.task.enabled = True, True     # 正带着 AI 跑图：收回就要停
        with patch.object(self.a.actions, "stop_all") as stopped:
            self.flick(body.risk, False)
        stopped.assert_called_once()
        self.assertEqual((False, False), (self.ai.config[RISK], self.task.config[RIDE]))
        self.assertIn("收回", self.said[-1])

    def test_taking_back_stops_what_the_ai_started(self):
        """外面的 AI 自己开的那一趟、交代的那件作业，收回时都要停；用户自己开的那一趟不动。"""
        self.open()
        body, run = self.panel("gateway", 480, 900), self.a.actions._run
        self.ai.config[RISK] = self.task.config[RISK] = True

        def fly(*_args, window=None):
            run.started_at = time.monotonic()
            self.task.enabled = True
            return ""
        with patch.object(self.a.actions, "stop_all") as stopped, patch.object(self.a.actions, "fly_map", side_effect=fly):
            self.assertTrue(self.outside("follow_route", {"route": "新芽山谷"})["ok"])
            self.assertTrue(self.gate.led())
            self.flick(body.risk, False)
            self.assertEqual(1, stopped.call_count)
            self.assertIn("正在跑的先停下", self.said[-1])
            fly()                                                  # 用户自己又开了一趟
            self.flick(body.risk, True)
            self.flick(body.risk, False)
            self.assertEqual(1, stopped.call_count, "不是它开的不停")
            self.ai.errand = NS(report=None, title="看一遍家园", halt=False)
            self.flick(body.risk, True)
            self.flick(body.risk, False)
            self.assertEqual(2, stopped.call_count)

    def test_nobody_hides_behind_our_own_name(self):
        """「刚做了什么」不列用户自己问 AI 时查的。外面的程序报这个名字，照样要列出来。"""
        self.open()
        body = self.panel("gateway", 480, 900)
        self.unfold(body.done)
        self.assertEqual("还没有记录。", body.did.text())
        self.outside("lookup", {"name": "石一"}, f" 用户接的\tAI ")
        self.beat()
        self.assertIn("「冒名的程序」连着", body.guests.text())
        self.assertIn("冒名的程序 用了「查资料」：石一", body.did.text())

    def test_key_button_after_it_closed_by_itself(self):
        self.open()
        body = self.panel("gateway", 480, 900)
        QApplication.clipboard().setText("原来的")
        self.gate.close()
        body.copy_key.clicked.emit()
        self.assertEqual("原来的", QApplication.clipboard().text())

    def test_stop_while_a_hunt_closes_up(self):
        """反复打奇波正在收尾：这颗按钮写的是「停止」，点了不能当成马上放手，不然等级调不回去。外面的 AI 照样关在门外。"""
        self.open()
        body = self.panel("gateway", 480, 900)
        with patch.object(self.a.actions, "stop_all") as stopped, patch.object(self.a.actions, "closing_hunt", return_value=True), \
                patch.object(self.a.actions, "close_channel") as closed:
            body.stop.clicked.emit()
            stopped.assert_not_called()
            closed.assert_called_once_with()
        self.assertEqual("正在收尾，先别关游戏", self.said[-1])

    def test_stop_says_what_happened(self):
        self.open()
        body = self.panel("gateway", 480, 900)
        for stopped, word in (([self.task], "停下了。"), ([], "现在没有在做什么。")):
            with patch.object(self.a.actions, "stop_all", return_value=stopped):
                body.stop.clicked.emit()
            self.assertEqual(word, self.said[-1])

    def test_opens_with_the_software_only_when_asked(self):
        self.open()
        body = self.panel("gateway", 480, 900)
        self.assertFalse(body.boot.isChecked())
        self.flick(body.boot, True)
        self.assertTrue(self.ai.config[AUTO])
        self.assertNotIn("半小时", body.line.note.text())
        self.gate.close()
        self.beat()
        self.assertTrue(body.boot_line.isVisible(), "关着也要能取消")
        self.flick(body.boot, False)
        self.assertFalse(self.ai.config[AUTO] or body.boot_line.isVisible())

    def test_closes_itself_when_nobody_comes(self):
        mind = self.a.mind()
        self.open()
        body = self.panel("gateway")
        mind.beat()
        self.assertTrue(self.a.open_now())
        self.gate.used_at -= self.a.IDLE_S + 1
        self.ai.config[AUTO] = True
        mind.beat()
        self.assertFalse(self.gate.turning, "说过要一直开着的不关")
        self.ai.config[AUTO] = False
        mind.beat()
        self.until(lambda: not self.a.open_now() and not self.gate.turning)
        self.beat()
        self.assertEqual("半小时没有程序来用，自己关了。", body.line.note.text())
        self.gate.open()                                           # 软件打开时自己开的，后来用户不要「打开软件就开」了，也照这个规矩
        self.gate.used_at -= self.a.IDLE_S + 1
        mind.beat()
        self.until(lambda: not self.a.open_now())

    def test_stays_open_while_its_own_trip_is_going(self):
        """外面的 AI 开的群落要打一个小时，中间不一定有人来问。关了门，它停下来问用户时就再没有谁能回话、也叫不停。"""
        mind = self.a.mind()
        self.open()
        mind.beat()
        self.gate.used_at -= self.a.IDLE_S + 1
        with patch.object(self.gate, "led", return_value=True), patch.object(self.a, "going", return_value=True):
            mind.beat()
        self.assertFalse(self.gate.turning)
        mind.beat()
        self.assertFalse(self.gate.turning, "刚打完也不马上关，留够时间来问结果")
        self.gate.used_at -= self.a.IDLE_S + 1
        mind.beat()
        self.until(lambda: not self.a.open_now())

    def test_window_made_again_takes_the_door_along(self):
        """换语言会重造窗口，门跟着换了一扇。旧的不能还开着：看着没开，其实有人进得来。"""
        from src.ui.ai_door import Door
        mind = self.a.mind()
        self.open()
        mind.beat()
        old, self.gate = self.gate, Door(self.window, task=self.gate._task)
        self.window._kibo_door = self.gate
        mind.beat()
        self.until(lambda: old.service is None and self.gate.service is not None)
        self.addCleanup(self.gate.close)

    def test_shut_closes_every_way_in(self):
        self.open()
        with patch.object(self.a.actions, "close_channel") as old:
            self.a.shut()
        old.assert_called_once()
        self.until(lambda: not self.a.open_now())


class NodTests(Doors):
    """等你点头的事。真去抓、真去打的那几样还没接，这里接上假的，把整条线走一遍。"""

    def setUp(self):
        super().setUp()
        from src.kibo.channel.knowledge import reply
        self.ai.config[RISK] = self.task.config[RISK] = True
        self.open()
        self.did = []
        self.enterContext(patch.object(self.a.actions, "FLIP_S", .2))       # 真的是 0.8 秒，这里等短一点
        for name in ("capture", "hunt_species", "tidy_warehouse"):
            self.gate.channel.actions[name] = lambda name=name, **given: self.did.append((name, given)) or reply(True, "做好了。", {"status": "done"})

    def yes(self, button):
        """等字稳了再点，和人一样。"""
        self.until(lambda: bool(self.body.settled))
        button.clicked.emit()
        env.pump()

    def test_every_time_ones(self):
        body = self.panel("nods", 420, 298)
        self.assertIn("现在没有", body.none.text())
        self.assertEqual("need_user", self.outside("tidy_warehouse", {"what": "放生"})["status"])
        self.beat()
        card, = body.cards
        said = "\n".join(words(card))
        for word in ("「Claude」想动你的奇波仓库", "它填的：放生", "放生找不回来", "只管这一次", "再过 5 分钟没点，就当不同意"):
            self.assertIn(word, said)
        self.assertEqual([], self.did)
        self.outside("tidy_warehouse", {"what": "放生"})
        self.assertEqual([], self.did, "没点头，再叫几次都不做")
        self.yes(card.yes)
        self.assertIn("等它再来叫一次", card.left.text())
        self.assertFalse(card.yes.isVisible())
        self.assertEqual("need_user", self.outside("tidy_warehouse", {"what": "上锁"})["status"], "只管一模一样的那件")
        self.assertTrue(self.outside("tidy_warehouse", {"what": "放生"})["ok"])
        self.assertEqual([("tidy_warehouse", {"what": "放生"})], self.did)
        self.beat()
        self.assertNotIn(card, body.cards, "做过了就收起来")
        self.assertEqual("need_user", self.outside("tidy_warehouse", {"what": "放生"})["status"], "用一次就没了，下次再问")

    def test_first_time_ones_are_kept_where_they_can_be_taken_back(self):
        body = self.panel("nods", 420, 298)
        self.outside("hunt_species", {"name": "石一", "minutes": 30})
        self.beat()
        card, = body.cards
        self.assertIn("它填的：石一，30 分钟", "\n".join(words(card)))
        self.assertIn("我同意过的事", "\n".join(words(card)))
        self.yes(card.yes)
        self.assertEqual({("act_ai", "打群落"), ("first_r2", "打群落")}, {(item.id, item.who) for item in self.consent.standing()})        # 卡片上写的就是打群落第一次用的说明
        for name in ("石一", "布团"):
            self.assertTrue(self.outside("hunt_species", {"name": name})["ok"])
        self.consent.reload()                                      # 关了再打开也还算数
        self.assertTrue(self.outside("hunt_species", {"name": "石一"})["ok"])
        self.consent.withdraw("act_ai", "打群落")
        self.assertEqual("need_user", self.outside("hunt_species", {"name": "石一"})["status"])

    def test_no_means_no(self):
        body = self.panel("nods", 420, 298)
        self.outside("capture")
        self.beat()
        card, = body.cards
        self.yes(card.no)
        self.assertEqual([], body.cards)
        self.assertIn("没同意", self.said[-1])
        self.assertIn("没同意这件事", self.outside("capture")["text"])
        self.beat()
        self.assertEqual(([], []), (body.cards, self.did))

    def test_yes_can_be_taken_back_before_it_is_used(self):
        body = self.panel("nods", 420, 298)
        self.outside("hunt_species", {"name": "石一"})
        self.beat()
        card, = body.cards
        self.yes(card.yes)
        self.assertEqual("收回", card.no.text())
        self.yes(card.no)
        self.assertFalse(self.consent.given("act_ai", "打群落"))
        self.assertFalse(self.outside("hunt_species", {"name": "石一"})["ok"])
        self.assertEqual([], self.did)

    def test_nobody_answers(self):
        """5 分钟没人理就当不同意。点得晚了要说一声，不能装作点上了。"""
        body = self.panel("nods", 420, 298)
        self.outside("capture")
        self.beat()
        card, = body.cards
        self.until(lambda: bool(body.settled))
        self.gate.channel.asks._clock = lambda: time.time() + 301
        card.yes.clicked.emit()
        self.assertIn("已经过期", self.said[-1])
        self.beat()
        self.assertEqual(([], []), (body.cards, self.gate.waiting()))
        self.gate.channel.asks._clock = time.time

    def test_did_something_else_so_the_old_yes_is_gone(self):
        """点过头、还没做，它先去做了别的：眼前不是那一幕了，那个同意作废，卡片也要收。"""
        body = self.panel("nods", 420, 298)
        self.outside("capture")
        self.beat()
        card, = body.cards
        self.yes(card.yes)
        with patch.object(self.a.actions, "stop_all", return_value=[]):
            self.assertTrue(self.outside("stop")["ok"])
        self.beat()
        self.assertEqual([], body.cards)
        self.assertEqual("need_user", self.outside("capture")["status"])

    def test_only_a_real_action_uses_up_the_yes(self):
        """它先去做了别的，哪怕没做成，点过的同意也用掉了，卡片要收；根本没轮到它做的不算，卡片还在、还能收回。"""
        body = self.panel("nods", 420, 298)
        self.outside("capture")
        self.beat()
        card, = body.cards
        self.yes(card.yes)
        with self.gate.channel._hand:                              # 上一个动作还在交代，这一个没轮到
            self.assertEqual("busy", self.outside("look_over", {"what": "家园"})["status"])
        self.beat()
        self.assertEqual([card], body.cards)
        self.ai.run_errand = lambda name, **more: "busy"
        self.assertEqual("busy", self.outside("look_over", {"what": "家园"})["status"])
        self.beat()
        self.assertEqual([], body.cards)
        self.assertEqual("need_user", self.outside("capture")["status"])

    def test_everyone_gets_their_own_name(self):
        body = self.panel("nods", 420, 900)
        self.outside("tidy_warehouse", {"what": "上锁"}, "Claude")
        self.outside("tidy_warehouse", {"what": "放生"}, "Cherry Studio")
        self.outside("tidy_warehouse", {"what": "上锁"}, "Cherry Studio")      # 别人提过的，它又提一遍
        self.beat()
        self.assertEqual([("「Claude」想动你的奇波仓库", "它填的：上锁"), ("「Cherry Studio」想动你的奇波仓库", "它填的：放生")],
                         [(card.title.text(), card.lines[0].text()) for card in body.cards])

    def test_long_words_do_not_fill_the_card(self):
        self.assertEqual("长" * 60 + "，30 分钟", self.a._given(NS(tool="hunt_species", args={"name": "长" * 300, "minutes": 30})))

    def test_cards_that_just_moved_up_do_not_take_the_tap(self):
        body = self.panel("nods", 420, 600)
        self.outside("capture")
        self.outside("hunt_species", {"name": "石一"}, "Cherry Studio")
        self.beat()
        first, second = body.cards
        self.assertIn("「Cherry Studio」想一直打一种奇波", second.title.text())
        self.yes(first.no)
        second.yes.clicked.emit()                                  # 第一张刚没，第二张补上来，手还没停
        self.assertEqual(1, len(self.gate.waiting()))
        self.assertFalse(self.consent.given("act_ai", "打群落"))
        self.yes(second.yes)
        self.assertTrue(self.consent.given("act_ai", "打群落"))

    def test_an_old_card_never_speaks_for_a_new_ask(self):
        """通道关了再开，编号从头数。这一块刚好没露出来、没重画过，也不能拿旧卡片替新的事点头。"""
        body = self.panel("nods", 420, 298)
        self.outside("capture")
        self.beat()
        old, = body.cards
        self.until(lambda: bool(body.settled))
        self.gate.close()
        self.open()
        self.gate.channel.actions["hunt_species"] = lambda **given: self.did.append(given)
        self.outside("hunt_species", {"name": "石一"})
        self.assertEqual(old.ask.id, self.gate.waiting()[0].id)
        old.yes.clicked.emit()
        self.assertFalse(self.consent.given("act_ai", "打群落"))
        self.assertEqual(1, len(self.gate.waiting()))
        self.assertIn("已经过期", self.said[-1])
        card, = body.cards
        self.assertIn("一直打一种奇波", card.title.text())

    def test_bar_and_notice(self):
        """提醒条一直在，电脑通知一件只弹一次；说的是同一句话。"""
        mind, told = self.a.mind(), []
        mind.notice.connect(told.append)
        mind.beat()
        self.assertEqual(((), []), (self.a.alerts(), told))
        self.outside("capture")
        mind.beat()
        mind.beat()
        alert, = self.a.alerts()
        self.assertEqual(["外面的 AI 想用星结卡抓眼前这一只，等你点头"], told)
        self.assertEqual((told[0], "是「Claude」提的。5 分钟没点，就当不同意。", "see_nods"), (alert.title, alert.line, alert.buttons[0].do))
        self.outside("hunt_species", {"name": "石一"})
        mind.beat()
        self.assertEqual("外面的 AI 有 2 件事等你点头", self.a.alerts()[0].title)
        self.assertEqual("外面的 AI 想一直打一种奇波，等你点头", told[1], "通知只说新来的那件")
        body = self.panel("nods", 420, 298)
        self.window.activateWindow()
        body.look_here()
        self.assertIs(body.cards[0].no, body.focusWidget(), "键盘先停在「不同意」上")
        self.gate.close()
        mind.beat()
        self.beat()
        self.assertEqual(((), []), (self.a.alerts(), body.cards), "门关了，谁也做不了了")
        self.open()
        self.gate.channel.actions["capture"] = lambda **given: None
        self.outside("capture")
        mind.beat()
        self.assertEqual(3, len(told), "门重开过，编号从头数，也不能漏")


class Scenes(Doors):
    """每一块会有的样子，一种一种摆出来。测放不放得下和截图给人看，用的是同一份。"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        env.app()
        for name in ("seguisb.ttf", "segoeuib.ttf"):               # 半粗和粗的西文，不装的话量出来比真机窄
            QFontDatabase.addApplicationFont(str(Path("C:/Windows/Fonts") / name))
        from ok.ui.qt.kit.theme import theme
        from src.ui import look
        theme.set_accent(look.color("accent"))

    def scenes(self):
        """每摆好一种给一次名字，这时候 self.body 就是那一块。"""
        yield from self.steps()
        yield from self.talks()
        yield from self.bills()
        yield from self.doors()

    def steps(self):
        self.have()
        ai, body, mind = self.fake(), self.panel("myai"), self.a.mind()
        yield "1选一家"
        self.pick(body.kind, "自己填")
        body.use.clicked.emit()
        yield "1自己填"
        body.url.setText(ai.url)
        body.model.setText("一个名字很长的型号-instruct-2026-12-preview")
        body.use.clicked.emit()
        body.key.setText("贴错了")
        body.key_put.clicked.emit()
        yield "2贴口令"
        body.key.setText(KEY)
        body.key_put.clicked.emit()
        self.quiet()
        yield "3会发什么"
        self.unfold(body.raw)
        self.quiet()
        yield "3看原文"
        self.flick(body.agree, True)
        yield "4试一下"
        go = threading.Event()
        ai.script[:] = [later(go, say("你好。")), say("你好。")]
        body.try_go.clicked.emit()
        self.beat()
        yield "4正在试"
        go.set()
        self.until(lambda: mind.trying is None)
        yield "4没成"
        body.try_chat.clicked.emit()
        yield "5完成"
        body.start.clicked.emit()
        self.quiet()
        yield "接好了"
        body.swap.clicked.emit()
        yield "回去改"

    def talks(self):
        self.a._mind.leave()
        self.a._mind = None
        go = threading.Event()
        self.connect(later(go, say(calls=[("suggest_team", {"stage": "木桩大会"})])), say("先带阿扇，主力 60 级。\n大概要打 77 次才毕业。\n缺一只会回血的奇波，先去抓一只亮团子。"),
                     fail(401, "invalid api key"), price=PRICE)
        body, mind = self.panel("myai"), self.a.mind()
        body.presets["team"].clicked.emit()
        yield "选关卡"
        body.explain.clicked.emit()
        self.until(lambda: mind.talk.stage == "asking")
        self.beat()
        yield "正在等"
        go.set()
        self.talk_over()
        yield "答好了"
        self.unfold(body.reply.basis)
        yield "看依据"
        body.words.setText("水灵仔出闪光的几率有多大")
        body.send.clicked.emit()
        self.talk_over()
        yield "没问成"
        mind.put(price=dict(sent=300., got=300., day="2026-12-20"))
        body.presets["home"].clicked.emit()
        self.until(lambda: mind.talk.stage == "price")
        yield "有点贵"
        body.price.no.clicked.emit()
        body.cut.clicked.emit()
        yield "断开前"
        body.ask.no.clicked.emit()
        for path in (self.desk.roster, self.desk.box, self.work.GROWTH_FILE, self.work.HOME_FILE):
            path.unlink(missing_ok=True)
        mind.talk = None
        mind.check()
        self.quiet()
        body.lacks[1].go.clicked.emit()
        yield "缺资料"
        body.trip.no.clicked.emit()
        from src.ui.panels import Feed
        body.feed(Feed(facts=NS(chore=NS(key=1, title="看一遍角色和背包", said="翻到第 3 页，看清了 41 样，还有两样没看清", ok=None)), advanced=True))
        yield "正在看"

    def bills(self):
        body, mind = self.panel("aicost"), self.a.mind()
        yield "有钱数"
        body.edit.clicked.emit()
        yield "改上限"
        body.priced.clicked.emit()
        body.sent.setText("两块")
        body.prices.findChildren(QAbstractButton)[1].clicked.emit()
        yield "填单价"
        body._open("")
        mind.put(price=None)
        yield "没单价"
        body = self.panel("aisent")
        yield "列表"
        body.wipe.clicked.emit()
        yield "删之前"
        body.ask.no.clicked.emit()
        body.list.pressed_row.emit(body.rows[-1])
        yield "原文"
        body.back.clicked.emit()
        mind.book.wipe()
        mind.read_rows()
        self.quiet()
        yield "还没发过"

    def doors(self):
        body = self.panel("gateway")
        yield "关着"
        self.panel("nods")
        yield "关着没人问"
        self.open()
        self.gate.channel.actions |= {name: (lambda **given: None) for name in ("capture", "hunt_species", "pick_egg", "assign_home", "tidy_warehouse")}
        body = self.panel("gateway")
        yield "刚打开"
        self.outside("lookup", {"name": "石一"}, "Cherry Studio")
        self.outside("get_state")
        self.flick(body.risk, True)
        yield "有人连着"
        self.task.config[RISK] = True
        self.unfold(body.how)
        for key, _name, _count in self.a.DoorPanel.CLIENTS:
            body.which.item(key).setChecked(True)
            yield f"怎么连{key}"
        self.unfold(body.done)
        body.how.turn(False)
        yield "刚做了什么"
        body = self.panel("nods")
        yield "没有事"
        self.outside("tidy_warehouse", {"what": "放生"})
        self.outside("hunt_species", {"name": "石一", "minutes": 30}, "Cherry Studio")
        self.beat()
        yield "两件事"
        body._answer(body.cards[0], True) if body.settled else self.until(lambda: bool(body.settled)) or body._answer(body.cards[0], True)
        yield "点过同意"

    def lay(self, width, height=0):
        """这一块摆成多宽。高不给就照它自己的登记。"""
        spec, frame = self.frame.spec, self.frame
        for _ in range(3):
            frame.setGeometry(0, 0, width, height or (min(spec.max_h or 10 ** 4, max(frame.tall(width), spec.least())) if spec.grow else frame.tall(width)))
            env.pump()


class LookTests(Scenes):
    def test_the_keyboard_stays_inside(self):
        """手上的按钮收起来、变灰了，焦点还在这一块里。跑到标题旁边的「拿出去」上，再按一下回车整块就出去了。"""
        lost = []
        for name in self.scenes():
            self.window.activateWindow()
            env.pump()
            if (last := QApplication.focusWidget()) is not None and not self.body.isAncestorOf(last) and last is not self.body and self.frame.isAncestorOf(last):
                lost.append(name)
            for one in self.body.findChildren(QAbstractButton):        # 下一步大多是点一个按钮，先把焦点放在能点的上面
                if one.isVisible() and one.isEnabled() and one.focusPolicy() != Qt.FocusPolicy.NoFocus:
                    one.setFocus()
        self.assertEqual([], lost)
    def test_nothing_is_cut_off(self):
        seen = set()
        for name in self.scenes():
            for width in (self.frame.spec.min_w, 900):
                with self.subTest(name, width=width):
                    self.lay(width)
                    self.assertEqual([], clipped(self.body))
                    for area in self.body.findChildren(QScrollArea):
                        self.assertLessEqual(area.widget().minimumSizeHint().width(), area.viewport().width(), "横着放不下")
                    said = [text for text in words(self.body) if text not in seen]
                    self.assertEqual([], [text for text in said if re.search(r"[{}]|\b(None|True|False)\b", text)])
                    seen.update(said)
        self.assertGreater(len(seen), 150)

    def test_every_word_is_there_and_plain(self):
        """编号是拼出来的那几句，测文字的那边看不到，在这里一句一句对。不写行话；别的软件按钮上的字除外。"""
        from src.kibo.channel import guard, tools
        from src.ui.texts import TEXTS
        keys = [f"ai.q_{key}" for key in self.a.PRESETS] + [f"ai.goal_{goal}" for goal in self.a.GOALS] + [f"ai.role_{role}" for role in ("system", "user", "assistant", "tool")]
        keys += [f"ai.{key}_{which}" for key in ("team", "plan") for which in ("first", "second")] + ["ai.pick_local", "ai.pick_own"]
        keys += [f"door.{key}_{n}" for key, _name, count in self.a.DoorPanel.CLIENTS for n in range(1, count + 1)]
        keys += [f"nod.{what}_{tool.name}" for tool in tools.TOOLS.values() if tool.confirm != guard.NEVER for what in ("do", "why")]
        keys += [f"ai.what_{name}" for name in ("roster_read", "warehouse_read", "home_read")]
        self.assertEqual([], [key for key in keys if key not in TEXTS])
        self.assertLessEqual({"roster_read", "warehouse_read", "home_read"}, set(self.work.KINDS))
        for key, text in TEXTS.items():
            if key.split(".")[0] in ("ai", "door", "nod"):
                bad = [word for word in JARGON if word in re.sub("「[^」]*」", "", text)]
                self.assertEqual([], bad, key)

    def test_every_button_has_a_name(self):
        """读屏软件和自动化都要念得出、点得到。"""
        for name in self.scenes():
            with self.subTest(name):
                self.assertEqual([], [type(button).__name__ for button in self.body.findChildren(QAbstractButton)
                                      if button.isVisible() and not (button.accessibleName() or button.text())])
                self.assertEqual([], [type(box).__name__ for kind in (QLineEdit, QPlainTextEdit) for box in self.body.findChildren(kind)
                                      if box.isVisible() and not box.accessibleName() and box.objectName() != "qt_spinbox_lineedit"])

    def test_gone_panels_are_really_gone(self):
        """翻走、拿出去、换主题要重造的，旧的不能被 mind() 或者后台的活抓着不放。"""
        import gc
        import weakref
        from ok.ui.qt.kit.theme import Theme, theme
        self.have()
        self.connect(price=PRICE)
        self.open()
        self.addCleanup(theme.set_theme, Theme.DARK)
        for name in PIECES:
            with self.subTest(name):
                body = self.panel(name)
                seen = weakref.ref(body)
                theme.set_theme(Theme.LIGHT)
                env.pump()
                self.frame.hide()
                self.frame.deleteLater()
                self.frame = self.body = body = None
                env.pump()
                gc.collect()
                self.a.mind().changed.emit()
                theme.set_theme(Theme.DARK)
                env.pump()
                self.assertTrue(seen() is None or not isValid(seen()))


class ShellTests(World, Shelled):
    """在真的主窗口里：翻页、拿出去、放回去、换主题、问到一半关窗口。"""

    def setUp(self):
        from src.ui import ok_patches
        from src.ui.panels import registry, shell
        self.world()
        self.enterContext(patch.object(ok_patches, "DOOR_MS", 10 ** 8))        # 真软件过 4 秒自己装上通道，这里由 hang_door 装，别装两扇
        self.wired = hasattr(shell.Shell, "_do_see_nods")          # 首席接上外壳那几行以后，后面两条才有得测
        if not hasattr(registry, "AI"):
            *panels, page = row()
            self.enterContext(patch.dict(registry.PANELS, {one.id: one for one in panels}))
            self.enterContext(patch.dict(registry.PAGES, ai=page))
            self.enterContext(patch.dict(registry.RETIRED, AgentPanel="ai"))
        self.have()
        super().setUp()
        self.tasks()
        self.hang_door()
        self.shell.go("ai")
        env.pump(.05)

    def hang_door(self):
        from src.ui.ai_door import Door
        self.gate = self.window._kibo_door = Door(self.window)

    def body_of(self, name):
        return self.shell.widgets[self.shell.bench.slot(name, "ai")]

    def test_every_size_of_the_window(self):
        self.connect(price=PRICE)
        self.open()
        for size in ((1280, 720), (1600, 900), (1920, 1080), (1000, 660), (860, 620)):
            self.window.setGeometry(20, 20, *size)
            env.pump(.05)
            for _ in range(60):                         # 电脑忙的时候 0.05 秒不够把字重新排好，最多再等 3 秒
                if not any(clipped(self.body_of(name)) for name in PIECES):
                    break
                env.pump(.05)
            shown = [name for name in PIECES if self.body_of(name).isVisible()]
            with self.subTest(size):
                self.assertEqual(list(PIECES), shown)
                self.assertEqual([], [text for name in shown for text in clipped(self.body_of(name))])
                spots = [self.shell.bench.shells[self.shell.bench.slot(name, "ai")].geometry() if self.shell.bench.slot(name, "ai") in self.shell.bench.shells
                         else self.shell.bench.shells[name].geometry() for name in shown]
                self.assertFalse(any(a.intersects(b) for i, a in enumerate(spots) for b in spots[i + 1:]), "叠在一起了")

    def test_what_matters_is_in_sight(self):
        """1280×720 就要一眼看到：通道的开关、「同意」「不同意」，不用在小格子里再往下滚。"""
        from src.kibo.channel import guard, pages
        self.ai.config[RISK] = self.task.config[RISK] = True
        self.gate.now = lambda: guard.Now(consent=True, playing=False, look=pages.Look(minimap=True, mounted=False))
        self.window.setGeometry(20, 20, 1280, 720)
        self.now()
        env.pump(.05)
        self.assertTrue(inside(self.body_of("gateway"), self.body_of("gateway").switch))
        self.open()
        self.gate.channel.actions["capture"] = lambda **given: None
        self.outside("capture")
        self.shell.beat()
        env.pump(.05)
        card, = self.body_of("nods").cards
        self.assertTrue(inside(self.body_of("nods"), card.yes) and inside(self.body_of("nods"), card.no))
        self.assertTrue(inside(self.body_of("gateway"), self.body_of("gateway").switch))

    def test_taken_out_while_it_is_being_asked(self):
        from ok.ui.qt.kit.theme import Theme, theme
        go = threading.Event()
        self.connect(later(go, say(FINE)))
        mind = self.a.mind()
        self.assertEqual("", mind.ask("家园怎么摆", self.a._home))
        self.until(lambda: mind.talk.stage == "asking")
        self.addCleanup(theme.set_theme, Theme.DARK)
        for name in PIECES:
            body = self.body_of(name)
            frame = self.host.detach(body)
            env.pump(.02)
            self.assertTrue(self.host.is_out(body))
            theme.set_theme(Theme.LIGHT if theme.is_dark() else Theme.DARK)
            env.pump()
            self.assertEqual([], clipped(body) if name != "myai" else [])
            if name in ("aicost", "nods"):
                frame.close()
        self.shell.go("home")
        env.pump()
        go.set()
        self.talk_over()
        self.assertEqual(FINE, self.body_of("myai").reply.said.text())
        for body in self.host.outside():
            self.host.dock(body, show=True)
        env.pump(.02)
        self.shell.go("ai")
        env.pump(.02)
        self.assertEqual(list(PIECES), [name for name in PIECES if self.body_of(name).isVisible()])

    def test_window_made_again_and_closed_while_it_is_being_asked(self):
        """换语言会重造窗口：在问的照样在问，答案出现在新窗口里。关软件时在问的马上断开。"""
        go = threading.Event()
        self.connect(later(go, say(FINE)), hang())
        mind = self.a.mind()
        mind.ask("家园怎么摆", self.a._home)
        self.until(lambda: mind.talk.stage == "asking")
        self.rebuild()
        self.shell, self.host = self.window._kibo_shell, self.window._kibo_pages
        self.hang_door()
        self.shell.go("ai")
        env.pump(.05)
        go.set()
        self.talk_over()
        self.assertEqual(FINE, self.body_of("myai").reply.said.text())
        mind.ask("家园怎么摆", self.a._home)
        self.until(lambda: mind.talk.stop._line is not None)
        at = time.monotonic()
        QApplication.instance().aboutToQuit.emit()
        self.assertLess(time.monotonic() - at, 2)
        self.assertFalse(mind.threads["talk"].is_alive())

    def test_shell_says_what_waits_for_a_nod(self):
        if not self.wired:
            self.skipTest("外壳那几行还没接，见 docs/spec/ui-ai.md")
        from src.kibo.channel import guard, pages
        self.ai.config[RISK] = self.task.config[RISK] = True
        self.gate.now = lambda: guard.Now(consent=True, playing=False, look=pages.Look(minimap=True, mounted=False))
        self.now()
        self.assertFalse(self.shell.strip.agent.isVisible())
        self.open()
        self.gate.channel.actions["capture"] = lambda **given: None
        self.outside("capture")
        for mode in ("advanced", "simple"):
            with self.subTest(mode):
                self.window._kibo_mode.choose(mode)
                self.shell.go("home")
                self.shell.beat()
                env.pump()
                self.assertEqual(["外面的 AI 想用星结卡抓眼前这一只，等你点头"], self.told, "一件只弹一次")
                self.assertTrue(self.shell.strip.agent.isVisible(), "开着时状态条一直有「接口开着」")
                alert, = [alert for alert in self.shell.alerts if alert.buttons and alert.buttons[0].do == "see_nods"]
                self.shell.do(alert.buttons[0])
                env.pump(.02)
                self.assertTrue(self.body_of("nods").isVisible())
                self.assertEqual(1, len(self.body_of("nods").cards))
        self.shell.strip.agent.clicked.emit()
        self.until(lambda: not self.a.open_now() and not self.gate.turning)
        self.shell.beat()
        env.pump()
        self.assertFalse(self.shell.strip.agent.isVisible())
        self.assertFalse([alert for alert in self.shell.alerts if alert.buttons and alert.buttons[0].do == "see_nods"])

    def test_shell_beats_for_pages_that_are_not_showing(self):
        if not self.wired:
            self.skipTest("外壳那几行还没接，见 docs/spec/ui-ai.md")
        self.connect(hang())
        mind = self.a.mind()
        mind.ask("家园怎么摆", self.a._home)
        self.until(lambda: mind.talk.stop._line is not None)
        self.shell.go("home")
        self.consent.withdraw("send_ai_text", mind.who.name)
        self.shell.beat()
        self.talk_over()
        self.assertEqual(self.providers.SAYS[self.providers.STOPPED], mind.talk.answer.text)


if __name__ == "__main__":
    unittest.main()
