"""家园里一座建筑的详情页和派驻页认不认得、怎么退出来。
字和位置抄自本机真图，玩家的号、名字、奇波的昵称都没抄进来；不含截图，不连接游戏。"""
import unittest
from unittest.mock import patch

from src.kibo.channel import pages as p
from src.kibo.channel import scenes as s
from tests.test_navigate import SCREENS, Game

CRAFT = (("★添加心愿清单", .802, .167), ("~加工~", .674, .178), ("拥有数量：12", .700, .239), ("空闲中", .174, .552), ("空闲中", .176, .643),
         ("1", .765, .769), ("1秒", .684, .837), ("开始生产", .821, .836), ("奇波管理", .047, .928))
DETAILS = {
    "加工，还没派": (("元素石炉", .085, .175), ("预计自由派驻", .188, .424), ("生产效率提升177%", .144, .462), *CRAFT),
    "加工，做完了": (("共鸣石台", .084, .175), ("自由派驻", .198, .424), ("生产效率提升177%", .144, .462), ("制作完成！", .184, .567), *CRAFT),
    "孵化": (("孵化桩", .078, .175), ("~孵化~", .674, .178), ("闪光孵化出闪光个体概率增高。", .731, .415), ("预计自由派驻", .186, .424),
             ("孵化效率提升148%", .145, .462), ("孵化完成！", .183, .566), ("空闲中", .176, .641), ("完成孵化", .765, .837), ("奇波管理", .046, .929)),
    "锻造": (("培养目标", .250, .074), ("装备制作", .536, .102), ("锻造铺", .068, .256), ("可能掉落", .542, .339), ("预计自由派驻", .130, .525),
             ("生产效率提升167%", .086, .564), ("定向", .912, .624), ("空闲中", .114, .649), ("消耗材料", .529, .658), ("开始生产", .886, .901)),
    "采集": (("星辉矿场", .080, .175), ("已建造增效设施", .085, .236), ("清确派驻中.", .252, .379), ("采集效率提升20%", .201, .411),
             ("采集清单预览", .221, .475), ("中量产出", .182, .624), ("收取", .724, .781), ("经验产出：", .195, .864), ("奇波管理", .047, .941)),
    "耕作小屋": (("耕作小屋", .081, .187), ("95/100", .738, .546), ("收取", .736, .817), ("自动领取收获物中的种子", .256, .838), ("关闭", .322, .838),
                 ("开启", .355, .837)),
    # 下面几种没拍到，照客户端文字拼的
    "加工，一只都没有": (("元素石炉", .085, .175), *CRAFT),
    "加工，钉着一只": (("元素石炉", .085, .175), ("清确派驻中.", .188, .424), ("生产效率提升177%", .144, .462), ("奇波管理", .047, .928)),
    "孵化，还没放蛋": (("孵化桩", .078, .175), ("预计自由派驻", .186, .424), ("开始孵化", .765, .837), ("奇波管理", .046, .929)),
    "孵化，一只都没有": (("孵化桩", .078, .175), ("未派驻奇波", .186, .424), ("开始孵化", .765, .837), ("奇波管理", .046, .929)),
}
STATION = {
    "正用着的那只": (("奇波管理手册·采矿", .351, .191), ("~星辉矿场的派驻~", .629, .170), ("派驻条件", .603, .214), ("工种评分53", .796, .507),
                     ("可派驻于合适的采集建筑，使产物的采集效率提升", .693, .541), ("同时取消家园派驻", .707, .753), ("取消精确派驻", .704, .806),
                     ("奇波管理", .064, .925)),
    "换一只": (("奇波管理手册·手工", .351, .190), ("~纺织铺的派驻~", .629, .169), ("派驻条件", .603, .214), ("工种评分65", .795, .507),
               ("可派驻于合适的生产建筑，使配方的生产效率提升", .693, .541), ("派驻于纺车、纺织铺时，加工所需时间-", .711, .648),
               ("精确派驻", .705, .806), ("奇波管理", .064, .925)),
}


def look(rows):
    return p.Look(tuple(p.Word(*row) for row in rows))


def seen(rows):
    return p.recognise(look(rows))


class HomeSceneTests(unittest.TestCase):
    def test_every_kind_of_building(self):
        for name, rows in DETAILS.items():
            with self.subTest(name=name):
                got = seen(rows)
                self.assertEqual((got.scene, got.sure), ("home_detail", .9))

    def test_the_station_page_is_not_taken_for_the_building(self):
        # 这一页也写着「精确派驻」「生产效率提升」，凑得够详情页的两样
        for name, rows in STATION.items():
            with self.subTest(name=name):
                got = seen(rows)
                self.assertEqual((got.scene, got.sure), ("home_station", .9))

    def test_one_line_misread_on_the_station_page(self):
        for name, rows in STATION.items():
            for lost in ("奇波管理手册", "派驻条件", "工种评分"):
                with self.subTest(name=name, lost=lost):
                    self.assertEqual(seen([row for row in rows if lost not in row[0]]).scene, "home_station")

    def test_a_nickname_can_say_anything(self):
        # 右边那张纸上写着奇波的名字，玩家可以自己起
        for name, rows in STATION.items():
            with self.subTest(name=name):
                self.assertEqual(seen((*rows, ("等更新才登录", .680, .360))).scene, "home_station")
                for ask in ("游客登录", "点击登录", "请输入密码", "登录", "授权登录", "短信登录", "重新登录", "微信登录"):
                    self.assertEqual(seen((*rows, (ask, .680, .360))).scene, "login")

    def test_a_question_on_top_comes_first(self):
        # 黑按钮「取消精确派驻」不是提示框的「取消」；真弹出框来，要先认出框
        ask = (("提示", .299, .405), ("是否调到该设备精确派驻", .497, .495), ("取消", .499, .613), ("确认", .654, .611))
        for name, rows in {**DETAILS, **STATION}.items():
            with self.subTest(name=name):
                self.assertEqual(seen((*rows, *ask)).scene, "popup")

    def test_the_list_of_buildings_with_its_title_misread(self):
        rows = (("生产建筑", .848, .193), ("耕作小屋", .875, .326), ("工作中", .172, .351), ("空闲中", .352, .351), ("待收取", .534, .351),
                ("无奇波派驻", .714, .351), ("一键收取", .053, .746), ("NO.10", .315, .756), ("纺织铺", .307, .780))
        self.assertEqual(seen((("建筑管理", .069, .040), *rows)).scene, "home_building")
        self.assertNotEqual(seen(rows).scene, "home_detail")

    def test_standing_next_to_a_building(self):
        # 走到孵化桩旁边，画面上也可能冒出「开始孵化」。只有这一样不算进了那一座
        self.assertEqual(seen((("家园中枢", .930, .672), ("离开家园", .929, .741), ("开始孵化", .640, .520))).scene, "home")

    def test_the_way_out_from_the_station_page(self):
        # 停在派驻页上没退，下一件要去大世界的事：按 Esc 一层层退，什么都不用另外放行
        with patch.dict(SCREENS, station=look(STATION["换一只"]), workshop=look(DETAILS["加工，还没派"])):
            game = Game("station", {("station", "esc"): "workshop", ("workshop", "esc"): "home_building"})
            result = game.nav(trust=()).ensure("world_walk")
        self.assertTrue(result.ok, result.message)
        self.assertEqual(game.sent, [("station", "esc"), ("workshop", "esc"), ("home_building", "esc"), ("home_hub", "esc"), ("home", "h"),
                                     ("home_exit", "确认")])
        self.assertTrue(s.EDGES["home_station>home_detail/返回"][1].verified)        # 2026-12-23 按过，前后都有图


if __name__ == "__main__":
    unittest.main()
