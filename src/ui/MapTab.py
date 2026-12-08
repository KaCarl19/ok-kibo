"""ok 内置「大地图」页（原生 Qt）。复用 apmap 的定位线程与渲染函数，只读截屏。

第一轮：底图、玩家位置与朝向、点位、拖动/滚轮缩放/跟随、区域选择、特殊奇波提醒并记录。
扫图、画线、完成标记、悬浮小地图、手机同步等后续轮次补上（目前仍可用「打开大地图」独立窗口）。
"""

from __future__ import annotations

import logging
import time
from functools import cache
from html import escape

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QHeaderView, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QSizePolicy, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ok import Config, Icon
from ok.ui.qt.widget.CustomTab import CustomTab

from src.kibo.map_service import NOTICE_SECONDS, MapService
from src.kibo.susu import MAP_FILE, icon_file, load
from src.kibo.records import RecordBook

ZOOM_MIN, ZOOM_MAX, ZOOM_DEFAULT = 1 / 16, 2.0, 0.5
BACKGROUND = QColor("#161D28")


@cache
def _render():
    from bsm import render
    return render


def pil_to_pixmap(image) -> QPixmap:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    buffer = image.tobytes()
    qimage = QImage(buffer, image.width, image.height, QImage.Format_RGBA8888)
    return QPixmap.fromImage(qimage.copy())


class MapCanvas(QWidget):
    def __init__(self, service: MapService, auto_region=lambda: True):
        super().__init__()
        self.service = service
        self.auto_region = auto_region
        self.region: str | None = None
        self.center = (4096.0, 4096.0)
        self.zoom = ZOOM_DEFAULT
        self.follow = True
        self._drag = None
        self._cache_key = None
        self._cache = None  # (pixmap, dx, dy)
        self.data_error = ""
        try:
            self.data = load() if MAP_FILE.is_file() else None
        except Exception as error:
            logging.getLogger(__name__).exception("素素地图数据加载失败")
            self.data = None
            self.data_error = str(error)
        self.categories = {c.key: c for c in self.data.categories} if self.data else {}
        self.enabled = self.data.defaults.copy() if self.data else set()
        self.matches = None
        self._hits = []
        self._pins: dict[str, QPixmap] = {}
        self._scaled = {}
        self._markers = {}
        self._players: dict = {}
        self.setMinimumHeight(420)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMouseTracking(True)

    # ---- 数据 ----
    def on_frame(self):
        fix = self.service.fix
        if fix is None:
            return
        if self.auto_region() and self.region != fix.region:
            self.region = fix.region
            self._cache_key = None
        if self.follow and self.region == fix.region:
            self.center = (float(fix.x), float(fix.y))
        self.update()

    def ensure_region(self):
        if self.auto_region() and self.region not in self.service.maps and self.service.maps:
            self.region = next(iter(self.service.maps))
            self._cache_key = None

    # ---- 绘制 ----
    def _base(self):
        data = self.service.maps.get(self.region)
        if data is None:
            return None
        cx, cy = self.center
        key = (self.region, round(cx * self.zoom), round(cy * self.zoom), self.zoom, self.width(), self.height())
        if key != self._cache_key:
            result = _render().viewport_image(data, self.center, self.zoom, self.width(), self.height(), region=self.region)
            self._cache = None if result is None else (pil_to_pixmap(result[0]), result[1], result[2])
            self._cache_key = key
        return self._cache

    def _icon(self, path):
        if path and path not in self._pins:
            try:
                file = icon_file(path)
                self._pins[path] = QPixmap(str(file)) if file.is_file() else QPixmap()
            except ValueError:
                self._pins[path] = QPixmap()
        return self._pins.get(path)

    def _layer(self, painter, path, rect, size):
        x, y, w, h = rect
        key = path, max(1, round(w * size)), max(1, round(h * size))
        if key not in self._scaled:
            pix = self._icon(path)
            self._scaled[key] = (pix.scaled(key[1], key[2], Qt.KeepAspectRatio, Qt.SmoothTransformation)
                                 if pix and not pix.isNull() else None)
        pix = self._scaled[key]
        if pix is None:
            return False
        painter.drawPixmap(QPointF((.5 + x) * size - pix.width() / 2,
                                   (.5 + y) * size - pix.height() / 2), pix)
        return True

    def _marker(self, point, category, size):
        key = point.plate_path, point.icon_path, category.icon_path, size, point.plate_rect, point.icon_rect
        if key not in self._markers:
            pix = QPixmap(size, size)
            pix.fill(Qt.transparent)
            painter = QPainter(pix)
            painter.setRenderHint(QPainter.Antialiasing)
            rect = point.icon_rect
            if not self._layer(painter, point.plate_path, point.plate_rect, size):
                painter.setBrush(QColor(30, 38, 51, 200))
                painter.setPen(QColor("#c3cbd6"))
                painter.drawEllipse(QRectF(.5, .5, size - 1, size - 1))
                rect = (0, 0, .8, .8)
            if not (self._layer(painter, point.icon_path, rect, size)
                    or self._layer(painter, category.icon_path, rect, size)):
                painter.setBrush(QColor("#eaa951"))
                painter.drawEllipse(QPointF(size / 2, size / 2), 4, 4)
            painter.end()
            self._markers[key] = pix
        return self._markers[key]

    def _draw_points(self, painter):
        if self.data is None:
            return
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.Antialiasing)
        for point in self.data.visible(self.region, self.center, self.zoom, self.width(), self.height(),
                                       self.enabled, self.matches):
            category = self.categories[point.category]
            mult = self.data.sizes.get(point.sub, category.size_mult)
            size = round(max(20, min(72, 36 * mult)) * (0.75 if self.zoom < 0.25 else 1))
            pos = self._screen(point.x, point.y)
            painter.drawPixmap(pos - QPointF(size / 2, size / 2), self._marker(point, category, size))
            self._hits.append((pos, size / 2, point))

    def event(self, event):
        if event.type() == QEvent.ToolTip:
            for pos, radius, p in reversed(self._hits):
                if (pos - QPointF(event.pos())).manhattanLength() <= radius * 1.3:
                    parts = (p.name, self.data.sub_names.get((p.category, p.sub)),
                             f"前置条件：{p.prereq}" if p.prereq else None)
                    QToolTip.showText(event.globalPos(), "<br>".join(escape(t) for t in parts if t), self)
                    return True
            QToolTip.hideText()
            event.ignore()
            return True
        return super().event(event)

    def _player(self, heading):
        step = None if heading is None else round(heading / 5) % 72
        if step not in self._players:
            self._players[step] = pil_to_pixmap(_render().player_marker(step))
        return self._players[step]

    def _screen(self, x, y):
        return QPointF(*_render().screen_point(x, y, self.center, self.zoom, self.width(), self.height()))

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BACKGROUND)
        self.ensure_region()
        self._hits.clear()
        base = self._base()
        if base is None:
            painter.setPen(QColor("#C9D3E0"))
            painter.drawText(self.rect(), Qt.AlignCenter, self.service.loading or self.service.status or "")
            return
        pixmap, dx, dy = base
        painter.drawPixmap(dx, dy, pixmap)
        self._draw_points(painter)
        fix = self.service.fix
        if fix is not None and fix.region == self.region:
            marker = self._player(self.service.heading)
            pos = self._screen(fix.x, fix.y)
            painter.drawPixmap(QPointF(pos.x() - marker.width() / 2, pos.y() - marker.height() / 2), marker)
        if time.time() - self.service.special_kibo_at < NOTICE_SECONDS:
            painter.setFont(QFont("Microsoft YaHei UI", 14, QFont.Bold))
            box = QRectF(self.width() / 2 - 140, 16, 280, 40)
            painter.fillRect(box, QColor(120, 60, 200, 220))
            painter.setPen(QColor("white"))
            painter.drawText(box, Qt.AlignCenter, "✨ 附近有特殊奇波")

    # ---- 交互 ----
    def wheelEvent(self, event):
        dy = event.angleDelta().y()
        if not dy:
            event.ignore()
            return
        factor = 1.25 ** (dy / 120)
        self.zoom = min(ZOOM_MAX, max(ZOOM_MIN, self.zoom * factor))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag = (event.position(), self.center)

    def mouseMoveEvent(self, event):
        if self._drag is not None:
            start, center = self._drag
            delta = event.position() - start
            self.center = (center[0] - delta.x() / self.zoom, center[1] - delta.y() / self.zoom)
            self.follow = False
            self.update()

    def mouseReleaseEvent(self, _):
        self._drag = None

    def mouseDoubleClickEvent(self, _):
        self.recenter()

    def recenter(self):
        self.follow = True
        self._drag = None
        self.on_frame()


class MapSidebar(QWidget):
    def __init__(self, canvas):
        super().__init__()
        self.canvas = canvas
        self.data = canvas.data
        self.setFixedWidth(280)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        self.region = None
        self._counts_initialized = False
        if self.data is None:
            hint = QLabel("缺少素素地图数据，请运行 tools/fetch_susu.py 后重新打开应用。")
            if canvas.data_error:
                hint.setTextFormat(Qt.PlainText)
                hint.setText(f"{hint.text()}\n{canvas.data_error}")
            hint.setWordWrap(True)
            layout.addWidget(hint)
            layout.addStretch()
        else:
            self.config = Config("SusuMap", {"enabled": self._serialize(self.data.defaults)})
            self.save_timer = QTimer(self)
            self.save_timer.setSingleShot(True)
            self.save_timer.setInterval(300)
            self.save_timer.timeout.connect(self._save)
            QApplication.instance().aboutToQuit.connect(self._flush)
            self.query = ""
            saved = self.config.get("enabled")
            if isinstance(saved, list):
                self.canvas.enabled = {tuple(key) for key in saved if isinstance(key, list) and len(key) == 2
                                       and isinstance(key[0], str) and (key[1] is None or isinstance(key[1], str))
                                       } & self.data.keys
            search = QLineEdit()
            search.setPlaceholderText("搜索点位或分类")
            search.setClearButtonEnabled(True)
            layout.addWidget(search)
            buttons = QHBoxLayout()
            for label, keys in (("默认", self.data.defaults), ("全选", self.data.keys), ("清空", set())):
                button = QPushButton(label)
                button.clicked.connect(lambda checked=False, keys=keys: self._select(keys))
                buttons.addWidget(button)
            layout.addLayout(buttons)
            self.tree = QTreeWidget()
            self.tree.setHeaderHidden(True)
            self.tree.setColumnCount(2)
            self.tree.header().setStretchLastSection(False)
            self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
            self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
            layout.addWidget(self.tree)
            self.parents = {}
            self.children = {}
            self.groups = {}
            self._expanded = None
            for c in self.data.categories:
                item = QTreeWidgetItem(self.tree, [c.name])
                self.parents[c.key] = item
                item.setData(0, Qt.UserRole, (c.key, None))
                first_sub = next((self.data.sub_icons[c.key, sub] for sub, _ in c.subs
                                  if (c.key, sub) in self.data.sub_icons), None)
                pix = canvas._icon(c.icon_path or first_sub)
                if pix is not None and not pix.isNull():
                    item.setIcon(0, QIcon(pix))
                self.groups[c.key] = {key for key in self.data.keys if key[0] == c.key}
                subs = list(c.subs)
                if subs and (c.key, None) in self.groups[c.key]:
                    subs.append((None, "其他"))
                for sub, name in subs:
                    child = QTreeWidgetItem(item, [name])
                    child.setData(0, Qt.UserRole, (c.key, sub))
                    self.children[c.key, sub] = child
                    pix = canvas._icon(self.data.sub_icons.get((c.key, sub)))
                    if pix and not pix.isNull():
                        child.setIcon(0, QIcon(pix))
            self._sync()
            self.tree.itemChanged.connect(self._changed)
            search.textChanged.connect(self._search)
        credit = QLabel("点位与图标：素素地图 lsxy.susudesu.com（CC BY-NC 4.0）")
        credit.setWordWrap(True)
        layout.addWidget(credit)

    @staticmethod
    def _serialize(keys):
        return [list(k) for k in sorted(keys, key=lambda k: (k[0], k[1] or ""))]

    def _select(self, keys):
        self.canvas.enabled = set(keys)
        self.save_timer.start()
        self._sync()
        self.canvas.update()

    def _save(self):
        self.config["enabled"] = self._serialize(self.canvas.enabled)

    def _flush(self):
        if self.data is None:
            return
        try:
            if not self.save_timer.isActive():
                return
            self.save_timer.stop()
        except RuntimeError:
            return
        self._save()

    def hideEvent(self, event):
        self._flush()
        super().hideEvent(event)

    def _region_group(self, cat):
        group = self.groups[cat]
        if self.region is None:
            return group
        counts = self.data.counts(self.region)
        return {key for key in group if counts[key]}

    def _sync(self):
        self.tree.blockSignals(True)
        enabled = self.canvas.enabled
        for key, item in self.children.items():
            item.setCheckState(0, Qt.Checked if key in enabled else Qt.Unchecked)
        for cat in self.groups:
            group = self._region_group(cat)
            state = Qt.Unchecked
            if group and group <= enabled:
                state = Qt.Checked
            elif group & enabled:
                state = Qt.PartiallyChecked
            self.parents[cat].setCheckState(0, state)
        self.tree.blockSignals(False)

    def _changed(self, item, column):
        if column != 0:
            return
        cat, sub = item.data(0, Qt.UserRole)
        keys = {(cat, sub)} if item.parent() else self._region_group(cat)
        current = self.canvas.enabled
        self._select(current | keys if item.checkState(0) == Qt.Checked else current - keys)

    def _search(self, text):
        text = text.strip().casefold()
        self.query = text
        if text and self._expanded is None:
            self._expanded = {k for k, item in self.parents.items() if item.isExpanded()}
        points = self.data.search(text) if text else []
        self.canvas.matches = {p.sid for p in points} if text else None
        keys = {self.data.filter_key(p) for p in points if self.region is None or p.region == self.region}
        for cat, item in self.parents.items():
            show_all = text in item.text(0).casefold()
            group = self._region_group(cat)
            visible = bool(group) and (show_all or bool(keys & group))
            for i in range(item.childCount()):
                child = item.child(i)
                key = tuple(child.data(0, Qt.UserRole))
                match = key in group and (show_all or key in keys or text in child.text(0).casefold())
                child.setHidden(not match)
                visible |= match
            item.setHidden(not visible)
            if text or self._expanded is not None:
                item.setExpanded(visible if text else cat in self._expanded)
        if not text:
            self._expanded = None
        self.canvas.update()

    def update_counts(self, region):
        if self.data is None or (self._counts_initialized and region == self.region):
            return
        self._counts_initialized = True
        self.region = region
        counts = self.data.counts(region)
        for cat, item in self.parents.items():
            item.setText(1, str(sum(counts[key] for key in self.groups[cat])))
        for key, item in self.children.items():
            item.setText(1, str(counts[key]))
        self._search(self.query)
        self._sync()


class MapTab(CustomTab):
    def __init__(self):
        super().__init__()
        self.icon = Icon.GLOBE if hasattr(Icon, "GLOBE") else Icon.APPLICATION
        self.service = MapService.instance()
        self.book = RecordBook()
        self._last_kibo = 0.0

        bar = QWidget()
        row = QHBoxLayout(bar)
        row.setContentsMargins(0, 0, 0, 0)
        self.region_box = QComboBox()
        self.status_label = QLabel("未启动")
        self.follow_button = QPushButton("回到我的位置")
        row.addWidget(QLabel("区域"))
        row.addWidget(self.region_box)
        row.addWidget(self.follow_button)
        row.addStretch(1)
        row.addWidget(self.status_label)
        self.add_widget(bar)

        self.canvas = MapCanvas(self.service, lambda: self.region_box.currentData() is None)
        self.sidebar = MapSidebar(self.canvas)
        body = QWidget()
        layout = QHBoxLayout(body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.sidebar)
        layout.addWidget(self.canvas, 1)
        self.add_widget(body)
        self.vBoxLayout.setAlignment(Qt.Alignment())

        from_region = self.region_box.currentIndexChanged
        from_region.connect(self._region_changed)
        self.follow_button.clicked.connect(self.canvas.recenter)
        self.service.listeners.append(self._on_event)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)

    @property
    def name(self):
        return "大地图"

    def showEvent(self, event):
        super().showEvent(event)
        if self.service.worker is None:
            try:
                self.service.start()
            except Exception as error:
                self.logger.error(f"大地图启动失败: {error}")
                self.status_label.setText(f"启动失败：{error}")
                return
        if self.region_box.count() == 0:
            self._fill_regions()
        # 切走后仍继续取事件：跑图任务和特殊奇波记录都靠它。
        if not self.timer.isActive():
            self.timer.start(100)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.canvas.setFixedHeight(max(420, self.viewport().height() - 80))

    def _fill_regions(self):
        from bsm.mapdata import REGIONS
        self.region_box.blockSignals(True)
        self.region_box.clear()
        self.region_box.addItem("自动", None)
        for key, label in REGIONS.items():
            self.region_box.addItem(label, key)
        self.region_box.blockSignals(False)

    def _region_changed(self, _):
        region = self.region_box.currentData()
        self.service.set_region(region)
        if region is None:
            self.canvas.on_frame()
        if region:
            self.canvas.region = region
            self.canvas._cache_key = None
            self.canvas.update()

    def _tick(self):
        self.service.poll()
        self.sidebar.update_counts(self.canvas.region)
        fps = f" · {self.service.fps:.0f} fps" if self.service.fps else ""
        self.status_label.setText(f"{self.service.loading or self.service.status or ''}{fps}")

    def _on_event(self, event, payload):
        if event == "frame":
            self.canvas.on_frame()
        elif event == "maps":
            self.canvas._cache_key = None
            self.canvas.update()
        elif event == "special_kibo":
            state = self.service.state()
            self.book.add(state.region, state.x, state.y, None, "map_minimap", note="小地图特殊奇波图标")
            self.canvas.update()
