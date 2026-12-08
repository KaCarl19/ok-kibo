import time
from pathlib import Path

from ok import BaseTask

from src.kibo.apmap_client import DEFAULT_URL, APMapClient
from src.kibo.camera import move_mouse_relative, turn_steps
from src.kibo.records import RecordBook
from src.kibo.route import Route, steer

ROUTE_DIR = Path("user_data") / "routes"


class KiboRouteTask(BaseTask):
    """按路线自动跑图；APbetterMap 提示发现特殊奇波时截图并记录坐标。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "自动跑图记录特殊奇波"
        self.description = "需先启动 APbetterMap 并开启手机同步；按路线跑图，发现异色/闪光奇波时记录位置和截图。"
        self.default_config.update({
            "我已了解键鼠模拟的封号风险": False,
            "路线文件": "",
            "循环次数": 1,
            "发现后": "记录并继续",
            "APbetterMap 地址": DEFAULT_URL,
            "APbetterMap 令牌": "",
            "转向灵敏度(像素/度)": 8.0,
            "前进键": "w",
            "坐骑键": "t",
        })
        self.config_description.update({
            "我已了解键鼠模拟的封号风险": "自动跑图会模拟键盘和鼠标，可能违反游戏条款。只用地图功能不需要勾选。",
            "路线文件": "user_data/routes 下的路线 JSON",
            "APbetterMap 令牌": "APbetterMap 手机同步链接里 ?k= 后面那串",
            "转向灵敏度(像素/度)": "鼠标水平移动多少像素等于视角转 1 度，需在游戏里实测",
        })
        self.config_type.update({
            "路线文件": {"type": "file_selector", "selector_type": "file",
                         "dialog_title": "选择路线", "filter": "路线 (*.json)"},
            "发现后": {"type": "drop_down", "options": ["记录并继续", "记录并停止"]},
        })
        self.book = RecordBook()
        self._holding = False

    # ---- 输入 ----
    def _hold_forward(self, on: bool):
        key = self.config.get("前进键")
        if on and not self._holding:
            self.send_key_down(key)
        elif not on and self._holding:
            self.send_key_up(key)
        self._holding = on

    def _turn(self, deg: float):
        for dx in turn_steps(deg, float(self.config.get("转向灵敏度(像素/度)"))):
            move_mouse_relative(dx)
            time.sleep(0.01)

    # ---- 记录 ----
    def _check_kibo(self, state, route: Route):
        if not state.special_kibo:
            return False
        stamp = time.strftime("%Y%m%d_%H%M%S")
        name = f"kibo_{stamp}"
        self.screenshot(name)
        record = self.book.add(state.region, state.x, state.y, route.name, "apmap_notice",
                               note=state.notice or "", screenshot=name)
        if record:
            self.log_info(f"发现特殊奇波 @ ({state.x:.0f}, {state.y:.0f})，已记录", notify=True)
            return self.config.get("发现后") == "记录并停止"
        return False

    def run(self):
        if not self.config.get("我已了解键鼠模拟的封号风险"):
            self.log_info("自动跑图会模拟键鼠：请先在任务设置里勾选「我已了解键鼠模拟的封号风险」", notify=True)
            return
        route =Route.load(self.config.get("路线文件"))
        from src.kibo.map_service import MapService
        # 优先用 ok 内置「大地图」页的进程内定位；没开时退回独立地图的 /api/state。
        client = MapService.running() or APMapClient(self.config.get("APbetterMap 地址"),
                                                     self.config.get("APbetterMap 令牌"))
        try:
            for lap in range(int(self.config.get("循环次数"))):
                for index, wp in enumerate(route.waypoints):
                    self.info_set("进度", f"第 {lap + 1} 圈 · 点 {index + 1}/{len(route.waypoints)}")
                    if self._go_to(client, route, wp):
                        return
        finally:
            self._hold_forward(False)

    def _go_to(self, client, route, wp) -> bool:
        """走到一个途径点；返回 True 表示需要停止任务。"""
        lost_since = None
        while True:
            state = client.state()
            if self._check_kibo(state, route):
                return True
            if not state.located or state.heading is None or state.region != route.region:
                self._hold_forward(False)
                lost_since = lost_since or time.time()
                if time.time() - lost_since > 15:
                    raise RuntimeError("APbetterMap 超过 15 秒没有定位，停止跑图")
                self.sleep(0.3)
                continue
            lost_since = None
            decision = steer(state.x, state.y, state.heading, wp, state.m_per_px, route.arrive_m)
            if decision.arrived:
                self._hold_forward(False)
                return False
            if abs(decision.turn_deg) > 5:
                self._turn(decision.turn_deg)
            self._hold_forward(decision.forward)
            self.sleep(0.2)
