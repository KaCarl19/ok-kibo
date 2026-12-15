"""Beta 新手教程中的非模态、自愿参与卡片。"""
from pathlib import Path

from PySide6.QtCore import QTimer
from src.kibo.beta_upload import INTERVAL_MS, Sharing, configured

from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel,
                               QPlainTextEdit, QPushButton, QVBoxLayout, QWidget)
from src.kibo.beta_feedback import SERVERS, SIZES, Session, is_beta


def _label(text):
    widget = QLabel(text)
    widget.setWordWrap(True)
    return widget


class FeedbackPanel(QWidget):
    def __init__(self, version, service):
        super().__init__()
        if not is_beta(version):
            raise ValueError("仅供 Beta 版本使用")
        self.version, self.service = version, service
        self.session = None
        self.snapshot = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.info = _label(
            "愿意帮助改善大地图定位吗？仅本次在内存统计各区域的定位、丢失和恢复情况。"
            "不含账号、IP、坐标、画面或日志。默认仅本地统计，自动上传另选。拒绝不影响使用，和跑图风险确认无关。")
        layout.addWidget(self.info)
        self.actions = QHBoxLayout()
        layout.addLayout(self.actions)
        self.start = QPushButton("本次参与")
        self.start.clicked.connect(self.toggle)
        self.decline = QPushButton("不参与")
        self.decline.clicked.connect(self.dismiss)
        self.actions.addWidget(self.start)
        self.actions.addWidget(self.decline)
        self.actions.addStretch()
        self.details = QWidget()
        body = QVBoxLayout(self.details)
        body.setContentsMargins(0, 0, 0, 0)
        options = QHBoxLayout()
        self.server, self.size = QComboBox(), QComboBox()
        for caption, box, values in (("区服", self.server, SERVERS), ("分辨率", self.size, SIZES)):
            options.addWidget(QLabel(caption))
            box.addItems(values)
            box.currentIndexChanged.connect(self.invalidate)
            options.addWidget(box)
        options.addStretch()
        body.addLayout(options)
        self.sharing = None
        self.schedule = QTimer(self)
        self.schedule.timeout.connect(self.upload)
        self.ack = QTimer(self)
        self.ack.timeout.connect(self.check_result)
        body.addWidget(_label(
            "可选自动分享 · 开启后每 5 分钟向 ok-kibo 作者的 Cloudflare 服务发送新增统计、版本、"
            "上方选项和随机批次号。Cloudflare 可见连接 IP，统计库不存 IP。"
            "报告按接收分钟保存，满 14 天后每日清理。关闭即清空待发，已发无法撤回。"))
        self.auto = QPushButton("同意并开启本次自动上传")
        self.auto.setEnabled(configured())
        self.auto.clicked.connect(self.toggle_upload)
        body.addWidget(self.auto)
        self.delivery = _label("自动上传已关闭")
        body.addWidget(self.delivery)
        buttons = QHBoxLayout()
        self.preview = QPushButton("生成预览")
        self.copy = QPushButton("复制报告")
        self.save = QPushButton("另存 JSON")
        for button, action in ((self.preview, self.make_preview), (self.copy, self.copy_report),
                               (self.save, self.save_report)):
            button.clicked.connect(action)
            buttons.addWidget(button)
        buttons.addStretch()
        body.addLayout(buttons)
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setMinimumHeight(160)
        body.addWidget(self.output)
        body.addWidget(_label("可将预览内容私信给 B 站作者。退出或停止会清空本次统计，已复制、保存或发出的副本请自行管理。"))
        layout.addWidget(self.details)
        self.status = _label("")
        layout.addWidget(self.status)
        self.details.hide()
        self.invalidate()

    def toggle(self):
        if self.info.isHidden():
            self.start.setText("本次参与")
            self.info.show()
            self.decline.show()
            self.status.clear()
            return
        if self.session is not None:
            self.end()
            return
        self.session = Session()
        self.service.listeners.append(self.receive)
        self.start.setText("停止并清空")
        self.info.show()
        self.decline.hide()
        self.details.show()
        self.status.setText("已参与。打开「大地图」后正常游玩，再回到这里生成本次预览。")

    def dismiss(self):
        self.info.hide()
        self.decline.hide()
        self.start.setText("重新查看邀请")
        self.status.setText("未参与，未统计。")

    def toggle_upload(self):
        if self.session is None or not configured():
            return
        if self.sharing is not None:
            self.stop_upload()
            return
        self.sharing = Sharing(self.version, self.server.currentText(), self.size.currentText())
        self.server.setEnabled(False)
        self.size.setEnabled(False)
        self.auto.setText("关闭自动上传并清空待发")
        self.delivery.setText("自动上传已开启，仅发送从现在开始的统计。退出时不补发。")
        self.schedule.start(INTERVAL_MS)

    def upload(self):
        if self.sharing is not None and self.sharing.send():
            self.delivery.setText("正在发送本批统计…")
            self.ack.start(400)

    def check_result(self):
        if self.sharing is not None:
            outcome = self.sharing.poll()
            if outcome:
                self.delivery.setText("自动上传中 · " + outcome)
                self.ack.stop()

    def stop_upload(self):
        self.schedule.stop()
        self.ack.stop()
        if self.sharing is not None:
            self.sharing.close()
            self.sharing = None
        self.server.setEnabled(True)
        self.size.setEnabled(True)
        self.auto.setText("同意并开启本次自动上传")
        self.delivery.setText("自动上传已关闭")

    def end(self):
        self.stop_upload()
        if self.session is not None:
            self.service.listeners.remove(self.receive)
        self.session = None
        self.server.setCurrentIndex(0)
        self.size.setCurrentIndex(0)
        self.invalidate()
        self.details.hide()
        self.start.setText("本次参与")
        self.decline.show()
        self.status.setText("已停止，本次统计已清空。")

    def receive(self, event, payload):
        if self.session is None:
            return
        if event in ("sweep_break", "worker_failed"):
            self.session.interrupt()
            if self.sharing:
                self.sharing.stats.interrupt()
        elif event == "frame":
            generation, fix, state, *_ = payload
            fixed = state == "已定位" and fix is not None
            region = fix.region if fixed else None
            self.session.observe(generation, region, fixed)
            if self.sharing:
                self.sharing.stats.observe(generation, region, fixed)

    def invalidate(self):
        self.snapshot = ""
        self.output.clear()
        self.output.hide()
        self.copy.setEnabled(False)
        self.save.setEnabled(False)
        self.status.clear()

    def make_preview(self):
        if self.session is None:
            return
        self.invalidate()
        try:
            self.snapshot = self.session.report(self.version, self.server.currentText(), self.size.currentText())
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.output.setPlainText(self.snapshot)
        self.output.show()
        self.copy.setEnabled(True)
        self.save.setEnabled(True)
        self.status.setText("仅复制或保存上方快照。需要最新统计时请重新生成预览。")

    def copy_report(self):
        if self.session is not None and self.snapshot:
            QApplication.clipboard().setText(self.snapshot)
            self.status.setText("报告已复制到剪贴板。")

    def save_report(self):
        if self.session is None or not self.snapshot:
            return
        snapshot = self.snapshot
        name, _ = QFileDialog.getSaveFileName(self, "另存定位报告", "ok-kibo-map.json", "JSON (*.json)")
        if not name or snapshot != self.snapshot or self.session is None:
            return
        try:
            with Path(name).open("x", encoding="utf-8", newline="") as stream:
                stream.write(snapshot)
        except FileExistsError:
            self.status.setText("为保护原文件，请换一个新文件名。")
        except OSError:
            self.status.setText("无法保存，请选择可写目录或复制报告。")
        else:
            self.status.setText("预览已保存到本机。")
