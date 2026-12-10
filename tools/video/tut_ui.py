"""教学视频用：在子会话里开第二个 ok-kibo 界面，自动切页并截图，不碰主桌面。

用独立配置目录（user_data/video/tut_cfg，从 configs 复制），关掉单实例锁、MCP、子会话、快捷方式，
截图存 user_data/video/tutorial/，截完自动退出。只截界面，不运行任何任务、不发键鼠。
"""
import json, os, shutil, sys, threading, time, traceback
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(ROOT); sys.path.insert(0, ROOT)
CFG = 'user_data/video/tut_cfg'; OUT = 'user_data/video/tutorial'
shutil.rmtree(CFG, ignore_errors=True); shutil.copytree('configs', CFG)
os.makedirs(OUT, exist_ok=True)
def patch(name, **kv):
    p = os.path.join(CFG, name); d = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
    d.update(kv); json.dump(d, open(p, 'w', encoding='utf-8'), ensure_ascii=False, indent=4)
patch('Basic Options.json', **{'Enable MCP Server': False, 'Create Start Menu Shortcut': False,
      'Create Desktop Shortcut': False, 'Auto Start Game When App Starts': False})
# 子会话里游戏就在本会话，直接 WGC 截图即可；交互不会被用到
patch('devices.json', capture='WGC', interaction='Pynput', selected_hwnd=0)
LOG = open(f'{OUT}/tut_log.txt', 'w', encoding='utf-8')
def log(*a): LOG.write(' '.join(map(str, a)) + '\n'); LOG.flush()

import ok
from src.config import config
config['debug'] = True; config['check_mutex'] = False; config['config_folder'] = CFG
config.pop('child_session', None); config['mcp'] = {'enabled': False}

def driver():
    from ok import og
    from PySide6.QtCore import QTimer, QObject
    from PySide6.QtWidgets import QScrollArea
    while getattr(og, 'main_window', None) is None: time.sleep(0.5)
    time.sleep(6)
    mw = og.main_window
    done = threading.Event(); box = {}
    def ui(fn):
        done.clear()
        def run():
            try: box['r'] = fn()
            except Exception: log(traceback.format_exc()); box['r'] = None
            done.set()
        QTimer.singleShot(0, mw, run); done.wait(30); return box.get('r')
    def setup():
        mw.showNormal(); mw.resize(1380, 1000)  # 只调大小，不移动、不抢焦点
    ui(setup); time.sleep(2)
    def page(i): ui(lambda: mw.switch_to(mw.stack.widget(i)))
    def shot(name): ui(lambda: mw.grab().save(f'{OUT}/{name}.png')); log('shot', name)
    def scroll_full(name):
        def g():
            p = mw.stack.currentWidget(); n = 0
            for sa in p.findChildren(QScrollArea):
                w = sa.widget()
                if w is not None and sa.isVisible() and w.height() > 400:
                    w.grab().save(f'{OUT}/{name}_{n}.png'); log('full', name, n, w.width(), w.height()); n += 1
        ui(g)
    tasks = mw.stack.widget(0)
    def pick(cls_name):
        def f():
            for t in og.executor.onetime_tasks:
                if type(t).__name__ == cls_name:
                    tasks.select_task(t); return True
        return ui(f)
    page(0); time.sleep(2)
    for cls in ('KiboRouteTask', 'AIControlTask'):
        pick(cls); time.sleep(2); shot(f'task_{cls}'); scroll_full(f'task_{cls}')
    page(1); time.sleep(12); shot('map')
    page(10); time.sleep(2); shot('about')
    log('done'); ui(lambda: og.app.quit() if hasattr(og, 'app') else None)
    time.sleep(3); os._exit(0)

threading.Thread(target=driver, daemon=True).start()
ok.OK(config).start()
