"""限次地图预览。只使用虚拟帧、模拟窗口与临时文件通道。"""
import json
import time
import unittest
from itertools import count
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo import ai_control, mesh_station
from src.kibo.patrol_mesh.apc_flight import Hold

if __package__:
    from . import test_ai_child_guard as guard_data, test_camera_menu as menu_data, test_mesh_station as data
else:
    import test_ai_child_guard as guard_data, test_camera_menu as menu_data, test_mesh_station as data


def patterned(left, top, right, bottom):
    columns = (104+abs((np.arange(left, right) % 32)-16)).astype(np.uint8)
    return np.broadcast_to(columns[None, :, None], (bottom-top, right-left, 3)).copy()


def plain(height=720):
    return patterned(0, 0, height*16//9, height)


def example():
    return dict(x1=.34, y1=.36, x2=.34-.11*9/16, y2=.36, duration=.48)


class Geometry(unittest.TestCase):
    def setUp(self):
        self.base = mesh_station.Placement(1., (2000., 2000.), .8)
        self.gate = data.station(x=3400., y=2000.)

    def test_both_resolutions_and_oblique_drag(self):
        for height in (720, 1080, 1440):
            for point in ((3400., 2000.), (2000., 1500.), (1000., 3000.), (2600., 1220.)):
                screen = plain(height)
                gate = data.station(x=point[0], y=point[1])
                args, target = mesh_station.preview_drag(screen, screen.copy(), self.base, self.base, gate)
                self.assertEqual(mesh_station.preview_surface(screen, args), 2)
                moved = mesh_station.Placement(1., target, .8)
                mesh_station.verify_pan(self.base, target, moved, moved)
                mesh_station.preview_projection(moved, moved, gate, screen.shape[1::-1], previous=self.base)

    def test_partial_icon_and_single_pixel_change(self):
        screen, args = plain(), example()
        left, top, right, bottom = mesh_station._preview_box((1280, 720), args)
        for position in ((top, left), (bottom-1, right-1), ((top+bottom)//2, (left+right)//2)):
            for color in ((0, 115, 115), (255, 255, 255), (150, 115, 115), (115, 75, 115)):
                altered = screen.copy()
                altered[position] = color
                with self.assertRaises(Hold):
                    mesh_station.preview_surface(altered, args)
        changed = screen.copy()
        changed[::11, ::11, 2] += 8
        self.assertLessEqual(mesh_station.preview_surface(changed, args), 10)
        with self.assertRaises(Hold):
            mesh_station.preview_drag(screen, changed, self.base, self.base, self.gate)

    def test_fixed_overlay_or_static_icon_is_not_terrain(self):
        screen, args = plain(), example()
        atlas = SimpleNamespace(original_crop=lambda left, top, right, bottom:
                                patterned(left-1360, top, right-1360, bottom))
        mesh_station.preview_terrain(screen, args, self.base, atlas)
        altered = screen.copy()
        altered[256:265, 429:440] += 10
        self.assertLessEqual(mesh_station.preview_surface(altered, args), 22)
        with self.assertRaises(Hold):
            mesh_station.preview_terrain(altered, args, self.base, atlas)
        with self.assertRaises(Hold):
            mesh_station.preview_surface(np.full_like(screen, 128), args)
        self.assertNotEqual(mesh_station.preview_band(screen, args), mesh_station.preview_band(altered, args))

    def test_coherent_low_contrast_details_are_not_interpolation_noise(self):
        screen, args = plain(), example()
        atlas = SimpleNamespace(original_crop=lambda left, top, right, bottom:
                                patterned(left-1360, top, right-1360, bottom))
        altered = screen.copy()
        altered[251:264, 414:417, 0] += 5
        altered[251:264, 414:417, 1] -= 1
        with self.assertRaises(Hold):
            mesh_station.preview_terrain(altered, args, self.base, atlas)
        self.assertFalse(mesh_station._preview_residual(altered, screen))

    def test_fallback_centers_keep_their_own_terrain_checks(self):
        frame = np.full_like(plain(), 20)
        frame[288:340, 337:469] = plain()[288:340, 337:469]
        frame[431:536, 568:748] = plain()[431:536, 568:748]+12
        atlas = SimpleNamespace(original_crop=lambda left, top, right, bottom:
                                patterned(left-1360, top, right-1360, bottom))
        args, _ = mesh_station.preview_drag(frame, frame.copy(), self.base, self.base, self.gate, atlas=atlas)
        self.assertTrue(.42 <= args["y1"] <= .46)

    def test_usable_space_between_original_fixed_candidates(self):
        frame = np.full_like(plain(), 20)
        frame[291:337, 337:469] = plain()[291:337, 337:469]
        args, _ = mesh_station.preview_drag(frame, frame.copy(), self.base, self.base, self.gate)
        self.assertTrue(.42 <= args["y1"] <= .45)
        self.assertEqual(mesh_station.preview_surface(frame, args), 2)

    def test_axis_is_planned_before_dispatch_and_still_approaches_gate(self):
        frame = np.full_like(plain(), 20)
        frame[291:337, 337:469] = plain()[291:337, 337:469]
        target = data.station(x=3000., y=2600.)
        args, point = mesh_station.preview_drag(frame, frame.copy(), self.base, self.base, target)
        self.assertEqual(args["y1"], args["y2"])
        self.assertGreater(args["x1"], args["x2"])
        result = mesh_station.Placement(1., point, .81)
        mesh_station.verify_pan(self.base, point, result, result)
        mesh_station.preview_projection(result, result, target, (1280,720), previous=self.base)

    def test_reject_unsafe_geometry_or_identity(self):
        screen, args = plain(), example()
        for change in (dict(x1=.19), dict(y1=.18), dict(y1=.5, y2=.5, x1=.52, x2=.52-.11*9/16),
                       dict(x2=float("nan")), dict(y2=.52), dict(duration=.5), dict(unexpected=True)):
            with self.assertRaises(Hold):
                mesh_station.preview_surface(screen, dict(args, **change))
        for frame in (plain(450), plain()[:,:-2], screen[:,:,0], screen.astype(float)):
            with self.assertRaises(Hold):
                mesh_station.preview_surface(frame, args)
        with self.assertRaises(Hold):
            mesh_station.preview_drag(screen, screen, self.base, self.base, self.gate)
        with self.assertRaises(Hold):
            mesh_station.preview_drag(screen, screen.copy(), self.base, self.base, data.station(x=2030., y=2000.))
        with self.assertRaises(Hold):
            mesh_station.preview_projection(self.base, self.base, self.gate, (1280,720), previous=self.base)

    def test_proof_opt_in_is_exact_and_only_for_supported_intents(self):
        screen = plain()
        bound = SimpleNamespace(window=(17,1280,720), session=2, source=(72,3.5))
        for intent in ("open_map", "pan", "open_cards", "exit_map", "select", "transfer"):
            proof = mesh_station.proof(bound, screen, 9., intent)
            operation = "drag" if intent == "pan" else "key"
            args = example() if intent == "pan" else dict(key=mesh_station.KEYS.get(intent, "m"), duration=.065)
            if intent == "pan":
                proof["band_v1"] = mesh_station.preview_band(screen, args)
            for marker in (True, 1, False, "True", None):
                proof["pan_preview_v1"] = marker
                if marker is True and intent in ("open_map", "pan"):
                    self.assertEqual(mesh_station.validate(proof, operation, args, 10.), intent)
                else:
                    with self.assertRaises(Hold):
                        mesh_station.validate(proof, operation, args, 10.)
        with self.assertRaises(Hold):
            mesh_station.validate(dict(data.proof("open_map"), pan_preview_v1=True), "key",
                                  dict(key="m", duration=.065), 10.)


class PreviewClient(unittest.TestCase):
    def setUp(self):
        menu_data.MenuTest.setUp(self)
        self.frame = plain()
        self.menu.pan_preview = True
        self.maps["xysg"].original_crop = lambda left, top, right, bottom: patterned(left-1330, top, right-1330, bottom)
        self.result["pan_preview_v1"] = True
        self.frames.window = (17, 1280, 720)
        self.frames.clock.return_value = 10.45
        ticks = count(10., .05)
        self.frames.read.side_effect = lambda: (self.frame.copy(), 21., next(ticks), .01)
        self.reader.menu_frame.return_value = self.frame, 9.9, self.fresh
        self.menu.text.side_effect = lambda frame, level=.85: "世界地图" if frame.shape[1] < 300 else "冒险地图"
        self.gate = data.station(x=self.fix.xy[0]+1400., y=self.fix.xy[1])
        self.start = 1., self.fix.xy, .86
        self.end = 1., (self.fix.xy[0]+.11*720, self.fix.xy[1]), .86
        self.registrations = self.enterContext(patch("src.kibo.teleport.register",
                                                     side_effect=[self.start]*2+[self.end]*2))
        self.compare.side_effect = [self.start, None, None, self.end, None, None]
        self.enterContext(patch.object(mesh_station.Placement, "action", side_effect=AssertionError("禁止常规选点")))

    def sent(self):
        return [item.kwargs["child_guard"]["intent"] for item in self.channel.send.call_args_list]

    def run_pair(self):
        self.menu.open(self.fix, self.reader)
        self.menu.register(self.maps, self.gate, self.fix, preview=True)

    def test_one_small_drag_new_global_pair_and_clean_exit(self):
        self.run_pair()
        self.menu.close_menu()
        self.assertEqual(self.sent(), ["open_map", "pan", "exit_map"])
        self.assertEqual(self.compare.call_count, 6)
        self.assertEqual(self.refine.call_count, 4)
        self.assertTrue(self.menu.report["pan_verified"] and self.menu.report["world"])
        self.assertFalse(self.menu.report["in_view"] or self.menu.report["selected"] or self.menu.report["executable"])
        self.assertEqual([item.kwargs["child_guard"].get("pan_preview_v1") for item in
                          self.channel.send.call_args_list], [True, True, None])

    def test_already_visible_is_not_a_drag_or_selection(self):
        self.gate = data.station(x=self.fix.xy[0]+50., y=self.fix.xy[1])
        self.run_pair()
        self.menu.close_menu()
        self.assertEqual(self.sent(), ["open_map", "exit_map"])
        self.assertFalse(self.menu.report["pan_attempted"] or self.menu.report["pan_verified"])
        self.assertTrue(self.menu.report["in_view"])

    def test_invalid_second_pair_never_causes_repeat_or_selection(self):
        self.compare.side_effect = [self.start, None, None, self.end, self.end, None]
        with self.assertRaises(Hold):
            self.run_pair()
        self.assertFalse(self.menu.report["pan_verified"])
        self.assertTrue(self.menu.report["pan_attempted"])
        for intent in ("select", "pan", "transfer", "open_cards"):
            with self.assertRaises(Hold):
                self.menu.dispatch(intent, self.frame, 10., args=example())
        self.assertEqual(self.sent(), ["open_map", "pan"])

    def test_unacknowledged_drag_never_attempts_cleanup(self):
        missing = self.result.copy()
        missing.pop("pan_preview_v1")
        self.channel.send.side_effect = [self.result, missing]
        with self.assertRaises(Hold):
            self.run_pair()
        self.assertTrue(self.menu.pending)
        with self.assertRaises(Hold):
            self.menu.close_menu()
        self.assertEqual(self.sent(), ["open_map", "pan"])

    def test_missing_switch_or_changed_title_blocks_drag(self):
        self.menu.open(self.fix, self.reader)
        for values in (["冒险地图", ""], ["冒险地图", "世界地图", "冒险地图·他处", "世界地图"]):
            self.menu.text.side_effect = values
            with self.assertRaises(Hold):
                self.menu.register(self.maps, self.gate, self.fix, preview=True)
        self.assertEqual(self.sent(), ["open_map"])

    def test_frozen_session_or_non_preview_cannot_drag(self):
        self.menu.open(self.fix, self.reader)
        with self.assertRaises(Hold):
            self.menu.register(self.maps, self.gate, self.fix, preview=False)
        self.frames.read.side_effect = lambda: (self.frame.copy(), 21., 10., .01)
        with self.assertRaises(Hold):
            self.menu.register(self.maps, self.gate, self.fix, preview=True)
        self.assertEqual(self.sent(), ["open_map"])


class PreviewServer(unittest.TestCase):
    def setUp(self):
        guard_data.GuardTest.setUp(self)
        self.image = plain()
        self.agent.call.return_value.update(width=1280, height=720)
        self.bound = SimpleNamespace(window=(17,1280,720), session=2, source=(72,3.5))
        self.ocr = [data.box("冒险地图"), data.box("世界地图", 1152, 658)]
        self.task.config["程序打开时自动打开 AI 通道"] = True

    def issue(self, intent, *, marker=True, stamp=None, operation=None):
        self.n += 1
        time.sleep(.018)
        evidence = mesh_station.proof(self.bound, self.image, time.monotonic() if stamp is None else stamp, intent)
        if marker:
            evidence["pan_preview_v1"] = marker
            if intent == "pan":
                evidence["band_v1"] = mesh_station.preview_band(self.image, example())
        if intent in mesh_station.KEYS:
            args = dict(op="key", key=mesh_station.KEYS[intent], duration=.065)
        elif intent == "select":
            args = dict(op="click", x=.46, y=.51)
        else:
            args = dict(op="drag", **example())
        cmd = dict(id=self.n, token=self.task._ai_token, ttl_s=4., child_guard=evidence, **args)
        if operation is not None:
            cmd.pop("child_guard")
            cmd["op"] = operation
        ai_control.write_json(self.inbox, cmd)
        self.task.ai_serve()
        result = json.loads(self.receipt.read_bytes())
        self.assertEqual(result["id"], self.n)
        self.assertNotIn("_child_proof", vars(self.task))
        self.assertNotIn("_guard_connection", vars(self.task))
        self.assertNotIn("_guard_reader", vars(self.task))
        return result

    def open_preview(self):
        reply = self.issue("open_map")
        self.assertTrue(reply["ok"], reply)
        self.assertIs(reply["pan_preview_v1"], True)
        self.assertIsNotNone(self.task._preview_grant)

    def moves(self):
        return [operation for operation, arguments in self.commands if operation != "release_all"]

    def test_real_envelope_and_dual_reads_only_one_pan(self):
        self.open_preview()
        reply = self.issue("pan")
        self.assertTrue(reply["ok"], reply)
        self.assertIs(reply["pan_preview_v1"], True)
        self.assertEqual(self.agent.frame.call_count, 6)
        self.assertIsNone(self.task._preview_grant)
        self.assertFalse(self.issue("pan")["ok"])
        self.assertFalse(self.issue("pan", marker=False)["ok"])
        self.assertFalse(self.issue("select", marker=False)["ok"])
        self.assertFalse(self.issue("pan", operation="drag")["ok"])
        self.assertEqual(self.moves(), ["tap","drag"])
        reply = self.issue("exit_map", marker=False)
        self.assertTrue(reply["ok"], reply)
        self.assertNotIn("pan_preview_v1", reply)
        self.assertIsNone(self.task._preview_binding)
        self.assertFalse(self.issue("open_map")["ok"])
        self.assertEqual(self.moves(), ["tap","drag","tap"])

    def test_invalid_window_or_no_grant(self):
        self.assertFalse(self.issue("pan")["ok"])
        self.assertFalse(self.issue("pan", marker=1)["ok"])
        self.open_preview()
        self.agent.call.return_value["hwnd"] = 23
        self.bound.window = 23, 1280, 720
        self.assertFalse(self.issue("pan")["ok"])
        self.assertIsNone(self.task._preview_grant)
        self.assertEqual(self.moves(), ["tap"])

    def test_connection_change_even_with_same_title(self):
        self.open_preview()
        self.task._ai_child.sock = object()
        self.assertFalse(self.issue("pan")["ok"])
        self.assertIsNone(self.task._preview_grant)
        self.assertEqual(self.moves(), ["tap"])

    def test_absent_button_never_grants_and_does_not_reopen(self):
        toggle = self.ocr.pop()
        self.assertFalse(self.issue("open_map")["ok"])
        self.ocr.append(toggle)
        self.assertIsNone(self.task._preview_grant)
        self.assertFalse(self.issue("open_map")["ok"])
        self.assertFalse(self.issue("pan")["ok"])
        self.assertEqual(self.moves(), ["tap"])

    def test_expired_or_intervening_command(self):
        self.open_preview()
        self.task._preview_grant = time.monotonic()-20.1
        self.assertFalse(self.issue("pan")["ok"])
        self.assertIsNone(self.task._preview_grant)
        self.assertEqual(self.moves(), ["tap"])

    def test_unrelated_read_retires_unused_grant(self):
        self.open_preview()
        self.n += 1
        ai_control.write_json(self.inbox, dict(id=self.n, token=self.task._ai_token,
                                              op="wait", seconds=0., ttl_s=3.))
        self.task.ai_serve()
        self.assertTrue(json.loads(self.receipt.read_bytes())["ok"])
        self.assertIsNone(self.task._preview_grant)
        self.assertFalse(self.issue("pan")["ok"])
        self.assertEqual(self.moves(), ["tap"])

    def test_frame_before_map_ack_does_not_count(self):
        self.open_preview()
        self.assertFalse(self.issue("pan", stamp=self.task._preview_grant)["ok"])
        self.assertEqual(self.moves(), ["tap"])

    def test_original_region_is_required_even_when_map_matches(self):
        self.open_preview()
        self.ocr[0] = data.box("冒险地图·弗利斯城邦")
        self.assertFalse(self.issue("pan")["ok"])
        self.assertEqual(self.moves(), ["tap"])

    def test_pre_drag_fresh_pixels_have_veto(self):
        self.open_preview()
        earlier = self.agent.frame.side_effect
        def obscured():
            frame = earlier()
            frame[259,415] += 4
            return frame
        self.agent.frame.side_effect = obscured
        reply = self.issue("pan")
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["guard_phase"], "before")
        self.assertIn("平移带画面变化", reply["msg"])
        self.assertEqual(self.moves(), ["tap"])

    def test_post_drag_second_frame_does_not_restore_grant(self):
        self.open_preview()
        self.task.ocr.side_effect = [self.ocr, self.ocr, [data.box("冒险地图")]]
        result = self.issue("pan")
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["guard_phase"], "post_review")
        self.assertNotIn("pan_preview_v1", result)
        self.assertIsNone(self.task._preview_grant)
        self.task.ocr.side_effect = lambda frame: self.ocr
        self.assertFalse(self.issue("pan")["ok"])
        self.assertEqual(self.moves(), ["tap","drag"])

    def test_ambiguous_drag_receipt_is_consumed(self):
        self.open_preview()

        def fail_ack(operation, **arguments):
            result = self.helper(operation, **arguments)
            return {} if operation == "drag" else result

        self.task._ai_child.call.side_effect = fail_ack
        answer = self.issue("pan")
        self.assertFalse(answer["ok"], answer)
        self.assertEqual(answer["guard_phase"], "input")
        self.assertIsNone(self.task._preview_grant)
        self.assertFalse(self.issue("pan")["ok"])
        self.assertEqual(self.moves(), ["tap","drag"])
