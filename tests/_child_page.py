"""框架自己的「后台桌面」页，真的那一份，只把碰得到这台电脑的地方换成假的：不登录、不连接、不看凭据、不起助手、不动注册表。

用法：在建主窗口之前 self.desk = child_page.put_on(self)，再改 desk.enabled、desk.session 这些，叫 desk.look() 当作过了一拍。
"""
from types import SimpleNamespace as NS
from unittest.mock import patch

from tests import _floating_env as env

OWN, BACK = 1, 7                       # 自己的桌面、后台桌面的会话号


class Desk:
    """这台电脑假装成的样子。"""

    def __init__(self):
        self.enabled = self.admin = self.lets = True
        self.session = None            # 后台桌面登录出来的会话号
        self.agent = self.game = False
        self.saved = None              # 存着的 (用户名, 密码)
        self.user = None               # Windows 说里面有没有人登录：True、False，None 是问不到
        self.calls = []                # 界面让它做了什么
        self.window = None
        self.opens = "opened"          # 请助手开启动器，结果怎样
        self.barred = False            # Windows 不许这一次登录在里面提权

    @property
    def tab(self):
        return self.window.child_session_tab

    def status(self) -> dict:
        info = dict(session=self.session, elevated=True, exists=self.game, title="蓝色星原：旅谣", width=1920, height=1080, barred=self.barred) if self.agent else None
        return dict(enabled=self.enabled, session=self.session, state=None, saved_user=self.saved and self.saved[0], agent=info)

    def look(self) -> None:
        """当作后台那条线程刚看了一眼回来。"""
        self.tab._apply_status(self.status())
        env.pump()

    def signed_in(self, agent=True, game=False) -> None:
        """登录进去了。"""
        self.session, self.agent, self.game, self.user = BACK, agent, game, True
        self.tab._starting, self.tab._logged_in, self.tab.view.is_connected = False, True, True
        self.look()

    def refused(self, code=7) -> None:
        """登录没进去，连接断了。"""
        self.tab.view.disconnected.emit(code)
        self.look()


def put_on(case, settings=None) -> Desk:
    """要在建主窗口之前叫，也就是 super().setUp() 之前。"""
    from ok.child_session import credentials, host, launcher, win_api
    from ok.ui.qt.MainWindow import MainWindow
    from ok.ui.qt.child_session import child_session_tab as module
    import src.config  # noqa: F401  换成我们的中文要它先打上补丁
    from src.kibo import child_apps, child_logon
    from ok.ui.qt.util import app as framework
    framework.install_translator(env.app())
    desk, build = Desk(), MainWindow.__init__

    def enable(on=True):
        desk.calls.append("enable")
        desk.enabled = desk.enabled or desk.lets
        return desk.lets

    def begin(window, app, config, *args, **more):
        from ok import og
        og.device_manager.child_session_config = config["child_session"] = {"resolution": (1920, 1080)}
        desk.window = window
        build(window, app, config, *args, **more)

    def forget():
        desk.saved = None
        desk.calls.append("forget")
    mine = settings if settings is not None else dict(close_apps=[], elevate=True, view_only=True, auto_connect=True)
    for target, more in (
            (MainWindow, dict(__init__=begin)),
            (win_api, dict(is_enabled=lambda: desk.enabled, is_elevated=lambda: desk.admin, enable=enable, child_session_id=lambda: desk.session,
                           current_session_id=lambda: OWN, session_state=lambda _s: None, sign_in_name=lambda: "PC\\me", logoff=lambda *_a, **_k: desk.calls.append("logoff") or True)),
            (credentials, dict(load=lambda: desk.saved, load_for_connect=lambda: desk.saved, forget=forget, save=lambda *one: setattr(desk, "saved", one))),
            (child_apps, dict(has_user=lambda _session: desk.user)),
            (child_logon, dict(open_launcher=lambda _manager: desk.calls.append("launcher") or desk.opens, account=lambda: "")),
            (launcher, dict(launch_agent_in_session=lambda *_a, **_k: (True, ""))),
            (host, dict(settings=lambda: mine, sync_agent_config=lambda *_a: {}, remove_autostart=lambda *_a: False,
                        StartupAppsLogonGuard=lambda *_a, **_k: NS(restore=lambda: None))),
            (module, dict(_ensure_own_audio_muted=lambda *_a: None)),
            (module.RdpView, dict(connect_session=lambda _view, *_a: desk.calls.append("connect"), disconnect_session=lambda view: setattr(view, "is_connected", False), dispose=lambda _view: None)),
            (module.ChildSessionTab, dict(refresh=lambda tab: tab._maybe_auto_start(), _start_agent_launcher=lambda _tab: None))):
        case.enterContext(patch.multiple(target, **more))
    return desk
