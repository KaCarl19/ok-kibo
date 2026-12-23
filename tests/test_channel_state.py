"""世界状态：字段齐全、不知道就写未知、登记的和看到的分开、摘要不超字数、不自相矛盾。"""
import json
import unittest
from datetime import datetime
from types import SimpleNamespace

from src.kibo.channel import state as S
from src.kibo.channel.scenes import SCENES
from src.kibo.records import BEIJING

NOW = datetime(2026, 12, 22, 5, 30, 12, tzinfo=BEIJING).timestamp()
M = 8192 / 2100          # 新芽山谷 1 米是多少底图像素
PLACE = "唤雷遗迹传送点东边 120 米"


def spot(sid, name, category, east_m, south_m, sub=None):
    return SimpleNamespace(sid=sid, name=name, category=category, sub=sub, region="xysg",
                           x=4000 + east_m * M, y=4000 + south_m * M)


def atlas(points=None, **kw):
    points = points if points is not None else [
        spot("transfer.1", "唤雷遗迹·简易节点", "transfer", -120, 0, "subTransfer"),
        spot("kiboHabitat.7~500057~1~2", "猪古力", "kiboHabitat", 30, -30),
        spot("kiboHabitat.7~500025~1~2", "拉加野猪", "kiboHabitat", 30, -30),
        spot("kiboHabitat.8~500024~1~2", "菜鸡", "kiboHabitat", 300, 0),
        spot("boss.1", "铁鬃霸主", "boss", 0, 85),
        spot("eggNest.1", "神秘的蛋", "eggNest", 0, 50),
    ]
    square = [(3000, 3000), (5000, 3000), (5000, 5000), (3000, 5000)]
    return S.Atlas(points, areas={"xysg": [("迹影崖谷", square)]}, **{"name_place": lambda region, x, y: PLACE, **kw})


def seen(**kw):
    base = dict(now=NOW, region="xysg", x=4000., y=4000., fix_at=NOW - .4, heading=45., altitude=131., above=18.2,
                above_err=3., above_at=NOW, mounted=True, airborne=True, page="world", combat=False, specials=())
    return S.Observation(**{**base, **kw})


class Fields(unittest.TestCase):
    def test_every_field_is_there_and_missing_ones_say_unknown(self):
        full = S.build(S.Observation(now=NOW), atlas()).full()
        self.assertEqual(set(full), {"time", "page", "player", "nearby", "job", "resources", "can_do", "warnings"})
        self.assertEqual(full["time"], {"beijing": "2026-12-22 05:30:12", "game_day": "2026-12-22", "next_refresh_min": 1349})
        for part, key in (("page", "id"), ("player", "scene"), ("player", "x"), ("player", "above_ground_m"),
                          ("player", "mounted"), ("player", "flying"), ("player", "in_combat"), ("player", "party_hp_pct"),
                          ("resources", "mount_hungry"), ("nearby", "by_data"), ("nearby", "seen")):
            self.assertEqual(full[part][key], "未知", (part, key))
        self.assertEqual(full["page"]["name"], "未知页面")
        self.assertNotIn("null", json.dumps(full, ensure_ascii=False))

    def test_game_day_turns_at_four(self):
        early = datetime(2026, 12, 22, 3, 59, tzinfo=BEIJING).timestamp()
        time = S.build(S.Observation(now=early), atlas()).full()["time"]
        self.assertEqual((time["game_day"], time["next_refresh_min"]), ("2026-12-21", 1))

    def test_place_uses_names_and_whole_metres(self):
        player = S.build(seen(), atlas()).full()["player"]
        self.assertEqual((player["scene_name"], player["area"]), ("新芽山谷", "迹影崖谷"))
        self.assertEqual(player["place"], PLACE)
        self.assertEqual((player["x"], player["z"]), (-14, -19))
        self.assertIs(type(player["x"]), int)
        self.assertEqual(player["heading"], "东北")

    def test_data_and_screen_are_kept_apart(self):
        near = S.build(seen(specials=(S.Special("a", 4000 + 40 * M, 4000., NOW - 12),)), atlas()).full()["nearby"]
        cluster = near["by_data"]["clusters"][0]
        self.assertEqual((cluster["species"], cluster["dist_m"], cluster["bearing"]), (["猪古力", "拉加野猪"], 42, "东北"))
        self.assertEqual((cluster["count"], cluster["can_special"]), ("未知", "未知"))
        self.assertEqual([len(near["by_data"][k]) for k in ("clusters", "bosses", "eggs", "teleports")], [1, 1, 1, 1])
        self.assertEqual(near["by_data"]["bosses"][0]["avoid_m"], 60)
        special = near["seen"]["special_kibo"][0]
        self.assertEqual((special["dist_m"], special["bearing"], special["age_s"]), (40, "东", 12))
        self.assertNotIn("special_kibo", near["by_data"])

    def test_ways_out_of_the_map_are_not_teleports(self):
        out = [spot("transfer.1", "唤雷遗迹·简易节点", "transfer", -120, 0, "subTransfer"),
               spot("transfer.2", "弗利斯城邦", "transfer", 60, 0, "transfer"),
               spot("transfer.3", "弗利斯城邦", "transfer", 65, 0, "sceneBorderTransfer")]
        rows = S.build(seen(), atlas(out)).full()["nearby"]["by_data"]["teleports"]
        self.assertEqual([r["name"] for r in rows], ["唤雷遗迹·简易节点"])

    def test_five_clusters_stay_five_when_a_boss_is_taken_out(self):
        crowd = [spot("boss.1", "铁鬃霸主", "boss", 0, 1), spot("kiboHabitat.0~1~0~0", "铁鬃霸主", "kiboHabitat", 0, 1)]
        crowd += [spot(f"kiboHabitat.{i}~1~0~0", "菜鸡", "kiboHabitat", 0, 10 * i) for i in range(1, 8)]
        self.assertEqual(len(S.build(seen(), atlas(crowd)).full()["nearby"]["by_data"]["clusters"]), 5)

    def test_a_boss_is_not_listed_again_as_a_cluster(self):
        both = [spot("boss.1", "铁鬃霸主", "boss", 0, 85), spot("kiboHabitat.9~1~0~0", "铁鬃霸主", "kiboHabitat", 0, 85),
                spot("kiboHabitat.8~1~0~0", "菜鸡", "kiboHabitat", 0, 80)]
        by_data = S.build(seen(), atlas(both)).full()["nearby"]["by_data"]
        self.assertEqual([c["species"] for c in by_data["clusters"]], [["菜鸡"]])
        self.assertEqual(len(by_data["bosses"]), 1)

    def test_not_fighting_means_no_foe_rather_than_unknown(self):
        foe = [S.build(seen(combat=c, foe=f), atlas()).full()["player"]["foe"] for c, f in ((False, None), (None, None), (True, "环影狼"))]
        self.assertEqual(foe, ["没有", "未知", "环影狼"])

    def test_no_position_means_nearby_is_unknown_not_empty(self):
        near = S.build(seen(x=None, y=None, fix_at=None), atlas()).full()["nearby"]
        self.assertEqual(near["by_data"], "未知")

    def test_no_go_names_carry_no_pixel_numbers(self):
        class Zone:
            contour, radius = S.np.array([[(3990, 3990)], [(4010, 3990)], [(4010, 4010)], [(3990, 4010)]], S.np.float32), 0.
        names = ("实跑岩壁（3964，6738）", "木栈村落（两轮卡死，Claude 2026-12-09）", "")
        state = S.build(seen(), atlas(zones=lambda region, scale: [(n, Zone) for n in names]))
        rows = state.full()["nearby"]["by_data"]["no_go"]
        self.assertEqual([r["name"] for r in rows], ["实跑岩壁", "木栈村落", "禁飞区"])
        self.assertEqual({r["dist_m"] for r in rows}, {0})
        rows = S.build(seen(x=4000 + 50 * M), atlas(zones=lambda region, scale: [("墙崖", Zone)])).full()["nearby"]["by_data"]["no_go"]
        self.assertEqual((rows[0]["bearing"], rows[0]["dist_m"]), ("西", 47))
        self.assertTrue(any("实跑岩壁" in w for w in state.full()["warnings"]))

    def test_old_position_is_kept_but_marked(self):
        state = S.build(seen(fix_at=NOW - 20), atlas())
        player = state.full()["player"]
        self.assertEqual((player["fix"], player["fix_age_s"]), (False, 20))
        self.assertTrue(any("20 秒" in w for w in state.full()["warnings"]))
        self.assertIn("最后", state.brief())


class Agreement(unittest.TestCase):
    """原始数据互相打架时，状态里不能也跟着打架。"""

    def check(self, **kw):
        state = S.build(seen(**kw), atlas())
        self.assertEqual(S.contradictions(state), [], kw)
        return state.full()["player"], state

    def test_flying_at_zero_height_is_not_called_flying(self):
        player, state = self.check(above=0.)
        self.assertEqual(player["flying"], "未知")
        self.assertNotIn("在飞", state.brief())

    def test_below_ground_reads_as_ground(self):
        self.assertEqual(self.check(above=-.4)[0]["above_ground_m"], 0)

    def test_on_foot_is_never_flying(self):
        self.assertNotEqual(self.check(mounted=False)[0]["flying"], True)

    def test_landed_drops_a_height_that_has_not_caught_up(self):
        player, _ = self.check(airborne=False, above=20.)
        self.assertEqual((player["flying"], player["above_ground_m"]), (False, 0))

    def test_scene_and_other_readings_agree(self):
        """场景识别说骑着，就是骑着；和骑乘图标打架时，只当认出是大世界。"""
        player, state = self.check(page="world_ride", mounted=None)
        self.assertEqual((player["mounted"], state.full()["page"]["scene"]), (True, "world_ride"))
        player, state = self.check(page="world_ride", mounted=False, airborne=False)
        self.assertEqual((player["mounted"], state.full()["page"]["scene"]), (False, "world_walk"))
        for page in ("battle", "boss_battle"):
            player, state = self.check(page=page, combat=None)
            self.assertEqual((player["in_combat"], state.full()["can_do"]), (True, [*SCENES[page].can, "stop"]))
        self.assertIs(self.check(page="battle", combat=False)[0]["in_combat"], False)

    def test_old_height_is_unknown(self):
        self.assertEqual(self.check(above_at=NOW - 6)[0]["above_ground_m"], "未知")
        self.assertEqual(self.check(above_at=NOW - 4)[0]["above_ground_m"], 18)

    def test_the_checker_itself_notices(self):
        state = S.build(seen(), atlas())
        state.data["player"].update(flying=True, above_ground_m=0)
        self.assertTrue(S.contradictions(state))
        state = S.build(seen(), atlas())
        state.data["player"].update(mounted=False)
        self.assertTrue(S.contradictions(state))


class Actions(unittest.TestCase):
    def can(self, **kw):
        return S.build(seen(**kw), atlas()).full()["can_do"]

    def test_follow_from_the_scene_table(self):
        riding, walking = SCENES["world_ride"].can, SCENES["world_walk"].can
        self.assertEqual(self.can(), [*riding, "stop"])
        self.assertEqual(self.can(mounted=False, airborne=False), [*walking, "stop"])
        self.assertEqual(self.can(mounted=None, airborne=None, above=None),
                         [a for a in riding if a in walking] + ["stop"])
        self.assertEqual(self.can(page="map"), [*SCENES["map"].can, "stop"])
        self.assertEqual(self.can(page="kibo_house"), [*SCENES["kibo_house"].can, "stop"])

    def test_only_what_the_moment_allows(self):
        self.assertEqual(self.can(combat=True), ["retreat", "stop"])
        self.assertEqual(self.can(combat=None), ["stop"])
        self.assertNotIn("land", self.can(airborne=False))
        self.assertFalse({"go_to", "follow_route"} & set(self.can(fix_at=NOW - 20)))

    def test_unknown_page_allows_only_stop(self):
        for page in (None, "unknown", "paid", "没登记过的"):
            self.assertEqual(self.can(page=page), ["stop"], page)
        self.assertEqual(self.can(popup="确认"), ["stop"])

    def test_only_registered_actions_are_offered(self):
        self.assertEqual(self.can(actions=("go_to", "stop")), ["go_to", "stop"])


class Summaries(unittest.TestCase):
    def test_a_job_that_waits_for_the_user_says_what_it_asks(self):
        """不回话它就一直停着：字数再不够，这句也留着。"""
        ask = "能回的是「先去抓」「照样开始」。它问：今天标出过 3 只特殊奇波。要是还有没抓的，建议先抓完"
        now = S.build(seen(job=S.Job("打群落", "第 2/8 处", "asking", ask=ask, more="已经打了 14 只"), foe="某某" * 9, combat=True, party_hp=(100, 90, 80),
                           alerts=("被挡住了" * 9,) * 3), atlas())
        for text, limit in ((now.brief(), 150), (now.standard(), 400)):
            self.assertIn("打群落停着，在等用户回话：" + ask, text)
            self.assertLessEqual(len(text), limit)
        self.assertEqual(ask, now.full()["job"]["ask"])
        now = S.build(seen(job=S.Job("打群落", state="asking", ask=ask + "，这件事说来话长" * 40)), atlas())
        for text, limit in ((now.brief(), 150), (now.standard(), 400)):              # 问的话再长，能回哪几句也留着
            self.assertIn("能回的是「先去抓」「照样开始」", text)
            self.assertLessEqual(len(text), limit)
        self.assertEqual("", S.build(seen(job=S.Job("跑图")), atlas()).full()["job"]["ask"])       # 没在问，不是「未知」

    def test_a_boss_nearby_says_what_the_distance_is_for(self):
        self.assertRegex(S.build(seen(), atlas()).standard(), r"首领.+在.+ \d+ 米，离它 60 米以内会被拉进战斗，软件自己会绕开")

    def test_long_progress_keeps_its_first_sentence_when_brief(self):
        now = S.build(seen(job=S.Job("打群落", "第 2/8 处「水灵仔」", more="已经打了 14 只，刷了 23 分钟。到现在出过一只的机会大约 3%")), atlas())
        self.assertIn("正在打群落，第 2/8 处「水灵仔」，已经打了 14 只，刷了 23 分钟。", now.brief())
        self.assertNotIn("机会", now.brief())
        self.assertIn("机会大约 3%", now.standard())

    def test_brief_says_where_what_and_options(self):
        done = S.build(seen(job=S.Job("看一遍家园", state="done", result="家园看完了。")), atlas()).standard()
        self.assertIn("上次结果：家园看完了。", done)
        self.assertNotIn("。。", done)
        text = S.build(seen(job=S.Job("跑图", "第 1/3 段", "running", .4, 600)), atlas()).brief()
        for words in ("新芽山谷", "迹影崖谷", PLACE, "在飞", "18 米", "不在战斗", "第 1/3 段", "约完成 40%", "现在可以：飞过去"):
            self.assertIn(words, text)
        self.assertLessEqual(len(text), 150)

    def test_standard_adds_what_is_near(self):
        text = S.build(seen(), atlas()).standard()
        for words in ("猪古力", "铁鬃霸主", "数据登记", "画面上没看到特殊奇波", "现在可以：go_to"):
            self.assertIn(words, text)
        self.assertLessEqual(len(text), 400)

    def test_seen_special_comes_first_and_is_never_dropped(self):
        crowd = [spot(f"kiboHabitat.{i}~1~0~{i}", f"名字很长的奇波{i}", "kiboHabitat", i, i) for i in range(60)]
        obs = seen(specials=(S.Special("a", 4000 + 40 * M, 4000., NOW),),
                   alerts=tuple(f"很长很长的提醒，编号{i}，请注意看清楚再决定要不要继续" for i in range(9)),
                   job=S.Job("跑图", "新芽山谷 第 1/3 段" * 9, "running", .4, 600))
        state = S.build(obs, atlas(crowd))
        self.assertLessEqual(len(state.brief()), 150)
        self.assertLessEqual(len(state.standard()), 400)
        for words in ("你在", "看到特殊奇波：东 40 米", "跑图", "编号0", "共 9 条", "现在可以"):
            self.assertIn(words, state.brief())

    def test_least_important_sentence_goes_first_and_nothing_is_cut_in_half(self):
        rows = [S.Clause("a", 1, "甲" * 60, "", 1), S.Clause("b", 1, "乙" * 60, "", 5), S.Clause("c", 1, "丙" * 60, "", 3)]
        self.assertEqual(S.WorldState({}, tuple(rows)).brief(), "甲" * 60 + "。" + "丙" * 60 + "。")
        self.assertEqual(len(S.WorldState({}, (rows[0]._replace(short="甲" * 300),)).brief()), 150)

    def test_brief_always_says_what_can_be_done(self):
        """再挤也要留下：在哪、在干什么、要紧的事、能做什么。"""
        near_boss = [spot("boss.1", "名字很长的地区首领", "boss", 0, 30)]
        text = S.build(seen(job=S.Job("跑图", "第 1/3 段", "running", .4)), atlas(near_boss)).brief()
        for words in ("你在", "跑图", "避让范围", "现在可以"):
            self.assertIn(words, text)

    def test_urgent_things_reach_the_brief(self):
        text = S.build(seen(territory="环影狼", mount_hungry=True, bag_full=True), atlas([])).brief()
        for words in ("画面提示已进入环影狼的领地", "坐骑饿了", "背包快满了"):
            self.assertIn(words, text)
        self.assertNotIn("坐骑不饿", S.build(seen(mount_hungry=False), atlas([])).brief())

    def test_scene_names_come_from_the_table(self):
        page = S.build(seen(page="kibo_house", mounted=None), atlas()).full()["page"]
        self.assertEqual((page["id"], page["name"]), ("kibo_house", "奇波小屋"))
        page = S.build(seen(page="world_ride"), atlas()).full()["page"]
        self.assertEqual((page["id"], page["scene"], page["name"]), ("world", "world_ride", "大世界"))
        self.assertIn("奇波小屋", S.build(seen(page="kibo_house"), atlas()).brief())

    def test_not_knowing_about_specials_is_said_in_the_standard(self):
        text = S.build(seen(specials=None), atlas()).standard()
        self.assertIn("未知：画面上有没有特殊奇波", text)
        self.assertNotIn("没看到特殊奇波", text)

    def test_unknown_page_is_said_out_loud(self):
        self.assertIn("未知页面", S.build(seen(page=None), atlas()).brief())

    def test_nothing_known_still_gives_text(self):
        state = S.build(S.Observation(now=NOW), atlas([]))
        self.assertEqual(state.brief(), "认不出现在是哪一屏（未知页面）。未知：位置、骑乘、在不在空中、有没有战斗。现在可以：停下。")
        self.assertTrue(state.standard())
        self.assertEqual(S.contradictions(state), [])


class Changes(unittest.TestCase):
    def test_same_state_reports_nothing(self):
        a, b = S.build(seen(), atlas()), S.build(seen(now=NOW + 1, fix_at=NOW + 1, above=19., x=4004.), atlas())
        self.assertEqual(S.changes(a, b), "")

    def test_place_is_news_after_fifty_metres(self):
        book = atlas(name_place=lambda region, x, y: f"唤雷遗迹传送点东边 {(x - 3530) / M:.0f} 米")
        old = S.build(seen(), book)
        self.assertEqual(S.changes(old, S.build(seen(x=4000 + 45 * M), book)), "")
        self.assertIn("东边 175 米", S.changes(old, S.build(seen(x=4000 + 55 * M), book)))

    def test_passing_clusters_are_not_news_but_a_boss_is(self):
        one = [spot("kiboHabitat.1~1~0~0", "猪古力", "kiboHabitat", 10, 0)]
        two = one + [spot("kiboHabitat.2~1~0~0", "菜鸡", "kiboHabitat", 20, 0)]
        boss = two + [spot("boss.1", "铁鬃霸主", "boss", 0, 85)]
        self.assertEqual(S.changes(S.build(seen(), atlas(one)), S.build(seen(), atlas(two))), "")
        self.assertIn("铁鬃霸主", S.changes(S.build(seen(), atlas(two)), S.build(seen(), atlas(boss))))

    def test_same_words_are_not_news_again(self):
        """挪开了 100 米，但地名说出来还是同一句，就不用再说。"""
        self.assertEqual(S.changes(S.build(seen(), atlas([])), S.build(seen(x=4000 + 100 * M), atlas([]))), "")

    def test_only_what_changed_is_said(self):
        text = S.changes(S.build(seen(), atlas()), S.build(seen(combat=True, foe="环影狼"), atlas()))
        self.assertIn("环影狼", text)
        self.assertNotIn("迹影崖谷", text)

    def test_back_to_the_world_is_news_but_not_a_standing_line(self):
        world = S.build(seen(), atlas())
        self.assertTrue(world.brief().startswith("你在新芽山谷"))
        self.assertIn("回到大世界", S.changes(S.build(seen(page="map"), atlas()), world))
        self.assertNotIn("回到", world.standard())

    def test_first_time_gives_the_whole_brief(self):
        state = S.build(seen(), atlas())
        self.assertEqual(S.changes(None, state), state.brief())


class RealData(unittest.TestCase):
    def test_shipped_maps_load_and_name_a_place(self):
        state = S.build(seen(x=3858., y=1014.), S.Atlas.load())
        player = state.full()["player"]
        self.assertIn(player["area"], ("倚风林地", "雾叶密林", "缘岩山地", "狼嚎平原", "迹影崖谷"))
        self.assertIn("传送点", player["place"])
        self.assertNotIn("没有地名", player["place"])


if __name__ == "__main__":
    unittest.main()
