"""场景表的性质：每条边五样齐全、除登录和更新外都有路回大世界、没有边指向付费画面、不出现会打开付费页面的键。"""
import ast
import unittest
from dataclasses import replace
from pathlib import Path

from src.kibo.channel import scenes as s

ROOT = Path(__file__).resolve().parents[1]
MODULES = ("scenes.py", "pages.py", "navigate.py", "tier.py")
# 规划 3.5 节的场景表，一行一个。左边是表里的名字，右边是这里的编号。
PLAN_ROWS = {
    "启动器": "launcher", "标题页": "title", "登录": "login", "更新提示": "update", "加载": "loading",
    "大世界·步行": "world_walk", "大世界·骑乘或飞行": "world_ride", "大世界·滑翔": "world_glide", "大世界·游泳": "world_swim",
    "普通战斗": "battle", "首领战": "boss_battle", "战斗结算": "battle_settle", "家园": "home", "家园·建造模式": "home_build",
    "家园退出确认框": "home_exit", "副本": "dungeon", "剧情对话": "dialogue", "过场动画": "cutscene", "大地图": "map",
    "传送确认框": "teleport", "主菜单": "menu", "背包": "bag", "角色": "hero", "编队": "team", "奇波小屋": "kibo_house", "邮箱": "mail",
    "每日奖励": "reward", "月卡弹窗": "monthly_card", "普通弹窗": "popup", "倒下与复活": "defeated", "掉线提示": "offline",
    "商城和一切付费页面": "paid", "未知": "unknown", "世界等级面板": "difficulty",
}
# 2026-12-22 有真图的那几屏：标记要核实过，按过的键、点过的字也要核实过
PICTURED = ("bag", "hero", "team", "kibo_house", "kibo_filter", "kibo_release", "home", "home_hub", "home_manage", "home_building", "home_detail",
            "home_enter", "home_exit", "difficulty", "map_filter")


def reachable(start, usable=lambda edge: True):
    """从 start 沿着边能走到哪些场景。"""
    seen, todo = {start}, [start]
    while todo:
        for edge in s.SCENES[todo.pop()].edges:
            if usable(edge) and edge.to not in seen:
                seen.add(edge.to)
                todo.append(edge.to)
    return seen


class TableTests(unittest.TestCase):
    def test_every_row_of_the_plan_is_in_the_table(self):
        for name, scene in PLAN_ROWS.items():
            with self.subTest(name=name):
                self.assertIn(scene, s.SCENES)
        for scene in s.SCENES.values():
            self.assertTrue(scene.name and scene.ask, scene.id)

    def test_every_scene_says_how_it_is_recognised(self):
        for scene in s.SCENES.values():
            if scene.id == "unknown":
                continue
            with self.subTest(scene=scene.id):
                self.assertTrue(scene.marks)
                for mark in scene.marks:
                    self.assertTrue(mark.source, "依据从哪来要写明")
                    self.assertTrue(mark.verified or mark.missing, "没核实的要写缺什么样本")

    def test_screens_with_a_real_picture_are_verified(self):
        for scene in PICTURED:
            with self.subTest(scene=scene):
                self.assertTrue(s.SCENES[scene].marks[0].verified)
                self.assertIn("真图", s.SCENES[scene].marks[0].source)

    def test_actions_come_from_the_catalogue(self):
        for scene in s.SCENES.values():
            self.assertLessEqual(set(scene.can), set(s.ACTIONS), scene.id)
        # AI 通道的工具用到的三样，也要有一屏能做，不然「现在可以做什么」里永远不会出现
        for action, scenes in (("hunt_species", s.WORLD[:2]), ("pick_egg", s.WORLD[:2]), ("tidy_warehouse", ("kibo_house",))):
            for scene in scenes:
                self.assertIn(action, s.SCENES[scene].can)

    def test_validation_catches_a_bad_row(self):
        good = s.Scene("x", "某一屏", "请自己处理。", (s.Mark(words=("某",), source="测试", verified=True),))
        self.assertEqual(s.problems({"x": good}), [])
        edge = s.Edge("x", s.BACK, ("x",), 5., verified=True, source="测试")
        self.assertEqual(s.problems({"x": replace(good, edges=(edge,))}), [])
        for bad in (dict(to="没有这一屏"), dict(arrive=()), dict(timeout=0.), dict(risk="随便"), dict(arrive=("paid",)),
                    dict(send=s.Key("没有这个动作")), dict(send=s.Button(())), dict(verified=False), dict(tries=0),
                    dict(gate="没有这个开关"), dict(source=""), dict(send=s.WAIT)):               # 在原地等到原地，一眼就算到了
            with self.subTest(bad=bad):
                row = replace(good, edges=(replace(edge, **bad),))
                self.assertTrue(s.problems({"x": row, "paid": good}))


class EdgeTests(unittest.TestCase):
    def test_every_edge_has_all_five_parts(self):
        self.assertEqual(s.problems(s.SCENES), [])
        self.assertGreater(len(s.EDGES), 40)
        for key, (origin, edge) in s.EDGES.items():
            with self.subTest(edge=key):
                self.assertIn(edge.to, s.SCENES)
                self.assertIsInstance(edge.send, (s.Key, s.Button, s.Wait, s.Job))
                self.assertTrue(edge.arrive)
                self.assertGreater(edge.timeout, 0)
                self.assertIn(edge.risk, (s.NORMAL, s.ASK))
                self.assertTrue(edge.source if edge.verified else edge.missing, "核实过的写依据，没核实的写缺什么样本")

    def test_no_edge_leads_to_a_paid_screen(self):
        for key, (origin, edge) in s.EDGES.items():
            self.assertNotEqual(edge.to, "paid", key)
            self.assertNotIn("paid", edge.arrive, key)
            self.assertFalse(s.arrived(edge, origin, "paid"), key)

    def test_the_paid_screen_only_has_one_way_out(self):
        self.assertEqual([edge.send for edge in s.SCENES["paid"].edges], [s.BACK])
        self.assertEqual(s.SCENES["paid"].can, ())

    def test_login_and_update_are_left_to_the_user(self):
        """号被退出来的那几屏也是：导航不许替他关那个框，更不许把号登回去。"""
        for scene in ("login", "update", *s.SENT_OUT):
            self.assertEqual((s.SCENES[scene].edges, s.SCENES[scene].can), ((), ()))

    def test_every_other_scene_has_a_way_back_to_the_world(self):
        for scene in s.SCENES:
            if scene in ("login", "update", *s.SENT_OUT):
                continue
            with self.subTest(scene=scene):
                self.assertTrue(reachable(scene) & set(s.WORLD))

    def test_finding_the_way_home_never_changes_the_game(self):
        # 传送、切换难度这类会改变人物位置或游戏状态的边，自动找路时不走；去掉它们以后照样有路回去。
        for scene in s.SCENES:
            if scene in ("login", "update", *s.SENT_OUT):
                continue
            with self.subTest(scene=scene):
                self.assertTrue(reachable(scene, lambda edge: edge.auto) & set(s.WORLD))
        manual = {key for key, (_, edge) in s.EDGES.items() if not edge.auto}
        self.assertIn("teleport>loading/传送", manual)
        self.assertIn("difficulty>map/启用该难度", manual)
        self.assertNotIn("map>difficulty/难度名", manual, "只是打开面板，不改变什么")

    def test_what_was_really_pressed_is_verified(self):
        # 2026-12-22 首席在实机上按过、点过的，前后都有截图
        for step in ("world_ride>menu/返回", "world_ride>bag/背包", "world_ride>hero/角色", "world_map>map/新芽山谷", "world_ride>map/地图",
                     "world_ride>home_enter/进出家园", "world_walk>team/编队", "world_walk>kibo_house/奇波小屋", "menu>kibo_house/奇波小屋",
                     "menu>world_walk/返回", "bag>world_walk/返回", "hero>world_walk/返回", "team>world_walk/返回", "kibo_house>world_walk/返回",
                     "kibo_filter>world_walk/返回", "home_enter>home/确认", "home_exit>loading/确认", "home_exit>home/取消", "home>home_exit/进出家园",
                     "home>home_hub/家园中枢", "home_hub>home/返回", "home_hub>home_manage/奇波管理", "home_hub>home_building/建筑管理",
                     "home_manage>home_hub/返回", "home_building>home_hub/返回", "home_detail>home_building/返回",
                     "map>difficulty/难度名", "difficulty>map/启用该难度", "map>world_map/世界地图", "map>map_filter/筛选", "map_filter>map/返回",
                     "capture>world_walk/星结", "kibo_new>world_walk/左边的空白"):
            with self.subTest(step=step):
                self.assertTrue(s.EDGES[step][1].verified)
        # 没按过的照旧不放行
        for step in ("difficulty>map/返回", "home_enter>world_walk/取消", "kibo_release>kibo_house/返回", "world_walk>bag/背包",
                     "world_ride>kibo_house/奇波小屋", "world_map>map/夏露露村"):
            with self.subTest(step=step):
                self.assertFalse(s.EDGES[step][1].verified)

    def test_the_team_page_needs_both_feet_on_the_ground(self):
        # 骑着按 L 没有反应，要先下坐骑
        self.assertFalse([edge for edge in s.SCENES["world_ride"].edges if edge.to == "team"])

    def test_edges_already_in_use_are_named_and_not_called_verified(self):
        for key in s.IN_USE:
            self.assertIn(key, s.EDGES)
            self.assertFalse(s.EDGES[key][1].verified, key)

    def test_risky_exits_wait_for_the_user(self):
        for scene in ("dungeon", "popup"):
            self.assertTrue(s.SCENES[scene].edges)
            self.assertTrue(all(edge.risk == s.ASK for edge in s.SCENES[scene].edges), scene)

    def test_no_coordinates_in_the_table(self):
        # 按钮只按文字找。zone 是「在哪一块里找」，不是点哪里，所以面积都不小。
        for key, (_, edge) in s.EDGES.items():
            if isinstance(edge.send, s.Button):
                left, top, right, bottom = edge.send.zone
                self.assertGreater((right - left) * (bottom - top), .01, key)
                self.assertLess(max(map(abs, edge.send.shift)), .08, "只许点字旁边紧挨着的图标")
                if edge.send.blank:                 # 点空白处：画面上写着可以点，那一块够大，里面一个字都没有才点（pages.find）
                    left, top, right, bottom = edge.send.blank
                    self.assertGreater((right - left) * (bottom - top), .04, key)
                    self.assertLessEqual(set(edge.send.words), set(s.CLOSE_HINT), key)

    def test_buttons_never_spend_or_release_anything(self):
        for key, (_, edge) in s.EDGES.items():
            for word in getattr(edge.send, "words", ()):
                for bad in ("购买", "充值", "支付", "放生", "使用", "更新", "下载", "登录", "切换账号", "观测", "兑换", "签订"):
                    self.assertNotIn(bad, word, key)


class KeyTests(unittest.TestCase):
    def test_keys_that_open_paid_pages_are_never_used(self):
        self.assertEqual(s.BANNED_KEYS, {"f2", "f3", "f6"})
        self.assertFalse(s.BANNED_KEYS & {key for key, _ in s.KEYS.values()})
        for action in s.KEYS:
            for bad in ("f2", "F3", " f6 "):
                with self.assertRaises(ValueError):
                    s.key_for(action, {action: bad})

    def test_default_keys_match_the_client_table(self):
        # 取自客户端键位表（MainInput、BigMapInput、PageDialogue），2026-12-22 导出。
        expect = dict(back="esc", map="m", bag="b", hero="c", team="l", kibo="p", home="h", hub="g", link="g", mount="t", talk="f")
        self.assertEqual({action: s.key_for(action) for action in s.KEYS}, expect)
        self.assertEqual(s.key_for("map", {"map": "N"}), "n")
        with self.assertRaises(KeyError):
            s.key_for("没有这个动作")

    def test_every_key_in_the_table_has_a_name(self):
        for key, (_, edge) in s.EDGES.items():
            if isinstance(edge.send, s.Key):
                self.assertIn(edge.send.action, s.KEYS, key)

    def test_paid_shortcuts_only_appear_in_the_ban(self):
        # 三个模块里除了「禁用」那一行，不许再写到这三个键。
        for name in MODULES:
            source = (ROOT / "src/kibo/channel" / name).read_text(encoding="utf-8")
            hits = [node.lineno for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)
                    and node.value.strip().lower() in {"f2", "f3", "f6"}]
            self.assertLessEqual(len(set(hits)), 1 if name == "scenes.py" else 0, name)


class DifficultyTests(unittest.TestCase):
    """大地图左上角的世界等级。2026-12-22 实机切过四次：没有确认框，点「启用该难度」直接回到大地图。"""

    def test_seven_tiers_in_order(self):
        self.assertEqual([tier.name for tier in s.TIERS],
                         ["初之星溯", "启之星泉", "跃之星涌", "莹之星洄", "灵之星流", "幽之星洋", "恒之星渊"])
        self.assertEqual([tier.title for tier in s.TIERS], ["沉寂", "平静", "活跃", "异动", "紊乱", "狂躁", "暴走"])

    def test_no_confirm_box_and_the_real_button(self):
        self.assertNotIn("difficulty_confirm", s.SCENES)
        self.assertNotIn("切换难度", [word for _, edge in s.EDGES.values() for word in getattr(edge.send, "words", ())])
        edge = s.EDGES["difficulty>map/启用该难度"][1]
        self.assertEqual((edge.send.words, edge.arrive, edge.auto), (("启用该难度",), ("map",), False))

    def test_picking_a_ball_is_not_in_the_table(self):
        # 小球上只有罗马数字，没有名字，按文字找不到。选哪一档由 tier.py 看像素
        self.assertFalse([edge for edge in s.SCENES["difficulty"].edges if edge.to == "difficulty"])


class SharedWordsTests(unittest.TestCase):
    """词表现在还有两份：这里一份，旧代码里各留一份。接线之前谁改了旧的，这里会提醒跟着改。"""

    def test_launcher_words_are_covered(self):
        from src.kibo import game_launcher as g
        self.assertEqual(set(s.UPDATE_PROMPTS), set(g.RESOURCE_PROMPTS))
        self.assertEqual(set(g._MODAL_WORDS), set(s.MODAL))
        self.assertLessEqual(set(g._LOGIN_WORDS), set(s.LOGIN_HARD) | set(s.LOGIN_SOFT))
        self.assertLessEqual(set(g._PAYMENT_WORDS), set(s.PAID))
        self.assertLessEqual(set(g.MENU_WORDS), set(s.MENU))
        self.assertEqual(set(g.ENTRY_WORDS), set(s.ENTRY))
        self.assertEqual(set(g.START_WORDS), set(s.START))
        self.assertEqual(set(g.WORLD_WORDS), set(s.HUD))
        self.assertEqual(set(g._RESOURCE_ACTIONS), set(s.UPDATE_ACTIONS))

    def test_teleport_blockers_are_covered(self):
        from src.kibo.mesh_station import BLOCKERS
        self.assertLessEqual(set(BLOCKERS), set(s.TELEPORT_BLOCKERS))

    def test_lost_connection_words_are_covered(self):
        tree = ast.parse((ROOT / "src/tasks/KiboRouteTask.py").read_text(encoding="utf-8"))
        words = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                     and getattr(node.targets[0], "id", "") == "GAME_LOST_WORDS")
        self.assertLessEqual(set(words), set(s.LOST) | set(s.LOST_SOFT))


class ModuleTests(unittest.TestCase):
    def test_modules_do_not_import_input_or_ui(self):
        for name in MODULES:
            pictures = name == "tier.py"                    # 只有它要看像素
            tree = ast.parse((ROOT / "src/kibo/channel" / name).read_text(encoding="utf-8"))
            names = [part.name for node in ast.walk(tree) if isinstance(node, ast.Import) for part in node.names]
            names += [node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]
            banned = ("camera", "camera_agent", "ctypes", "win32", "ok", "PySide6", "game_launcher", "KiboRouteTask")
            for bad in (*banned, *(() if pictures else ("cv2",))):
                self.assertFalse([n for n in names if bad in n.split(".")], f"{name} 引用了 {bad}")

    def test_lines_stay_readable(self):
        for name in MODULES:
            raw = (ROOT / "src/kibo/channel" / name).read_bytes()
            self.assertNotIn(b"\r\n", raw, name)
            self.assertLessEqual(max(map(len, raw.decode("utf-8").splitlines())), 150, name)


if __name__ == "__main__":
    unittest.main()
