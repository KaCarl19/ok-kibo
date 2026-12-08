import subprocess
import sys
from pathlib import Path

from ok import BaseTask

APMAP_DIR = Path(__file__).resolve().parents[2] / "apmap"


def _pythonw() -> str:
    exe = Path(sys.executable)
    windowed = exe.with_name("pythonw.exe")
    return str(windowed if windowed.exists() else exe)


class MapTask(BaseTask):
    """打开大地图（原 APbetterMap）。只读截屏，不模拟任何键鼠。"""

    _process: subprocess.Popen | None = None

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "打开大地图（只读）"
        self.description = "实时定位、点位、扫图、特殊奇波提醒、悬浮小地图、手机同步。只截屏读取，不操作游戏。"

    def run(self):
        if MapTask._process is not None and MapTask._process.poll() is None:
            self.log_info("大地图已在运行")
            return
        MapTask._process = subprocess.Popen([_pythonw(), str(APMAP_DIR / "app.py")], cwd=str(APMAP_DIR))
        self.log_info("已启动大地图")
