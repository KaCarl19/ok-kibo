"""像新用户那样打开一次打好的软件：用它自带的 Python，不出窗口，每一页都翻一遍。发布流程里不过就不公开。

    python tools/try_package.py 装好或者解开的文件夹 v1.1.0

看六样：src 里每个模块都导得进来；用到的包都是软件自己带的；随软件带的数据包展得开；主窗口和新界面建得起来；简易、进阶两种模式每一页都翻到，
没有报错；版本号对。跑的时候电脑上别的 Python 一律看不见（PATH 只留系统自带的，PYTHON 开头的全清掉），少带了东西才验得出来。

不碰游戏：不启动定位、不接后台桌面、不抢停止键。想起别的程序、连网、写注册表、往这个文件夹外面写文件的，一律拦下来。
只会在这个文件夹里留下 configs、logs、user_data，和头一次打开软件一样，所以别拿正在用的那份来试。
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import traceback

NOT_NOW = "试开时不做"
KEEP = {"SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "USERPROFILE", "USERNAME", "COMPUTERNAME", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE",
        "PROGRAMDATA", "PROGRAMFILES", "HOMEDRIVE", "HOMEPATH", "COMSPEC", "PATHEXT"}
STOP = {"subprocess.Popen", "os.startfile", "os.startfile/2", "os.system", "os.exec", "os.spawn", "socket.connect", "socket.getaddrinfo",
        "winreg.SetValue", "winreg.CreateKey", "winreg.DeleteKey", "winreg.DeleteValue"}
PACKAGES = ("ok", "pyappify", "numpy", "cv2", "openvino", "onnxocr", "shapely", "PySide6", "win32api", "psutil", "mcp", "requests", "PIL", "pynput", "opencc")
MIN_MODULES = 150               # 现在有两百多个；少得离谱就是没装全
# 单独起成一个进程的几份脚本：它们不经过 main.py，自己找不到软件的文件夹就起不来。截图助手真的走到框架那一层，别的只看开头导不导得进来
ALONE = {"src/kibo/child_session/agent.py": "--help", "src/kibo/camera_agent.py": None, "src/kibo/helpers_alive.py": None, "src/kibo/channel/server_mcp.py": None}


# ---- 外面这一半：找到那份 Python，给它一个干净的环境 ----

def clean(env, scratch):
    """新电脑上的环境：没有别的 Python，用户文件夹和临时文件夹也换成空的。"""
    kept = {k: v for k, v in env.items() if k.upper() in KEEP}
    root = env.get("SYSTEMROOT") or env.get("SystemRoot") or r"C:\Windows"
    kept.update({name: str(Path(scratch, name)) for name in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP")},
                PATH=rf"{root}\System32;{root}", QT_QPA_PLATFORM="offscreen", QT_QPA_FONTDIR=rf"{root}\Fonts")
    return kept


def app_folder(folder):
    found = [p.parent.parent for p in Path(folder).glob("data/apps/*/python/python.exe")]
    if len(found) != 1:
        raise SystemExit(f"{folder} 里应该正好有一份软件，找到 {len(found)} 份")
    return found[0]


def problems(report, version):
    """报告里哪些不对，一条一句。空的就是都好。"""
    if "crash" in report:
        return ["半路停了：" + report["crash"][-3000:]]
    bad = [f"导入不了 {name}：{why}" for name, why in report["failed"].items()]
    if report["modules"] < MIN_MODULES:
        bad.append(f"src 里只找到 {report['modules']} 个模块")
    bad += [f"{name} 用的是软件外面的：{path}" for name, path in report["outside"].items()]
    if report["data"] != "fits":
        bad.append(f"数据包没展开：{report['data']} {report['data_why']}")
    if report["version"] != version or version not in report["title"]:
        bad.append(f"版本号应该是 {version}，软件里写着 {report['version']}，标题是「{report['title']}」")
    if report["app_json"] != version:
        bad.append(f"app.json 里的版本是 {report['app_json']}")
    bad += [f"{mode}没有翻到页" for mode in ("simple", "advanced") if not report["pages"].get(mode)]
    return bad + [f"报错：{line}" for line in report["errors"]]


def alone(app, env, scratch):
    """后台桌面的助手这些，照真用的时候那样单独起一次。起不来的一条一句。当前文件夹故意不在软件里，借不到光。"""
    bad = []
    for name, word in ALONE.items():
        script = str(app / "working" / name)
        code = ["-c", f"import runpy; runpy.run_path({script!r}, run_name='only_loaded')"] if word is None else [script, word]
        done = subprocess.run([app / "python/python.exe", "-X", "utf8", "-B", *code], cwd=scratch, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120, creationflags=0x08000000)
        if done.returncode:
            bad.append(f"单独起不来 {name}：" + done.stdout.decode("utf-8", "replace")[-1500:])
    return bad


def outside(folder, version, seconds=600):
    app = app_folder(folder)
    with tempfile.TemporaryDirectory(prefix="ok-kibo-try-", ignore_cleanup_errors=True) as scratch:
        env, out = clean(os.environ, scratch), Path(scratch, "report.json")
        for name in ("LOCALAPPDATA", "APPDATA", "TEMP", "TMP"):
            Path(env[name]).mkdir(exist_ok=True)
        env.update({name: os.environ[name] for name in ("KIBO_TRY_SECONDS",) if name in os.environ})
        flags = 0x08000000 | (0x40 if os.environ.get("KIBO_TRY_IDLE") else 0)
        done = subprocess.run([app / "python/python.exe", "-X", "utf8", "-B", Path(__file__).resolve(), "--inside", out], cwd=app / "working", env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=seconds, creationflags=flags)
        text = done.stdout.decode("utf-8", "replace")
        if not out.is_file():
            print(text[-6000:])
            return [f"没跑完就停了，退出码 {done.returncode}"], {}
        report = json.loads(out.read_text("utf-8"))
        if shot := os.environ.get("KIBO_TRY_SHOTS"):
            for picture in Path(scratch).glob("*.png"):
                Path(shot).mkdir(parents=True, exist_ok=True)
                picture.replace(Path(shot, picture.name))
        lost = alone(app, env, scratch)
    return problems(report, version) + lost, report


# ---- 里面这一半：由软件自带的 Python 跑 ----

class Watch(logging.Handler):
    """记下试开时冒出来的错。因为我们拦着才出的不算。"""

    def __init__(self):
        super().__init__(logging.ERROR)
        self.lines = []

    def note(self, text):
        if NOT_NOW not in text and len(self.lines) < 40:
            self.lines.append(text[-1500:])

    def emit(self, record):
        self.note(self.format(record))

    def hook(self, kind, error, trace, *_):
        self.note("".join(traceback.format_exception(kind, error, trace)))


def fence(root, scratch):
    """外面的事一件都不做。"""
    inside = tuple(os.path.normcase(os.path.abspath(p)) + os.sep for p in (root, scratch))

    def guard(event, args):
        if event in STOP:
            raise PermissionError(f"{NOT_NOW}：{event}")
        if event == "open" and isinstance(args[0], (str, bytes)):
            path, mode, flags = args
            if any(c in (mode or "") for c in "wax+") or (flags or 0) & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
                full = os.path.normcase(os.path.abspath(os.fsdecode(path)))
                if not full.startswith(inside) and not full.endswith("nul"):
                    raise PermissionError(f"{NOT_NOW}：写 {full}")
    sys.addaudithook(guard)

    import ctypes
    ctypes.windll.user32.RegisterHotKey = lambda *_: 1               # 停止键可能正被用着的那份软件拿着，不去抢


def import_all(name, failed):
    """导入一个包和它下面所有的模块，返回一共几个。"""
    import importlib
    import pkgutil
    try:
        package = importlib.import_module(name)
    except BaseException as error:                                   # SystemExit 也算没导进来
        failed[name] = f"{type(error).__name__}: {error}"
        return 1
    return 1 + sum(import_all(f"{name}.{item.name}", failed) for item in pkgutil.iter_modules(getattr(package, "__path__", [])))


def spin(app, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(.01)


def walk(app, window, shots):
    """两种模式每一页都翻到。返回 {模式: [翻过的页]}。"""
    shell, seen = window._kibo_shell, {}
    for mode in ("simple", "advanced"):
        window._kibo_mode.choose(mode)
        spin(app, .5)
        for key, page in list(shell.bench.pages.items()):
            if mode not in page.modes:
                continue
            shell.go(key)
            spin(app, .4)
            if shell.bench.current != key or not shell.bench.shells:
                raise RuntimeError(f"翻不到 {key}")
            seen.setdefault(mode, []).append(key)
            window.grab().save(str(Path(shots, f"{mode}-{key}.png")))
    for page in list(window._pages.values()):                       # 框架自己的页，和还留着的旧页面
        window.switch_to(page)
        spin(app, .2)
        seen.setdefault("framework", []).append(type(page).__name__)
    return seen


def inside(out):
    try:
        report = open_up(Path(out))
    except BaseException:
        report = {"crash": traceback.format_exc()}
    Path(out).write_text(json.dumps(report, ensure_ascii=False, indent=1), "utf-8")
    sys.stdout.flush()
    import ctypes
    kernel = ctypes.WinDLL("kernel32")
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    kernel.TerminateProcess(ctypes.c_void_p(kernel.GetCurrentProcess()), 0)     # 直接结束：正常退出会去收拾后台桌面，还要等后台的线


def open_up(out):
    import faulthandler
    faulthandler.dump_traceback_later(int(os.environ.get("KIBO_TRY_SECONDS", "480")), exit=True)      # 卡住了就写出卡在哪，再退
    working = Path.cwd()
    watch = Watch()
    sys.path[0] = str(working)                                       # 和直接运行 main.py 一样；不能留着 tools，也不能碰到打包机上的源码
    sys.argv = [str(working / "main.py")]
    sys.excepthook = threading.excepthook = sys.unraisablehook = lambda *a: watch.hook(*(a if len(a) == 3 else (a[0].exc_type, a[0].exc_value, a[0].exc_traceback)))
    fence(working.parents[3], out.parent)
    failed = {}
    modules = import_all("src", failed) + import_all("main", failed)
    where = {}
    for name in PACKAGES:
        if import_one(name, failed):
            where[name] = str(getattr(sys.modules[name], "__file__", "") or "")
    home = os.path.normcase(str(working.parent)) + os.sep
    from src.kibo import data_pack
    data_pack.prepare()

    import ok
    import pyappify
    import src.config as settings
    pyappify.get_version_list = lambda *a, **k: []                   # 找新版本要连网
    config = dict(settings.config)
    config.pop("child_session", None)                                # 关软件时会顺手关掉后台桌面，不能让它看见
    runtime = ok.OK(config)
    runtime.start_runtime = lambda: True                             # 找游戏、连截图都从这里开始
    runtime.device_manager.refresh = runtime.device_manager.close = lambda *a, **k: None
    logging.getLogger().addHandler(watch)
    for name in list(logging.root.manager.loggerDict):
        logger = logging.getLogger(name)
        if not logger.propagate:
            logger.addHandler(watch)
    front, qt = runtime.app, runtime.app.app
    front._create_main_window()
    window = front.main_window
    window.show()                                                    # 离屏：画得出来，看不见
    spin(qt, 6)                                                      # 有几样是窗口出来四秒以后才做的
    if getattr(window, "_kibo_shell", None) is None:
        watch.note("新界面没装上，退回了旧界面")
        pages = {}
    else:
        pages = walk(qt, window, out.parent)
    text = str(runtime.task_executor.ocr_lib().ocr(picture()))
    if "12345" not in text:
        watch.note(f"识字引擎读不出字：{text[:200]}")
    state = data_pack.state()
    return {
        "modules": modules, "failed": failed,
        "outside": {name: path for name, path in where.items() if not os.path.normcase(path).startswith(home)},
        "data": state.kind, "data_why": str(data_pack.why()), "version": settings.version, "title": window.windowTitle(),
        "app_json": json.loads((working.parent / "app.json").read_text("utf-8")).get("current_version"),
        "pages": pages, "errors": watch.lines}


def import_one(name, failed):
    import importlib
    try:
        importlib.import_module(name)
        return True
    except BaseException as error:
        failed[name] = f"{type(error).__name__}: {error}"
        return False


def picture():
    import cv2
    import numpy as np
    image = np.full((120, 600, 3), 255, np.uint8)
    cv2.putText(image, "HELLO 12345", (20, 80), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
    return image


def main(argv):
    if argv[:1] == ["--inside"]:
        return inside(argv[1])
    sys.stdout.reconfigure(encoding="utf-8")
    folder, version = argv
    began = time.monotonic()
    bad, report = outside(folder, version)
    pages = {mode: len(keys) for mode, keys in report.get("pages", {}).items()}
    print(f"{folder}：{report.get('modules')} 个模块，翻过的页 {pages}，{time.monotonic() - began:.0f} 秒")
    for line in bad:
        print("  不对：", line)
    if not bad:
        print("  都好")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
