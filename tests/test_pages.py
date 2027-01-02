"""场景识别。文字和位置来自三处：旧测试里的实机识别结果、本机跑图画面、客户端文字表。不含截图，不连接游戏。"""
import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

import cv2
import numpy as np

from src.kibo.channel import pages as p
from src.kibo.channel import scenes as s

# 大世界右侧的提示和左侧的任务追踪。位置是本机跑图画面上量的（中心，0–1）
QUEST = (("敬请期待", .06, .25), ("在元素石炉中进行1次元素微粒转化(0/1)", .13, .35))
WALK = (*QUEST, ("编队", .93, .16), ("骑乘", .93, .60), ("开启骑乘轮盘长按", .91, .64), ("星结奇波", .93, .67), ("动作表情", .93, .71),
        ("召出奇波", .93, .74))
FLY = (*QUEST, ("编队", .93, .16), ("提升高度", .91, .57), ("降低高度", .91, .60), ("退出骑乘", .93, .64), ("开启骑乘轮盘长按", .91, .67),
       ("星结奇波", .93, .71), ("动作表情", .93, .74))
FIGHT = (*QUEST, ("星结奇波", .93, .67), ("动作表情", .93, .71), ("唤回奇波", .93, .74))
MAP = (("冒险地图", .06, .04), ("弗利斯城邦", .50, .05), ("莹之星洄", .08, .15), ("奇波对决", .06, .84), ("筛选", .96, .60), ("世界地图", .94, .96))
PANEL = (*MAP[:4], ("花林幽境·简易节点", .85, .06), ("传送", .87, .92))

# 2026-12-22 实机整屏真图上认出来的字和位置：(该认成哪一屏, 当时的像素检查, 字)。只留和识别有关的，
# 玩家名、UID、家园名、小屋名、角色名、奇波名都没抄进来。角色页和等级面板上的小地图是误报，照样抄下来
NOT_A_MAP = dict(minimap=True)
RIDE_HUD = (("G", .027, .041), ("Esc", .026, .075), ("编队", .925, .167), ("敬请期待", .060, .251), ("提升高度", .905, .567), ("Space", .952, .567),
            ("降低高度", .915, .602), ("Ctrl", .956, .601), ("退出骑乘", .928, .637), ("开启骑乘轮盘 长按", .908, .672), ("星结奇波", .929, .707),
            ("动作表情", .929, .741), ("Tab", .075, .964), ("Space", .909, .964), ("Shift", .953, .964))
HOME_ART = ("PAMY'S SATRAELE MOUSE", .499, .910)
HOUSE = (("奇波小屋", .074, .043), ("总评", .319, .930), ("放生", .439, .930), ("整理", .531, .930), ("长按奇波可拖拽改变位置", .282, .856))
CARD = (("输出", .699, .191), ("B196", .633, .338), ("战斗信息", .721, .589), ("基础信息", .871, .588), ("Lv.1", .710, .680), ("喂食", .797, .923))
TABS = (("详情", .084, .956), ("星赐", .165, .955), ("装备", .246, .956), ("定弦", .329, .956), ("资料", .411, .956))
ON_MAP = (("冒险地图", .075, .043), ("筛选", .964, .594), ("采集物", .963, .691), ("世界地图", .939, .956))
RANGE = (("敌人等级", .259, .414), ("野生奇波平均资质", .555, .413))
REAL = {
    "全队倒下": ("defeated", {}, (("CHALLENGE FAILED", .500, .282), ("通过以下途径提升队伍实力", .506, .412), ("角色等级", .320, .598), ("奇波等级", .444, .598),
                              ("星赐等级", .568, .598), ("灵子等级", .691, .598), ("复苏", .492, .741))),          # 2026-12-31 实机，1080p
    "骑着": ("world_ride", dict(minimap=True, mounted=True), RIDE_HUD),
    "步行": ("world_walk", dict(minimap=True), (
        ("编队", .925, .168), ("敬请期待", .060, .252), ("骑乘", .939, .603), ("T", .963, .601), ("开启骑乘轮盘 长按", .908, .636),
        ("星结奇波", .929, .672), ("G", .963, .670), ("动作表情", .929, .707), ("U", .963, .705), ("召出奇波", .929, .741), ("Z", .963, .741),
        ("Tab", .074, .964), ("Shift", .807, .963), ("Caps", .395, .976))),
    "主菜单": ("menu", {}, (
        ("任务", .668, .073), ("编队", .701, .074), ("旅录", .733, .071), ("活动", .768, .074), ("游记", .801, .073), ("观测", .834, .073),
        ("活跃", .868, .073), ("奇波", .902, .073), ("角色", .933, .073), ("F2", .800, .100), ("F3", .834, .099), ("商城", .758, .796),
        ("委托", .883, .796), ("帮助·", .103, .931), ("·心得", .196, .931), ("·家园中枢・", .301, .932), ("·家园", .399, .933), ("·背包·", .597, .932),
        ("·星临图志", .699, .932), ("·星源之庭", .799, .932), ("·成就·", .901, .931))),
    "背包": ("bag", {}, (
        ("背包", .060, .043), ("拥有总数", .733, .189), ("道具", .095, .256), ("料理", .096, .350), ("礼包", .826, .394), ("装备", .096, .441),
        ("灵子", .096, .534), ("奇波蛋", .096, .628), ("任务道具", .095, .719), ("打开", .825, .826))),
    "角色": ("hero", NOT_A_MAP, (("角色", .049, .041), ("X", .972, .039), ("EXP", .780, .336), ("生命", .737, .457), ("攻击", .737, .490),
                                 ("暴击率", .742, .586), ("MORE", .894, .654), ("BATTLE SKILL", .728, .670), *TABS)),
    "角色·装备": ("hero", NOT_A_MAP, (("角色", .050, .043), ("+0", .722, .636), ("详情", .738, .768), ("一键装备", .881, .768), *TABS[1:])),
    "角色·定弦": ("hero", NOT_A_MAP, (("角色", .051, .043), ("请坐", .803, .229), ("需要我做什么?", .254, .600), ("还有别的事吗？", .379, .751), *TABS)),
    "编队": ("team", {}, (("编队", .049, .043), ("战斗编队", .430, .043), ("奇波对决编队", .570, .043), ("快速编队", .902, .926))),
    "奇波小屋": ("kibo_house", {}, (*HOUSE, *CARD)),
    "奇波小屋·排序": ("kibo_house", {}, (*HOUSE, *CARD, ("总评", .342, .801), ("等级", .342, .845), ("工种", .342, .890))),
    "奇波小屋·筛选": ("kibo_filter", {}, (
        *HOUSE, ("筛选范围 1/1", .695, .129), ("当前小屋", .723, .172), ("所有小屋", .862, .173), ("奇波资质", .683, .227), ("0/5", .720, .227),
        ("奇波评分", .684, .385), ("SSS", .882, .545), ("主元素属性", .689, .602), ("特殊奇波类型 0/1", .706, .818), ("确认", .858, .905))),
    "奇波小屋·放生": ("kibo_release", {}, (("奇波小屋", .074, .043), ("暂无奇波信息", .800, .546), ("总评", .300, .946), ("快速选择", .435, .947),
                                          ("已选：0", .776, .946), ("确认放生", .875, .946))),
    "大地图": ("map", {}, (*ON_MAP, ("新芽山谷", .499, .049), ("灵之星流", .081, .153), ("Lv.95", .655, .484), ("Lv.80", .348, .519))),
    "大地图·弗利斯": ("map", {}, (*ON_MAP, ("弗利斯城邦", .498, .049), ("灵之星流", .081, .152), ("弗利斯城邦", .588, .562), ("对决", .069, .839))),
    "大地图·筛选": ("map_filter", {}, (
        ("弗利斯城邦", .498, .050), ("筛选", .778, .063), ("全选标记点", .801, .117), ("灵之星流", .081, .153), ("星脉节点", .819, .199),
        ("商人", .809, .257), ("奇波对决", .819, .315), ("强敌挑战", .816, .434), ("目标点1", .817, .493), ("奇波对决", .062, .839))),
    "刚切完等级": ("map", {}, (("冒险地图", .078, .043), ("新芽山谷", .499, .050), ("切换难度成功", .499, .123), ("IV莹之星洄", .068, .153),
                              ("筛选", .964, .594), ("集物", .967, .691), ("探索完成", .965, .774), ("世界地图", .939, .956))),
    "切等级的动画": ("map", {}, (*ON_MAP[:1], *ON_MAP[2:], ("新芽山谷", .499, .049), ("灵之星流", .077, .153), ("星", .448, .500), ("脉", .474, .500))),
    "世界地图": ("world_map", {}, (("世界地图", .075, .042), ("新芽山谷", .471, .470), ("弗利斯城邦", .580, .673), ("夏露露村", .416, .699))),
    "等级面板·现在": ("difficulty", NOT_A_MAP, (
        *RANGE, ("当前难度", .474, .078), ("ⅢI", .104, .208), ("IV", .270, .198), ("8", .728, .220), ("O", .582, .280), ("灵之星流", .499, .341),
        ("Lv.68 - Lv.98掉落奖励", .413, .413), ("当前地图等级", .500, .766))),
    "等级面板·另一档": ("difficulty", {}, (
        *RANGE, ("前难度", .720, .192), ("ⅢI", .270, .238), ("莹之星洄", .499, .338), ("Lv.60- Lv.90掉落奖励", .415, .413), ("启用该难度", .499, .811))),
    "进家园的框": ("home_enter", {}, (("提示", .298, .405), ("是否要进入家园?", .497, .495), ("X", .450, .615), ("取消", .499, .613), ("确认", .654, .611))),
    "离开家园的框": ("home_exit", {}, (("提示", .299, .405), ("是否要离开家园?", .497, .495), ("X", .451, .613), ("取消", .499, .613), ("确认", .654, .611))),
    "加载·还没有字": ("loading", dict(signs=frozenset(("加载",))), ()),
    "加载·去家园": ("loading", {}, (HOME_ART, ("奇波伙伴不仅能在战斗中提供协助，还能帮助更好地建设家园。", .496, .950))),
    "加载·回大世界": ("loading", {}, (HOME_ART, ("善用奇波伙伴的能力，可以更好地探索这个世界哦。", .496, .950))),
    "刚到家园": ("home", dict(minimap=True), (("某某的家园", .216, .042), ("3", .964, .039), ("Esc", .027, .076), ("敬请期待", .061, .253),
                                              ("栗栗花小铺", .685, .379), ("栗栗花", .686, .400), ("Shift", .960, .964))),
    "家园": ("home", dict(minimap=True), (
        ("G", .027, .041), ("某某的家园", .216, .042), ("X", .779, .045), ("敬请期待", .060, .252), ("栗栗花小铺", .686, .378), ("家园中枢", .930, .672),
        ("G", .963, .671), ("动作表情", .930, .707), ("U", .962, .706), ("离开家园", .929, .741), ("H", .963, .741), ("Shift", .960, .964))),
    "家园中枢": ("home_hub", {}, (
        ("家园中枢", .063, .042), ("NUM", .933, .143), ("建筑管理", .116, .661), ("货品出售", .162, .781), ("闪亮奇珍", .222, .902),
        ("耕作小屋", .673, .933), ("奇波餐桌", .735, .933), ("订单看板", .801, .933), ("奇波牧场", .865, .933), ("奇波管理", .933, .934))),
    "劳作管理": ("home_manage", {}, (("劳作管理", .063, .043), ("劳作管理手册", .860, .238), ("2", .945, .309))),
    "建筑管理": ("home_building", {}, (
        ("建筑管理", .071, .043), ("生产建筑", .848, .194), ("耕作小屋", .875, .326), ("工作中", .171, .351), ("待收取", .533, .350),
        ("一键收取", .054, .747), ("NO.10", .315, .756), ("纺织铺", .307, .780))),
    "一座建筑": ("home_detail", {}, (
        ("林果园", .077, .175), ("已建造增效设施", .085, .238), ("采集效率提升23%", .201, .411), ("采集清单预览", .221, .474), ("大量产出", .182, .625),
        ("奇波正在工作中", .409, .783), ("收取", .724, .781), ("经验产出：", .195, .864), ("奇波管理", .047, .941))),
    # 四周大世界的图标全收起来了，追着打的时候也一样。最下面那句晚半秒才出来
    "星结界面": ("capture", {}, (("100%", .487, .446), ("星结卡加成", .580, .501), ("连结力影响", .578, .529), ("切换星结卡", .931, .672), ("星结", .944, .707),
                             ("退出星结模式", .921, .740))),
    "活跃页·日常": ("activity", {}, (("日常活跃", .430, .042), ("周常活跃", .570, .042), ("每日登录", .528, .588), ("1/1", .515, .613), ("已领取", .873, .600),
                                ("前往", .874, .348), ("100/100", .235, .920))),
    "活跃页·日服": ("activity", {}, (("日常活跃", .430, .042), ("ウィークリー", .570, .042), ("每日登录", .528, .588), ("1/1", .515, .613), ("100/100", .235, .920))),
    "活跃页·周常": ("activity", {}, (("日常活跃", .430, .042), ("周常活跃", .570, .042), ("累计登录5天", .534, .462), ("3/5", .515, .488), ("进行中", .873, .473),
                                ("领取", .873, .221), ("100/100", .235, .920))),
    "星结界面·骑着": ("capture", {}, (("提升高度", .906, .602), ("降低高度", .916, .637), ("切换星结卡", .930, .672), ("退出星结模式", .921, .741))),
    "奇波介绍页": ("kibo_new", {}, (("该奇波图鉴已解锁", .071, .251), ("攻击", .525, .695), ("一键放生", .344, .862), ("选择小屋", .502, .862),
                               ("查看详情", .662, .862), ("点击空白区域关闭", .498, .929))),
    "奇波介绍页·刚出来": ("kibo_new", {}, (("该奇波图鉴已解锁", .071, .251), ("攻击", .525, .695), ("一键放生", .344, .862), ("选择小屋", .502, .862),
                                   ("查看详情", .662, .862))),
}


def look(*rows, **facts):
    """rows 是 (字, x, y)，或者只有字、不知道位置。"""
    return p.Look(tuple(p.Word(*((row,) if isinstance(row, str) else row)) for row in rows), **facts)


def real(name, *more, **facts):
    """REAL 里的一屏。more 是再加几个字，facts 换掉当时的像素检查。"""
    _, seen, rows = REAL[name]
    return look(*rows, *more, **{**seen, **facts})


def scene(*rows, **facts):
    return p.recognise(look(*rows, **facts)).scene


def world(*rows, **facts):
    return look(*rows, **{"minimap": True, "mounted": False, **facts})


class WorldTests(unittest.TestCase):
    def test_walking_and_riding(self):
        self.assertEqual(p.recognise(world(*WALK)).scene, "world_walk")
        seen = p.recognise(world(*FLY, mounted=True))
        self.assertEqual((seen.scene, seen.flying), ("world_ride", True))
        self.assertGreaterEqual(seen.sure, .9)
        # 骑乘图标看不清时，右侧提示也够用
        self.assertEqual(scene(*FLY, minimap=True), "world_ride")
        self.assertEqual(scene(*WALK, minimap=True), "world_walk")

    def test_no_minimap_is_not_the_world(self):
        self.assertNotIn(scene(*WALK[3:]), s.WORLD)
        self.assertEqual(scene("编队", "骑乘"), "unknown")

    def test_boss_fight(self):
        self.assertEqual(p.recognise(world(*FIGHT, signs=frozenset(("首领血条",)))).scene, "boss_battle")
        # 野生奇波的名牌也写着「Lv.」，飞低时会跑到画面顶上：没有血条就不算
        self.assertEqual(p.recognise(world(*FLY, ("Lv.12奇波", .50, .06), mounted=True)).scene, "world_ride")
        # 任务文字里的等级不算首领
        self.assertEqual(p.recognise(world(*WALK, ("推荐等级Lv.30", .10, .40))).scene, "world_walk")

    def test_fight_without_a_boss_is_only_a_guess(self):
        seen = p.recognise(world(*FIGHT))
        self.assertEqual(seen.scene, "battle")
        self.assertLess(seen.sure, .7)
        self.assertEqual(p.recognise(world(*FIGHT, mounted=True)).scene, "world_ride")

    def test_boss_territory_prompt(self):
        self.assertTrue(p.recognise(world(*FLY, ("已进入菜鸡的领地", .50, .14), mounted=True)).territory)
        self.assertFalse(p.recognise(world(*FLY, ("已离开菜鸡的领地", .50, .14), mounted=True)).territory)

    def test_misread_hints_are_not_a_popup(self):
        # 本机画面上「退出骑乘」读成过「退出转南」。小地图或骑乘按键有一个看得到，提示框就只在画面中间找
        rows = (("退出转南", .93, .64), ("复升海店", .91, .57))
        for facts in (dict(minimap=True), dict(mounted=True), dict(minimap=True, mounted=True)):
            with self.subTest(facts=facts):
                self.assertNotEqual(scene(*rows, **facts), "popup")
                self.assertEqual(scene(*rows, ("确定", .6, .68), **facts), "popup")
        self.assertNotIn(scene(("继续向前", .10, .30), mounted=True), ("popup", "update"))

    def test_quest_text_may_only_hide_paid_words_when_the_world_is_certain(self):
        # 付费宁可错认：小地图和按键两样都看得到，左侧任务栏里的付费词才放过
        rows = (("寻找星石", .10, .30),)
        self.assertEqual(scene(*rows, minimap=True, mounted=False), "world_walk")
        for facts in (dict(minimap=True), dict(mounted=True), {}):
            self.assertEqual(scene(*rows, **facts), "paid")

    def test_quest_text_never_looks_like_a_popup_update_or_shop(self):
        # 2026-12-22 查客户端的任务文字：5642 条里 230 条带弹窗词、30 条带更新词、36 条带付费词。旧判断会因此停下
        for quest in ("继续向前", "修复断桥", "寻找星石", "修复野外采集设施，助力生产！", "在闪亮奇珍中购买1次奇波蛋", "确认村长的安危", "调查异常的奇波",
                      "累计登录5天", "祈愿新生之歌"):
            with self.subTest(quest=quest):
                self.assertEqual(p.recognise(world(*WALK, (quest, .10, .30))).scene, "world_walk")
        # 同样的字出现在画面中间，照旧拦下
        for text, expected in (("购买", "paid"), ("确定", "popup"), ("￥6", "paid"), ("请输入验证码", "login")):
            with self.subTest(text=text):
                self.assertEqual(p.recognise(world(*WALK, (text, .50, .55))).scene, expected)


    def test_login_task_and_its_ocr_variants_are_not_login_buttons(self):
        for title, text in (("活动", "七日登录"), ("活动", "镜花洲登录"), ("邮件", "首日登录"), ("成就", "初次登录")):
            rows = ((title, .06, .04), (text, .52, .32), ("第1天", .51, .42), ("领取", .85, .67))
            with self.subTest(title=title, text=text):
                self.assertEqual("mail" if title == "邮件" else "other_page", scene(*rows))
                for ask in ("登录", "立即登录", "游客登录", "点击登录", "扫码登录", "输入密码", "请重新登录", "再次登录", "请登录", "手机登录", "邮箱登录", "哔哩哔哩登录",
                            "使用微信登录", "请使用微信登录", "登录已过期，请重新登录", "先登录", "G登录"):
                    self.assertEqual("login", scene(*rows, (ask, .51, .52)), ask)
        for name in ("每日登录", "每曰登录", "每日登录1", "七日登录", "初次登录", "首日登录"):
            self.assertEqual("activity", p.recognise(real("活跃页·日常", (name, .5, .6))).scene, name)

    def test_login_in_mail_or_an_event_is_not_itself_a_button(self):
        for text in ("使用手机登录的玩家每日登录", "活动期间前往登录即可领取", "使用手机登录的玩家", "更新完成后请重新登录游戏即可",
                     "请提前下线并于维护后重新登录"):
            self.assertEqual("mail", scene(("邮件", .06, .04), (text, .52, .32)))
            self.assertEqual("activity", p.recognise(real("活跃页·日常", (text, .5, .54))).scene)
        for text in ("继续登录", "登录已过期，请重新登录"):
            self.assertEqual("login", scene(("邮件", .06, .04), (text, .52, .32)))
            self.assertEqual("login", p.recognise(real("活跃页·日常", (text, .5, .54))).scene)

    def test_a_maintenance_banner_does_not_hide_the_page_behind_it(self):
        for name in ("骑着", "步行", "家园", "刚到家园", "大地图", "主菜单", "背包", "星结界面"):
            before = p.recognise(real(name)).scene
            for text in ("请提前下线并于维护后重新登录", "更新完成后请重新登录游戏即可"):
                with self.subTest(name=name, text=text):
                    self.assertEqual(before, p.recognise(real(name, (text, .5, .12))).scene)
            for ask in ("立即登录", "游客登录", "登录已过期，请重新登录"):
                self.assertEqual("login", p.recognise(real(name, (ask, .5, .5))).scene, (name, ask))

    def test_a_real_login_box_over_the_activity_page(self):
        """活跃页的「累计登录」是任务；开着它的时候弹出来要验证码、密码的，还是要他自己来，不能去按 Esc。"""
        for name in ("活跃页·日常", "活跃页·周常"):
            for ask in ("请输入验证码", "请输入密码", "实名认证", "点击登录", "游客登录", "快速登陆", "去登录"):
                with self.subTest(name=name, ask=ask):
                    self.assertEqual(p.recognise(real(name, (ask, .50, .45))).scene, "login")

    def test_quest_text_in_the_home(self):
        # 家园里左侧也挂着任务。没有骑乘按键，靠右侧提示、家园的名字认准了是家园，任务里的「购买」才放过
        quest = ("在闪亮奇珍中购买1次奇波蛋", .10, .30)
        for name in ("家园", "刚到家园"):
            with self.subTest(name=name):
                self.assertEqual(p.recognise(real(name, quest)).scene, "home")
                self.assertEqual(p.recognise(real(name, quest, minimap=False)).scene, "paid")          # 小地图看不到就不放过
                self.assertEqual(p.recognise(real(name, ("购买", .50, .55))).scene, "paid")             # 画面中间的照旧拦下
        # 主菜单底部也有「家园中枢」「家园」。就算小地图误报，也不能当成人在家园、把左侧的付费字放过去
        for mounted in (None, True, False):
            self.assertEqual(p.recognise(real("主菜单", ("购买", .10, .30), minimap=True, mounted=mounted)).scene, "paid")

    def test_a_place_name_drifting_past_is_not_a_page_title(self):
        # 标题压在小地图那个圆上，再往右飘过的地名、家园的名字不是标题
        for word in ("帕米邮局", "冒险公会", "交易站", "设置"):
            with self.subTest(word=word):
                self.assertEqual(p.recognise(world(*WALK, (word, .20, .06), mounted=False)).scene, "world_walk")
        self.assertEqual(p.recognise(world(*WALK, ("商城", .20, .06), mounted=False)).scene, "paid")     # 付费的照旧从严，这一带都查
        # 家园的名字是玩家起的，写在标题右边。起得和标题、和「冒险地图」像的，都不能认成页面
        hints = (("家园中枢", .930, .672), ("动作表情", .930, .707), ("离开家园", .929, .741))
        for name in ("缘起", "冒险基地", "冒险之地的家园", "设置"):
            with self.subTest(name=name):
                self.assertEqual(p.recognise(look((name, .216, .042), *hints, minimap=True)).scene, "home")
        self.assertEqual(p.recognise(look(("冒险之地的家园", .216, .042), ("Esc", .027, .076), minimap=True)).scene, "home")


class CaptureTests(unittest.TestCase):
    """星结界面，和头一次抓到时停住的介绍页。2026-12-22 首席实机留的图，各看过三十来张。"""

    def test_whatever_it_says_it_is_still_the_same_screen(self):
        """瞄着不能抓的、正被追着打的时候，画面上会写「无法星结」这类话。不能因为有「无法」「失败」就说认不出来。"""
        for said in ("当前状态无法星结", "该奇波等级过高，无法进行星结", "禁止使用星结", "不可星结", "星结失败", "进入战斗"):
            for name in ("星结界面", "星结界面·骑着"):
                with self.subTest(said, name=name):
                    self.assertEqual("capture", p.recognise(real(name, (said, .58, .48))).scene)
        self.assertEqual("capture", scene(("切换星结卡~", .93, .67), ("退出星结模式G", .93, .74)))
        self.assertNotEqual("capture", p.recognise(world(*WALK, ("用星结卡抓住它", .13, .38))).scene)

    def test_an_icon_that_reads_as_money(self):
        """介绍页上的小图标偶尔认成「￥」（31 张里 1 张），不是要付钱。真写着价钱、购买的照旧，别的画面也照旧。"""
        self.assertEqual("kibo_new", p.recognise(real("奇波介绍页", ("￥", .62, .60))).scene)
        for word in ("购买", "¥648.00", "6元", "充值"):
            self.assertEqual("paid", p.recognise(real("奇波介绍页", (word, .62, .60))).scene, word)
        self.assertEqual("paid", scene(("￥", .62, .60), ("查看详情", .66, .86)))

    def test_names_of_skills_are_not_prompts(self):
        """招式、奇波的名字里会有「修复」「下载」「继续」：不是游戏在更新，也不是有个框要点。"""
        for name, at in (("奇波介绍页", (.62, .70)), ("星结界面", (.58, .40))):
            for word in ("修复光线", "继续追击", "安装机关", "下载者"):
                with self.subTest(word, name=name):
                    self.assertEqual(REAL[name][0], p.recognise(real(name, (word, *at))).scene)

    def test_only_a_place_without_words_is_clicked(self):
        """底下有「一键放生」，所以点左边那块空白：那句提示出来了，那一块里一个字都没有，才点。"""
        button = s.SCENES["kibo_new"].edges[0].send
        self.assertEqual((.12, .60), tuple(round(at, 2) for at in p.find(real("奇波介绍页"), button)[:2]))
        self.assertIsNone(p.find(real("奇波介绍页·刚出来"), button))
        self.assertIsNone(p.find(real("奇波介绍页", ("选择小屋", .15, .65)), button))

    def test_a_wide_ocr_box_can_cover_the_intro_click_even_with_its_centre_outside(self):
        from types import SimpleNamespace as Box
        button = s.SCENES["kibo_new"].edges[0].send
        page = real("奇波介绍页")
        source = [Box(name=w.text, x=1000*w.x - 25, y=1000*w.y - 10, width=50, height=20) for w in page.words]
        for name, x, allowed in (("按钮", 110, False), ("", 110, False), ("按钮", 180, True)):
            words = p.read([*source, Box(name=name, x=x, y=580, width=400, height=50)], 1000, 1000)
            self.assertEqual(allowed, bool(p.find(p.Look(words), button)))

    def test_split_blank_hint_only_keeps_unread_boxes_at_the_click(self):
        from types import SimpleNamespace as Box
        hint = [Box(name=part, x=460, y=920, width=80, height=20) for part in ("点击空", "白区域关闭")]
        for x, covered in ((30, False), (110, True)):
            words = p.read([*hint, Box(name="", x=x, y=580, width=20, height=30)], 1000, 1000)
            self.assertEqual(2 + int(covered), len(words))

    def test_only_one_of_the_three_buttons_was_read(self):
        """抓奇波那边凭「一键放生」加「空白」就当是这一页，这里也认：那排按钮常漏一两个。光有其中一样的不算。"""
        rows = [("一键放生", .344, .862), ("点击空白区域关闭", .498, .929), ("攻击", .525, .695)]
        self.assertEqual("kibo_new", p.recognise(look(*rows)).scene)
        self.assertEqual("kibo_new", p.recognise(look(*rows, ("￥", .62, .60))).scene, "小图标认成钱的样子，也不当成付费画面")
        self.assertEqual("paid", p.recognise(look(*rows, ("￥68", .62, .60))).scene)
        for part in (rows[:1], rows[1:]):
            self.assertNotEqual("kibo_new", p.recognise(look(*part)).scene)


class RealScreenTests(unittest.TestCase):
    """真图上的字。每一屏都要认对，而且有把握。"""

    def test_every_real_screen(self):
        for name, (expected, _, _) in REAL.items():
            with self.subTest(name=name):
                seen = p.recognise(real(name))
                self.assertEqual((seen.scene, seen.sure), (expected, .9), seen.words)

    def test_every_sample_on_this_computer(self):
        # 真图和识字结果只留本机。识过字的才核对，没有就跳过；第一次先跑一遍 tools/check_scene_samples.py
        from tools import check_scene_samples as tool
        paths = sorted(tool.HOME.glob("*.png"))
        if not (tool.HOME / "words.json").exists() or not paths:
            self.skipTest("这台电脑上没有实机样本")
        checked = 0
        for name, seen in tool.looks(paths, read=False):
            checked += 1
            with self.subTest(name=name):
                self.assertIn(tool.check(name, seen)[2], ("", None))
        if not checked:
            self.skipTest("样本都还没识过字，先跑一遍 tools/check_scene_samples.py")

    def test_a_wrong_minimap_changes_nothing(self):
        # 角色头像、等级小球是圆的，会被当成小地图；左上角写着认得的标题，或者面板上的字都在，就不信它
        for name in ("角色", "角色·装备", "角色·定弦", "背包", "奇波小屋", "家园中枢", "等级面板·现在", "等级面板·另一档", "大地图"):
            for minimap in (True, False):
                for mounted in (None, True, False):
                    with self.subTest(name=name, minimap=minimap, mounted=mounted):
                        self.assertEqual(p.recognise(real(name, minimap=minimap, mounted=mounted)).scene, REAL[name][0])

    def test_gift_boxes_in_the_bag_are_not_a_shop(self):
        # 背包里道具的分类就叫「礼包」。只放过这一个整框，别的付费字照旧拦下
        for more in (("购买", .825, .90), ("￥6", .5, .5), ("新手礼包", .5, .5), ("月卡", .826, .45)):
            with self.subTest(more=more):
                self.assertEqual(p.recognise(real("背包", more)).scene, "paid")
        self.assertEqual(scene(("礼包", .826, .394)), "paid")
        self.assertEqual(scene(("活动", .06, .04), ("礼包", .826, .394)), "paid")

    def test_what_a_character_says_is_not_a_question_to_answer(self):
        self.assertEqual(p.recognise(real("角色·定弦", ("是否要更换？", .5, .495))).scene, "popup")          # 提示框里的问话在正中间
        self.assertEqual(p.recognise(real("角色·定弦", ("确认", .654, .611))).scene, "popup")

    def test_the_toast_after_switching_is_not_the_panel(self):
        for name, level in (("刚切完等级", 4), ("切等级的动画", 5), ("大地图", 5), ("大地图·弗利斯", 5)):
            with self.subTest(name=name):
                self.assertEqual(p.recognise(real(name)).tier, level)

    def test_home_is_known_before_the_hints_show_up(self):
        # 刚进家园约十秒，右侧三行提示还没出来，只有小地图右边写着家园的名字
        self.assertEqual(p.recognise(real("刚到家园")).words, ("家园",))                                    # 依据里不带家园的名字
        self.assertNotEqual(p.recognise(real("刚到家园", minimap=False)).scene, "home")
        self.assertEqual(p.recognise(real("骑着", ("建设家园", .10, .30))).scene, "world_ride")

    def test_draw_buttons_written_with_numbers(self):
        # 抽卡按钮上的次数有时写成数字
        for rows in (("观测1次",), ("观测10次",), ("观测 十 次",), ("观测", "10次")):             # 最后一种是一个按钮被拆成两个框
            with self.subTest(rows=rows):
                seen = p.recognise(look(("新的一期", .5, .2), *((text, .8 + .02 * i, .9) for i, text in enumerate(rows))))
                self.assertEqual(seen.scene, "paid")
                self.assertTrue(seen.words[0].startswith("观测"))
        self.assertEqual(p.recognise(world(*WALK, ("用望远镜观测3次", .10, .30))).scene, "world_walk")      # 大世界左侧的任务不算
        self.assertNotEqual(scene(*MAP, ("地区观测", .9, .3), ("85%", .9, .4)), "paid")


class SettingsPageTests(unittest.TestCase):
    """设置页。位置是 2026-12-22 真图上量的：选中的分页变宽、带字，后面的图标往右挤。"""
    WORD = {"控制": .2885, "按键": .3614, "图像": .4355, "声音": .5084, "其他": .7276}        # 选中时那两个字在哪
    ICONS = {"控制": {"按键": .3945, "图像": .4680, "声音": .5411, "其他": .7609}, "图像": {"控制": .2323, "按键": .3055, "声音": .5411, "其他": .7609},
             "其他": {"控制": .2323, "按键": .3055, "图像": .3789, "声音": .4521}}

    def page(self, tab, *more, title="设置", push=0.):
        return look((title, .049, .041), ("其他", .160, .156), ("脱离卡死", .214, .808), ("恢复默认设置", .785, .809), (tab, self.WORD[tab] + push, .911), *more)

    def test_which_tab_is_open(self):
        for tab in self.WORD:
            self.assertEqual(tab, p.settings_tab(self.page(tab)))
        for name in ("主菜单", "背包", "奇波小屋", "骑着"):
            self.assertEqual("", p.settings_tab(real(name)))

    def test_not_where_it_should_be_means_do_not_click(self):
        """图标在哪是照选中的那个算的。多了一个分页、排法变了，字就不在记下的地方，宁可不点。"""
        self.assertEqual("", p.settings_tab(self.page("控制", push=.037)))
        self.assertEqual("", p.settings_tab(self.page("控制", ("按键", .3614, .911))))
        self.assertEqual("", p.settings_tab(self.page("控制", title="活动")))
        self.assertEqual("", p.settings_tab(look(("设置", .049, .041))))

    def test_icons_move_with_the_open_tab(self):
        for now, icons in self.ICONS.items():
            for tab, x in icons.items():
                at = p.tab_spot(tab, now)
                self.assertAlmostEqual(x, at[0], delta=.002, msg=f"{now} → {tab}")
                self.assertEqual(.911, at[1])
        with self.assertRaises(ValueError):
            p.tab_spot("账户", "控制")

    def test_no_icon_is_near_the_two_dangerous_buttons(self):
        for now in p.SETTING_TABS:
            for tab in set(p.SETTING_TABS) - {"账户", now}:
                x, y = p.tab_spot(tab, now)
                self.assertGreater(y - .831, .05)                          # 「脱离卡死」「恢复默认设置」的下边在 .831
                self.assertTrue(.2 < x < .8)

    def test_leaving_is_just_esc_and_the_shop_rows_still_count_as_paid(self):
        """设置页按 Esc 就关。按键那一页往下有「商城」「普罗米利亚游记」：护栏没有为它放宽，照样当付费画面。"""
        for tab in self.WORD:
            self.assertEqual("other_page", p.recognise(self.page(tab)).scene)
        for name in ("商城", "普罗米利亚游记"):
            self.assertEqual("paid", p.recognise(self.page("按键", (name, .17, .6), ("F6", .787, .6))).scene)

    def menu(self, size=1080, shift=0, envelope=True, ground=60):
        image = np.full((size, size * 16 // 9, 3), ground, np.uint8)
        for (x, y), wide, high in (((.0961, .107), 40, 31), ((.1466, .107), 30, 23))[:1 + envelope]:
            left, top = round(x * image.shape[1] - wide * size / 2160) + shift, round(y * size - high * size / 2160)
            cv2.rectangle(image, (left, top), (left + round(wide * size / 1080) - 1, top + round(high * size / 1080) - 1), (245, 240, 238), 2)
        return image

    def test_gear(self):
        for size in (1080, 1440, 2160):
            x, y = p.gear(self.menu(size))
            self.assertAlmostEqual(.0961, x, delta=.001)
            self.assertAlmostEqual(.107, y, delta=.001)
        self.assertAlmostEqual(.0961 + 6 / 1920, p.gear(self.menu(shift=6))[0], delta=.001)       # 照画面上的位置点，不是死记的
        self.assertIsNone(p.gear(self.menu(envelope=False)))
        self.assertIsNone(p.gear(self.menu(shift=24)))
        self.assertIsNone(p.gear(self.menu(ground=230)))
        self.assertIsNone(p.gear(np.zeros((8, 8, 3), np.uint8)))


class SampleToolTests(unittest.TestCase):
    """核对工具自己：坏图、没登记的名字、改过像素检查，都不能悄悄混过去。用临时文件夹和假的识字。"""

    def run_tool(self, folder, *args, minimap=True):
        from tools import check_scene_samples as tool
        done = []

        class Eyes:
            def words(self, frame):
                done.append("识字")
                return [list(row) for row in REAL["骑着"][2]]

            def checks(self, frame):
                done.append("像素")
                return {"minimap": minimap, "mounted": True, "signs": []}
        out = io.StringIO()
        with mock.patch.object(tool, "HOME", folder), mock.patch.object(tool, "Eyes", Eyes), mock.patch.object(tool, "step_aside", lambda: None), \
                mock.patch("sys.argv", ["check", *args]), contextlib.redirect_stdout(out):
            return tool.main(), out.getvalue(), done

    def test_bad_files_new_names_and_changed_checks(self):
        from tools import check_scene_samples as tool
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            picture = cv2.imencode(".png", np.zeros((9, 16, 3), np.uint8))[1].tobytes()
            for file, data in (("a_broken", b""), ("b_broken", b"not a picture"), ("home_dorm", picture), ("world_flying", picture)):
                (folder / f"{file}.png").write_bytes(data)
            code, text, done = self.run_tool(folder)
            self.assertEqual((code, done), (1, ["识字", "像素"] * 2))                 # 坏图说出来，后面的照样看
            for file in ("a_broken", "b_broken"):
                self.assertIn(f"{file}：打不开", text)
            self.assertIn("认对 1 张，认错 2 张", text)
            self.assertIn("没写该认成哪一屏：home_dorm", text)                          # 补拍的图没登记，不算对也不算错
            for file in ("a_broken", "b_broken"):
                (folder / f"{file}.png").unlink()
            self.assertEqual(self.run_tool(folder)[::2], (0, []))                       # 什么都没变，不用重做
            for file in ("apmap/bsm/locator.py", "tools/check_scene_samples.py"):       # 小地图看不看得见在前一个里判，做哪几样检查在后一个里
                self.assertIn(file, tool.CHECKS)
            with mock.patch.object(tool, "CHECKS", tool.CHECKS[:1]):                    # 像素检查的代码改过：只重做像素那一半
                code, text, done = self.run_tool(folder, minimap=False)
            self.assertEqual((code, done), (1, ["像素"] * 2))
            self.assertIn("认错 1 张", text)
            self.assertEqual(self.run_tool(folder, "--fresh")[2], ["识字", "像素"] * 2)


class PaperTests(unittest.TestCase):
    """进出家园的加载画面，画面刚出来时一个字都没有，靠下面那条浅色的纸认。"""

    def picture(self, paper=(236, 239, 241), noise=4., h=1080, w=1920):
        frame = np.random.default_rng(0).normal(120., 50., (h, w, 3))
        frame[int(h * .75):] = np.random.default_rng(1).normal(paper, noise, (h - int(h * .75), w, 3))
        return np.clip(frame, 0, 255).astype(np.uint8)

    def test_paper(self):
        for h, w in ((1080, 1920), (720, 1280), (360, 640)):
            self.assertTrue(p.paper(self.picture(h=h, w=w)))

    def test_not_paper(self):
        for name, frame in (("深色底", self.picture(paper=(20, 20, 20))), ("天空", self.picture(paper=(240, 190, 120))), ("花的", self.picture(noise=40.)),
                            ("一半", np.concatenate((self.picture()[:, :960], self.picture(paper=(60, 60, 60))[:, 960:]), axis=1))):
            with self.subTest(name=name):
                self.assertFalse(p.paper(frame))


class PriorityTests(unittest.TestCase):
    def test_paid_beats_everything(self):
        for rows in (("月卡", "点击进入"), ("开始旅程", "购买"), ("确定", "购买"), ("获得", "空白处关闭", "购买"), ("加载中", "充值"), ("登录", "支付"),
                     ("需要更新", "支付")):
            with self.subTest(rows=rows):
                self.assertEqual(scene(*rows), "paid")
        for word in ("充值", "商城", "6元", "¥648.00"):
            self.assertEqual(p.recognise(world(*WALK, (word, .5, .5))).scene, "paid", word)

    def test_paid_pages_under_their_in_game_names(self):
        # 抽卡在游戏里叫「观测」，通行证叫「普罗米利亚游记」，月卡叫「飞信订约」。旧词表认不出
        for rows in ((("观测", .06, .04), ("概率详情", .2, .9)), (("普罗米利亚游记", .08, .04),), ("观测一次",), ("飞信订约·余吟", "签订"),
                     (("星沙通路", .06, .04),), (("角色装扮", .06, .04),)):
            with self.subTest(rows=rows):
                self.assertEqual(scene(*rows), "paid")
        self.assertNotEqual(scene(*MAP, ("地区观测", .9, .3)), "paid")     # 大地图的探索进度就叫这个

    def test_split_payment_words_still_count(self):
        self.assertEqual(scene("开始旅程", "购", "买"), "paid")
        self.assertEqual(scene("开始旅程", "6", "元"), "paid")

    def test_someone_paying_right_now_is_not_disturbed(self):
        self.assertTrue(p.recognise(look("微信支付", "扫码", "￥68")).hot)
        self.assertTrue(p.recognise(look("充值", "验证码")).hot)
        self.assertFalse(p.recognise(look("商城", "购买")).hot)

    def test_login_then_update_then_popup(self):
        self.assertEqual(scene("请输入密码", "确定", "需要更新"), "login")
        self.assertEqual(scene("本地资源需要更新", "确定"), "update")
        self.assertEqual(scene("开始旅程", "确认"), "popup")

    def test_popup_beats_pages_and_the_world(self):
        for rows in (MAP, (("背包", .06, .04),), (("奇波小屋", .06, .04),)):
            self.assertEqual(scene(*rows, ("是否确认", .5, .45), ("确定", .6, .68), ("取消", .4, .68)), "popup")
        self.assertEqual(p.recognise(world(*WALK, ("是否确认", .5, .45), ("确定", .6, .68))).scene, "popup")

    def test_every_scene_is_in_the_order_once_it_can_be_recognised(self):
        self.assertEqual({name for name, _ in p.ORDER} | {"unknown"}, set(s.SCENES))
        first = [name for name, _ in p.ORDER]
        out = [*s.SENT_OUT, "update", "offline"]                               # 号被退出来的那个框认得严，后面是付费画面、登录都不管，先认它
        self.assertEqual((set(out), ["paid", "login", "update"]), (set(first[:6]), first[6:9]))
        self.assertLess(max(first.index(name) for name in ("home_exit", "popup", "monthly_card", "reward", "notice")),
                        min(first.index(name) for name in s.WORLD))


class ScreenTests(unittest.TestCase):
    def test_nothing_to_go_on(self):
        for rows in ((), ("某段没见过的字",), ("敬请期待",)):
            seen = p.recognise(look(*rows))
            self.assertEqual((seen.scene, seen.sure), ("unknown", 0.))

    def test_window_gone(self):
        seen = p.recognise(look(window=""))
        self.assertEqual((seen.scene, seen.sure), ("offline", .9))

    def test_lost_connection_wording_from_the_client(self):
        for rows in (("重新连接", "当前连接失效，是否重试？", "确认", "取消"), ("网络连接失败，无法连接服务器，请检查网络", "确定"),
                     ("当前网络状态不佳，请尝试重新连接",), ("网络重连失败，是否重试？", "返回登录", "重试"), ("您已断开连接",)):
            with self.subTest(rows=rows):
                self.assertEqual(scene(*rows), "offline")
        self.assertEqual(scene("网络错误", "请输入密码"), "login")            # 停在登录画面上的断网，不去重开

    def test_home_and_its_confirm_box(self):
        hints = (("家园中枢", .93, .70), ("离开家园", .93, .74))
        self.assertEqual(scene(*hints), "home")
        self.assertEqual(scene(("家园中枢", .06, .04)), "home_hub")           # 左上角的是「家园中枢」那个页面
        self.assertEqual(scene("提示", "是否要离开家园？", "确认", "取消"), "home_exit")
        self.assertEqual(scene("是否离开宿舍？", "确认", "取消"), "home_exit")
        self.assertEqual(scene("是否要进入家园？", "确认", "取消"), "home_enter")
        # 家园里别的确认框：右侧提示里也有「离开家园」，不能当成退出确认
        self.assertEqual(scene(*hints, ("是否提前结束合作动作？", .5, .45), ("确认", .6, .68), ("取消", .4, .68)), "popup")

    def test_only_the_whole_question_counts_as_leaving_home(self):
        # 这个框会自动点「确认」。主菜单底部有「家园」、家园里一直写着它的名字，凑几个字就算的话，退出游戏也会被点掉
        box = (("提示", .299, .405), ("取消", .499, .613), ("确认", .654, .611))
        for name in ("主菜单", "家园", "刚到家园", "骑着", "家园中枢"):
            for question in ("是否确认要退出游戏？", "是否离开队伍？", "是否要退出登录？", "确定要离开吗？", "是否退出家园合作？"):
                with self.subTest(name=name, question=question):
                    self.assertEqual(p.recognise(real(name, (question, .5, .495), *box)).scene, "popup")
            for question in ("是否要离开家园？", "是否要离开家园?", "是否离开宿舍？"):
                with self.subTest(name=name, question=question):
                    self.assertEqual(p.recognise(real(name, (question, .5, .495), *box)).scene, "home_exit")
        self.assertEqual(p.recognise(real("家园", ("是否要离开家园？", .5, .15), *box)).scene, "popup")     # 问话不在正中间

    def test_home_sub_modes(self):
        self.assertEqual(scene("取消布置", "收入仓库", "改变朝向"), "home_build")
        self.assertEqual(scene("离开宿舍", "家园中枢"), "home_dorm")
        self.assertEqual(scene(("暂停中", .5, .4), ("家园中枢", .93, .70)), "home")   # 停工的建筑头上就写着「暂停中」

    def test_daily_layers(self):
        self.assertEqual(scene("获得", "90", "1", "20", "点击下方空白处关闭"), "reward")
        self.assertEqual(scene("飞信订约·余吟", "点击任意处领取今日订阅配送(29)"), "monthly_card")   # 客户端原文
        self.assertEqual(scene("累计订阅剩余：151天"), "monthly_card")        # 2026-12-24 实机：下面那行字会淡掉，只剩这一行
        self.assertEqual(scene("累计订阅剩余：151天", "￥30"), "paid")
        self.assertEqual(scene("月卡", "今日奖励"), "monthly_card")
        self.assertEqual(scene("飞信订约·余吟", "点击任意处领取今日订阅配送(29)", "￥30"), "paid")
        self.assertNotIn(scene("获得", "点击下方空白处关闭", "前往"), ("reward", "paid"))

    def test_loading_tips(self):
        for tip in s.TIPS:
            with self.subTest(tip=tip[:8]):
                self.assertEqual(scene(tip), "loading")
        self.assertEqual(scene("闪亮的硬币可以在家园购买到好东西，快去交易站出售货物巴"), "loading")   # 认错一个字也算
        self.assertEqual(scene("在家园购买到好东西"), "paid")                 # 只有半句就不放过
        # 一句话被拆成两个框，画面上还有一行英文（进出家园的加载画面都有）、一个进度
        halves = (("闪亮的硬币可以在家园购买到好东西，", .40, .95), ("快去交易站出售货物吧~", .60, .95))
        self.assertEqual(scene(*halves), "loading")
        self.assertEqual(scene(HOME_ART, *halves, ("87%", .93, .95)), "loading")

    def test_loading_check_from_pixels_comes_last(self):
        dark = frozenset(("加载",))
        self.assertEqual(scene(signs=dark), "loading")
        self.assertEqual(scene("是否确认", "确定", signs=dark), "popup")       # 压暗的背景也会被当成加载画面
        for other in ("传送面板", "首领血条"):                                  # 一个汉字都没有的加载画面，别的像素检查也可能看走眼：先算加载
            for rows in ((), (HOME_ART,), (("87%", .93, .95),)):
                with self.subTest(other=other, rows=rows):
                    self.assertEqual(scene(*rows, signs=frozenset(("加载", other))), "loading")
        for name in ("角色", "大地图", "主菜单", "骑着", "家园", "背包"):       # 字认得清清楚楚的页面，像素检查看走了眼也不听它的
            with self.subTest(name=name):
                self.assertEqual(p.recognise(real(name, signs=dark)).scene, REAL[name][0])
        self.assertEqual(p.recognise(world(*WALK, signs=dark)).scene, "world_walk")

    def test_map_pages(self):
        self.assertEqual(scene(*MAP), "map")
        self.assertEqual(scene(*PANEL), "teleport")
        self.assertEqual(scene(*MAP, signs=frozenset(("传送面板",))), "teleport")
        self.assertEqual(scene(("世界地图", .06, .04), ("新芽山谷", .5, .5)), "world_map")
        # 标题压在地图花纹上认错过的几种写法（2026-12-10、12-11 实跑）
        for title in ("冒险地图·克大风车", "冒地图克大风车", "冒检地扫克大风车"):
            self.assertEqual(scene((title, .08, .04)), "map", title)

    def test_menu_and_its_paid_entries(self):
        menu = ("帮助", "心得", "家园中枢", "背包", "星临图志", "成就", "商城", "委托", "观测", "游记")
        self.assertEqual(scene(*menu), "menu")
        self.assertEqual(scene(*menu, ("退出", .05, .05)), "menu")            # 左上角本来就有「退出」
        self.assertEqual(scene(*menu, "购买"), "paid")
        self.assertEqual(scene(*menu, ("是否确认要退出游戏？", .5, .45), ("确认", .6, .68)), "popup")

    def test_pages_by_their_title(self):
        for title, expected in (("背包", "bag"), ("角色", "hero"), ("编队", "team"), ("奇波小屋", "kibo_house"), ("邮箱", "mail"), ("任务", "other_page"),
                                ("星临图志", "other_page"), ("设置", "other_page"), ("背包BAG", "bag")):
            with self.subTest(title=title):
                seen = p.recognise(look((title, .06, .04), ("升级", .8, .9)))
                self.assertEqual((seen.scene, seen.sure), (expected, .6 if expected in ("mail", "other_page") else .9), "没有样本的，把握不能写高")
        self.assertEqual(scene(("启用编队", .90, .93), ("快速编队", .76, .93)), "team")
        self.assertEqual(scene(("背包", .50, .60)), "unknown")                 # 不在左上角就不是标题
        self.assertEqual(scene(("设置", .06, .04), ("返回登录", .8, .9)), "other_page")

    def test_long_text_on_a_page_is_not_a_dialog(self):
        # 任务页、背包详情里整段的话常带「继续」「确认」「失败」。提示框要有单独的按钮，或者一句问话
        for title, text in (("任务", "继续前往狼神雕像的所在地，确认民兵们的安危"), ("背包", "使用后若失败，可以继续尝试"), ("星临图志", "提示：它喜欢甜食")):
            with self.subTest(title=title):
                self.assertNotEqual(scene((title, .06, .04), (text, .55, .50)), "popup")
        for rows in ((("任务", .06, .04), ("继续", .5, .6)), (("背包", .06, .04), ("确定要丢弃吗？", .5, .45)), (("背包", .06, .04), ("取消", .4, .68))):
            self.assertEqual(scene(*rows), "popup")
        # 背包右侧详情、传送点右侧说明不在提示框的位置
        self.assertEqual(scene(("背包", .06, .04), ("取消", .83, .60)), "bag")

    def test_a_start_button_on_a_page_is_not_the_title_screen(self):
        # 活动、小游戏页上也有「开始游戏」。左上角有认得的标题就按页面算，走 Esc；当成标题页会停下来，还让用户去点它
        for title in ("活动", "钓鱼"):
            for rows in ((), (("本周还能参加2次", .5, .5),)):
                with self.subTest(title=title, rows=len(rows)):
                    self.assertEqual(scene((title, .06, .04), ("开始游戏", .8, .9), *rows), "other_page")
        self.assertEqual(scene(("开始游戏", .5, .85), ("本周还能参加2次", .5, .5)), "popup")        # 没有标题就还是不敢动

    def test_key_letter_stuck_to_a_hint(self):
        self.assertEqual(scene(("家园中枢G", .93, .70)), "home")
        self.assertEqual(scene(("离开宿舍H", .93, .70)), "home_dorm")

    def test_wheel_and_capture(self):
        self.assertEqual(scene("坐骑", "载具", "点击编辑轮盘"), "wheel")
        self.assertEqual(scene("切换星结卡", "退出星结模式"), "capture")

    def test_defeated_and_settlement(self):
        self.assertEqual(scene("BATTLEFAILED", "通过以下途径提升队伍实力", "复活"), "defeated")
        self.assertEqual(scene("BATTLE     CLEAR", "EXP"), "battle_settle")
        self.assertNotEqual(scene(("背包", .06, .04), "恢复", "战斗", "生存", "复活"), "defeated")   # 背包里药剂的分类

    def test_scenes_without_text_come_from_outside_checks(self):
        for sign, expected in (("对话", "dialogue"), ("过场", "cutscene")):
            self.assertEqual(scene(signs=frozenset((sign,))), expected)
        for sign, expected in (("滑翔", "world_glide"), ("游泳", "world_swim"), ("战斗", "battle")):
            self.assertEqual(p.recognise(world(*WALK, signs=frozenset((sign,)))).scene, expected)

    def test_words_are_from_the_table_not_from_the_screen(self):
        # 依据会写进日志，不能带出玩家名字一类的原文
        seen = p.recognise(look("某玩家的背包", "确定要购买某某吗", "￥68"))
        self.assertEqual(seen.scene, "paid")
        self.assertNotIn("某", "".join(seen.words))


class DifficultyTests(unittest.TestCase):
    def test_current_tier_on_the_map(self):
        for tier in s.TIERS:
            with self.subTest(tier=tier.name):
                rows = (*MAP[:2], (tier.name, .08, .15))
                self.assertEqual(p.recognise(look(*rows)).tier, tier.level)
        self.assertEqual(p.recognise(look(*MAP)).tier, 4)

    def test_misread_and_cut_names(self):
        for text, level in (("莹之星", 4), ("堂之星洄", 4), ("IV莹之星洄", 4), ("之星流", 5), ("灵之星", 5)):
            self.assertEqual(p.tier(look((text, .08, .15))), level, text)
        for text in ("之星", "星", "星辉泉", "弗利斯城邦", "灵之星渊"):
            self.assertEqual(p.tier(look((text, .08, .15))), 0, text)
        self.assertEqual(p.tier(look(("灵之星流", .60, .50))), 0)              # 不在按钮的位置

    def test_panel(self):
        self.assertEqual(p.recognise(real("等级面板·另一档")).scene, "difficulty")
        self.assertEqual(scene(*RANGE, ("完成主线任务【某一章】后解锁", .5, .77)), "difficulty")         # 选中没解锁的那一档。文字取自客户端，没有真图
        self.assertNotEqual(scene(("敌人等级", .259, .414), ("掉落奖励", .413, .413)), "difficulty")      # 副本入口也会写这两样
        # 客户端里有这么一句确认，实机切了四次都没出现。真出现了就当普通提示框，停下来请用户看
        self.assertEqual(p.recognise(real("等级面板·另一档", ("确认调整新芽山谷地图难度吗？", .5, .495), ("取消", .499, .613), ("确认", .654, .611))).scene,
                         "popup")


class ToolTests(unittest.TestCase):
    def test_reading_ocr_boxes(self):
        boxes = [NS(name="冒险地图", x=60, y=30, width=120, height=30), NS(name="", x=0, y=0, width=1, height=1)]
        got = p.read(boxes, 1920, 1080)
        self.assertEqual([word.text for word in got], ["冒险地图"])
        self.assertAlmostEqual(got[0].x, 120 / 1920)
        self.assertAlmostEqual(got[0].y, 45 / 1080)

    def test_buttons_are_found_by_text_and_must_be_unique(self):
        yes = s.Button(("确认", "确定"), zone=s.DIALOG_ZONE)
        self.assertEqual(p.find(look(("确认", .6, .68), ("取消", .4, .68)), yes), (.6, .68, "确认"))
        self.assertIsNone(p.find(look(("确认", .6, .68), ("确定", .4, .68)), yes))
        self.assertIsNone(p.find(look(("确认", .9, .95)), yes))                # 不在提示框的位置
        self.assertIsNone(p.find(look("确认"), yes))                           # 不知道位置就没法点
        tiers = s.Button(s.TIER_NAMES)
        rows = [(tier.name, .3, .1 * tier.level) for tier in s.TIERS]
        self.assertIsNone(p.find(look(*rows), tiers))
        self.assertEqual(p.find(look(*rows), tiers, pick="灵之星流"), (.3, .5, "灵之星流"))
        with self.assertRaises(ValueError):
            p.find(look(*rows), tiers, pick="购买")

    def test_icons_beside_the_text(self):
        # 实机点的是字旁边的图标，就照着那里点；字还是要先找到
        icon = s.Button(("奇波管理",), shift=(0., -.039))
        x, y, word = p.find(real("家园中枢"), icon)
        self.assertEqual((round(x, 3), round(y, 3), word), (.933, .895, "奇波管理"))
        self.assertIsNone(p.find(real("建筑管理"), icon))

    def test_refusals_in_plain_words(self):
        self.assertIn("冷却", p.refusal(look(("难度切换冷却中", .5, .12))))
        self.assertIn("上不了坐骑", p.refusal(look(("目前无法骑乘", .5, .12))))
        self.assertEqual(p.refusal(look(*WALK)), "")

    def test_foreign_text(self):
        self.assertEqual(scene(("冒険マップ", .06, .04), lang="ja"), "map")
        self.assertEqual(scene(("バッグ", .06, .04), lang="ja"), "bag")
        self.assertEqual(scene(("観測", .06, .04), lang="ja"), "paid")
        self.assertEqual(scene("幫助", "心得", "家園中樞", "離開家園", "背包", "星臨圖志", "成就", lang="zh-TW"), "menu")
        self.assertEqual(p.recognise(world("キボに乗る", "マウント管理（長押し）", "キボとスターリンク", "エモート", lang="ja")).scene, "world_walk")


# ---- 和旧判断对照 ----
FOOTER = "游戏著作权人：上海积咪网络科技有限公司运营单位：上海积咪网络科技有限公司"
HEALTH = ("警告：游戏前详阅读", "有极少数的人在观看一些视觉影像时可能会突然癫痫发作，这些影像包括电子游戏中出现的闪光或图形",
          "游戏，并且请您于再次进行本游戏之前咨询您的医生", "后，症状仍没有减退，请立即寻求医生的诊疗。")
SPLASH = ("MANJUU", "NETWORK TECHNOLOGY", "抵制不良游戏，拒绝盗版游戏。注意自我保护，谨防受骗上当。",
          "适度游戏益脑，沉迷游戏伤身。合理安排时间，享受健康生活。")
TITLE = ("AppVer:1.0.0.30", ":2868078.35614636.35614636.35614636:3561", "蓝色星原", "16+", "适龄提示", FOOTER,
         "审批文号：国新出审〔2023〕1787号著作权登记号：2023SR0534580", "ICP备案:沪ICP备2025121680号-2A")
OLD_MENU = ("帮助", "心得", "家园中枢", "背包", "星临图志", "成就", "商城", "委托")
OLD_HUD = ("Eso", "箱", "编队", "敬请期待", "骑乘", "T", "开启骑乘轮盘长按", "星结奇波", "G")


def launcher_samples():
    """test_game_launcher、test_startup_gates、test_kibo_logic、test_child_prepare 里喂给 decision() 的字，(字, 是不是大世界)。"""
    yield from (((t,), False) for t in ("加载中", "点击进入", "AppVer:1.0.0.30", "家园中枢", "商城", "儲值", "購買", "¥ 9", "980 円", "月卡"))
    yield from ((row, False) for row in (("公告", "×"), HEALTH, (*HEALTH, "确定"), ("警告", "确定"), (*HEALTH, "立即更新"), SPLASH, (*SPLASH, "拒绝"),
                                         (*SPLASH, "确定"), ("是否拒绝", "同意"), (*TITLE, "开始旅程"), ("AppVer:1.0.0.30", "ResVer:2868078")))
    yield from (((*TITLE, "开始旅程", other), False)
                for other in ("648.00", "¥648.00", "30.5:1", "剩余12.30.45.60.70", "2868078.35614636确认"))
    yield from ((row, False) for row in (
        ("138****0000欢迎回来", "切换账号"), ("138****0000", "欢迎回来", "切换账号"), ("切换账号",), ("欢迎回来", "切换账号", "请输入密码"),
        ("欢迎回来", "账号登录"), ("欢迎回来", "切换账号", "登录"), ("手机号", "验证码", "登录")))
    for line in ("正在检查更新…(98.00%)", "正在检查更新…（0%）", "正在检查更新…", "正在校验资源(12.5%)", "更新完毕，即将进入游戏！",
                 "正在下载更新(98.00%)", "正在更新资源，请稍候", "资源更新中 3/120"):
        yield from (((line,), False), (("蓝色星原", line), False))
    yield ("蓝色星原", "发现新版本", "正在检查更新…(98.00%)"), False
    yield from ((("蓝色星原", *page), False) for page in (
        ("正在检查更新…(98.00%)", "确定"), ("正在检查更新…(98.00%)", "立即更新"), ("发现新版本，是否更新", "确定", "取消"),
        ("本地资源需要更新", "确定"), ("检查更新失败", "重试"), ("更新",), ("立即更新",), ("下载",), ("需要修复", "修复")))
    yield ("AppVer:1.0.0.30", "开始旅程", "本地资源需要更新"), False
    for part in ("App", "AppV", "AppVer", "Res", "ResVer:", "AppVer:1.0", "Apple", "Pay", "VIP", "Buy", "Appx"):
        yield (part, "蓝色星原", "开始旅程", "16+", FOOTER), False
    yield from (((FOOTER, word), False) for word in ("开始旅程", "·开始旅程", "开始旅程·"))
    yield from ((row, False) for row in (("AppVer:1.0.0.30", FOOTER, "适龄提示"), ("AppVer:1.0.0.30", "适龄提示", "购买")))
    for word in ("检查中", "正在检查…", "正在校验", "校验中..."):
        yield (word,), False
        yield from (((word, other), False) for other in ("开始旅程", "启动游戏", "确定", "下载", "重新连接", "支付", "未知内容"))
    for word in ("检查更新", "正在校验", "更新中", "安装中", "正在下载", "资源更新", "正在安装", "立即修复", "暂停下载", "下载失败", "修复中", "资源合并中"):
        yield ("AppVer", "ResVer", "开始旅程", word), False
    for extra in (("需", "要更", "新"), ("下", "载"), ("安", "装"), ("修", "复"), ("付", "款"), ("6", "元"), ("登", "陆"), ("登", "录"), ("确认",),
                  ("未知内容",), ("继续",), ("我已阅读", "同意"), ("系统提示", "×")):
        yield ("AppVer", "ResVer", "开始旅程", *extra), False
    for overlay in (("月卡", "关闭"), ("月卡", "今日奖励"), ("获得", "空白处关闭"), ("公告", "×")):
        yield from (((*overlay, *prompt), False) for prompt in (("购", "买"), ("充值",), ("验证码",), ("登", "录"), ("更", "新")))
    yield from ((row, False) for row in (OLD_MENU, (*OLD_MENU, "购买"), ("背包", "商城"), ("退出家园", "确认", "确定")))
    yield from (((word, "点击进入"), True) for word in ("充值", "购买", "月卡", "商城", "抽取", "祈愿", "礼包", "¥6", "6元"))
    yield from (((), True), (("元素微粒转化", "在元素石炉中进行1次元素微粒转化(0/1)"), True), (("请输入密码", "进入游戏"), True), (OLD_HUD, True))
    yield from (((*OLD_HUD, word), True) for word in ("支付", "￥6", "请输入验证码", "正在下载"))
    for words in (("本地资源需要更新", "确定", "退出"), ("本地资", "源需", "要更", "新"), ("需 要 更 新", "版本"), ("下载", "资源"), ("发现新版本",),
                  ("需要", "修复"), ("版本过低",), ("请更新客户端",)):
        yield from (((*OLD_HUD, *words), True), (("公告", "关闭", *words), False), (("开始旅程", *words), False))
    yield from (((word, "开始旅程"), False) for word in ("登录", "账号登录", "扫码登录", "请输入验证码"))
    yield from (((*card, *more), top) for top in (True, False) for card in (("月卡", "今日奖励"), ("获得", "点击下方空白处关闭"))
                for more in ((), ("续费",), ("购买",), ("充值",), ("30元",), ("前往",), ("输入账号",), ("前往购买",)))


SAME = {"等待": {"loading"}, "就绪": set(s.WORLD), "家园": {"home"}, "需要手动登录": {"login"}, "需要手动处理游戏更新": {"update"},
        "需要人工确认弹窗": {"popup"}, "需要人工确认标题画面": {"popup"}, "遇到氪金画面": {"paid"}, "请手动关闭每日奖励画面": {"popup"},
        "请手动关闭公告": {"popup"}, "未知": {"unknown"}}
CLICKED = {"×": "notice", "关闭主菜单": "menu", "关闭月卡画面": "monthly_card", "关闭获得奖励": "reward"}


def differs(names, mine, old):
    """和旧判断不一致、而且说得出理由的几类。返回理由，说不出就是空串。"""
    text = "".join(names)
    if mine == "paid" and old in ("需要手动登录", "需要手动处理游戏更新"):
        return "同屏又有付费词又有登录或更新词：新规矩付费最优先，两边都不会点，新的还会当帧停"
    if mine == "paid" and old == "就绪":
        return "大世界画面上有付费词：旧的先看大世界，新规矩付费最优先（任务追踪栏里的字不算）"
    if mine == "loading" and old == "未知" and "抵制不良游戏" in text:
        return "开场的健康忠告：旧的叫未知，新的叫加载，都是只等；叫加载就不会在十秒后去按 Esc"
    return ""


class SameAsTheLauncherTests(unittest.TestCase):
    def test_every_text_in_the_old_tests_gets_the_same_answer(self):
        from src.kibo.game_launcher import decision
        total, reasons = 0, {}
        for names, top in launcher_samples():
            boxes = [NS(name=name, x=40, y=30, width=20, height=20) for name in names]
            old, box = decision(boxes, top, close_monthly=True, lang="zh-CN")
            clicked = getattr(box, "name", "").strip(" ·")
            wanted = {CLICKED.get(clicked, "title")} if old == "点击" else SAME[old]
            mine = scene(*names, minimap=top, mounted=False if top else None)
            total += 1
            if mine in wanted:
                continue
            reason = differs(names, mine, old)
            with self.subTest(names=names, old=old, mine=mine):
                self.assertTrue(reason, f"旧的是「{old}」{clicked}，新的是 {mine}")
            reasons[reason] = reasons.get(reason, 0) + 1
        self.assertGreater(total, 180)
        self.assertLessEqual(sum(reasons.values()), 20, reasons)

    def test_real_title_rows_with_positions(self):
        from src.kibo.game_launcher import decision
        from tests.test_startup_gates import TITLE_FRAME_A, TITLE_FRAME_B, title
        extras = [(), ("旅谣", .92, .13), ("未知内容", .5, .5), ("服务器维护中", .5, .5), ("确定", .5, .5), ("立即更新", .5, .5), ("账号登录", .5, .5),
                  ("购买", .5, .5), ("同意", .5, .5), ("新角色登场预告将于今晚在官方频道播出敬请期待", .5, .5), ("开始旅程", .5, .6)]
        extras += [(name, .6, .55) for name in ("×", "✕", "X", "是", "否", "OK", "ok", "NO", "确", "购", "录", "新", "载", "元", "闭", "！", "?", "+", "→")]
        extras += [(name, .96, .6) for name in ("·", "—", "然", "G", "MJ", "7", "a1")]
        for rows in (TITLE_FRAME_A, TITLE_FRAME_B):
            for extra in extras:
                more = ((*extra, 60, 30, .99),) if extra else ()
                old, box = decision(title(rows, *more), False)
                mine = scene(*(row[:3] for row in (*rows, *more)))
                with self.subTest(extra=extra):
                    self.assertEqual(mine, "upkeep" if extra[:1] == ("服务器维护中",) else "title" if old == "点击" else next(iter(SAME[old])))

    def test_launcher_page(self):
        from src.kibo import game_launcher as g
        from tests import test_startup_gates as gates
        # 「更新」和「手动」都是不点、交给用户。同屏有两种字时，新的先报付费和登录
        blocked = {"login", "paid", "update"}
        want = {"启动": {"launcher"}, "更新": blocked, "手动": blocked | {"popup"}, "等待": {"loading"}}
        pages = [gates.launcher(), gates.launcher(rows=gates.LAUNCHER_PAGE[:-1])]
        pages += [gates.launcher((word, .55, .55, 120, 30, .99)) for word in
                  ("发现新版本", "立即更新", "下载中", "确认", "登录", "购买", "未知指令", "同意")]
        for boxes in pages:
            names = g.launcher_labels(boxes, gates.LAUNCHER_FRAME)
            with self.subTest(names=names):
                self.assertIn(scene(*names, window="launcher"), want[g.launcher_decision(names)])
        for names in (["启动游戏", "更新说明", "任务已更新"], ["启动游戏", "检查更新"], ["检查中"], ["检查中", "启动游戏"], ["启动游戏", "需", "要更", "新"],
                      ["启动游戏", "6", "元"], ["启动游戏", "登", "录"], ["启动游戏", "我已阅读", "同意"]):
            with self.subTest(names=names):
                self.assertIn(scene(*names, window="launcher"), want[g.launcher_decision(names)])


class SameAsTheMapCheckTests(unittest.TestCase):
    """mesh_station 的判断是「能不能接着点」，这里只判断「在哪一屏」。它放行的，这里要认成同一屏；它拒绝的，这里不能说是可以操作的大世界。"""

    def boxes(self, *rows):
        return [NS(name=name, x=x, y=y, width=14, height=6) for name, x, y in rows]

    def mine(self, boxes, w=800, h=450, **facts):
        return p.recognise(p.Look(p.read(boxes, w, h), **facts)).scene

    def test_opened_menus(self):
        from src.kibo import mesh_station as m
        from src.kibo.patrol_mesh.apc_flight import Hold
        frame = np.zeros((450, 800, 3), np.uint8)
        good_map, good_card, corner = ("冒险地图", 12, 10), ("切换星结卡", 12, 10), ("世界地图", 720, 409)
        cases = [("open_map", [good_map]), ("open_map", [corner]), ("open_cards", [good_card])]
        for intent, good in (("open_map", good_map), ("open_cards", good_card)):
            cases += [(intent, rows) for rows in ([], [("设置", 12, 10)], [good_map, good_card], [good, ("骑乘轮盘", 12, 10)], [good, ("支付", 12, 10)],
                                                  [good, ("网络异常", 12, 10)])]
            cases += [(intent, [(text, 12, 10)]) for word in ("无法", "禁止", "不能", "失败", "未开放", "教程") for text in (word + good[0], good[0] + word)]
        cases.append(("open_map", [good_map, ("传送", 695, 412)]))
        for intent, rows in cases:
            boxes = self.boxes(*rows)
            try:
                m.check_opened(intent, frame, boxes)
                passed = True
            except Hold:
                passed = False
            with self.subTest(intent=intent, rows=rows):
                self.assertEqual(self.mine(boxes) == {"open_map": "map", "open_cards": "capture"}[intent], passed)

    def test_words_that_stop_a_teleport_never_look_like_a_free_world(self):
        for word in ("需要更新", "资源下载", "本地资 源需 要更 新", "修复中", "发现新版本", "确认购买", "切换星结卡", "退出游戏", "世界地图", "取消", "冒险地图"):
            with self.subTest(word=word):
                got = p.recognise(look("开启骑乘轮盘", "星结奇波", word, minimap=True, mounted=False)).scene
                self.assertNotIn(got, s.WORLD)

    def test_the_teleport_button_is_blocked_by_the_same_words(self):
        # 站名、费用、解锁这些由 mesh_station.free_panel 核对；这里保证「传送」那条边看到同样的词也不发
        blocked = s.EDGES["teleport>loading/传送"][1].unless
        for word in ("付费", "未解锁", "复活", "确认消费", "战斗中", "消耗"):
            self.assertTrue(any(bad in word for bad in blocked), word)


if __name__ == "__main__":
    unittest.main()
