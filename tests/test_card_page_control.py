"""受限滚轮核对。所有通道都在临时目录或内存中，不连接子会话。"""
from types import SimpleNamespace as NS
import time
import unittest
from unittest.mock import patch, Mock

from src.kibo import ai_control, camera, camera_agent as ca, mesh_station as station
from tools.kibo_ctl import Offline

if __package__:
    from . import test_ai_child_guard as guard, test_card_pages as fixtures, test_kibo_exclusive as exclusive
else:
    import test_ai_child_guard as guard, test_card_pages as fixtures, test_kibo_exclusive as exclusive


BOUND = NS(session=2, window=(17,1280,720), source=(72,3.5))


def frame(n=1, selected=1, start=0):
    return fixtures.image(n, selected, start, height=720)


def proof(action, stamp=None, image=None):
    return station.proof(BOUND, frame() if image is None else image,
                         time.monotonic() if stamp is None else stamp, action)


class ProofTest(unittest.TestCase):
    def test_only_fixed_operations_have_a_proof(self):
        for action in station.CARD_ACTIONS:
            p = proof(action, 9.)
            self.assertEqual(station.validate(p, "card_page", {}, 10.), action)
            for change in (dict(left=[]), dict(left=[True,*p["left"][1:]]), dict(left=[1]*5),
                           dict(window=[17,1024,720]), dict(name="购买"), dict(intent="scroll")):
                with self.assertRaises(ValueError):
                    station.validate(dict(p, **change), "card_page", {}, 10.)
            for op, args in (("scroll",{}),("click",{}),("card_page",{"count":-1}),("card_page",{"x":0.1})):
                with self.assertRaises(ValueError):
                    station.validate(p, op, args, 10.)
        request = dict(token="test", id=3, op="card_page")
        with self.assertRaises(ValueError):
            ai_control.validate(request, "test")
        with self.assertRaises(ValueError):
            ai_control.validate(dict(request, count=1), "test", guarded=True)
        self.assertEqual(ai_control.validate(request, "test", guarded=True), ("card_page",{}))

    def test_left_column_changes_are_not_hidden_by_full_frame_match(self):
        p = proof("card_hover")
        labels = [guard.data.box("切换星结卡")]
        station.check_screen(p,frame(2),labels)
        for image, text in ((frame(3,2), labels), (frame(4,1,1), labels),
                            (frame(5), [guard.data.box("冒险地图")]),
                            (frame(6), labels + [guard.data.box("购买")])):
            with self.assertRaises(ValueError):
                station.check_screen(p, image, text)


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.now = 300.
        self.backend = Mock()
        self.backend.card_page.return_value = (225,445)
        self.input = ca.InputServer(self.backend, "test", clock=lambda:self.now)
        self.input.sleep = lambda seconds:setattr(self,"now",self.now+seconds)
        self.connection = object()
        self.window = list(BOUND.window)
        self.enterContext(patch.object(ca.time, "monotonic", side_effect=lambda:self.now))

    def open(self):
        answer = self.input.handle(dict(cmd="tap", expected_window=self.window,key="g",seconds=.065),
                                   connection=self.connection)
        self.assertIs(answer["ok"], True)
        self.now += .2

    def step(self, action, connection=None, **kw):
        self.now += .12
        message = dict(cmd="card_page",action=action, expected_window=self.window,expires=self.now+1)
        return self.input.handle(dict(message, **kw), connection=connection or self.connection)

    def test_exactly_one_step_and_one_reversal(self):
        self.open()
        for action in ("card_hover","card_down","card_back"):
            result = self.step(action)
            self.assertEqual(result, dict(ok=True, card_page_v1=True, action=action))
        self.assertIn("error",self.step("card_back"))
        self.assertEqual(self.backend.card_page.call_count,3)
        self.assertEqual(self.backend.card_page.call_args_list[1].args[2], (225,445))
        self.backend.click.assert_not_called()

    def test_missing_window_old_connection_and_expired_sequence(self):
        self.assertIn("error",self.step("card_hover"))
        for change in (dict(expected_window=[18,1280,720]),dict(expected_window=None), dict(connection=object()),
                       dict(count=1), dict(expires=True), dict(expires=float("inf")), dict(expires=10.)):
            self.open()
            self.assertIn("error",self.step("card_hover",**change))
            self.assertIn("error",self.step("card_hover"))
        self.open()
        self.now += 25
        self.input.handle({"cmd":"ping"})
        self.assertIn("error",self.step("card_hover"))
        self.backend.card_page.assert_not_called()

    def test_wrong_order_release_and_focus_loss_consume_sequence(self):
        for change in ("skip","release","change","duplicate"):
            self.open()
            self.assertTrue(self.step("card_hover")["ok"])
            if change == "skip":
                self.assertIn("error",self.step("card_back"))
            elif change == "release":
                self.input.release_all()
            elif change == "change":
                self.backend.card_page.side_effect = ValueError("已移动")
            else:
                self.assertIn("error",self.step("card_hover"))
            self.assertIn("error",self.step("card_down"))
            self.backend.card_page.side_effect = None
            self.assertIn("error",self.step("card_down"))
            self.assertIn("error",self.step("card_back"))


class TaskTests(unittest.TestCase):
    def setUp(self):
        guard.GuardTest.setUp(self)
        self.ask = lambda **kw:guard.GuardTest.request(self, **kw)
        self.agent.call.return_value.update(width=1280,height=720)
        self.ping["card_page_v1"] = True
        self.selected = 1
        self.offset = 0
        self.page_text = "切换星结卡"
        def capture():
            time.sleep(.017)
            return frame(self.agent.frame.call_count, self.selected, self.offset)
        self.agent.frame.side_effect = capture
        self.task.ocr.side_effect = lambda frame:[guard.data.box(self.page_text)]
        def send(op,**kw):
            if op != "card_page":
                return self.helper(op,**kw)
            action = kw["action"]
            self.commands.append((op,action))
            if action == "card_down":
                self.selected += 1
            elif action == "card_back":
                self.selected -= 1
            return dict(ok=True,card_page_v1=True,action=action)
        self.task._ai_child.call.side_effect = send

    def grant(self, *, previous=0):
        self.task._card_grant = ("card_hover",(2, BOUND.source, BOUND.window),self.task._ai_child.sock,
                                 time.monotonic()-1.-previous, (), None)

    def step(self, action, **kw):
        p = proof(action, image=frame(200,self.selected,self.offset))
        return self.ask(op="card_page",child_guard=p,**kw)

    def test_full_menu_uses_original_connection_and_rechecks_twice(self):
        self.task.ocr.side_effect = lambda frame:[guard.data.box(self.page_text if self.commands else "星结")]
        opened = self.ask(key="g", child_guard=proof("open_cards"))
        self.assertTrue(opened.get("card_page_v1"),opened.get("msg"))
        for action, effect in (("card_hover","same"),("card_down","down"),("card_back","up")):
            result = self.step(action)
            self.assertTrue(result["ok"],result.get("msg"))
            self.assertEqual((result["action"],result["effect"]), (action,effect))
            self.assertTrue(result.get("card_page_v1"))
        self.assertEqual(self.selected,1)
        self.assertEqual(self.agent.frame.call_count,12)
        self.assertFalse(self.step("card_back")["ok"])
        self.assertEqual(len(self.commands),4)
        self.assertIsNone(self.task._card_grant)

    def test_no_permission_no_window_no_new_input(self):
        for k,v in (("card_page_v1",False), ("card_page_v1",1), ("held",["w"]), ("admin",False), ("session",4)):
            self.grant()
            old = self.ping[k]
            self.ping[k] = v
            self.assertFalse(self.step("card_hover")["ok"])
            self.ping[k] = old
            self.assertIsNone(self.task._card_grant)
        for k in ("我已了解键鼠模拟的封号风险","允许操作氪金内容"):
            self.grant()
            self.config[k] = not self.config[k]
            self.assertFalse(self.step("card_hover")["ok"])
            self.config[k] = not self.config[k]
        self.grant()
        self.task._ai_child.sock = object()
        self.assertFalse(self.step("card_hover")["ok"])
        self.grant(previous=30.)
        self.assertFalse(self.step("card_hover")["ok"])
        self.grant()
        self.page_text = "切换星结卡购买"
        self.assertFalse(self.step("card_hover")["ok"])
        self.assertFalse(self.commands)

    def test_changed_hover_and_ambiguous_receipt_stop(self):
        send = self.task._ai_child.call.side_effect
        def hover_changes(op, **kw):
            if op == "card_page":
                self.selected = 2
            return send(op, **kw)
        self.grant()
        self.task._ai_child.call.side_effect = hover_changes
        self.assertFalse(self.step("card_hover")["ok"])
        self.assertFalse(self.step("card_down")["ok"])
        self.assertEqual(len(self.commands),1)
        self.grant()
        self.task._ai_child.call.side_effect = lambda op, **kw: self.ping if op == "ping" else {"ok":True}
        self.assertFalse(self.step("card_hover")["ok"])
        self.assertIsNone(self.task._card_grant)


class ClientTests(unittest.TestCase):
    def setUp(self):
        exclusive.ExclusiveClientTest.setUp(self)
        self.changes = {}
        def tick(delay):
            exclusive.ExclusiveClientTest.tick(self,delay)
            if self.received:
                last = self.received[-1]
                intent = last["child_guard"]["intent"]
                effect = {"card_hover":"same","card_down":"down","card_back":"up"}.get(intent)
                reply = dict(id=last["id"],ok=True,idle=True,msg="完成",helper_version=ca.VERSION,
                             child_guard_v1=True,card_page_v1=True,action=intent,effect=effect)
                ai_control.write_json(self.result,dict(reply,**self.changes))
        self.clock.sleep.side_effect = tick

    def tick(self,delay):
        exclusive.ExclusiveClientTest.tick(self,delay)

    def publish(self,session):
        exclusive.ExclusiveClientTest.publish(self,session)

    def send(self, action):
        p = proof(action, self.now)
        if action == "open_cards":
            return self.client.send("key",key="g",duration=.065,front=False,child_guard=p)
        return self.client.send("card_page",front=False,child_guard=p)

    def test_no_extra_command_or_retry_after_uncertain_result(self):
        with self.client.exclusive():
            for action in ("open_cards","card_hover","card_down","card_back"):
                self.assertIs(self.send(action)["ok"],True)
            with self.assertRaises(Offline):
                self.send("card_back")
        for change in (dict(action="card_back"),dict(effect="unknown"),dict(card_page_v1=1)):
            with self.client.exclusive():
                self.changes = {}
                self.send("open_cards")
                self.changes = change
                with self.assertRaises(Offline):
                    self.send("card_hover")
                with self.assertRaises(Offline):
                    self.send("card_down")
        self.assertEqual(len(self.received), 10)
        self.front.assert_not_called()


class MenuChainTests(unittest.TestCase):
    def replay(self, mode):
        state = NS(index=1, start=0, serial=0)
        frames = Mock(session=2, source=BOUND.source, window=BOUND.window)
        frames.clock.return_value = 10.
        frames.wall.return_value = 21.
        def capture():
            state.serial += 1
            return frame(state.serial,state.index,state.start), 21., 9.+state.serial/100., .02
        frames.read.side_effect = capture
        self.traces = []
        def send(op, *, front, child_guard, **kw):
            self.assertFalse(front)
            action = station.validate(child_guard, op, kw, 10.)
            self.traces.append(action)
            answer = dict(ok=True, msg="完成", child_guard_v1=True, held_seconds=.07, helper_version=ca.VERSION,
                          idle=True, card_page_v1=mode!="old")
            if op != "card_page":
                return answer
            if action == "card_hover":
                if mode == "hover":
                    state.index = 2
                return dict(answer, action=action, effect="same")
            if action == "card_down":
                if mode == "shift":
                    state.start = 1
                    return dict(answer, action=action, effect="forward")
                if mode == "still":
                    return dict(answer, action=action, effect="same")
                state.index = 2
                if mode == "lost":
                    raise TimeoutError("虚拟回执超时")
                return dict(answer, action=action, effect="down")
            if action == "card_back":
                state.index = 1
                return dict(answer, action=action, effect="up")
            self.fail("发生意外提交")

        menu = camera._CheckedMenu(frames, Mock(), Mock(send=send), Mock(), Mock(), Mock())
        menu.text = Mock(return_value="切换星结卡")
        menu.open = lambda *a, **k: menu.dispatch("open_cards",frame(202),9.)
        def reading(img, ocr):
            from dataclasses import replace
            item = fixtures.sample(img, state.start)[1]
            if mode == "gap":
                # 第五行在第一屏和滚动后各仅读到一次，中间悬停屏完全漏读。
                lost = (None,)*5
                extra = {1: 111, 9: 222}.get(state.serial)
                return replace(item, counts=(*item.counts[:4], None), verified_counts=(True,)*4+(False,),
                               veto_counts=(*lost[:4], extra))
            if mode == "missing" and state.index == 2:
                return replace(item, verified_counts=(False,True,True,True,True))
            return item
        with patch("src.kibo.card_menu.verify_menu", side_effect=reading), patch.object(station,"world"):
            return menu.card_pages(None,None)

    def test_select_one_and_return_only_with_confirmed_highlight(self):
        report = self.replay("normal")
        self.assertTrue(report["restored"])
        self.assertFalse(report["consumed"] or report["executable"])
        self.assertEqual(self.traces,["open_cards","card_hover","card_down","card_back","exit_cards"])
        for mode in ("shift","still","old"):
            report = self.replay(mode)
            self.assertFalse(report["restored"])
            self.assertNotIn("card_back",self.traces)
            self.assertEqual(self.traces.count("card_down"), int(mode!="old"))
            self.assertEqual(self.traces[-1],"exit_cards")

    def test_ambiguous_never_automatically_reverses_or_closes(self):
        for mode in ("lost","hover","missing","gap"):
            with self.assertRaises((TimeoutError,ValueError)):
                self.replay(mode)
            self.assertEqual(self.traces,["open_cards","card_hover"]+(["card_down"] if mode!="hover" else []))
