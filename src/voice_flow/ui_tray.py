"""Windows 系统托盘图标与右键快捷菜单（纯代码绘制多 DPI 矢量图标，无外部素材依赖）。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QObject, QRectF, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .types import AppConfig, AppState, PolishEngine, PolishStyle
from .ui_theme import (
    TRAY_COLOR_ERROR,
    TRAY_COLOR_IDLE,
    TRAY_COLOR_LISTENING,
    TRAY_COLOR_PAUSED,
    TRAY_COLOR_PROCESSING,
    build_menu_qss,
)

ENGINE_MENU_ITEMS: tuple[tuple[str, str], ...] = (
    (PolishEngine.LOCAL_OLLAMA.value, "本地 Ollama（离线免费）"),
    (PolishEngine.DEEPSEEK_API.value, "云端 API 排版（DeepSeek 等）"),
    (PolishEngine.OFFLINE_RULES.value, "极速离线规则（0.1s 秒出）"),
)

STYLE_MENU_ITEMS: tuple[tuple[str, str], ...] = (
    (PolishStyle.AI_PROMPT.value, "给 AI 提需求（默认）"),
    (PolishStyle.DAILY_CHAT.value, "日常清晰口语"),
    (PolishStyle.LITERAL_CLEAN.value, "轻度清洗"),
)

STATE_LABELS: dict[AppState, str] = {
    AppState.LOADING: "正在预热本地模型…",
    AppState.IDLE: "待机中（按快捷键说话）",
    AppState.LISTENING: "正在聆听…",
    AppState.LOCKED: "锁麦录音中",
    AppState.TRANSCRIBING: "本地语音识别中…",
    AppState.POLISHING: "AI 润色排版中…",
    AppState.INJECTED: "已成功上屏",
    AppState.CANCELLED: "已取消本次录音",
    AppState.ERROR: "运行异常，请查看设置",
}


def resolve_tray_badge_color(state: AppState, paused: bool = False) -> str:
    """根据当前运行状态与暂停标志决定托盘角标颜色。"""
    if paused:
        return TRAY_COLOR_PAUSED
    if state == AppState.ERROR:
        return TRAY_COLOR_ERROR
    if state in (AppState.LISTENING, AppState.LOCKED):
        return TRAY_COLOR_LISTENING
    if state in (AppState.TRANSCRIBING, AppState.POLISHING, AppState.LOADING):
        return TRAY_COLOR_PROCESSING
    return TRAY_COLOR_IDLE


def build_tray_icon(badge_color: str, paused: bool = False) -> QIcon:
    """纯代码绘制多分辨率矢量麦克风 + 音波 + 状态角标 QIcon。"""
    icon = QIcon()
    for size in (16, 24, 32, 48, 64):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(size / 64.0, size / 64.0)

        # 1. 圆角深色底座
        bg_rect = QRectF(4.0, 4.0, 56.0, 56.0)
        bg_grad = QLinearGradient(0.0, 4.0, 0.0, 60.0)
        if paused:
            bg_grad.setColorAt(0.0, QColor("#334155"))
            bg_grad.setColorAt(1.0, QColor("#1E293B"))
        else:
            bg_grad.setColorAt(0.0, QColor("#22293A"))
            bg_grad.setColorAt(1.0, QColor("#11151E"))

        painter.setPen(QPen(QColor(255, 255, 255, 42), 1.6))
        painter.setBrush(bg_grad)
        painter.drawRoundedRect(bg_rect, 15.0, 15.0)

        # 2. 极简矢量麦克风主体
        fg = QColor("#CBD5E1" if paused else "#F8FAFC")
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fg)
        painter.drawRoundedRect(QRectF(24.0, 14.0, 12.0, 21.0), 6.0, 6.0)

        # U 型拾音托架 + 底座竖杆
        stroke = QPen(fg, 3.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(stroke)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        cradle = QPainterPath()
        cradle.arcMoveTo(QRectF(18.0, 19.0, 24.0, 22.0), 180.0)
        cradle.arcTo(QRectF(18.0, 19.0, 24.0, 22.0), 180.0, 180.0)
        painter.drawPath(cradle)

        painter.drawLine(30, 41, 30, 48)
        painter.drawLine(23, 48, 37, 48)

        # 两侧细腻声波弧线
        if not paused:
            wave_pen = QPen(QColor(248, 250, 252, 165), 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
            painter.setPen(wave_pen)
            left_arc = QPainterPath()
            left_arc.arcMoveTo(QRectF(10.0, 17.0, 14.0, 18.0), 135.0)
            left_arc.arcTo(QRectF(10.0, 17.0, 14.0, 18.0), 135.0, 90.0)
            painter.drawPath(left_arc)

            right_arc = QPainterPath()
            right_arc.arcMoveTo(QRectF(36.0, 17.0, 14.0, 18.0), -45.0)
            right_arc.arcTo(QRectF(36.0, 17.0, 14.0, 18.0), -45.0, 90.0)
            painter.drawPath(right_arc)

        # 3. 右下角状态角标圆点（带深色隔离描边）
        dot_cx, dot_cy = 49.0, 49.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#0F172A"))
        painter.drawEllipse(QRectF(dot_cx - 11.2, dot_cy - 11.2, 22.4, 22.4))

        painter.setBrush(QColor(badge_color))
        painter.drawEllipse(QRectF(dot_cx - 8.2, dot_cy - 8.2, 16.4, 16.4))

        painter.end()
        icon.addPixmap(pixmap)
    return icon


class VoiceTrayIcon(QSystemTrayIcon):
    """Voice Flow CN 系统托盘图标与右键控制中心。"""

    open_settings_requested = Signal()
    open_history_requested = Signal()
    engine_selected = Signal(str)
    style_selected = Signal(str)
    toggle_pause_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._state: AppState = AppState.IDLE
        self._paused: bool = False
        self._current_engine: str = PolishEngine.LOCAL_OLLAMA.value
        self._current_style: str = PolishStyle.AI_PROMPT.value
        self._icon_cache: dict[tuple[str, bool], QIcon] = {}

        self._menu = QMenu()
        self._menu.setStyleSheet(build_menu_qss())

        # 状态标题（禁用展示）
        self._status_action = QAction("状态：待机中", self._menu)
        self._status_action.setEnabled(False)
        self._menu.addAction(self._status_action)
        self._menu.addSeparator()

        # 打开工作台与历史
        self._open_settings_action = QAction("打开语音工作台主界面", self._menu)
        self._open_settings_action.triggered.connect(self.open_settings_requested.emit)
        self._menu.addAction(self._open_settings_action)

        self._open_history_action = QAction("查看历史对照记录", self._menu)
        self._open_history_action.triggered.connect(self.open_history_requested.emit)
        self._menu.addAction(self._open_history_action)
        self._menu.addSeparator()

        # 子菜单：切换润色引擎
        self._engine_menu = QMenu("切换润色引擎", self._menu)
        self._engine_menu.setStyleSheet(build_menu_qss())
        self._engine_group = QActionGroup(self._engine_menu)
        self._engine_group.setExclusive(True)
        self._engine_actions: dict[str, QAction] = {}
        for value, label in ENGINE_MENU_ITEMS:
            act = QAction(label, self._engine_menu)
            act.setCheckable(True)
            act.setData(value)
            act.triggered.connect(lambda _checked=False, v=value: self._on_engine_triggered(v))
            self._engine_group.addAction(act)
            self._engine_menu.addAction(act)
            self._engine_actions[value] = act
        self._menu.addMenu(self._engine_menu)

        # 子菜单：切换排版风格
        self._style_menu = QMenu("切换排版风格", self._menu)
        self._style_menu.setStyleSheet(build_menu_qss())
        self._style_group = QActionGroup(self._style_menu)
        self._style_group.setExclusive(True)
        self._style_actions: dict[str, QAction] = {}
        for value, label in STYLE_MENU_ITEMS:
            act = QAction(label, self._style_menu)
            act.setCheckable(True)
            act.setData(value)
            act.triggered.connect(lambda _checked=False, v=value: self._on_style_triggered(v))
            self._style_group.addAction(act)
            self._style_menu.addAction(act)
            self._style_actions[value] = act
        self._menu.addMenu(self._style_menu)
        self._menu.addSeparator()

        # 暂停 / 恢复热键
        self._pause_action = QAction("暂停全局热键", self._menu)
        self._pause_action.triggered.connect(self.toggle_pause_requested.emit)
        self._menu.addAction(self._pause_action)
        self._menu.addSeparator()

        # 退出
        self._quit_action = QAction("退出 Voice Flow CN", self._menu)
        self._quit_action.triggered.connect(self.quit_requested.emit)
        self._menu.addAction(self._quit_action)

        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)

        # 初始同步默认配置与待机图标
        self.sync_config(AppConfig())
        self.set_state(AppState.IDLE, paused=False)

    @property
    def state(self) -> AppState:
        return self._state

    @property
    def paused(self) -> bool:
        return self._paused

    def set_state(self, state: AppState, paused: bool = False) -> None:
        """更新托盘图标角标色、状态提示标题与暂停文案。"""
        self._state = state
        self._paused = bool(paused)

        color = resolve_tray_badge_color(state, paused=self._paused)
        cache_key = (color, self._paused)
        if cache_key not in self._icon_cache:
            self._icon_cache[cache_key] = build_tray_icon(color, paused=self._paused)
        self.setIcon(self._icon_cache[cache_key])

        if self._paused:
            status_text = "已暂停全局热键"
            self._pause_action.setText("恢复全局热键")
        else:
            status_text = STATE_LABELS.get(state, "待机中")
            self._pause_action.setText("暂停全局热键")

        self._status_action.setText(f"状态：{status_text}")
        self._update_tooltip(status_text)

    def sync_config(self, config: AppConfig) -> None:
        """同步菜单内引擎与排版风格的勾选状态（不触发选中信号）。"""
        engine = config.polish_engine
        style = config.polish_style
        self._current_engine = engine
        self._current_style = style

        for val, act in self._engine_actions.items():
            act.setChecked(val == engine)
        for val, act in self._style_actions.items():
            act.setChecked(val == style)

        status_text = "已暂停全局热键" if self._paused else STATE_LABELS.get(self._state, "待机中")
        self._update_tooltip(status_text)

    def _update_tooltip(self, status_text: str) -> None:
        engine_label = dict(ENGINE_MENU_ITEMS).get(self._current_engine, self._current_engine)
        self.setToolTip(f"Voice Flow CN · {status_text}\n引擎：{engine_label}")

    def _on_engine_triggered(self, engine_value: str) -> None:
        self._current_engine = engine_value
        self.engine_selected.emit(engine_value)

    def _on_style_triggered(self, style_value: str) -> None:
        self._current_style = style_value
        self.style_selected.emit(style_value)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.DoubleClick,
            QSystemTrayIcon.ActivationReason.Trigger,
        ):
            self.open_settings_requested.emit()
