"""Windows 底部深色磨砂悬浮波形胶囊（绝不抢占焦点，对标 Wispr Flow 精致动效）。"""

from __future__ import annotations

import ctypes
import math
import sys
from typing import Optional

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
    QShowEvent,
)
from PySide6.QtWidgets import QWidget

from .types import AppState
from .ui_theme import CAPSULE_STATE_COLORS, THEME, make_font

# Win32 常量（防止窗口获取焦点与激活）
GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
HWND_TOPMOST = -1

CAPSULE_HEIGHT = 46
CAPSULE_MIN_WIDTH = 240
CAPSULE_MAX_WIDTH = 460
WAVE_BAR_COUNT = 12

# 12 根波形柱的对称声学包络权重
_BAR_ENVELOPE = (
    0.42, 0.58, 0.76, 0.92, 1.00, 0.96,
    0.96, 1.00, 0.92, 0.76, 0.58, 0.42,
)

DEFAULT_STATE_MESSAGES: dict[AppState, str] = {
    AppState.LOADING: "正在加载语音模型…",
    AppState.IDLE: "",
    AppState.LISTENING: "正在聆听…",
    AppState.LOCKED: "锁麦录音中（按 Esc 取消）",
    AppState.TRANSCRIBING: "本地识别中…",
    AppState.POLISHING: "AI 排版中…",
    AppState.INJECTED: "已上屏",
    AppState.CANCELLED: "已取消",
    AppState.ERROR: "识别失败，请重试",
}


def _apply_win32_noactivate_styles(hwnd: int) -> bool:
    """为 Windows 原生句柄附加 WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        user32 = ctypes.windll.user32
        user32.IsWindow.argtypes = [ctypes.c_void_p]
        user32.IsWindow.restype = ctypes.c_int
        if not user32.IsWindow(ctypes.c_void_p(hwnd)):
            return False

        is_64bit = ctypes.sizeof(ctypes.c_void_p) == 8
        get_long = user32.GetWindowLongPtrW if is_64bit else user32.GetWindowLongW
        set_long = user32.SetWindowLongPtrW if is_64bit else user32.SetWindowLongW
        long_type = ctypes.c_ssize_t if is_64bit else ctypes.c_long

        get_long.argtypes = [ctypes.c_void_p, ctypes.c_int]
        get_long.restype = long_type
        set_long.argtypes = [ctypes.c_void_p, ctypes.c_int, long_type]
        set_long.restype = long_type

        ex_style = int(get_long(ctypes.c_void_p(hwnd), GWL_EXSTYLE))
        target_style = ex_style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        if target_style != ex_style:
            set_long(ctypes.c_void_p(hwnd), GWL_EXSTYLE, long_type(target_style))

        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_uint,
        ]
        user32.SetWindowPos.restype = ctypes.c_int
        user32.SetWindowPos(
            ctypes.c_void_p(hwnd),
            ctypes.c_void_p(HWND_TOPMOST),
            0,
            0,
            0,
            0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
        )
        return True
    except Exception:
        return False


class FloatingCapsule(QWidget):
    """底部深色磨砂悬浮波形胶囊。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)

        self._state: AppState = AppState.IDLE
        self._message: str = ""
        self._audio_level: float = 0.0
        self._smoothed_level: float = 0.0
        self._phase: float = 0.0
        self._bar_heights: list[float] = [5.0] * WAVE_BAR_COUNT
        self._text_font: QFont = make_font(10, weight=QFont.Weight.DemiBold)
        self._win32_styled: bool = False

        self.setFixedHeight(CAPSULE_HEIGHT)
        self.resize(CAPSULE_MIN_WIDTH, CAPSULE_HEIGHT)

        # 动画帧定时器 (~33fps)
        self._anim_timer = QTimer(self)
        self._anim_timer.setInterval(30)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        # 状态自动隐藏定时器
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._auto_hide_timeout)

        self._update_bars()

    @property
    def state(self) -> AppState:
        return self._state

    @property
    def message(self) -> str:
        return self._message

    @property
    def audio_level(self) -> float:
        return self._audio_level

    @property
    def bar_levels(self) -> list[float]:
        return list(self._bar_heights)

    def set_state(self, state: AppState, message: str = "", auto_hide: bool = True) -> None:
        """切换胶囊视觉状态并自适应尺寸与自动隐藏。"""
        self._hide_timer.stop()
        self._state = state
        resolved = message.strip() if message else DEFAULT_STATE_MESSAGES.get(state, "")
        self._message = resolved

        if state == AppState.IDLE:
            self._anim_timer.stop()
            self._audio_level = 0.0
            self._smoothed_level = 0.0
            self.hide()
            return

        if state not in (AppState.LISTENING, AppState.LOCKED):
            self._audio_level = 0.0
            self._smoothed_level = 0.0

        self._adjust_width_for_text()
        self._update_bars()
        self.reposition_bottom_center()

        if not self.isVisible():
            self.show()

        if not self._anim_timer.isActive():
            self._anim_timer.start()

        if auto_hide:
            if state in (AppState.INJECTED, AppState.CANCELLED):
                self._hide_timer.start(1200)
            elif state == AppState.ERROR:
                self._hide_timer.start(3000)

        self.update()

    def set_audio_level(self, level: float) -> None:
        """更新实时麦克风音量电平（0.0 ~ 1.0）。"""
        try:
            val = float(level)
            if math.isnan(val) or math.isinf(val):
                val = 0.0
        except (TypeError, ValueError):
            val = 0.0
        clamped = max(0.0, min(1.0, val))
        self._audio_level = clamped
        # 快速起音响应，确保单帧与实时画面都灵动
        if clamped >= self._smoothed_level:
            self._smoothed_level = self._smoothed_level * 0.35 + clamped * 0.65
        else:
            self._smoothed_level = self._smoothed_level * 0.72 + clamped * 0.28
        self._update_bars()
        if self.isVisible():
            self.update()

    def reposition_bottom_center(self) -> None:
        """居中于主屏可用区域底端上方 28px。"""
        screen = QGuiApplication.primaryScreen() or self.screen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = avail.x() + (avail.width() - self.width()) // 2
        y = avail.y() + avail.height() - self.height() - 28
        self.move(x, y)

    def _adjust_width_for_text(self) -> None:
        fm = QFontMetrics(self._text_font)
        text_width = fm.horizontalAdvance(self._message)
        # 左侧状态点 + 12 根波形柱 + 分割线共占 ~128px，右侧留白 22px
        target = 128 + text_width + 22
        clamped = max(CAPSULE_MIN_WIDTH, min(CAPSULE_MAX_WIDTH, target))
        if self.width() != clamped:
            self.setFixedWidth(clamped)

    def _auto_hide_timeout(self) -> None:
        self._anim_timer.stop()
        self.hide()

    def _on_anim_tick(self) -> None:
        self._phase = (self._phase + 0.19) % (math.tau * 100.0)
        # 平滑衰减电平，避免音频帧间隔内僵硬
        if self._state in (AppState.LISTENING, AppState.LOCKED):
            self._smoothed_level = self._smoothed_level * 0.82 + self._audio_level * 0.18
        self._update_bars()
        self.update()

    def _update_bars(self) -> None:
        heights: list[float] = []
        state = self._state
        phase = self._phase

        if state in (AppState.LISTENING, AppState.LOCKED):
            lvl = max(0.08, self._smoothed_level)
            for idx, env in enumerate(_BAR_ENVELOPE):
                harmonic = (
                    0.55
                    + 0.30 * math.sin(phase * 1.45 + idx * 0.72)
                    + 0.15 * math.cos(phase * 2.35 - idx * 0.48)
                )
                bar_h = 4.2 + 18.0 * env * (0.22 + 0.78 * lvl) * harmonic
                heights.append(max(4.0, min(22.5, bar_h)))
        elif state in (AppState.TRANSCRIBING, AppState.POLISHING, AppState.LOADING):
            # 流光波浪脉冲：平滑波峰自左向右掠过
            wave_center = (phase * 1.65) % (WAVE_BAR_COUNT + 4) - 2.0
            for idx in range(WAVE_BAR_COUNT):
                dist = abs(idx - wave_center)
                crest = math.exp(-(dist * dist) / 4.2)
                ambient = 0.5 + 0.5 * math.sin(phase * 1.1 + idx * 0.55)
                bar_h = 4.6 + 13.5 * crest + 2.4 * ambient
                heights.append(max(4.5, min(20.0, bar_h)))
        elif state == AppState.INJECTED:
            for idx, env in enumerate(_BAR_ENVELOPE):
                heights.append(4.8 + 5.2 * env)
        elif state == AppState.ERROR:
            for idx in range(WAVE_BAR_COUNT):
                heights.append(5.5 + (2.5 if idx % 2 == 0 else 0.0))
        else:
            heights = [4.5] * WAVE_BAR_COUNT

        self._bar_heights = heights

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        try:
            hwnd = int(self.winId())
        except Exception:
            hwnd = 0
        if hwnd:
            self._win32_styled = _apply_win32_noactivate_styles(hwnd)

    def nativeEvent(self, eventType, message):  # type: ignore[override]
        """拦截 Windows WM_MOUSEACTIVATE，确保点击胶囊也不会夺取前台输入焦点。"""
        if sys.platform == "win32":
            try:
                etype = bytes(eventType)
                if etype in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                    msg_ptr = int(message)
                    if msg_ptr:
                        from ctypes import wintypes

                        msg = wintypes.MSG.from_address(msg_ptr)
                        if msg.message == WM_MOUSEACTIVATE:
                            return True, MA_NOACTIVATE
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.GlobalColor.transparent)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        w = float(self.width())
        h = float(self.height())
        pill_rect = QRectF(1.0, 1.0, w - 2.0, h - 2.0)
        radius = pill_rect.height() / 2.0

        # 1. 深色磨砂胶囊主体渐变背景
        pill_path = QPainterPath()
        pill_path.addRoundedRect(pill_rect, radius, radius)

        bg_grad = QLinearGradient(0.0, pill_rect.top(), 0.0, pill_rect.bottom())
        top_c = QColor(THEME.capsule_bg_top)
        top_c.setAlpha(246)
        bot_c = QColor(THEME.capsule_bg)
        bot_c.setAlpha(250)
        bg_grad.setColorAt(0.0, top_c)
        bg_grad.setColorAt(1.0, bot_c)

        painter.fillPath(pill_path, bg_grad)

        # 2. 外框与顶部细微高光描边（磨砂玻璃质感）
        border_color = QColor(THEME.capsule_border)
        border_color.setAlpha(220)
        painter.setPen(QPen(border_color, 1.15))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(pill_path)

        inner_rect = pill_rect.adjusted(1.0, 1.0, -1.0, -1.0)
        inner_path = QPainterPath()
        inner_path.addRoundedRect(inner_rect, inner_rect.height() / 2.0, inner_rect.height() / 2.0)
        sheen_grad = QLinearGradient(0.0, inner_rect.top(), 0.0, inner_rect.bottom())
        sheen_grad.setColorAt(0.0, QColor(255, 255, 255, 36))
        sheen_grad.setColorAt(0.35, QColor(255, 255, 255, 8))
        sheen_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(sheen_grad, 1.0))
        painter.drawPath(inner_path)

        # 3. 左侧呼吸状态灯
        accent_hex = CAPSULE_STATE_COLORS.get(self._state, "#3B82F6")
        accent = QColor(accent_hex)
        cy = h / 2.0
        dot_cx = 22.0

        pulse = 0.5 + 0.5 * math.sin(self._phase * 1.2)
        if self._state in (AppState.CANCELLED, AppState.IDLE):
            pulse = 0.25

        halo_r = 7.5 + 3.2 * pulse
        halo_grad = QRadialGradient(dot_cx, cy, halo_r)
        halo_center = QColor(accent)
        halo_center.setAlpha(int(65 + 55 * pulse))
        halo_edge = QColor(accent)
        halo_edge.setAlpha(0)
        halo_grad.setColorAt(0.0, halo_center)
        halo_grad.setColorAt(1.0, halo_edge)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(halo_grad)
        painter.drawEllipse(QRectF(dot_cx - halo_r, cy - halo_r, halo_r * 2.0, halo_r * 2.0))

        core_r = 4.2
        painter.setBrush(accent)
        painter.drawEllipse(QRectF(dot_cx - core_r, cy - core_r, core_r * 2.0, core_r * 2.0))

        # 状态灯微高光
        painter.setBrush(QColor(255, 255, 255, 130))
        painter.drawEllipse(QRectF(dot_cx - 1.8, cy - 2.3, 2.2, 2.2))

        # 4. 12 根平滑动画声波柱
        bar_start_x = 38.0
        bar_w = 3.0
        bar_gap = 3.0
        wave_center = (self._phase * 1.65) % (WAVE_BAR_COUNT + 4) - 2.0
        is_shimmer = self._state in (AppState.TRANSCRIBING, AppState.POLISHING, AppState.LOADING)

        for idx, bar_h in enumerate(self._bar_heights):
            bx = bar_start_x + idx * (bar_w + bar_gap)
            by = cy - bar_h / 2.0
            bar_rect = QRectF(bx, by, bar_w, bar_h)

            if is_shimmer:
                dist = abs(idx - wave_center)
                glow = math.exp(-(dist * dist) / 4.2)
                bar_color = _blend_color(QColor("#64748B"), accent, 0.30 + 0.70 * glow)
                if glow > 0.65:
                    bar_color = _blend_color(bar_color, QColor("#FFFFFF"), (glow - 0.65) * 0.9)
                bar_color.setAlpha(int(170 + 85 * glow))
            elif self._state in (AppState.LISTENING, AppState.LOCKED):
                ratio = max(0.0, min(1.0, (bar_h - 4.0) / 18.0))
                bar_color = _blend_color(QColor("#CBD5E1"), accent, 0.35 + 0.65 * ratio)
                bar_color.setAlpha(int(185 + 70 * ratio))
            elif self._state == AppState.INJECTED:
                bar_color = QColor(accent)
                bar_color.setAlpha(220)
            elif self._state == AppState.ERROR:
                bar_color = QColor(accent)
                bar_color.setAlpha(200)
            else:
                bar_color = QColor("#64748B")
                bar_color.setAlpha(155)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bar_color)
            painter.drawRoundedRect(bar_rect, bar_w / 2.0, bar_w / 2.0)

        # 5. 细腻垂直分隔线
        div_x = 116.5
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        painter.drawLine(int(div_x), int(cy - 8), int(div_x), int(cy + 8))

        # 6. 右侧清晰中文状态文字
        text_x = 128
        text_w = max(40, int(w) - text_x - 18)
        painter.setFont(self._text_font)
        if self._state == AppState.ERROR:
            text_color = QColor("#FECACA")
        elif self._state == AppState.INJECTED:
            text_color = QColor("#D1FAE5")
        else:
            text_color = QColor(THEME.capsule_text)
        painter.setPen(text_color)

        fm = QFontMetrics(self._text_font)
        elided = fm.elidedText(self._message, Qt.TextElideMode.ElideRight, text_w)
        text_rect = QRect(text_x, 0, text_w, int(h))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, elided)


def _blend_color(c1: QColor, c2: QColor, t: float) -> QColor:
    """线性混合两个 QColor。"""
    ratio = max(0.0, min(1.0, t))
    r = int(c1.red() + (c2.red() - c1.red()) * ratio)
    g = int(c1.green() + (c2.green() - c1.green()) * ratio)
    b = int(c1.blue() + (c2.blue() - c1.blue()) * ratio)
    return QColor(r, g, b)
