"""只向已核验的共建服务发送本次同意后的统计。"""
from http.client import HTTPSConnection
import json
from queue import SimpleQueue
import re
import secrets
from threading import Event, Thread

from src.kibo.beta_feedback import Session

# 发布前在真实 Worker 完成写入和拒绝路径核验。空配置时禁止联网。
HOST = "ok-kibo-feedback.shimakazebz.workers.dev"
INTERVAL_MS = 300_000


def configured():
    return bool(re.fullmatch(r"ok-kibo-feedback\.[a-z0-9-]+\.workers\.dev", HOST))


def post(body, stopped):
    if not configured() or stopped.is_set():
        return False
    client = HTTPSConnection(HOST, timeout=8)
    try:
        client.connect()
        if stopped.is_set():
            return False
        client.request("POST", "/v1/map", body=body, headers={"Content-Type": "application/json"})
        with client.getresponse() as response:
            return response.status == 204
    finally:
        client.close()


class Sharing:
    """一批最多重试一次，关闭后不保留待发送内容。只在界面线程操作统计。"""

    def __init__(self, version, server, size, transport=post):
        self.options = version, server, size
        self.stats = Session()
        self.stopped = Event()
        self.result = SimpleQueue()
        self.transport = transport
        self.in_flight = False
        self.pending = None

    def close(self):
        self.stopped.set()
        self.pending = self.stats = None

    def send(self):
        if self.stopped.is_set() or self.in_flight:
            return False
        retry = self.pending is not None
        if not retry:
            if not self.stats.groups:
                return False
            report = self.stats.report(*self.options)
            self.pending = json.dumps({"id": secrets.token_hex(16), "report": json.loads(report)},
                                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self.stats = Session()
        body = self.pending
        self.in_flight = True

        def deliver():
            success = False
            try:
                if not self.stopped.is_set():
                    success = self.transport(body, self.stopped)
            except Exception:
                pass  # 不写入网络错误、连接信息或响应正文
            finally:
                self.result.put((success, retry))

        try:
            Thread(target=deliver, name="BetaFeedback", daemon=True).start()
        except RuntimeError:
            self.result.put((False, retry))
        return True

    def poll(self):
        if self.stopped.is_set() or self.result.empty():
            return None
        success, retry = self.result.get_nowait()
        self.in_flight = False
        if success or retry:
            self.pending = None
        if success:
            return "已收到服务器确认。"
        return "本批发送失败，已放弃。" if retry else "发送失败，下一周期重试一次。"
