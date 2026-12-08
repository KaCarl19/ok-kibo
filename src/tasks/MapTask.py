import subprocess
import sys
import time
from pathlib import Path

from ok import BaseTask

from src.kibo.window import bring_to_front, find_window

APMAP_DIR = Path(__file__).resolve().parents[2] / "apmap"
MAP_TITLE = "蓝原更好的地图 · APbetterMap"
STARTUP_WAIT = 30  # 秒：首次启动要加载地图图块


def _pythonw() -> str:
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")
    return str(windowed if windowed.exists() else exe)


class MapTask(BaseTask):
    """打开大地图（原 APbetterMap）。只读截屏，不模拟任何键鼠。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "打开大地图（只读）"
        self.description = "实时定位、点位、扫图、特殊奇波提醒、悬浮小地图、手机同步。只截屏读取，不操作游戏。已打开时切到前台。"

    def run(self):
        hwnd = find_window(MAP_TITLE)
        if hwnd is None:
            # 按窗口标题判断，venv 的 pythonw 会再起一个子进程，进程句柄不可靠。
            subprocess.Popen([_pythonw(), str(APMAP_DIR / "app.py")], cwd=str(APMAP_DIR))
            self.log_info("正在启动大地图…")
            deadline = time.time() + STARTUP_WAIT
            while hwnd is None and time.time() < deadline:
                self.sleep(0.5)
                hwnd = find_window(MAP_TITLE)
            if hwnd is None:
                self.log_info("大地图 30 秒内没有出现窗口，请看 apmap/logs 里的日志", notify=True)
                return
            # 地图启动时会把焦点还给游戏，稍等它完成后再切前台。
            self.sleep(1.5)
        if bring_to_front(hwnd):
            self.log_info("大地图已切到前台")
        else:
            self.log_info("大地图已打开，但 Windows 没允许切到前台，请用 Alt+Tab 切换", notify=True)
