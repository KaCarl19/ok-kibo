"""离线静态检查项目 Python 源码。既不导入被扫描模块，也不打开玩家数据目录。"""
import ast
import os
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
INPUT_ALLOWED = {
    "src/kibo/camera.py",         # 前台相对鼠标后端
    "src/kibo/camera_agent.py",   # 受限子会话输入助手
    "src/kibo/input_backend.py",  # 预留的跑图输入后端
    "src/tasks/KiboRouteTask.py", # 跑图入口先检查风险勾选
    "src/tasks/AIControlTask.py", # AI 操控入口先检查风险勾选
}
# 本机交接档有两份旧版快照和一个需要外部注入 self 的交互片段，不属于应用或发布模块。
# 只识别这三份档案，不豁免 ai/ 下其他/新增的 Python 代码。
LOCAL_ARCHIVES = {"ai/AIControlTask.bak.py", "ai/AIControlTask.pre_child.py", "ai/bridge/probe.py"}
INPUT_LIBS = {"pydirectinput", "pyautogui", "interception", "pynput", "mouse", "keyboard"}
WIN_INPUT = {"SendInput", "keybd_event", "mouse_event", "SetCursorPos"}
BACKENDS = {"ChildInputClient", "SendInputBackend", "OwnInput", "OwnBackend"}
INPUT_COMMANDS = {"tap", "key_up", "key_down", "click", "drag", "move_relative", "release_all", "card_page", "wake"}
VM = {"ReadProcessMemory", "WriteProcessMemory", "NtReadVirtualMemory", "NtWriteVirtualMemory"}
OK_INPUT = set("""send_key send_key_down send_key_up click click_relative click_box click_box_if_name_match
    right_click middle_click middle_click_relative wait_click_box wait_click_feature wait_click_ocr
    move move_relative scroll scroll_relative swipe swipe_relative mouse_down mouse_up drag""".split())
VM_FLAGS = {"PROCESS_VM_OPERATION": 8, "PROCESS_VM_READ": 16, "PROCESS_VM_WRITE": 32,
            "PROCESS_ALL_ACCESS": 0x1fffff, "PROCESS_QUERY_LIMITED_INFORMATION": 0x1000,
            "PROCESS_QUERY_INFORMATION": 0x400, "SYNCHRONIZE": 0x100000}

# 同名的控件/模拟世界操作，精确到接收者，不能把相应地图模块放进输入白名单。
LOCAL_UI = {
    "apmap/bsm/ui.py": {"c.move", "capture.mouse_down"},      # Tk 图元和 GetAsyncKeyState 只读按键状态
    "apmap/bsm/widgets.py": {"c.move", "self.scroll"},        # Tk 滚动控件
    "apmap/tools/video/demo_record.py": {"self.move"},         # SetWindowPos，移动演示窗口
    "apmap/tests/test_drawing.py": {"win.drag"},                # 测试画布事件
    "apmap/tests/test_ui_smoke.py": {"self.click", "w.drag"},  # Tk 测试驱动
    "src/ui/mascot.py": {"self.move"},                         # Qt 控件坐标
    "tests/test_map_tab_ui.py": {"tab.qr_button.click", "tab.web_button.click",
                                 "copy.click", "dialog.ok_button.click"},
    "tests/test_ui_mascot.py": {"button.click"},
    "tests/test_screen_text.py": {"tests.test_tested_run.TransferTests.click"},        # 假画面的替身，不碰真鼠标
    "tests/test_ui_lag.py": {"window.move"},                   # Qt 窗口挪地方
}


def sources():
    # 从根目录走到新模块，剪掉虚拟环境、工具私有目录、非源码资源和本机输出。
    ignored = {"user_data", "cache", "logs", "screenshots", "dist_review", "models", "__pycache__",
               "build", "dist", "node_modules"}
    for directory, dirs, files in os.walk(ROOT, followlinks=False):
        folder = Path(directory)
        dirs[:] = [d for d in dirs if not d.startswith(".") and d != "__pycache__"
                   and not (folder == ROOT and d in ignored)
                   and not (folder == ROOT / "apmap" and d in {"data", "samples", "logs"})]
        for name in files:
            if name.endswith(".py"):
                yield folder / name


def violations(source, filename):
    tree = ast.parse(source, filename)
    aliases, values, hits = {}, {}, set()
    allowed = filename in INPUT_ALLOWED
    def report(node, reason):
        hits.add((node.lineno, reason))

    def literal(node):
        return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else ""

    def name(node):
        if isinstance(node, ast.Name):
            return aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            return name(node.value) + "." + node.attr
        if isinstance(node, ast.Subscript) and literal(node.slice):
            return name(node.value) + "." + literal(node.slice)
        if isinstance(node, ast.Call):
            fn = name(node.func)
            if fn == "getattr" and len(node.args) > 1:
                return name(node.args[0]) + "." + literal(node.args[1])
            if fn.rsplit(".", 1)[-1] == "bind" and len(node.args) > 1:
                return literal(node.args[1])
            return fn + "()"
        return ""

    def flag(node, seen=frozenset()):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return node.value
        if isinstance(node, (ast.Name, ast.Attribute)):
            key = name(node).split(".")[-1]
            if key in VM_FLAGS:
                return VM_FLAGS[key]
            if key in values and key not in seen:
                return flag(values[key], seen | {key})
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            a, b = flag(node.left, seen), flag(node.right, seen)
            if a is not None and b is not None:
                return a | b
        return None

    def check_import(node, path):
        head = path.split(".")[0]
        tail = path.rsplit(".", 1)[-1]
        if head == "pymem" or tail in VM:
            report(node, "进程内存接口 " + path)
        if not allowed and (head in INPUT_LIBS or tail in WIN_INPUT | BACKENDS or
                            tail == "move_mouse_relative" or head == "ok" and tail in OK_INPUT or
                            path in {"win32api.*", "src.kibo.camera.*", "src.kibo.camera_agent.*"}):
            report(node, "输入接口 " + path)

    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            module = (n.module or "") if isinstance(n, ast.ImportFrom) else ""
            for part in n.names:
                path = ".".join(filter(None, (module, part.name)))
                aliases[part.asname or part.name.split(".")[0]] = (
                    path if module or part.asname else part.name.split(".")[0])
                check_import(n, path)
    task_types = {"BaseTask", "TriggerTask", "MyBaseTask"}
    for n in ast.walk(tree):
        if isinstance(n, ast.ClassDef) and any(name(b).split(".")[-1] in task_types
                                               or name(b).endswith("Task") for b in n.bases):
            task_types.add(n.name)
        if isinstance(n, ast.Assign):
            for target in n.targets:
                if isinstance(target, ast.Name):
                    # 不让后面的同名赋值把先前的 VM 权限覆盖成只读查询。
                    values[target.id] = n.value if target.id not in values else None
                    resolved = name(n.value)
                    if resolved and (resolved.split(".")[-1] in VM | WIN_INPUT | OK_INPUT | {"OpenProcess"}
                                     or resolved.startswith(("ctypes.", "win32api.", "ok."))):
                        aliases[target.id] = resolved

    def walk(node, task=False):
        if isinstance(node, ast.ClassDef):
            task = node.name in task_types
        if isinstance(node, (ast.Attribute, ast.Subscript)) and isinstance(node.ctx, ast.Load):
            tail = name(node).split(".")[-1]
            if tail in VM or not allowed and tail in WIN_INPUT:
                report(node, "受限的系统接口 " + tail)
        if isinstance(node, ast.Call):
            fn = name(node.func)
            tail = fn.split(".")[-1]
            if fn in {"__import__", "importlib.import_module"} and node.args:
                check_import(node, literal(node.args[0]))
            if fn in {"getattr"} or tail == "bind":
                if len(node.args) >= 2:
                    check_import(node, literal(node.args[1]))
            if tail in VM:
                report(node, "进程内存接口 " + fn)
            if tail == "OpenProcess":
                rights = node.args[0] if node.args else next((k.value for k in node.keywords
                        if k.arg in {"dwDesiredAccess", "desiredAccess", "access"}), None)
                mask = flag(rights)
                if mask is None or mask & (0x38 | 0xf2000000):  # 含通用/最大权限
                    report(node, "OpenProcess 含虚拟内存权限或权限不可确认")
            if not allowed:
                fake_client = (filename == "tests/test_camera_agent.py" and
                               ({"project_dir", "conn_file"} <= {k.arg for k in node.keywords} or
                                tail == "OwnInput" and any(k.arg == "backend" for k in node.keywords)))      # 自己造的假后端
                if tail in BACKENDS and not fake_client:
                    report(node, "输入后端 " + fn)
                if tail in {"SendMessage", "SendMessageW", "SendMessageA", "PostMessage",
                            "PostMessageW", "PostMessageA"} and len(node.args) >= 2:
                    msg = node.args[1]
                    code = flag(msg)
                    if (name(msg).split(".")[-1].startswith(("WM_KEY", "WM_SYSKEY", "WM_MOUSE",
                            "WM_LBUTTON", "WM_RBUTTON", "WM_MBUTTON", "WM_XBUTTON", "WM_CHAR")) or
                            code is not None and (0x100 <= code <= 0x109 or 0x200 <= code <= 0x20e)):
                        report(node, "向窗口发送键鼠消息")
                if (tail == "call" and fn != "unittest.mock.call" and node.args and literal(node.args[0]) in INPUT_COMMANDS
                        and not (filename == "tests/test_camera_agent.py" and fn == "client.call")):
                    report(node, "子会话输入命令 " + literal(node.args[0]))
                # Qt/Tk 的 move、scroll 和测试窗口的 click 都操作本程序控件。
                # 识别 ok 任务接收者、interaction 接口，以及该框架特有的动作名。
                known = (task or fn.startswith("ok.") or any(k in fn.split(".")[:-1] for k in
                         ("interaction", "task", "executor", *task_types)))
                member = isinstance(node.func, ast.Attribute) or "." in fn
                ui = fn == "shutil.move" or fn in LOCAL_UI.get(filename, ())
                # 仅识别三个上游 Gradio 示例的回调注册，继续检查参数内的调用。
                if tail == "click" and fn in {
                    "third_party/Depth-Anything-V2/app.py": {"submit.click"},
                    "third_party/Video-Depth-Anything/app.py": {"generate_btn.click"},
                    "third_party/Depth-Anything-3/src/depth_anything_3/app/gradio_app.py": {
                        "submit_btn.click", "prev_measure_btn.click", "next_measure_btn.click"},
                }.get(filename, ()):
                    keys = {k.arg for k in node.keywords}
                    ui = {"inputs", "outputs"} <= keys and ("fn" in keys or len(node.args) == 1)
                unique = OK_INPUT - {"click", "move", "scroll", "drag", "mouse_down", "mouse_up", "move_relative"}
                simulation = (fn == "world.move_mouse_relative" and filename.startswith("tests/") and
                              "src.kibo.route_sim.SimWorld" in aliases.values())
                if (tail in WIN_INPUT or tail == "move_mouse_relative" and not simulation
                        or tail in unique or
                        tail in OK_INPUT and (known or member and not ui) or fn.split(".")[0] in INPUT_LIBS):
                    report(node, "输入调用 " + fn)
        for child in ast.iter_child_nodes(node):
            walk(child, task)
    walk(tree)
    return sorted(hits)


class SecurityBoundaryTests(unittest.TestCase):
    def test_project_sources(self):
        files = list(sources())
        self.assertIn(ROOT / "apmap/app.py", files)
        # 档案必须保持不在更新清单内，不能被移动到 src/ 或 apmap/ 后继续享受排除。
        self.assertIn("ai/", (ROOT / ".gitignore").read_text(encoding="utf8").splitlines())
        deploy = (ROOT / "deploy.txt").read_text(encoding="utf8").splitlines()
        self.assertFalse(any(p.strip("/").split("/")[0] == "ai" or p.strip() in {"*", "."} for p in deploy))
        failures = [(p.relative_to(ROOT).as_posix(), hits) for p in files
                    if p.relative_to(ROOT).as_posix() not in LOCAL_ARCHIVES
                    if (hits := violations(p.read_text(encoding="utf-8-sig"), p.relative_to(ROOT).as_posix()))]
        self.assertEqual(failures, [])

    def test_gradio_registration_only(self):
        path = "third_party/Depth-Anything-V2/app.py"
        code = "submit.click(on_submit, inputs=[], outputs=[])"
        self.assertFalse(violations(code, path))
        self.assertTrue(violations(code, "apmap/app.py"))
        self.assertTrue(violations("submit.click(1, 2)", path))
        self.assertTrue(violations(code.replace("on_submit", "other.click()"), path))

    def test_task_entry_checks_risk_before_control(self):
        for path in ("src/tasks/KiboRouteTask.py", "src/tasks/AIControlTask.py"):
            tree = ast.parse((ROOT/path).read_text(encoding="utf8"))
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == Path(path).stem)
            entry = next(n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name == "run")
            guard = entry.body[0]
            self.assertIsInstance(guard, ast.If)
            self.assertTrue(any(isinstance(n, ast.Return) for n in guard.body))
            expr = ast.unparse(guard.test)
            self.assertIn(expr, {"self.config.get('我已了解键鼠模拟的封号风险') is not True",
                                 "self.config.get(RISK) is not True"})
            if "RISK" in expr:
                self.assertTrue(any(isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "RISK"
                                    for t in n.targets) and isinstance(n.value, ast.Constant)
                                    and n.value.value == "我已了解键鼠模拟的封号风险" for n in tree.body))

    def test_real_input_is_rejected_in_map_modules(self):
        for snippet in ("import pydirectinput as p", "from pyautogui import click as press",
                        "import interception", "from win32api import mouse_event as send",
                        "getattr(ctypes.windll.user32, 'SendInput')(1, data, 32)",
                        "from ok import BaseTask as B\nclass T(B):\n def run(self): self.move(1,2)",
                        "task.interaction.click(1, 2)", "self.send_key('w')",
                        "self.move(1, 2)", "device.scroll(4)", "other.mouse_down()",
                        "proxy.call('key_down', key='w')", "client.call('wake', session=2)", "agent.ChildInputClient()",
                        "agent.OwnInput(hwnd)", "agent.OwnInput(hwnd, backend=own)", "agent.OwnBackend(hwnd)",
                        "from src.kibo.camera_agent import OwnInput", "from src.kibo.camera_agent import OwnBackend as B",
                        "user.PostMessageW(h, WM_KEYDOWN, k, 0)", "camera.move_mouse_relative(1)",
                        "k['SendInput'](1, data, size)", "dispatch(win32api.mouse_event)",
                        "a = task.click\na(1, 2)", "importlib.import_module('pymem')"):
            with self.subTest(snippet=snippet):
                self.assertTrue(violations(snippet, "apmap/bsm/future.py"))

    def test_the_door_on_his_own_desktop_is_made_in_one_place(self):
        """自己桌面的输入口只在 AIControlTask.own_input() 里造：该不该造、造之前查什么，都在那一处。"""
        made = [path.relative_to(ROOT).as_posix() for path in (ROOT / "src").rglob("*.py")
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig")))
                if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "OwnInput"]
        self.assertEqual(["src/tasks/AIControlTask.py"], made)
        self.assertTrue(violations("agent.OwnInput(7)", "tests/test_camera_agent.py"), "测试里不许用真的后端")

    def test_memory_is_prohibited_even_in_input_backends(self):
        for s in ("import pymem", "kernel.ReadProcessMemory(h, p, b, n, 0)",
                  "from win32api import OpenProcess as op\nop(0x20, False, pid)",
                  "access = flags.PROCESS_VM_READ | 0x1000\nk.OpenProcess(access, 0, pid)",
                  "access = 0x10\nk.OpenProcess(access, 0, pid)\naccess = 0x1000",
                  "op = bind(k, 'OpenProcess', int)\nop(unknown, 0, pid)"):
            self.assertTrue(violations(s, "src/kibo/camera.py"), s)
        self.assertFalse(violations("op = bind(k, 'OpenProcess', int)\nop(0x1000, False, pid)",
                                    "apmap/bsm/capture.py"))
        self.assertFalse(violations("import pydirectinput as p\np.click()", "src/kibo/camera.py"))

    def test_source_literals_have_no_placeholder_question_marks(self):
        failures = []
        for path in (ROOT / "src").rglob("*.py"):
            source = path.read_text(encoding="utf-8-sig")
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Constant) and isinstance(node.value, str) and "???" in node.value:
                    failures.append((path.relative_to(ROOT).as_posix(), node.lineno, node.value))
        self.assertEqual(failures, [])
