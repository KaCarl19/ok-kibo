"""小窗测试的公用部分：真的主窗口和页面，假的运行时、地图服务和点位。全部离屏，不弹窗口，不连游戏。

源码先拷一份到临时目录再导入，configs、user_data、日志都落在那里，碰不到主人的设置和记录。
两块虚拟屏幕要在 QApplication 建好之前定，所以这些测试要自己一个进程：一个文件一个文件跑时就在本进程里；
和别的测试一起跑（CI 跑整套）时另开一个进程，见 own_process。

直接运行这个文件等于「打开一次软件」，test_floating_restore.py 用它模拟关掉再开。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import MagicMock, patch

REPO = Path(__file__).resolve().parents[1]
# apmap 里的个人数据一律不拷。maps 有一百多兆，这里用不到底图。
SKIP = ("__pycache__", "*.pyc", "data", "logs", "samples", "maps", "config.json", "docs", "installer", "tests", "tools", "dist")
# 两块虚拟屏：2560×1440 主屏，右边一块 1920×1080 副屏。KIBO_SCREENS 可以换成别的组合
SCREENS = [["主屏", 0, 0, 2560, 1440, 1], ["副屏", 2560, 100, 1920, 1080, 1]]

HOME = ["src.ui.HomeTab", "HomeTab"]
MAP = ["src.ui.MapTab", "MapTab"]
DAILY = ["src.ui.PatrolFeatureTabs", "DailyPatrolTab"]
CYCLE = ["src.ui.PatrolFeatureTabs", "HabitatCycleTab"]
EGGS = ["src.ui.PatrolFeatureTabs", "EggsTab"]
ROUTES = ["src.ui.PatrolFeatureTabs", "RoutePlanTab"]
GATHER = ["src.ui.PatrolFeatureTabs", "GatherTab"]
AGENT = ["src.ui.AgentPanel", "AgentPanel"]
APPS = ["src.ui.ChildAppsTab", "ChildAppsTab"]
ALL = [HOME, MAP, DAILY, CYCLE, EGGS, ROUTES, AGENT, APPS]


# ---- 自己一个进程 ---------------------------------------------------------------

def _fresh() -> bool:
    """这个进程里还没建过 QApplication，也没导入过仓库里的 src。"""
    widgets = sys.modules.get("PySide6.QtWidgets")
    return "src" not in sys.modules and (widgets is None or widgets.QApplication.instance() is None)


OWN = _fresh()
os.environ.setdefault("KIBO_NO_GUARDIAN", "1")                         # 挂机单子：不存盘、不起看着软件的小程序、不登记开机


def own_process(name: str):
    """每个小窗测试文件都写 load_tests = env.own_process(__name__)。进程已经被别的测试用过，就另开一个跑这个文件。"""
    module = "tests." + name.rpartition(".")[2]

    def load_tests(_loader, tests, _pattern):
        if OWN:
            return tests

        class Elsewhere(unittest.TestCase):
            def test_in_its_own_process(self):
                done = subprocess.run([sys.executable, "-m", "unittest", module], cwd=REPO, capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", env=dict(os.environ, PYTHONUTF8="1"),
                                      creationflags=0x08000000)
                self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        Elsewhere.__qualname__ = module
        return unittest.TestSuite([Elsewhere("test_in_its_own_process")])
    return load_tests


_open = []


def _sandbox() -> Path:
    """临时工作目录：源码副本（留着反复用，见 _sandbox.py），加上空的 configs 和 user_data。KIBO_SANDBOX 指向现成的一份时直接用它。"""
    if ready := os.environ.get("KIBO_SANDBOX"):
        box = Path(ready)
    else:
        from tests._sandbox import take
        plain = shutil.ignore_patterns("__pycache__", "*.pyc", "game_data")          # 随软件带的数据包不拷：碰到一次就要展开十几秒。要有资料的测试自己摆
        box = take(REPO, {**dict.fromkeys(("src", "assets", "icons", "i18n"), plain), "apmap": shutil.ignore_patterns(*SKIP)}, Path(tempfile.gettempdir()))
        (box / "configs").mkdir()
        (box / "user_data").mkdir()
        # 新手引导当作看过，不然窗口一激活它就弹出来挡住要测的页面。
        (box / "user_data" / "guide_seen").write_text("tips-2026-12", "utf-8")
    os.chdir(box)
    rows = json.loads(os.environ.get("KIBO_SCREENS") or json.dumps(SCREENS))
    screens = [dict(name=n, x=x, y=y, width=w, height=h, logicalDpi=96, logicalBaseDpi=96, dpr=ratio) for n, x, y, w, h, ratio in rows]
    layout = Path(f"screens-{os.getpid()}.json")                       # 几个进程可能共用这个目录，各写各的
    layout.write_text(json.dumps({"synchronousWindowSystemEvents": True, "windowFrameMargins": False, "screens": screens}), "utf-8")
    _open.append(layout.open())                                        # 开着不关。借用别人那份的进程手里没有锁，靠它挡住来清的
    os.environ["QT_QPA_PLATFORM"] = f"offscreen:configfile={layout}"
    os.environ["PYAPPIFY_PYTHON_TEST"] = "1"       # 「关于」页不用一层层往上找 git 仓库，每个窗口省一秒
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(box))
    logging.disable(logging.WARNING)
    return box


BOX = _sandbox() if OWN else None


# ---- 假运行时 -------------------------------------------------------------------

class FakeController:
    def __init__(self):
        self.starting, self.started, self.pending = False, [], []

    def start(self, task=None, *_args, **_kwargs):
        self.started.append(task)
        return True

    def cancel_start(self):
        self.starting = False

    def cancel_task(self, task):
        self.pending.remove(task)

    def is_task_pending(self, task):
        return task in self.pending


class FakeCapture:
    def connected(self):
        return True

    def get_frame(self, busy_wait=0):
        import numpy as np
        return np.zeros((720, 1280, 3), np.uint8)


class FakeDevices:
    """只回答界面会问的问题。capture 是现在用的截图方式。"""

    def __init__(self, capture="ChildSession"):
        self.capture = capture
        self.child_session_config = None          # 真的子会话页一放进主窗口就会去连后台桌面，这里不要它
        self.windows_capture_config = {"capture_method": ["WGC", "BitBlt_RenderFull", "BitBlt"]}
        self.capture_method = FakeCapture()
        self.interaction = NS(on_run=lambda: None, on_destroy=lambda: None, should_capture=lambda: True)
        self.config, self.executor, self.in_child_session = {}, None, False
        self.hwnd_window = NS(exists=True, width=1920, height=1080, hwnd=0, x=0, y=0)

    def get_preferred_device(self):
        return {"device": "windows", "connected": True, "nick": "蓝色星原：旅谣", "resolution": "1920x1080"}

    def get_preferred_capture(self):
        return self.capture

    def get_preferred_interaction(self):
        return self.capture if self.capture == "ChildSession" else "Pynput"

    def available_capture_methods(self, _device=None):
        return ["WGC", "BitBlt_RenderFull", "BitBlt", "ChildSession"]

    def available_interaction_methods(self, _device=None):
        return ["Pynput"]

    def uses_child_session(self):
        return self.capture == "ChildSession"

    def child_session_client(self):
        return NS(try_call=lambda *_a, **_k: None, agent_info=lambda: None)

    def close(self):
        pass


class FakeExecutor:
    def __init__(self, global_config, tasks=()):
        from ok.util.GlobalConfig import basic_options
        self.global_config = global_config
        self.basic_options = global_config.get_config(basic_options)
        self.onetime_tasks, self.trigger_tasks, self.onetime_task_queue = list(tasks), [], []
        self.current_task = self.exclusive_owner = self.device_manager = None
        self.paused = self.destroyed = False
        self.exit_event = threading.Event()

    def get_all_tasks(self):
        return self.onetime_tasks + self.trigger_tasks

    def get_task_by_class_name(self, name):
        return next((t for t in self.onetime_tasks if type(t).__name__ == name), None)

    def get_task_by_class(self, cls):
        return next((t for t in self.onetime_tasks if isinstance(t, cls)), None)

    def connected(self):
        return True

    def can_capture(self):
        return True

    def active_trigger_task_count(self):
        return 0

    def request_destroy(self):
        self.destroyed = True

    def release_exclusive(self, _owner):
        self.exclusive_owner = None

    def ocr_lib(self, *_a):
        return None

    def pause(self, *_a):
        self.paused = True

    def stop_current_task(self):
        pass


class Inline:
    """主窗口用 handler.post 过一会儿存自己的位置，这里直接丢掉。"""

    def post(self, _call, *_a, **_k):
        pass

    def stop(self):
        pass


def _no_side_effects() -> None:
    """会影响这台电脑的一律换成空操作：全局热键、桌面快捷方式、关启动器、退出看门狗、抢前台、推送、看这台电脑上的游戏是哪一版、接没接手柄。"""
    from ok.ui.qt import MainWindow as module
    from ok.ui.qt.shell import run_bar
    from ok.util import process, shortcut
    import ok.notification as notification
    from src.kibo import game_launcher, pads
    module.request_pyappify_shutdown = lambda: None
    module.create_app_shortcut = shortcut.create_app_shortcut = lambda *_a: None
    process.start_exit_watchdog = lambda *_a, **_k: None
    module.MainWindow.bring_to_front = lambda self: None
    from src.ui import hotkeys
    hotkeys.user32 = lambda: NS(RegisterHotKey=lambda *_a: 1, UnregisterHotKey=lambda *_a: 1, PeekMessageW=lambda *_a: 0)
    hotkeys._book = hotkeys.waiting = None                      # 上一条测试选过的键不留
    run_bar.RunBar._rebind_hotkey = staticmethod(lambda _hotkey: None)
    run_bar.RunBar._check_hotkey = lambda self: None
    run_bar.RunBar._release_hotkey = lambda self: self.handler.stop()
    game_launcher.watch_version = lambda *_a: None
    pads.listed, pads.sticks = lambda: [], lambda: {}
    notification.NotificationManager = lambda *_a, **_k: NS(notify_system=lambda *_a: None, submit=lambda *_a: None, stop=lambda: None)


def app():
    from PySide6.QtWidgets import QApplication
    existing = QApplication.instance()
    if existing is not None:
        return existing
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFont, QFontDatabase
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    from src.kibo import secret_store
    secret_store.PREFIX = "ok-kibo-test/"       # 页面一摆出来就去看存没存口令：不读这台电脑上真的那几条
    application = QApplication(["ok-kibo-test"])
    application.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"      # 离屏平台不会自己去找系统字体
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguisym.ttf", "consola.ttf"):
        QFontDatabase.addApplicationFont(str(fonts / name))
    application.setFont(QFont("Microsoft YaHei UI", 9))
    from ok.ui.qt.common.config import Language, cfg
    from ok.ui.qt.events import install_qt_event_dispatcher
    from ok.ui.qt.util.app import install_translator
    install_qt_event_dispatcher()
    cfg.language = Language.CHINESE_SIMPLIFIED                          # 只改内存，不保存
    install_translator(application)
    return application


def pump(seconds: float = 0.0) -> None:
    """让界面转一会儿，顺便真的删掉该删的控件。"""
    from PySide6.QtCore import QCoreApplication, QEvent
    application, end = app(), time.monotonic() + seconds
    while True:
        application.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if time.monotonic() >= end:
            return
        time.sleep(0.005)


def make_task(name, title=None, **config):
    """类名对得上就能被页面找到的假任务。"""
    fields = dict(name=title or name, description="", enabled=False, paused=False, running=False, info={}, config=dict(config),
                  visible=True, first_run_alert=None, support_schedule_task=False, group_name=None, group_icon=None, icon=None,
                  start_time=0, instructions=None, supported_languages=[], default_config={}, config_description={}, config_type={},
                  trigger_interval=0)
    task = type(name, (NS,), {"__hash__": object.__hash__, "__eq__": object.__eq__})(**fields)
    task.enable = lambda: setattr(task, "enabled", True)
    task.disable = lambda: setattr(task, "enabled", False)
    task.unpause = lambda: setattr(task, "paused", False)
    return task


def runtime(tasks=(), capture="ChildSession"):
    from ok import og
    import src.config  # noqa: F401  和 main.py 一样，导入时给框架打上项目的补丁
    from ok.util.GlobalConfig import GlobalConfig
    from ok.util.handler import ExitEvent
    application = app()
    _no_side_effects()
    exit_event = ExitEvent()
    config = og.global_config = GlobalConfig([])
    devices, executor = FakeDevices(capture), FakeExecutor(config, tasks)
    executor.exit_event, executor.device_manager, devices.executor = exit_event, devices, executor
    fake = NS(tr=lambda text: text, app=application, start_controller=FakeController(), exit_event=exit_event, quit=lambda: None,
              overlay_state=lambda: {"boxes": False}, set_overlay_setting=lambda *_a: None)
    og.app, og.executor, og.device_manager = fake, executor, devices
    og.task_manager = NS(has_custom=False, imported_scripts={}, task_map={}, task_errors={}, task_folder=str(Path.cwd() / "ok_tasks"))
    og.ok = NS(exit_event=exit_event, args={}, start_runtime=lambda: None, take_deferred_mcp_start=lambda: False, _mcp_server=None)
    og.exit_event, og.my_app = exit_event, None
    return NS(app=fake, executor=executor, devices=devices, global_config=config, exit_event=exit_event, handler=Inline())


def main_window(env, tabs=(), title="ok-kibo", size=(1200, 800)):
    """真的 MainWindow。shown=True 跳过第一次显示时的联网、快捷方式和抢前台。"""
    from PySide6.QtGui import QIcon
    from ok import og
    from ok.ui.qt.MainWindow import MainWindow
    from ok.ui.qt.common.config import cfg
    from ok.ui.qt.kit.theme import Theme, theme
    cfg.theme_mode, cfg.backdrop = "dark", "none"
    theme.set_backdrop("none")
    theme.set_theme(Theme.DARK)
    og.config = config = {"custom_tabs": [list(tab) for tab in tabs], "version": "1.0.0", "gui_title": title, "links": {},
                          "windows": {"exe": ["x.exe"]}, "gui_icon": "icons/icon.png", "kibo_start_page": True}
    ok_config = {"window_width": 0, "window_height": 0, "window_x": 0, "window_y": 0, "window_maximized": False, "navigation_expanded": True}
    icon = QIcon(str(Path.cwd() / "icons" / "icon.png"))
    window = MainWindow(env.app, config, ok_config, icon, title, "1.0.0", debug=False, exit_event=env.exit_event,
                        global_config=env.global_config, executor=env.executor, handler=env.handler)
    window.setWindowIcon(icon)
    og.main_window = window
    window.shown = True
    window.setMinimumSize(600, 450)
    window.setGeometry(200, 160, *size)
    window.show()
    pump(0.05)          # 让 ok_patches 排在下一拍的那几样装好
    pump(0.02)          # 再转一圈，新装上的控件排好位置
    return window


def reopened() -> None:
    """当作把软件关掉又打开了一次：界面设置重新从文件读。"""
    from src.ui import mode
    mode._prefs = None


def close(window) -> None:
    """走框架自己的 dispose，再删窗口。"""
    from shiboken6 import isValid
    if isValid(window):
        window.dispose()
        window.hide()
        window.deleteLater()
        pump()


# ---- 模拟鼠标 -------------------------------------------------------------------
# 名字避开 click、drag、mouse：安全边界测试按名字找键鼠调用，这里发的只是给自己窗口的 Qt 事件。

def pointer(widget, kind, local=None, glob=None, button=None):
    """事件交给顶层窗口的 QWindow，由 Qt 自己找落在哪个控件上、按下后跟着谁，和真鼠标走同一条路。"""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication
    top, none = widget.window(), Qt.MouseButton.NoButton
    glob = widget.mapToGlobal(local) if glob is None else glob
    button = button or Qt.MouseButton.LeftButton
    pos = QPointF(top.mapFromGlobal(glob))
    event = QMouseEvent(kind, pos, pos, QPointF(glob), none if kind == QEvent.Type.MouseMove else button,
                        none if kind == QEvent.Type.MouseButtonRelease else button, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(top.windowHandle(), event)


def pull(widget, start, path, release=True):
    """在 widget 的 start 处按下，沿全局坐标 path 拖过去，最后松开。"""
    from PySide6.QtCore import QEvent
    pointer(widget, QEvent.Type.MouseButtonPress, local=start)
    for point in path:
        pointer(widget, QEvent.Type.MouseMove, glob=point)
    if release:
        pointer(widget, QEvent.Type.MouseButtonRelease, glob=path[-1])


BEGIN, MOVING, SIZING, END = 0x0231, 0x0216, 0x0214, 0x0232


def tell(frame, code):
    """按住小窗标题拖的时候，是 Windows 自己在拖，只给窗口发消息，Qt 收不到鼠标松开。"""
    import ctypes
    from ctypes import wintypes
    from shiboken6 import VoidPtr
    message = wintypes.MSG()
    message.message = code
    frame.nativeEvent(b"windows_generic_MSG", VoidPtr(ctypes.addressof(message), ctypes.sizeof(message)))


def system_move(frame, points, release=True):
    """按住标题，鼠标依次到这几处。release 是松手，不松的自己再发 END。"""
    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QCursor
    tell(frame, BEGIN)
    for point in points:
        QCursor.setPos(point)
        frame.setGeometry(QRect(point - QPoint(120, 20), frame.size()))
        tell(frame, MOVING)
    if release:
        tell(frame, END)
        pump(0.02)


def push(button):
    """和人点一下一样，按不动的没有反应。不写成 .click()：查安全边界的那份（test_security_boundary）会当成往游戏里按键。"""
    if button.isEnabled():
        if button.isCheckable():
            button.toggle()
        button.clicked.emit()


def press(widget):
    from PySide6.QtCore import QEvent
    at = widget.rect().center()
    pointer(widget, QEvent.Type.MouseButtonPress, local=at)
    pointer(widget, QEvent.Type.MouseButtonRelease, local=at)


def moves_window(widget) -> bool:
    """真窗口上按住 widget 正中，是不是变成拖窗口。框架处理 WM_NCHITTEST 时问的就是标题栏的 is_drag_area。"""
    bar = widget.window().title_bar
    return bar.is_drag_area(widget.mapTo(bar, widget.rect().center()))


def areas(screens):
    from PySide6.QtCore import QRect
    return [QRect(x, y, w, h) for _name, x, y, w, h, _ratio in screens]


# ---- 用例 -----------------------------------------------------------------------

LAYOUT, PREFS = Path("configs/kibo_layout.json"), Path("configs/kibo_ui.json")
FIRST = Path("configs/window_layout.json")       # 第 1 版的小窗记录，现在只读


MODAL_MS = 3000


def guard_dialogs(case):
    """信号里的异常可能只印在控制台。意外弹了模态框就关掉，收尾时让这一条测试失败。"""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog
    case.unanswered = []
    case.addCleanup(case.assertEqual, [], case.unanswered, "离屏测试没有回答弹窗")
    run = QDialog.exec

    def checked(dialog):
        def reject():
            case.unanswered.append(type(dialog).__name__)
            dialog.reject()

        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(reject)
        timer.start(MODAL_MS)
        try:
            return run(dialog)
        finally:
            timer.stop()

    case.enterContext(patch.object(QDialog, "exec", checked))


class Case(unittest.TestCase):
    """每条一个新主窗口。默认装首页、大地图、AI 接入三页，进阶模式，小窗由 setUp 手动装上。

    old 为真是旧界面，新外壳装不上时退回的就是它；新外壳的用例写 old = False，外壳自己会装好小窗。"""

    tabs = [HOME, MAP, AGENT]
    capture = "ChildSession"
    mode = "advanced"
    old = True
    record = None               # 上次存下的摆法，开之前先写进文件。第 1 版的写进以前那个文件，顺便查接得上
    auto_start = 10 ** 8        # ok_patches 过多少毫秒自己装小窗。默认等不到，只有验证接线的用例改小

    @classmethod
    def setUpClass(cls):
        if not OWN:
            raise unittest.SkipTest("要自己一个进程，请单独跑这个文件")

    def setUp(self):
        app()
        guard_dialogs(self)
        self.enterContext(patch("src.kibo.guard11.current", return_value=("zh-CN", 36930472)))    # 假游戏用核对过的版本
        self.task = make_task("KiboRouteTask", "自动跑图")
        self.ai = make_task("AIControlTask", "AI 操控通道")
        self.stub_pages()
        self.env = runtime([self.task, self.ai], self.capture)
        for path in (LAYOUT, FIRST, PREFS):             # 上一条用例留下的记录和它的备份都不要
            for old in path.parent.glob(f"{path.stem}.*"):
                old.unlink()
        PREFS.write_text(json.dumps({"version": 1, "mode": self.mode, "legacy": self.old}), "utf-8")
        if self.record is not None:
            old = isinstance(self.record, dict) and self.record.get("version") == 1
            (FIRST if old else LAYOUT).write_text(json.dumps(self.record), "utf-8")
        from src.ui import floating, native, ok_patches
        still = patch.object(native, "animated", return_value=False)         # 直接到位，量位置不用等；要看动的那几条自己打开
        still.start()
        self.addCleanup(still.stop)
        from src.kibo import data_pack
        self.enterContext(patch.object(data_pack, "state", return_value=data_pack.State("fits", 7, 7, "")))      # 临时目录里没有游戏数据，外壳看到会一直提醒
        reopened()
        ok_patches.START_PAGES_MS = self.auto_start
        self.f = floating
        self.window = main_window(self.env, self.tabs)
        self.addCleanup(lambda: close(self.window))
        if self.old:
            self.host = floating.install(self.window) if self.auto_start == Case.auto_start else None
        else:
            self.host = getattr(self.window, "_kibo_pages", None)

    def stub_pages(self):
        """地图服务、点位全部换成假的。大地图开定位的入口换成空操作，不会去截屏。"""
        from src.kibo import habitat_patrol, susu
        from src.ui import MapTab, PatrolFeatureTabs
        service = self.service = MagicMock()
        service.maps, service.listeners, service.worker = {}, [], None
        service.loading, service.status, service.special_kibo_at = "", "已定位", 0.0
        service.no_go.return_value = service.kibo_marks.marks.return_value = []
        service.kibo_marks.likely.return_value = []
        service.route_snapshot.return_value = dict(route=[], mountains=[], events=[], target_index=None, progress=None, last_scan_t=0,
                                                   pause_notice=None)
        service.state.return_value = NS(fix=False, region=None, notice=None)
        store = MagicMock()
        store.tracker.enabled, store.tracker.version, store.dirty = True, 0, False
        point = susu.SusuPoint("first", "库库", "kiboHabitat", "500304", None, "xysg", 4196., 4096., None)
        nest = susu.SusuPoint("eggNest.200", "神秘的蛋", "eggNest", "神秘的蛋", None, "xysg", 4090., 4100., None)
        plan = NS(folder=Path.cwd() / "plan", assignments=[habitat_patrol.Assignment(point)], lines={})
        for target, name, value in (
                (MapTab.MapService, "instance", MagicMock(return_value=service)),
                (MapTab.MapService, "running", MagicMock(return_value=None)),
                (MapTab.SweepStore, "shared", MagicMock(return_value=store)),
                (MapTab, "RecordBook", MagicMock()), (MapTab, "LiveWeb", MagicMock()), (MapTab, "MAP_FILE", Path("not-present.json")),
                (MapTab.MapTab, "_ensure_running", lambda _self, **_k: None),
                (PatrolFeatureTabs, "Survey", MagicMock(return_value=plan)),
                (susu, "load", MagicMock(return_value=NS(points=(nest,), categories=())))):
            self.enterContext(patch.object(target, name, value))
        MapTab.MapService.ui_start = None

    # -- 小工具 --
    def page(self, name):
        """按类名找页面。"""
        return next(p for p in self.window._pages.values() if type(p).__name__ == name)

    def item(self, page):
        return self.window.navigation.item(page.objectName())

    def go(self, page):
        self.window.switch_to(page)
        pump(0.02)

    def out(self, page, **kwargs):
        """拿出去，返回那个小窗。"""
        frame = self.host.detach(page, **kwargs)
        pump(0.02)
        self.assertTrue(self.host.is_out(page))
        return frame

    def saved(self):
        """存盘里的每个小窗。"""
        return json.loads(LAYOUT.read_text("utf-8"))["windows"]

    def rebuild(self):
        """换语言：框架清理旧窗口，再建一个新的。顺序和 ok 的 _apply_language 一样。"""
        self.window.dispose()
        old, self.window = self.window, main_window(self.env, self.tabs)
        old.hide()
        old.deleteLater()


def seen_by(widget):
    """返回一个列表，里面陆续记下控件真正收到的显示和隐藏。后装的过滤器先执行，被 _Quiet 挡下的到不了这里，
    和页面自己的 showEvent、hideEvent 看到的一样。直接换掉类方法不行，Shiboken 会缓存旧方法。"""
    from PySide6.QtCore import QEvent, QObject

    class Recorder(QObject):
        def eventFilter(self, _watched, event):
            if event.type() in (QEvent.Type.Show, QEvent.Type.Hide):
                log.append("show" if event.type() == QEvent.Type.Show else "hide")
            return False
    log = []
    widget.installEventFilter(Recorder(widget))
    return log


# ---- 打开一次软件 ---------------------------------------------------------------

def _describe(host) -> dict:
    rows = {}
    for page in host.outside():
        frame = host.frame_of(page)
        rows[type(page).__name__] = dict(rect=list(frame.geometry().getRect()), pinned=frame.pinned, opacity=round(frame.windowOpacity(), 2),
                                         maximized=frame.isMaximized(), normal=list(frame.normalGeometry().getRect()),
                                         screen=frame.screen().name(), visible=page.isVisible())
    return rows


def _boot(mode, path, places="{}") -> None:
    """out：把几页拿出去摆好再退出。back：重新打开，看它们回到哪。结果打印成一行 JSON。"""
    from PySide6.QtCore import QRect
    case = Case()
    case.setUp()
    from src.ui.layout_store import LayoutStore
    host = case.host
    host.store = LayoutStore(path)
    if mode == "out":
        for name, options in json.loads(places).items():
            frame = host.detach(case.page(name))
            if options.get("rect"):
                frame.setGeometry(QRect(*options["rect"]))
            frame.set_pinned(options.get("pinned", False))
            frame.set_opacity(options.get("opacity", 1.0))
            if options.get("maximized"):
                frame.showMaximized()
        pump(0.05)
        rows = _describe(host)
        host.shutdown()
    else:
        host.restore()
        pump(0.05)
        rows = _describe(host)
    print("RESULT " + json.dumps(rows, ensure_ascii=False))
    case.doCleanups()


def boot(mode, path, screens, places=None) -> dict:
    """每次都是全新的进程，等于真的重开软件。共用同一份源码副本，省得每次重拷。"""
    env = dict(os.environ, KIBO_SCREENS=json.dumps(screens), KIBO_SANDBOX=str(BOX), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
    done = subprocess.run([sys.executable, str(Path(__file__)), mode, str(path), json.dumps(places or {})], env=env, cwd=BOX,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, creationflags=0x08000000)
    lines = [line for line in done.stdout.splitlines() if line.startswith("RESULT ")]
    if not lines:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(lines[-1][7:])


if __name__ == "__main__":
    _boot(*sys.argv[1:])
