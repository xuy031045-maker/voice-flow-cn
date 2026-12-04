"""Voice Flow CN Studio v2.0 主窗口：6 栏声学工作台、一键多厂商 API 中心与内置试说测速台。"""

from __future__ import annotations

import math
from copy import deepcopy
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QGuiApplication,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPen,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .hotkey import format_hotkey
from .presets import (
    ASR_PRESETS,
    LLM_PRESETS,
    ASRProviderPreset,
    LLMProviderPreset,
    get_asr_preset,
    get_llm_preset,
)
from .types import (
    ApiConfig,
    AppConfig,
    AppState,
    AsrConfig,
    AsrEngine,
    HotkeyConfig,
    OllamaConfig,
    PolishEngine,
    PolishStyle,
    ProviderCredential,
    TranscriptRecord,
)
from .ui_hotkey_widget import HotkeyRecorderWidget
from .ui_icons import (
    ProviderMonogramWidget,
    build_app_icon,
    build_nav_icon,
    render_brand_pixmap,
)
from .ui_theme import (
    STUDIO_THEME,
    ModernCheckBox,
    SelectionCard,
    StyledComboBox,
    StyledDoubleSpinBox,
    StyledSpinBox,
    build_studio_qss,
    make_display_font,
    make_font,
    make_mono_font,
)

_STYLE_LABELS: dict[str, str] = {
    PolishStyle.AI_PROMPT.value: "给 AI 提需求",
    PolishStyle.DAILY_CHAT.value: "日常口语",
    PolishStyle.LITERAL_CLEAN.value: "轻度清洗",
}


def _clear_layout(layout) -> None:
    """安全清空布局内所有子控件并立即脱离父级，彻底避免 Qt deleteLater 视觉残影。"""
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()


def _refresh_style(widget: QWidget) -> None:
    style = widget.style()
    if style is not None:
        style.unpolish(widget)
        style.polish(widget)
    widget.update()


def _short_badge_name(full_name: str, fallback: str = "") -> str:
    """将引擎显示名压缩为历史卡片紧凑徽标，避免窄屏下横向溢出。"""
    text = (full_name or fallback or "").split("（", 1)[0].strip()
    compact_map = {
        "硅基流动 SiliconFlow": "硅基流动",
        "硅基流动云端 ASR": "硅基流动 ASR",
        "阿里云百炼 DashScope": "阿里云百炼",
        "智谱 BigModel": "智谱 GLM",
        "Kimi / Moonshot": "Kimi",
        "DeepSeek 官方": "DeepSeek",
        "本地 SenseVoiceSmall": "本地 SenseVoice",
        "本地 Ollama": "本地 Ollama",
        "Groq Whisper Turbo": "Groq Whisper",
        "OpenAI Audio API": "OpenAI Audio",
        "自定义 OpenAI 兼容": "自定义 API",
        "自定义语音 API": "自定义 ASR",
    }
    if text in compact_map:
        return compact_map[text]
    return text if len(text) <= 14 else text[:14] + "…"


def _engine_display_name(engine_id: str) -> str:
    if engine_id in ("local_ollama", PolishEngine.LOCAL_OLLAMA.value):
        return "本地 Ollama"
    if engine_id in ("offline_rules", PolishEngine.OFFLINE_RULES.value):
        return "离线规则"
    if engine_id == PolishEngine.DEEPSEEK_API.value:
        return "云端 API"
    preset = get_llm_preset(engine_id)
    if preset.id == engine_id:
        return preset.name
    return engine_id or "未知引擎"


def _asr_display_name(engine_id: str) -> str:
    if not engine_id or engine_id == AsrEngine.LOCAL_SENSEVOICE.value:
        return "本地 SenseVoice"
    preset = get_asr_preset(engine_id)
    if preset.id == engine_id:
        return preset.name
    if engine_id.startswith("cloud:"):
        return f"云端 {engine_id.split(':', 1)[1]}"
    return engine_id


# =============================================================================
# 精致自绘工作台子组件
# =============================================================================


class _StudioBrandMark(QWidget):
    """侧栏顶部 36x36 高定黑曜石声学方圆徽标（与系统托盘/桌面图标同源）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(36, 36)
        self._pix = render_brand_pixmap(72)
        self._pix.setDevicePixelRatio(2.0)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(0, 0, self._pix)


class _StatusDot(QWidget):
    """8px 状态指示圆点。"""

    def __init__(self, color: str = "#0D9488", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._color = QColor(color)
        self.setFixedSize(9, 9)

    def set_color(self, color: str) -> None:
        self._color = QColor(color)
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(QRectF(1.0, 1.0, 7.0, 7.0))


class _AcousticMeterWidget(QWidget):
    """内置声学试说台 32 柱精密声波电平谱（待机银灰呼吸轮廓 / 录音翡翠→钴蓝动态渐变）。"""

    BAR_COUNT = 32

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(40)
        self.setMaximumHeight(40)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._recording = False
        self._level = 0.0
        self._smoothed = 0.0
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    def set_recording(self, recording: bool) -> None:
        self._recording = bool(recording)
        if self._recording:
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()
            self._level = 0.0
            self._smoothed = 0.0
            self.update()

    def set_level(self, level: float) -> None:
        clamped = max(0.0, min(1.0, float(level or 0.0)))
        self._level = clamped
        self._smoothed = self._smoothed * 0.35 + clamped * 0.65
        if self.isVisible():
            self.update()

    def _tick(self) -> None:
        self._phase = (self._phase + 0.24) % (math.tau * 50.0)
        self._smoothed = self._smoothed * 0.80 + self._level * 0.20
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        cy = h / 2.0

        bar_w = 3.2
        gap = max(2.5, min(6.5, (w - self.BAR_COUNT * bar_w) / max(1, self.BAR_COUNT - 1)))
        total_w = self.BAR_COUNT * bar_w + (self.BAR_COUNT - 1) * gap
        start_x = max(2.0, (w - total_w) / 2.0)

        painter.setPen(Qt.PenStyle.NoPen)
        for idx in range(self.BAR_COUNT):
            norm = abs(idx - (self.BAR_COUNT - 1) / 2.0) / ((self.BAR_COUNT - 1) / 2.0)
            env = 0.28 + 0.72 * math.cos(norm * math.pi * 0.5)
            bx = start_x + idx * (bar_w + gap)
            if self._recording:
                wave_mod = 0.52 + 0.48 * math.sin(self._phase * 1.45 + idx * 0.46)
                bar_h = 4.0 + 28.0 * env * (0.20 + 0.80 * max(0.10, self._smoothed)) * wave_mod
                t = idx / max(1, self.BAR_COUNT - 1)
                grad = QLinearGradient(bx, cy - bar_h / 2.0, bx, cy + bar_h / 2.0)
                if t < 0.5:
                    grad.setColorAt(0.0, QColor("#5EEAD4"))
                    grad.setColorAt(1.0, QColor("#0D9488"))
                else:
                    grad.setColorAt(0.0, QColor("#60A5FA"))
                    grad.setColorAt(1.0, QColor("#2F5BFF"))
                painter.setBrush(grad)
            else:
                harmonic = 0.75 + 0.25 * math.cos(idx * 0.75)
                bar_h = 3.5 + 10.5 * env * harmonic
                painter.setBrush(QColor("#CBD5E1"))
            painter.drawRoundedRect(QRectF(bx, cy - bar_h / 2.0, bar_w, bar_h), bar_w / 2.0, bar_w / 2.0)


class _LatencyBreakdownBar(QWidget):
    """极简 6px 比例拆分进度条（翡翠青 = 语音识别，钴蓝 = AI 排版）。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._asr_ms = 0
        self._polish_ms = 0
        self.setFixedHeight(6)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def set_timings(self, asr_ms: int, polish_ms: int) -> None:
        self._asr_ms = max(0, int(asr_ms))
        self._polish_ms = max(0, int(polish_ms))
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#ECEFF4"))
        painter.drawRoundedRect(QRectF(0.0, 0.0, w, h), h / 2.0, h / 2.0)

        total = self._asr_ms + self._polish_ms
        if total <= 0:
            return
        asr_w = max(8.0, w * (self._asr_ms / total))
        if self._polish_ms <= 0:
            asr_w = w
        elif asr_w > w - 8.0:
            asr_w = w - 8.0

        painter.setBrush(QColor(STUDIO_THEME.emerald))
        painter.drawRoundedRect(QRectF(0.0, 0.0, asr_w, h), h / 2.0, h / 2.0)
        if self._polish_ms > 0:
            painter.setBrush(QColor(STUDIO_THEME.accent))
            painter.drawRoundedRect(QRectF(asr_w + 2.5, 0.0, max(6.0, w - asr_w - 2.5), h), h / 2.0, h / 2.0)


class _LatencyChartWidget(QWidget):
    """瑞士极简风格近期延迟趋势堆叠柱状图（最近 16 句：翡翠青识别底座 + 钴蓝排版顶段 + 悬停明细）。"""

    MAX_BARS = 16
    hover_changed = Signal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._records: list[TranscriptRecord] = []
        self._bar_rects: list[QRectF] = []
        self._hover_idx: int = -1
        self.setMinimumHeight(106)
        self.setMaximumHeight(106)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)

    def set_records(self, records: list[TranscriptRecord]) -> None:
        # 历史记录通常倒序（最新在前），图表按时间从左到右（旧 -> 新）呈现最近 16 句
        recent = list(records[: self.MAX_BARS])
        recent.reverse()
        self._records = recent
        self._hover_idx = -1
        self.hover_changed.emit("")
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        pos = event.position()
        hit = -1
        for idx, rect in enumerate(self._bar_rects):
            if rect.left() - 6 <= pos.x() <= rect.right() + 6 and rect.top() - 10 <= pos.y() <= rect.bottom() + 10:
                hit = idx
                break
        if hit != self._hover_idx:
            self._hover_idx = hit
            if 0 <= hit < len(self._records):
                rec = self._records[hit]
                total = rec.asr_ms + rec.polish_ms
                ts = (rec.timestamp or "")[-8:] or "刚刚"
                self.hover_changed.emit(
                    f"{ts}  识别 {rec.asr_ms} ms + 排版 {rec.polish_ms} ms = 总计 {total} ms"
                )
            else:
                self.hover_changed.emit("")
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        if self._hover_idx != -1:
            self._hover_idx = -1
            self.hover_changed.emit("")
            self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())

        pad_left = 4.0
        pad_right = 38.0
        pad_top = 12.0
        pad_bottom = 20.0
        plot_w = max(40.0, w - pad_left - pad_right)
        plot_h = max(36.0, h - pad_top - pad_bottom)
        base_y = pad_top + plot_h

        if not self._records:
            # 极简空态基准线
            grid_pen = QPen(QColor("#ECEFF4"), 1.0, Qt.PenStyle.DashLine)
            painter.setPen(grid_pen)
            painter.drawLine(QPointF(pad_left, base_y), QPointF(pad_left + plot_w, base_y))
            painter.setFont(make_font(9))
            painter.setPen(QColor(STUDIO_THEME.text_muted))
            painter.drawText(
                QRectF(pad_left, pad_top, plot_w, plot_h),
                Qt.AlignmentFlag.AlignCenter,
                "完成首次试说或语音输入后，将自动展示最近 16 句的毫秒级响应趋势",
            )
            self._bar_rects = []
            return

        max_ms = max(1000, max((r.asr_ms + r.polish_ms) for r in self._records))
        # 优雅向上取整到整千毫秒档位（1s / 2s / 3s / 4s...）
        ceil_ms = int(math.ceil(max_ms / 1000.0) * 1000)
        ceil_ms = max(1000, ceil_ms)

        # 细腻水平虚线刻度（0s / 中档 / 顶档）
        tick_font = make_mono_font(8)
        painter.setFont(tick_font)
        for frac, ms_val in ((0.0, 0), (0.5, ceil_ms // 2), (1.0, ceil_ms)):
            y = base_y - plot_h * frac
            pen_style = Qt.PenStyle.SolidLine if frac == 0.0 else Qt.PenStyle.DashLine
            pen_color = QColor("#E6E9EF") if frac == 0.0 else QColor("#F0F2F6")
            painter.setPen(QPen(pen_color, 1.0, pen_style))
            painter.drawLine(QPointF(pad_left, y), QPointF(pad_left + plot_w, y))

            painter.setPen(QColor(STUDIO_THEME.text_muted))
            sec_label = f"{ms_val / 1000:.1f}s" if ms_val % 1000 else f"{ms_val // 1000}s"
            painter.drawText(
                QRectF(pad_left + plot_w + 6.0, y - 7.0, pad_right - 6.0, 14.0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                sec_label,
            )

        # 绘制堆叠圆角柱
        n = len(self._records)
        slot_w = plot_w / max(n, 8)
        bar_w = max(8.0, min(18.0, slot_w * 0.48))
        total_span = n * slot_w
        # 靠右对齐，最新记录贴近右侧基准刻度
        origin_x = pad_left + max(0.0, plot_w - total_span)

        self._bar_rects = []
        painter.setPen(Qt.PenStyle.NoPen)
        for idx, rec in enumerate(self._records):
            cx = origin_x + (idx + 0.5) * slot_w
            bx = cx - bar_w / 2.0
            asr_ms = max(0, int(rec.asr_ms))
            pol_ms = max(0, int(rec.polish_ms))
            total = asr_ms + pol_ms

            total_h = max(4.0, plot_h * min(1.0, total / float(ceil_ms)))
            asr_h = max(3.0, total_h * (asr_ms / float(total))) if (total > 0 and asr_ms > 0) else 0.0
            pol_h = max(0.0, total_h - asr_h)
            if pol_ms > 0 and pol_h < 3.0:
                pol_h = 3.0
                asr_h = max(2.0, total_h - pol_h)

            is_hover = idx == self._hover_idx
            is_dim = self._hover_idx != -1 and not is_hover

            if is_hover:
                painter.setBrush(QColor(20, 23, 31, 12))
                painter.drawRoundedRect(
                    QRectF(bx - 4.0, pad_top, bar_w + 8.0, plot_h),
                    5.0,
                    5.0,
                )

            # 底层：翡翠青（ASR 语音识别）
            if asr_h > 0:
                c_asr = QColor(STUDIO_THEME.emerald)
                if is_dim:
                    c_asr.setAlpha(105)
                painter.setBrush(c_asr)
                r_asr = QRectF(bx, base_y - asr_h, bar_w, asr_h)
                painter.drawRoundedRect(r_asr, 3.5, 3.5)

            # 顶层：钴蓝（AI 排版润色）
            if pol_h > 0:
                gap_y = 1.5 if asr_h > 0 else 0.0
                c_pol = QColor(STUDIO_THEME.accent)
                if is_dim:
                    c_pol.setAlpha(105)
                painter.setBrush(c_pol)
                top_y = base_y - asr_h - gap_y - pol_h
                r_pol = QRectF(bx, max(pad_top, top_y), bar_w, max(3.0, base_y - asr_h - gap_y - max(pad_top, top_y)))
                painter.drawRoundedRect(r_pol, 3.5, 3.5)

            bar_rect = QRectF(bx, base_y - total_h, bar_w, total_h)
            self._bar_rects.append(bar_rect)

            # X 轴克制注脚：仅标首、尾与悬停项
            if idx == 0 or idx == n - 1 or is_hover:
                painter.setPen(QColor(STUDIO_THEME.text_primary if is_hover else STUDIO_THEME.text_muted))
                lbl = "最新" if (idx == n - 1 and not is_hover) else f"#{idx + 1}"
                painter.drawText(
                    QRectF(cx - 18.0, base_y + 3.0, 36.0, 14.0),
                    Qt.AlignmentFlag.AlignCenter,
                    lbl,
                )
                painter.setPen(Qt.PenStyle.NoPen)


class _Card(QFrame):
    """宽裕留白的 Studio 极简建筑感卡片。"""

    def __init__(self, title: str = "", subtitle: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(22, 18, 22, 18)
        self.body.setSpacing(14)
        if title:
            lbl = QLabel(title, self)
            lbl.setProperty("cardTitle", True)
            self.body.addWidget(lbl)
        if subtitle:
            sub = QLabel(subtitle, self)
            sub.setProperty("hintText", True)
            sub.setWordWrap(True)
            sub.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self.body.addWidget(sub)


class _ProviderCard(QFrame):
    """一键厂商预设卡片（极简几何字母徽标 + 克制选中态 + 当前启用提示）。"""

    clicked = Signal(str)

    def __init__(
        self,
        provider_id: str,
        name: str,
        badge: str,
        description: str,
        price_hint: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.provider_id = provider_id
        self._selected = False
        self._active = False
        self._has_key = False
        self._hovered = False

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(0)
        self.setMinimumHeight(104)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(8)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(9)

        self._mono = ProviderMonogramWidget(provider_id, self)
        top.addWidget(self._mono, 0, Qt.AlignmentFlag.AlignTop)

        self._name_lbl = QLabel(name, self)
        self._name_lbl.setFont(make_font(10, bold=True))
        self._name_lbl.setWordWrap(True)
        self._name_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._name_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
        top.addWidget(self._name_lbl, 1, Qt.AlignmentFlag.AlignVCenter)

        self._key_tag = QLabel("已填 Key", self)
        self._key_tag.setProperty("badge", "emerald")
        self._key_tag.hide()
        top.addWidget(self._key_tag, 0, Qt.AlignmentFlag.AlignTop)

        self._active_tag = QLabel("当前启用", self)
        self._active_tag.setProperty("badge", "engine")
        self._active_tag.hide()
        top.addWidget(self._active_tag, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(top)

        desc_lbl = QLabel(description, self)
        desc_lbl.setFont(make_font(9))
        desc_lbl.setWordWrap(True)
        desc_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        desc_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
        root.addWidget(desc_lbl)

        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(6)
        if badge:
            b_lbl = QLabel(badge, self)
            b_lbl.setProperty("badge", "style")
            meta.addWidget(b_lbl, 0, Qt.AlignmentFlag.AlignVCenter)

        price_lbl = QLabel(price_hint, self)
        price_lbl.setFont(make_font(8))
        price_lbl.setWordWrap(True)
        price_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        price_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        meta.addWidget(price_lbl, 1)
        root.addLayout(meta)

        self._apply_style()

    def set_flags(self, *, selected: Optional[bool] = None, active: Optional[bool] = None, has_key: Optional[bool] = None) -> None:
        if selected is not None:
            self._selected = selected
        if active is not None:
            self._active = active
            self._active_tag.setVisible(active)
        if has_key is not None:
            self._has_key = has_key
            self._key_tag.setVisible(has_key and not self._active)
        self._mono.set_active(self._active or self._selected)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            self.setStyleSheet(
                f"_ProviderCard {{ background-color: #FAFBFD; "
                f"border: 1.5px solid {STUDIO_THEME.ink}; border-radius: 12px; }}"
            )
        elif self._active:
            self.setStyleSheet(
                f"_ProviderCard {{ background-color: #FFFFFF; "
                f"border: 1.5px solid {STUDIO_THEME.accent}; border-radius: 12px; }}"
            )
        elif self._hovered:
            self.setStyleSheet(
                f"_ProviderCard {{ background-color: {STUDIO_THEME.subtle_bg}; "
                f"border: 1px solid {STUDIO_THEME.border_hover}; border-radius: 12px; }}"
            )
        else:
            self.setStyleSheet(
                f"_ProviderCard {{ background-color: #FFFFFF; "
                f"border: 1px solid {STUDIO_THEME.card_border}; border-radius: 12px; }}"
            )

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self._apply_style()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.provider_id)
        super().mousePressEvent(event)


class _QuickCorrectionDialog(QDialog):
    """一键将识别错词加入个人纠错词典的极简小弹窗。"""

    def __init__(self, sample_raw: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("一键添加纠错词")
        self.setFixedWidth(420)
        self.setStyleSheet(build_studio_qss())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)

        title = QLabel("添加固定纠错规则（下次识别自动替换）", self)
        title.setProperty("cardTitle", True)
        layout.addWidget(title)

        if sample_raw:
            snippet = sample_raw if len(sample_raw) <= 60 else sample_raw[:60] + "…"
            hint = QLabel(f"参考原稿：{snippet}", self)
            hint.setProperty("hintText", True)
            hint.setWordWrap(True)
            layout.addWidget(hint)

        self.wrong_edit = QLineEdit(self)
        self.wrong_edit.setPlaceholderText("识别错词（例如：黑钱、悠悠远程、精神）")
        layout.addWidget(self.wrong_edit)

        self.right_edit = QLineEdit(self)
        self.right_edit.setPlaceholderText("正确词（例如：费钱、UU 远程、精心）")
        layout.addWidget(self.right_edit)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        cancel_btn = QPushButton("取消", self)
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("加入纠错词典", self)
        ok_btn.setProperty("variant", "primary")
        ok_btn.clicked.connect(self._on_ok)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def _on_ok(self) -> None:
        if self.wrong_edit.text().strip() and self.right_edit.text().strip():
            self.accept()

    def pair(self) -> tuple[str, str]:
        return self.wrong_edit.text().strip(), self.right_edit.text().strip()


# =============================================================================
# 主窗口：Voice Flow CN Studio
# =============================================================================


class StudioMainWindow(QMainWindow):
    """Voice Flow CN Studio v2.0 桌面工作台主窗口。"""

    config_saved = Signal(object)
    hotwords_saved = Signal(list, dict, dict)
    quick_add_replacement_requested = Signal(str, str)
    test_ollama_requested = Signal(object)
    test_llm_provider_requested = Signal(str, object)
    test_asr_provider_requested = Signal(str, object)
    clear_history_requested = Signal()
    refresh_history_requested = Signal()
    record_hotkey_requested = Signal()
    record_hotkey_cancelled = Signal()
    bench_record_toggled = Signal()
    toggle_pause_requested = Signal()
    minimized_to_tray = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("StudioMainWindow")
        self.setWindowTitle("Voice Flow CN Studio — 中文 AI 语音排版工作台")
        self.setWindowIcon(build_app_icon())
        self.resize(1080, 720)
        self.setMinimumSize(940, 600)
        self.setFont(make_font(10))
        self.setStyleSheet(build_studio_qss())

        self._config: AppConfig = AppConfig()
        self._audio_devices: list[str] = []
        self._history_records: list[TranscriptRecord] = []
        self._force_quit = False
        self._paused = False
        self._bench_recording = False
        self._bench_last_raw = ""
        self._bench_last_final = ""

        # 当前页面选中项
        self._selected_asr_card_id: str = "local_sensevoice"
        self._selected_llm_card_id: str = "local_ollama"
        self._selected_style: str = PolishStyle.AI_PROMPT.value
        self._selected_trigger_mode: str = "hold"

        # 独立暂存的云端凭据草稿（切换卡片立即保存当前输入，互不覆盖）
        self._draft_llm_creds: dict[str, ProviderCredential] = {}
        self._draft_asr_creds: dict[str, ProviderCredential] = {}
        self._llm_key_visible = False
        self._asr_key_visible = False

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(lambda: self._toast_label.setText(""))

        self._build_ui()
        self.load_state(AppConfig(), [], {}, {}, [], [])
        self.select_page(0)

    # ------------------------------------------------------------------
    # 框架搭建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)

        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        right_col = QVBoxLayout()
        right_col.setContentsMargins(0, 0, 0, 0)
        right_col.setSpacing(0)

        self._stack = QStackedWidget(central)
        self._stack.addWidget(self._build_page_dashboard())   # 0
        self._stack.addWidget(self._build_page_asr())         # 1
        self._stack.addWidget(self._build_page_llm_hub())     # 2
        self._stack.addWidget(self._build_page_hotkey())      # 3
        self._stack.addWidget(self._build_page_dictionary())  # 4
        self._stack.addWidget(self._build_page_history())     # 5
        right_col.addWidget(self._stack, 1)

        right_col.addWidget(self._build_footer_bar())
        root.addLayout(right_col, 1)

    def _build_sidebar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("StudioSidebar")
        bar.setFixedWidth(216)

        layout = QVBoxLayout(bar)
        layout.setContentsMargins(14, 20, 14, 16)
        layout.setSpacing(4)

        # 顶部品牌区
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 12)
        brand_row.setSpacing(10)
        brand_row.addWidget(_StudioBrandMark(bar))

        brand_txt = QVBoxLayout()
        brand_txt.setContentsMargins(0, 0, 0, 0)
        brand_txt.setSpacing(1)
        title_lbl = QLabel("Voice Flow", bar)
        title_lbl.setFont(make_display_font(12, letter_spacing=0.1))
        sub_lbl = QLabel("中文声学排版工作台", bar)
        sub_lbl.setProperty("studioRailSub", True)
        brand_txt.addWidget(title_lbl)
        brand_txt.addWidget(sub_lbl)
        brand_row.addLayout(brand_txt, 1)
        layout.addLayout(brand_row)

        div = QFrame(bar)
        div.setFixedHeight(1)
        div.setStyleSheet(f"background-color: {STUDIO_THEME.sidebar_border}; border: none;")
        layout.addWidget(div)
        layout.addSpacing(10)

        nav_items: tuple[tuple[str, str], ...] = (
            ("dashboard", "  工作台"),
            ("asr", "  语音识别"),
            ("api", "  API 中心"),
            ("hotkey", "  快捷键与手感"),
            ("dictionary", "  纠错词典"),
            ("history", "  历史记录"),
        )
        self._nav_icon_names: list[str] = []
        self._nav_buttons: list[QPushButton] = []
        for idx, (icon_name, text) in enumerate(nav_items):
            btn = QPushButton(text, bar)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("studioNav", True)
            btn.setProperty("active", idx == 0)
            btn.setIconSize(QSize(16, 16))
            btn.setIcon(
                build_nav_icon(
                    icon_name,
                    STUDIO_THEME.text_primary if idx == 0 else STUDIO_THEME.text_muted,
                    size=16,
                )
            )
            btn.clicked.connect(lambda _c=False, i=idx: self.select_page(i))
            layout.addWidget(btn)
            self._nav_icon_names.append(icon_name)
            self._nav_buttons.append(btn)

        layout.addStretch(1)

        # 底部纯白悬浮实时状态坞
        dock = QFrame(bar)
        dock.setObjectName("SidebarDock")
        dock_layout = QVBoxLayout(dock)
        dock_layout.setContentsMargins(13, 12, 13, 12)
        dock_layout.setSpacing(8)

        asr_row = QHBoxLayout()
        asr_row.setSpacing(7)
        self._dock_asr_dot = _StatusDot(STUDIO_THEME.emerald, dock)
        self._dock_asr_lbl = QLabel("识别 · 本地 SenseVoice", dock)
        self._dock_asr_lbl.setFont(make_font(8))
        self._dock_asr_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
        asr_row.addWidget(self._dock_asr_dot)
        asr_row.addWidget(self._dock_asr_lbl, 1)
        dock_layout.addLayout(asr_row)

        llm_row = QHBoxLayout()
        llm_row.setSpacing(7)
        self._dock_llm_dot = _StatusDot(STUDIO_THEME.accent, dock)
        self._dock_llm_lbl = QLabel("排版 · 本地 Ollama", dock)
        self._dock_llm_lbl.setFont(make_font(8))
        self._dock_llm_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
        llm_row.addWidget(self._dock_llm_dot)
        llm_row.addWidget(self._dock_llm_lbl, 1)
        dock_layout.addLayout(llm_row)

        self._dock_hk_lbl = QLabel("热键  Ctrl + Space", dock)
        self._dock_hk_lbl.setFont(make_mono_font(8, bold=True))
        self._dock_hk_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
        dock_layout.addWidget(self._dock_hk_lbl)

        self._dock_pause_btn = QPushButton("暂停全局热键", dock)
        self._dock_pause_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._dock_pause_btn.setProperty("dockToggle", True)
        self._dock_pause_btn.setProperty("paused", False)
        self._dock_pause_btn.clicked.connect(self.toggle_pause_requested.emit)
        dock_layout.addWidget(self._dock_pause_btn)

        layout.addWidget(dock)
        return bar

    def _build_footer_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("StudioToastBar")
        bar.setFixedHeight(58)
        row = QHBoxLayout(bar)
        row.setContentsMargins(34, 10, 34, 10)
        row.setSpacing(12)

        self._toast_label = QLabel("按住 Ctrl + Space 说话，松手自动排版上屏", bar)
        self._toast_label.setFont(make_font(9))
        self._toast_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._toast_label.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        row.addWidget(self._toast_label, 1)

        save_btn = QPushButton("保存设置", bar)
        save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        save_btn.setProperty("variant", "primary")
        save_btn.setMinimumWidth(104)
        save_btn.clicked.connect(self._on_save_all)
        row.addWidget(save_btn)
        return bar

    def _make_scroll_page(self, title: str, subtitle: str) -> tuple[QScrollArea, QVBoxLayout, QHBoxLayout]:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = QWidget(scroll)
        inner.setObjectName("StudioPageContainer")
        vbox = QVBoxLayout(inner)
        vbox.setContentsMargins(34, 26, 34, 28)
        vbox.setSpacing(20)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 4)
        header.setSpacing(14)
        t_col = QVBoxLayout()
        t_col.setContentsMargins(0, 0, 0, 0)
        t_col.setSpacing(4)
        t_lbl = QLabel(title, inner)
        t_lbl.setProperty("pageTitle", True)
        s_lbl = QLabel(subtitle, inner)
        s_lbl.setProperty("pageSubtitle", True)
        s_lbl.setWordWrap(True)
        s_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        t_col.addWidget(t_lbl)
        t_col.addWidget(s_lbl)
        header.addLayout(t_col, 1)
        vbox.addLayout(header)

        scroll.setWidget(inner)
        return scroll, vbox, header

    # ------------------------------------------------------------------
    # Page 0: 工作台首页（极简声学工作室 + 实时延迟趋势图）
    # ------------------------------------------------------------------
    def _build_page_dashboard(self) -> QWidget:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        inner = QWidget(scroll)
        inner.setObjectName("StudioPageContainer")
        layout = QVBoxLayout(inner)
        layout.setContentsMargins(34, 20, 34, 24)
        layout.setSpacing(15)

        # 顶部极简标题栏：左侧主标题 + 当前链路副标，右侧分段引擎速切 + 键帽
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 2)
        header.setSpacing(14)

        t_col = QVBoxLayout()
        t_col.setContentsMargins(0, 0, 0, 0)
        t_col.setSpacing(4)
        t_lbl = QLabel("工作台", inner)
        t_lbl.setProperty("pageTitle", True)
        self._dash_pipeline_lbl = QLabel("本地 SenseVoice  →  本地 Ollama (qwen2.5:3b)", inner)
        self._dash_pipeline_lbl.setProperty("pageSubtitle", True)
        self._dash_pipeline_lbl.setWordWrap(True)
        self._dash_pipeline_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        t_col.addWidget(t_lbl)
        t_col.addWidget(self._dash_pipeline_lbl)
        header.addLayout(t_col, 1)

        seg = QFrame(inner)
        seg.setProperty("segmentTrack", True)
        seg_row = QHBoxLayout(seg)
        seg_row.setContentsMargins(3, 3, 3, 3)
        seg_row.setSpacing(2)

        self._quick_local_btn = QPushButton("本地", seg)
        self._quick_local_btn.setProperty("segmentBtn", True)
        self._quick_local_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._quick_local_btn.clicked.connect(lambda: self._quick_switch_mode("local_ollama"))

        self._quick_cloud_btn = QPushButton("云端 API", seg)
        self._quick_cloud_btn.setProperty("segmentBtn", True)
        self._quick_cloud_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._quick_cloud_btn.clicked.connect(self._quick_switch_cloud)

        self._quick_rules_btn = QPushButton("极速规则", seg)
        self._quick_rules_btn.setProperty("segmentBtn", True)
        self._quick_rules_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._quick_rules_btn.clicked.connect(lambda: self._quick_switch_mode("offline_rules"))

        for btn in (self._quick_local_btn, self._quick_cloud_btn, self._quick_rules_btn):
            seg_row.addWidget(btn)
        header.addWidget(seg, 0, Qt.AlignmentFlag.AlignVCenter)

        self._dash_hk_badge = QLabel("Ctrl + Space", inner)
        self._dash_hk_badge.setProperty("keycap", True)
        header.addWidget(self._dash_hk_badge, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        # 1. 核心视觉焦点：声学试说台
        bench_card = _Card(parent=inner)
        bench_card.body.setContentsMargins(20, 15, 20, 15)
        bench_card.body.setSpacing(11)
        b_head = QHBoxLayout()
        b_head.setContentsMargins(0, 0, 0, 0)
        b_head.setSpacing(8)
        b_title = QLabel("声学试说台", bench_card)
        b_title.setProperty("cardTitle", True)
        b_head.addWidget(b_title)
        b_head.addStretch(1)

        self._bench_fix_btn = QPushButton("+ 纠错入库", bench_card)
        self._bench_fix_btn.setProperty("variant", "ghost")
        self._bench_fix_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bench_fix_btn.clicked.connect(lambda: self._open_quick_correction(self._bench_last_raw))

        self._bench_copy_btn = QPushButton("复制结果", bench_card)
        self._bench_copy_btn.setProperty("variant", "softPrimary")
        self._bench_copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bench_copy_btn.clicked.connect(lambda: self._copy_text(self._bench_last_final, "已复制试说排版稿"))
        b_head.addWidget(self._bench_fix_btn)
        b_head.addWidget(self._bench_copy_btn)
        bench_card.body.addLayout(b_head)

        # 轻盈声学操控台（录音时自然切换黑曜石高对比舞台）
        self._bench_console = QFrame(bench_card)
        self._bench_console.setProperty("heroConsole", True)
        self._bench_console.setProperty("recording", False)
        c_row = QHBoxLayout(self._bench_console)
        c_row.setContentsMargins(14, 11, 16, 11)
        c_row.setSpacing(14)

        self._bench_btn = QPushButton("开始试说", self._bench_console)
        self._bench_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._bench_btn.setProperty("variant", "emerald")
        self._bench_btn.setMinimumWidth(116)
        self._bench_btn.setMinimumHeight(36)
        self._bench_btn.clicked.connect(self.bench_record_toggled.emit)
        c_row.addWidget(self._bench_btn)

        self._bench_meter = _AcousticMeterWidget(self._bench_console)
        c_row.addWidget(self._bench_meter, 1)

        self._bench_status_lbl = QLabel("待机就绪", self._bench_console)
        self._bench_status_lbl.setFont(make_mono_font(8, bold=True))
        self._bench_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        self._bench_status_lbl.setMinimumWidth(92)
        self._bench_status_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        c_row.addWidget(self._bench_status_lbl)
        bench_card.body.addWidget(self._bench_console)

        # 左右对照框（原稿陶瓷浅底 vs 排版稿纯白左钴蓝竖条）
        cmp_row = QHBoxLayout()
        cmp_row.setSpacing(12)

        raw_box = QFrame(bench_card)
        raw_box.setProperty("rawBox", True)
        rl = QVBoxLayout(raw_box)
        rl.setContentsMargins(14, 11, 14, 11)
        rl.setSpacing(5)
        rt = QLabel("语音原稿", raw_box)
        rt.setFont(make_font(8, bold=True))
        rt.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        self._bench_raw_lbl = QLabel("点击「开始试说」直接说话，无需切窗即可实时对比原稿与排版效果。", raw_box)
        self._bench_raw_lbl.setWordWrap(True)
        self._bench_raw_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._bench_raw_lbl.setMinimumHeight(42)
        self._bench_raw_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
        self._bench_raw_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rl.addWidget(rt)
        rl.addWidget(self._bench_raw_lbl)

        pol_box = QFrame(bench_card)
        pol_box.setProperty("polishedBox", True)
        pl = QVBoxLayout(pol_box)
        pl.setContentsMargins(14, 11, 14, 11)
        pl.setSpacing(5)
        pt = QLabel("排版结果", pol_box)
        pt.setFont(make_font(8, bold=True))
        pt.setStyleSheet(f"color: {STUDIO_THEME.accent}; background: transparent;")
        self._bench_final_lbl = QLabel("自动去口头禅、纠同音错字并整理分点后的文本将呈现在这里。", pol_box)
        self._bench_final_lbl.setWordWrap(True)
        self._bench_final_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._bench_final_lbl.setMinimumHeight(42)
        self._bench_final_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
        self._bench_final_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(pt)
        pl.addWidget(self._bench_final_lbl)

        cmp_row.addWidget(raw_box, 1)
        cmp_row.addWidget(pol_box, 1)
        bench_card.body.addLayout(cmp_row)

        # 6px 极简比例拆分条 + 耗时文字
        t_col_bar = QVBoxLayout()
        t_col_bar.setSpacing(6)
        self._bench_timing_lbl = QLabel("等待试说…  翡翠青 = 语音识别，钴蓝 = AI 排版", bench_card)
        self._bench_timing_lbl.setFont(make_mono_font(8))
        self._bench_timing_lbl.setWordWrap(True)
        self._bench_timing_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._bench_timing_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        self._bench_bar = _LatencyBreakdownBar(bench_card)
        t_col_bar.addWidget(self._bench_timing_lbl)
        t_col_bar.addWidget(self._bench_bar)
        bench_card.body.addLayout(t_col_bar)
        layout.addWidget(bench_card)

        # 2. 统一数据洞察卡：极简无框 3 列核心指标 + 16 句响应趋势堆叠柱状图
        telemetry_card = _Card(parent=inner)
        telemetry_card.body.setContentsMargins(20, 15, 20, 14)
        telemetry_card.body.setSpacing(11)

        kpi_row = QHBoxLayout()
        kpi_row.setContentsMargins(0, 0, 0, 0)
        kpi_row.setSpacing(0)
        self._stat_count_val = self._make_editorial_metric(kpi_row, "累计语音上屏", "0 次", "本地历史统计", telemetry_card, add_divider=True)
        self._stat_asr_val = self._make_editorial_metric(kpi_row, "平均语音识别", "-- ms", "本地 / 云端 ASR", telemetry_card, add_divider=True)
        self._stat_polish_val = self._make_editorial_metric(kpi_row, "平均排版润色", "-- ms", "短句直出 + 缓存加速", telemetry_card, add_divider=False)
        telemetry_card.body.addLayout(kpi_row)

        h_div = QFrame(telemetry_card)
        h_div.setFixedHeight(1)
        h_div.setStyleSheet("background-color: #F0F2F5; border: none;")
        telemetry_card.body.addWidget(h_div)

        chart_head = QHBoxLayout()
        chart_head.setContentsMargins(0, 0, 0, 0)
        chart_head.setSpacing(12)
        c_title = QLabel("近期响应速度趋势", telemetry_card)
        c_title.setFont(make_font(9, bold=True))
        c_title.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
        chart_head.addWidget(c_title)

        self._chart_hover_lbl = QLabel("", telemetry_card)
        self._chart_hover_lbl.setFont(make_mono_font(8))
        self._chart_hover_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._chart_hover_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
        chart_head.addWidget(self._chart_hover_lbl, 1)

        leg_asr_dot = _StatusDot(STUDIO_THEME.emerald, telemetry_card)
        leg_asr_lbl = QLabel("识别", telemetry_card)
        leg_asr_lbl.setFont(make_font(8))
        leg_asr_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        leg_pol_dot = _StatusDot(STUDIO_THEME.accent, telemetry_card)
        leg_pol_lbl = QLabel("排版", telemetry_card)
        leg_pol_lbl.setFont(make_font(8))
        leg_pol_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        chart_head.addWidget(leg_asr_dot)
        chart_head.addWidget(leg_asr_lbl)
        chart_head.addSpacing(4)
        chart_head.addWidget(leg_pol_dot)
        chart_head.addWidget(leg_pol_lbl)
        telemetry_card.body.addLayout(chart_head)

        self._latency_chart = _LatencyChartWidget(telemetry_card)
        self._latency_chart.hover_changed.connect(self._chart_hover_lbl.setText)
        telemetry_card.body.addWidget(self._latency_chart)
        layout.addWidget(telemetry_card)

        # 3. 极简无框分隔线最近记录列表
        rc_head = QHBoxLayout()
        rc_head.setContentsMargins(2, 2, 2, 0)
        rc_title = QLabel("最近上屏", inner)
        rc_title.setProperty("cardTitle", True)
        rc_all_btn = QPushButton("全部历史", inner)
        rc_all_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        rc_all_btn.setProperty("variant", "ghost")
        rc_all_btn.clicked.connect(lambda: self.select_page(5))
        rc_head.addWidget(rc_title)
        rc_head.addStretch(1)
        rc_head.addWidget(rc_all_btn)
        layout.addLayout(rc_head)

        self._recent_container = QWidget(inner)
        self._recent_layout = QVBoxLayout(self._recent_container)
        self._recent_layout.setContentsMargins(0, 0, 0, 0)
        self._recent_layout.setSpacing(0)
        layout.addWidget(self._recent_container)

        layout.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _make_editorial_metric(
        self,
        parent_row: QHBoxLayout,
        label: str,
        value: str,
        sub: str,
        parent: QWidget,
        *,
        add_divider: bool,
    ) -> QLabel:
        box = QWidget(parent)
        vl = QVBoxLayout(box)
        vl.setContentsMargins(6 if not add_divider else 2, 2, 16, 2)
        vl.setSpacing(3)
        l_lbl = QLabel(label, box)
        l_lbl.setProperty("hintText", True)
        v_lbl = QLabel(value, box)
        v_lbl.setFont(make_display_font(20, letter_spacing=-0.4))
        v_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
        s_lbl = QLabel(sub, box)
        s_lbl.setFont(make_font(8))
        s_lbl.setWordWrap(True)
        s_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        s_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        vl.addWidget(l_lbl)
        vl.addWidget(v_lbl)
        vl.addWidget(s_lbl)
        parent_row.addWidget(box, 1)
        if add_divider:
            vdiv = QFrame(parent)
            vdiv.setFixedWidth(1)
            vdiv.setStyleSheet("background-color: #F0F2F5; border: none; margin-top: 6px; margin-bottom: 6px;")
            parent_row.addWidget(vdiv)
            parent_row.addSpacing(16)
        return v_lbl

    # ------------------------------------------------------------------
    # Page 1: 语音识别引擎（ASR Center）
    # ------------------------------------------------------------------
    def _build_page_asr(self) -> QWidget:
        page, layout, _ = self._make_scroll_page(
            "语音识别引擎（ASR）",
            "本地免费极速识别与云端高精识别一键切换，彻底解决同音偏差与英文连读误识",
        )

        grid_card = _Card("选择语音识别服务", "点击卡片查看详情并一键启用；各云端厂商的 API Key 独立保存、切换不丢失。", parent=page)
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._asr_cards: dict[str, _ProviderCard] = {}
        for idx, preset in enumerate(ASR_PRESETS):
            card = _ProviderCard(
                provider_id=preset.id,
                name=preset.name,
                badge=preset.badge,
                description=preset.description,
                price_hint=preset.price_hint,
                parent=grid_card,
            )
            card.clicked.connect(self._on_asr_card_clicked)
            grid.addWidget(card, idx // 2, idx % 2)
            self._asr_cards[preset.id] = card
        grid_card.body.addLayout(grid)
        layout.addWidget(grid_card)

        # 选中 ASR 详情与独立凭据卡
        self._asr_detail_card = _Card("当前选中识别引擎配置", parent=page)
        self._asr_detail_title = QLabel("本地 SenseVoiceSmall（离线免费）", self._asr_detail_card)
        self._asr_detail_title.setFont(make_font(10, bold=True))
        self._asr_detail_title.setWordWrap(True)
        self._asr_detail_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._asr_detail_card.body.addWidget(self._asr_detail_title)

        self._asr_cloud_panel = QWidget(self._asr_detail_card)
        cp = QVBoxLayout(self._asr_cloud_panel)
        cp.setContentsMargins(0, 0, 0, 0)
        cp.setSpacing(10)

        key_row = self._make_form_row("API Key", self._asr_cloud_panel)
        self._asr_key_edit = QLineEdit(self._asr_cloud_panel)
        self._asr_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._asr_key_edit.setPlaceholderText("粘贴该厂商的 API Key（仅保存在本机 data/config.json）")
        self._asr_key_toggle = QPushButton("显示", self._asr_cloud_panel)
        self._asr_key_toggle.setFixedWidth(64)
        self._asr_key_toggle.clicked.connect(self._toggle_asr_key_vis)
        key_row.addWidget(self._asr_key_edit, 1)
        key_row.addWidget(self._asr_key_toggle)
        cp.addLayout(key_row)

        url_row = self._make_form_row("接口地址", self._asr_cloud_panel)
        self._asr_url_edit = QLineEdit(self._asr_cloud_panel)
        self._asr_url_edit.setFont(make_mono_font(9))
        url_row.addWidget(self._asr_url_edit, 1)
        cp.addLayout(url_row)

        model_row = self._make_form_row("识别模型", self._asr_cloud_panel)
        self._asr_model_combo = StyledComboBox(self._asr_cloud_panel)
        self._asr_model_combo.setEditable(True)
        model_row.addWidget(self._asr_model_combo, 1)
        cp.addLayout(model_row)
        self._asr_detail_card.body.addWidget(self._asr_cloud_panel)

        asr_act = QHBoxLayout()
        asr_act.setSpacing(10)
        self._asr_test_btn = QPushButton("测试语音接口", self._asr_detail_card)
        self._asr_test_btn.setProperty("variant", "softPrimary")
        self._asr_test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._asr_test_btn.clicked.connect(self._on_test_asr_clicked)

        self._asr_enable_btn = QPushButton("保存并启用此识别引擎", self._asr_detail_card)
        self._asr_enable_btn.setProperty("variant", "primary")
        self._asr_enable_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._asr_enable_btn.clicked.connect(self._on_enable_selected_asr)

        self._asr_status_lbl = QLabel("已内置离线 SenseVoiceSmall INT8 + Silero VAD", self._asr_detail_card)
        self._asr_status_lbl.setProperty("hintText", True)
        self._asr_status_lbl.setWordWrap(True)

        asr_act.addWidget(self._asr_test_btn)
        asr_act.addWidget(self._asr_enable_btn)
        asr_act.addWidget(self._asr_status_lbl, 1)
        self._asr_detail_card.body.addLayout(asr_act)
        layout.addWidget(self._asr_detail_card)

        # 预处理与本地提速卡
        opt_card = _Card("识别提速与异常兜底", parent=page)
        self._asr_trim_cb = ModernCheckBox("自动裁剪录音首尾静音（加速识别并减少空白幻觉字）", opt_card)
        self._asr_fallback_cb = ModernCheckBox("云端 ASR 超时、断网或未填 Key 时，自动回退本地 SenseVoice", opt_card)
        opt_card.body.addWidget(self._asr_trim_cb)
        opt_card.body.addWidget(self._asr_fallback_cb)

        th_row = self._make_form_row("本地 CPU 线程", opt_card, label_w=110)
        self._asr_threads_spin = StyledSpinBox(opt_card)
        self._asr_threads_spin.setRange(1, 16)
        self._asr_threads_spin.setSuffix(" 线程")
        self._asr_threads_spin.setFixedWidth(128)
        th_hint = QLabel("推荐 4 线程（速度与 CPU 占用均衡）", opt_card)
        th_hint.setProperty("hintText", True)
        th_hint.setWordWrap(True)
        th_hint.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        th_row.addWidget(self._asr_threads_spin)
        th_row.addWidget(th_hint, 1)
        opt_card.body.addLayout(th_row)
        layout.addWidget(opt_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 2: API 与排版中心（LLM Hub）
    # ------------------------------------------------------------------
    def _build_page_llm_hub(self) -> QWidget:
        page, layout, _ = self._make_scroll_page(
            "API 与排版中心",
            "内置主流国产与海外模型预设，贴入 API Key 即可一键启用；各厂商 Key 独立保存互不覆盖",
        )

        wall_card = _Card("一键选择排版润色引擎（支持本地离线与云端高速 API）", parent=page)
        grid = QGridLayout()
        grid.setSpacing(10)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        self._llm_cards: dict[str, _ProviderCard] = {}
        for idx, preset in enumerate(LLM_PRESETS):
            card = _ProviderCard(
                provider_id=preset.id,
                name=preset.name,
                badge=preset.badge,
                description=preset.description,
                price_hint=preset.price_hint,
                parent=wall_card,
            )
            card.clicked.connect(self._on_llm_card_clicked)
            grid.addWidget(card, idx // 2, idx % 2)
            self._llm_cards[preset.id] = card
        wall_card.body.addLayout(grid)
        layout.addWidget(wall_card)

        # 厂商专属配置与一键启用卡
        self._llm_detail_card = _Card("选中服务配置与连接测试", parent=page)
        self._llm_detail_title = QLabel("本地 Ollama（离线免费）", self._llm_detail_card)
        self._llm_detail_title.setFont(make_font(10, bold=True))
        self._llm_detail_title.setWordWrap(True)
        self._llm_detail_title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._llm_detail_card.body.addWidget(self._llm_detail_title)

        # 子面板 A：Ollama 专属配置
        self._ollama_panel = QWidget(self._llm_detail_card)
        op = QVBoxLayout(self._ollama_panel)
        op.setContentsMargins(0, 0, 0, 0)
        op.setSpacing(10)

        ol_u = self._make_form_row("服务地址", self._ollama_panel)
        self._ollama_url_edit = QLineEdit(self._ollama_panel)
        self._ollama_url_edit.setFont(make_mono_font(9))
        ol_u.addWidget(self._ollama_url_edit, 1)
        op.addLayout(ol_u)

        ol_m = self._make_form_row("本地模型", self._ollama_panel)
        self._ollama_model_combo = StyledComboBox(self._ollama_panel)
        self._ollama_model_combo.setEditable(True)
        for m in get_llm_preset("local_ollama").models:
            self._ollama_model_combo.addItem(m)
        ol_m.addWidget(self._ollama_model_combo, 1)
        op.addLayout(ol_m)

        ol_tune = QHBoxLayout()
        ol_tune.setSpacing(16)
        t_lbl = QLabel("超时时间", self._ollama_panel)
        t_lbl.setProperty("fieldLabel", True)
        t_lbl.setFixedWidth(92)
        self._ollama_timeout_spin = StyledDoubleSpinBox(self._ollama_panel)
        self._ollama_timeout_spin.setRange(2.0, 120.0)
        self._ollama_timeout_spin.setSingleStep(1.0)
        self._ollama_timeout_spin.setDecimals(1)
        self._ollama_timeout_spin.setSuffix(" 秒")
        self._ollama_timeout_spin.setFixedWidth(128)

        ctx_lbl = QLabel("上下文窗口", self._ollama_panel)
        ctx_lbl.setProperty("fieldLabel", True)
        self._ollama_ctx_combo = StyledComboBox(self._ollama_panel)
        self._ollama_ctx_combo.addItem("1024（推荐，最快最省显存）", 1024)
        self._ollama_ctx_combo.addItem("2048（均衡）", 2048)
        self._ollama_ctx_combo.addItem("4096（长段落）", 4096)
        self._ollama_ctx_combo.setMinimumWidth(210)

        ol_tune.addWidget(t_lbl)
        ol_tune.addWidget(self._ollama_timeout_spin)
        ol_tune.addWidget(ctx_lbl)
        ol_tune.addWidget(self._ollama_ctx_combo)
        ol_tune.addStretch(1)
        op.addLayout(ol_tune)
        self._llm_detail_card.body.addWidget(self._ollama_panel)

        # 子面板 B：云端 API 通用配置（按当前选中厂商独立存取）
        self._cloud_llm_panel = QWidget(self._llm_detail_card)
        clp = QVBoxLayout(self._cloud_llm_panel)
        clp.setContentsMargins(0, 0, 0, 0)
        clp.setSpacing(10)

        ck = self._make_form_row("API Key", self._cloud_llm_panel)
        self._llm_key_edit = QLineEdit(self._cloud_llm_panel)
        self._llm_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._llm_key_edit.setPlaceholderText("sk-...（每个厂商独立保存，切换不丢失）")
        self._llm_key_toggle = QPushButton("显示", self._cloud_llm_panel)
        self._llm_key_toggle.setFixedWidth(64)
        self._llm_key_toggle.clicked.connect(self._toggle_llm_key_vis)
        ck.addWidget(self._llm_key_edit, 1)
        ck.addWidget(self._llm_key_toggle)
        clp.addLayout(ck)

        cu = self._make_form_row("Base URL", self._cloud_llm_panel)
        self._llm_url_edit = QLineEdit(self._cloud_llm_panel)
        self._llm_url_edit.setFont(make_mono_font(9))
        cu.addWidget(self._llm_url_edit, 1)
        clp.addLayout(cu)

        cm = self._make_form_row("推荐模型", self._cloud_llm_panel)
        self._llm_model_combo = StyledComboBox(self._cloud_llm_panel)
        self._llm_model_combo.setEditable(True)
        cm.addWidget(self._llm_model_combo, 1)
        clp.addLayout(cm)
        self._llm_detail_card.body.addWidget(self._cloud_llm_panel)

        # 子面板 C：离线规则说明
        self._rules_hint_lbl = QLabel(
            "极速离线规则模式跳过大模型，直接用本地规则去口头禅 + 个人热词表纠错，端到端仅需 ~0.1~0.2 秒。",
            self._llm_detail_card,
        )
        self._rules_hint_lbl.setProperty("hintText", True)
        self._rules_hint_lbl.setWordWrap(True)
        self._llm_detail_card.body.addWidget(self._rules_hint_lbl)

        # 操作行
        llm_act = QHBoxLayout()
        llm_act.setSpacing(10)
        self._llm_test_btn = QPushButton("测试连接", self._llm_detail_card)
        self._llm_test_btn.setProperty("variant", "softPrimary")
        self._llm_test_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._llm_test_btn.clicked.connect(self._on_test_llm_clicked)

        self._llm_enable_btn = QPushButton("保存并设为当前主力", self._llm_detail_card)
        self._llm_enable_btn.setProperty("variant", "primary")
        self._llm_enable_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._llm_enable_btn.clicked.connect(self._on_enable_selected_llm)

        self._llm_status_lbl = QLabel("未测试（可直接测试连接，再一键设为当前主力）", self._llm_detail_card)
        self._llm_status_lbl.setProperty("hintText", True)
        self._llm_status_lbl.setWordWrap(True)

        llm_act.addWidget(self._llm_test_btn)
        llm_act.addWidget(self._llm_enable_btn)
        llm_act.addWidget(self._llm_status_lbl, 1)
        self._llm_detail_card.body.addLayout(llm_act)
        layout.addWidget(self._llm_detail_card)

        # 风格与提速开关卡
        style_card = _Card("中文排版风格与提速策略", parent=page)
        self._style_cards: dict[str, SelectionCard] = {}
        for val, title, desc, badge, accent in (
            (
                PolishStyle.AI_PROMPT.value,
                "给 AI 提需求（默认）",
                "去语气词 + 按语境修同音错字 + 自动纠口误分点，严禁模型回答你的需求",
                "默认",
                True,
            ),
            (
                PolishStyle.DAILY_CHAT.value,
                "日常清晰口语",
                "适合微信/飞书聊天，去口头禅与明显错字，保留自然口吻不强行分条",
                "",
                False,
            ),
            (
                PolishStyle.LITERAL_CLEAN.value,
                "轻度清洗",
                "最小改动，仅清理明显犹豫词与整理标点空格",
                "",
                False,
            ),
        ):
            sc = SelectionCard(val, title, desc, badge=badge, badge_accent=accent, parent=style_card)
            sc.clicked.connect(self._select_style)
            style_card.body.addWidget(sc)
            self._style_cards[val] = sc

        self._short_direct_cb = ModernCheckBox(
            "超短句（≤4 字）直接规则秒出，提速且防小模型误改短句",
            style_card,
        )
        self._fallback_rules_cb = ModernCheckBox(
            "大模型超时、断网或异常时，自动回退离线规则直出（绝不丢字）",
            style_card,
        )
        style_card.body.addWidget(self._short_direct_cb)
        style_card.body.addWidget(self._fallback_rules_cb)
        layout.addWidget(style_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 3: 快捷键与手感
    # ------------------------------------------------------------------
    def _build_page_hotkey(self) -> QWidget:
        page, layout, _ = self._make_scroll_page(
            "快捷键与手感",
            "自定义全局呼出快捷键、锁麦手势、麦克风与桌面窗口驻留偏好",
        )

        hk_card = _Card("全局触发快捷键", parent=page)
        self._hotkey_widget = HotkeyRecorderWidget(parent=hk_card)
        self._hotkey_widget.record_requested.connect(self.record_hotkey_requested.emit)
        self._hotkey_widget.record_cancelled.connect(self.record_hotkey_cancelled.emit)
        hk_card.body.addWidget(self._hotkey_widget)

        tip = QFrame(hk_card)
        tip.setProperty("tipBox", True)
        tl = QVBoxLayout(tip)
        tl.setContentsMargins(12, 9, 12, 9)
        t_lbl = QLabel(
            "使用说明：当前默认 Ctrl + Space（Ctrl + 空格键，底层钩子自动拦截空格不会误切输入法）。"
            "长段口述时按住主热键轻按 Tab 锁麦免按住，说完再按主热键上屏或按 Esc 取消。",
            tip,
        )
        t_lbl.setProperty("tipText", True)
        t_lbl.setWordWrap(True)
        tl.addWidget(t_lbl)
        hk_card.body.addWidget(tip)
        layout.addWidget(hk_card)

        mode_card = _Card("触发模式与锁麦设置", parent=page)
        m_row = QHBoxLayout()
        m_row.setSpacing(10)
        self._trigger_cards: dict[str, SelectionCard] = {}
        for val, title, desc, badge, acc in (
            ("hold", "按住说话，松手出字", "像对讲机一样按住录音，松手自动排版上屏", "推荐", True),
            ("toggle", "按一下开始，再按结束", "轻按开关录音，适合习惯免按住的长句口述", "", False),
        ):
            c = SelectionCard(val, title, desc, badge=badge, badge_accent=acc, parent=mode_card)
            c.clicked.connect(self._select_trigger_mode)
            m_row.addWidget(c, 1)
            self._trigger_cards[val] = c
        mode_card.body.addLayout(m_row)

        lock_row = self._make_form_row("按住时锁麦键", mode_card, label_w=112)
        self._lock_key_combo = StyledComboBox(mode_card)
        self._lock_key_combo.addItem("Tab（制表键，配合 Ctrl + Space 推荐）", "tab")
        self._lock_key_combo.addItem("Space（空格键）", "space")
        self._lock_key_combo.addItem("无（禁用锁麦）", "")
        self._lock_key_combo.setMinimumWidth(260)
        lock_row.addWidget(self._lock_key_combo)
        lock_row.addStretch(1)
        mode_card.body.addLayout(lock_row)

        hold_row = self._make_form_row("最短防误触时长", mode_card, label_w=112)
        self._min_hold_spin = StyledSpinBox(mode_card)
        self._min_hold_spin.setRange(80, 1500)
        self._min_hold_spin.setSingleStep(20)
        self._min_hold_spin.setSuffix(" ms")
        self._min_hold_spin.setFixedWidth(128)
        hold_hint = QLabel("按键时长短于该值自动忽略", mode_card)
        hold_hint.setProperty("hintText", True)
        hold_row.addWidget(self._min_hold_spin)
        hold_row.addWidget(hold_hint, 1)
        mode_card.body.addLayout(hold_row)
        layout.addWidget(mode_card)

        io_card = _Card("麦克风、悬浮胶囊与窗口驻留", parent=page)
        mic_row = self._make_form_row("输入麦克风", io_card, label_w=112)
        self._mic_combo = StyledComboBox(io_card)
        mic_row.addWidget(self._mic_combo, 1)
        io_card.body.addLayout(mic_row)

        self._restore_clipboard_cb = ModernCheckBox("文字上屏后自动恢复原剪贴板内容", io_card)
        self._show_capsule_cb = ModernCheckBox("说话时在屏幕底部显示不抢焦点的动态波形胶囊", io_card)
        self._open_on_start_cb = ModernCheckBox("双击桌面快捷方式启动时，直接打开本工作台主窗口", io_card)
        self._min_to_tray_cb = ModernCheckBox("点击窗口右上角关闭 × 时，自动最小化到右下角托盘继续后台待机", io_card)
        for cb in (self._restore_clipboard_cb, self._show_capsule_cb, self._open_on_start_cb, self._min_to_tray_cb):
            io_card.body.addWidget(cb)
        layout.addWidget(io_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 4: 热词与纠错词典
    # ------------------------------------------------------------------
    def _build_page_dictionary(self) -> QWidget:
        page, layout, _ = self._make_scroll_page(
            "热词与纠错词典",
            "把常说的技术词、人名和容易听错的同音词放进来，越用越准",
        )

        hw_card = _Card("专业热词表", "每行一个词条（如 DeepSeek、Prompt、JSON、UU 远程），同时喂给排版模型并保护大小写。", parent=page)
        self._hotwords_edit = QPlainTextEdit(hw_card)
        self._hotwords_edit.setMinimumHeight(110)
        self._hotwords_edit.setMaximumHeight(156)
        hw_card.body.addWidget(self._hotwords_edit)
        layout.addWidget(hw_card)

        exact_card = _Card(parent=page)
        eh = QHBoxLayout()
        el = QLabel("固定错词替换（精确匹配）", exact_card)
        el.setProperty("cardTitle", True)
        ea = QPushButton("新增一行", exact_card)
        ea.setProperty("variant", "softPrimary")
        ea.setCursor(Qt.CursorShape.PointingHandCursor)
        ed = QPushButton("删除选中", exact_card)
        ed.setProperty("variant", "dangerGhost")
        ed.setCursor(Qt.CursorShape.PointingHandCursor)
        eh.addWidget(el)
        eh.addStretch(1)
        eh.addWidget(ea)
        eh.addWidget(ed)
        exact_card.body.addLayout(eh)
        self._exact_table = self._create_pair_table("识别错词", "正确词", exact_card)
        ea.clicked.connect(lambda: self._add_table_row(self._exact_table))
        ed.clicked.connect(lambda: self._delete_selected_rows(self._exact_table))
        exact_card.body.addWidget(self._exact_table)
        layout.addWidget(exact_card)

        py_card = _Card(parent=page)
        ph = QHBoxLayout()
        pl = QLabel("拼音同音替换（≥2 汉字自动纠偏）", py_card)
        pl.setProperty("cardTitle", True)
        pa = QPushButton("新增一行", py_card)
        pa.setProperty("variant", "softPrimary")
        pa.setCursor(Qt.CursorShape.PointingHandCursor)
        pd = QPushButton("删除选中", py_card)
        pd.setProperty("variant", "dangerGhost")
        pd.setCursor(Qt.CursorShape.PointingHandCursor)
        ph.addWidget(pl)
        ph.addStretch(1)
        ph.addWidget(pa)
        ph.addWidget(pd)
        py_card.body.addLayout(ph)
        self._pinyin_table = self._create_pair_table("同音错词", "正确词", py_card)
        pa.clicked.connect(lambda: self._add_table_row(self._pinyin_table))
        pd.clicked.connect(lambda: self._delete_selected_rows(self._pinyin_table))
        py_card.body.addWidget(self._pinyin_table)
        layout.addWidget(py_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Page 5: 历史对照记录
    # ------------------------------------------------------------------
    def _build_page_history(self) -> QWidget:
        page, layout, header = self._make_scroll_page(
            "历史对照记录",
            "查看每句话的识别原稿、AI 排版稿与耗时，看到错字可直接一键加入纠错词典",
        )

        ref_btn = QPushButton("刷新", page)
        ref_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        ref_btn.clicked.connect(self.refresh_history_requested.emit)
        clr_btn = QPushButton("清空历史", page)
        clr_btn.setProperty("variant", "dangerGhost")
        clr_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        clr_btn.clicked.connect(self.clear_history_requested.emit)
        header.addWidget(ref_btn)
        header.addWidget(clr_btn)

        self._history_list_container = QWidget(page)
        self._history_list_layout = QVBoxLayout(self._history_list_container)
        self._history_list_layout.setContentsMargins(0, 0, 0, 0)
        self._history_list_layout.setSpacing(12)
        layout.addWidget(self._history_list_container)
        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # 公开接口实现（供 controller.py 驱动）
    # ------------------------------------------------------------------
    def load_state(
        self,
        config: AppConfig,
        hotwords: list[str],
        exact_replacements: dict[str, str],
        pinyin_replacements: dict[str, str],
        history_records: list[TranscriptRecord],
        audio_devices: list[str],
    ) -> None:
        self._config = deepcopy(config)
        self._audio_devices = list(audio_devices or [])
        self._draft_llm_creds = deepcopy(self._config.llm_providers)
        self._draft_asr_creds = deepcopy(self._config.asr.providers)

        # 确定默认选中的 ASR 与 LLM 卡片
        if self._config.asr.engine == AsrEngine.CLOUD_API.value:
            self._selected_asr_card_id = self._config.asr.cloud_provider
        else:
            self._selected_asr_card_id = "local_sensevoice"
        self._selected_llm_card_id = self._config.active_llm_provider or "local_ollama"

        # 填充各页控件
        self._apply_asr_controls()
        self._apply_llm_controls()
        self._apply_hotkey_controls()

        self._hotwords_edit.setPlainText("\n".join(str(w).strip() for w in (hotwords or []) if str(w).strip()))
        self._populate_pair_table(self._exact_table, exact_replacements or {})
        self._populate_pair_table(self._pinyin_table, pinyin_replacements or {})

        self.update_history(history_records or [])
        self._sync_summary_badges()

    def update_history(self, history_records: list[TranscriptRecord]) -> None:
        self._history_records = list(history_records or [])
        self._rebuild_stats_and_recent()
        self._rebuild_history_list()

    def set_app_state(self, state: AppState, message: str = "", paused: bool = False) -> None:
        self._paused = bool(paused)
        self._dock_pause_btn.setText("恢复全局热键" if self._paused else "暂停全局热键")
        self._dock_pause_btn.setProperty("paused", self._paused)
        _refresh_style(self._dock_pause_btn)

        if state == AppState.ERROR:
            self._dock_asr_dot.set_color("#EF4444")
        elif self._paused:
            self._dock_asr_dot.set_color("#94A3B8")
        elif state in (AppState.LISTENING, AppState.LOCKED):
            self._dock_asr_dot.set_color("#10B981")
        else:
            self._dock_asr_dot.set_color("#10B981")

        if message:
            self._toast_label.setText(message)

    def set_bench_audio_level(self, level: float) -> None:
        self._bench_meter.set_level(level)

    def set_bench_recording(self, recording: bool, status_text: str = "") -> None:
        self._bench_recording = bool(recording)
        self._bench_meter.set_recording(self._bench_recording)
        self._bench_console.setProperty("recording", self._bench_recording)
        _refresh_style(self._bench_console)
        if self._bench_recording:
            self._bench_btn.setText("停止并测速")
            self._bench_btn.setProperty("variant", "danger")
            self._bench_status_lbl.setText(status_text or "正在收音…")
            self._bench_status_lbl.setStyleSheet("color: #5EEAD4; background: transparent;")
        else:
            self._bench_btn.setText("开始试说")
            self._bench_btn.setProperty("variant", "emerald")
            self._bench_status_lbl.setText(status_text or "待机就绪")
            self._bench_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
        _refresh_style(self._bench_btn)

    def set_bench_result(
        self,
        raw_text: str,
        final_text: str,
        asr_ms: int,
        polish_ms: int,
        asr_engine: str,
        polish_engine: str,
        fallback_note: str = "",
    ) -> None:
        self._bench_last_raw = raw_text or ""
        self._bench_last_final = final_text or ""
        self._bench_raw_lbl.setText(raw_text or "（未检测到清晰语音）")
        self._bench_final_lbl.setText(final_text or "（无排版输出）")
        self._bench_bar.set_timings(asr_ms, polish_ms)
        total = max(0, int(asr_ms)) + max(0, int(polish_ms))
        note = f"  |  {fallback_note}" if fallback_note else ""
        self._bench_timing_lbl.setText(
            f"总耗时 {total} ms  =  识别 {asr_ms} ms（{_short_badge_name(_asr_display_name(asr_engine))}）"
            f" + 排版 {polish_ms} ms（{_short_badge_name(_engine_display_name(polish_engine))}）{note}"
        )
        self._bench_status_lbl.setText(f"完成 {total}ms")
        self._bench_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.emerald_text}; background: transparent;")

    def set_ollama_status(self, ok: bool, message: str) -> None:
        self.set_llm_test_status("local_ollama", ok, message)

    def set_llm_test_status(self, provider_id: str, ok: bool, message: str) -> None:
        if self._selected_llm_card_id != provider_id:
            return
        prefix = "✓ " if ok else "✕ "
        color = STUDIO_THEME.emerald_text if ok else STUDIO_THEME.danger_text
        self._llm_status_lbl.setText(f"{prefix}{message}")
        self._llm_status_lbl.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")

    def set_asr_test_status(self, provider_id: str, ok: bool, message: str) -> None:
        if self._selected_asr_card_id != provider_id:
            return
        prefix = "✓ " if ok else "✕ "
        color = STUDIO_THEME.emerald_text if ok else STUDIO_THEME.danger_text
        self._asr_status_lbl.setText(f"{prefix}{message}")
        self._asr_status_lbl.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")

    def set_captured_hotkey(self, keys: list[str]) -> None:
        self._hotkey_widget.set_recording_state(False, emit_cancel=False)
        if keys:
            self._hotkey_widget.set_keys(keys)

    def cancel_hotkey_recording(self, emit_cancel: bool = False) -> None:
        if self._hotkey_widget.is_recording():
            self._hotkey_widget.set_recording_state(False, emit_cancel=emit_cancel)

    def select_page(self, index: int) -> None:
        if not (0 <= index < self._stack.count()):
            return
        self._stack.setCurrentIndex(index)
        for idx, btn in enumerate(self._nav_buttons):
            is_active = idx == index
            btn.setProperty("active", is_active)
            if idx < len(self._nav_icon_names):
                btn.setIcon(
                    build_nav_icon(
                        self._nav_icon_names[idx],
                        STUDIO_THEME.text_primary if is_active else STUDIO_THEME.text_muted,
                        size=16,
                    )
                )
            _refresh_style(btn)

    def prepare_quit(self) -> None:
        self._force_quit = True

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.cancel_hotkey_recording(emit_cancel=True)
        if not self._force_quit and self._min_to_tray_cb.isChecked():
            event.ignore()
            self.hide()
            self.minimized_to_tray.emit()
            return
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # 配置采集与草稿管理
    # ------------------------------------------------------------------
    def _flush_current_provider_drafts(self) -> None:
        """把当前界面上编辑中的云端 ASR / LLM 凭据刷回独立字典，切换卡片绝不丢 Key。"""
        asr_preset = get_asr_preset(self._selected_asr_card_id)
        if asr_preset.engine_type == AsrEngine.CLOUD_API.value:
            self._draft_asr_creds[asr_preset.id] = ProviderCredential(
                base_url=self._asr_url_edit.text().strip() or asr_preset.base_url,
                api_key=self._asr_key_edit.text().strip(),
                model=self._asr_model_combo.currentText().strip() or asr_preset.default_model,
                timeout_sec=self._draft_asr_creds.get(asr_preset.id, ProviderCredential()).timeout_sec or 15.0,
            )

        llm_preset = get_llm_preset(self._selected_llm_card_id)
        if llm_preset.engine_type == PolishEngine.DEEPSEEK_API.value:
            self._draft_llm_creds[llm_preset.id] = ProviderCredential(
                base_url=self._llm_url_edit.text().strip() or llm_preset.base_url,
                api_key=self._llm_key_edit.text().strip(),
                model=self._llm_model_combo.currentText().strip() or llm_preset.default_model,
                timeout_sec=self._draft_llm_creds.get(llm_preset.id, ProviderCredential()).timeout_sec or 10.0,
            )

    def build_config_from_ui(self) -> AppConfig:
        self._flush_current_provider_drafts()
        base = deepcopy(self._config)
        lock_key = str(self._lock_key_combo.currentData() or "")
        selected_mic = str(self._mic_combo.currentData() or "")
        num_ctx = int(self._ollama_ctx_combo.currentData() or 1024)

        cfg = AppConfig(
            hotkey=HotkeyConfig(
                mode=self._selected_trigger_mode,
                keys=self._hotkey_widget.get_keys(),
                lock_key=lock_key,
                min_hold_ms=int(self._min_hold_spin.value()),
            ),
            polish_engine=base.polish_engine,
            polish_style=self._selected_style,
            active_llm_provider=base.active_llm_provider,
            ollama=OllamaConfig(
                base_url=self._ollama_url_edit.text().strip() or "http://127.0.0.1:11434",
                model=self._ollama_model_combo.currentText().strip() or "qwen2.5:3b",
                timeout_sec=float(self._ollama_timeout_spin.value()),
                keep_alive=base.ollama.keep_alive,
            ),
            api=deepcopy(base.api),
            llm_providers=deepcopy(self._draft_llm_creds),
            asr=AsrConfig(
                engine=base.asr.engine,
                cloud_provider=base.asr.cloud_provider,
                trim_silence=self._asr_trim_cb.isChecked(),
                fallback_to_local=self._asr_fallback_cb.isChecked(),
                providers=deepcopy(self._draft_asr_creds),
            ),
            audio_device=selected_mic,
            asr_num_threads=int(self._asr_threads_spin.value()),
            restore_clipboard=self._restore_clipboard_cb.isChecked(),
            paste_delay_ms=base.paste_delay_ms,
            fallback_to_rules=self._fallback_rules_cb.isChecked(),
            show_capsule=self._show_capsule_cb.isChecked(),
            min_audio_sec=base.min_audio_sec,
            short_text_direct_max_chars=4 if self._short_direct_cb.isChecked() else 0,
            ollama_num_ctx=num_ctx,
            open_window_on_start=self._open_on_start_cb.isChecked(),
            minimize_to_tray_on_close=self._min_to_tray_cb.isChecked(),
        )
        cfg.sync_active_api_from_provider()
        return cfg

    def collect_hotwords_from_ui(self) -> tuple[list[str], dict[str, str], dict[str, str]]:
        if self._exact_table.state() == QAbstractItemView.State.EditingState:
            self._exact_table.clearFocus()
        if self._pinyin_table.state() == QAbstractItemView.State.EditingState:
            self._pinyin_table.clearFocus()

        hotwords: list[str] = []
        seen: set[str] = set()
        for line in self._hotwords_edit.toPlainText().splitlines():
            w = line.strip()
            if w and w not in seen:
                seen.add(w)
                hotwords.append(w)
        return hotwords, self._read_pair_table(self._exact_table), self._read_pair_table(self._pinyin_table)

    # ------------------------------------------------------------------
    # 内部同步与事件处理
    # ------------------------------------------------------------------
    def _apply_asr_controls(self) -> None:
        self._asr_trim_cb.setChecked(bool(self._config.asr.trim_silence))
        self._asr_fallback_cb.setChecked(bool(self._config.asr.fallback_to_local))
        self._asr_threads_spin.setValue(max(1, min(16, int(self._config.asr_num_threads))))
        self._refresh_asr_card_panel(self._selected_asr_card_id)

    def _refresh_asr_card_panel(self, provider_id: str) -> None:
        self._selected_asr_card_id = provider_id
        preset = get_asr_preset(provider_id)
        active_id = (
            self._config.asr.cloud_provider
            if self._config.asr.engine == AsrEngine.CLOUD_API.value
            else "local_sensevoice"
        )
        for pid, card in self._asr_cards.items():
            cred = self._draft_asr_creds.get(pid)
            card.set_flags(
                selected=(pid == provider_id),
                active=(pid == active_id),
                has_key=bool(cred and cred.api_key.strip()),
            )

        self._asr_detail_title.setText(f"{preset.name}  —  {preset.price_hint}")
        is_cloud = preset.engine_type == AsrEngine.CLOUD_API.value
        self._asr_cloud_panel.setVisible(is_cloud)
        self._asr_test_btn.setVisible(is_cloud)
        if is_cloud:
            cred = self._draft_asr_creds.get(
                provider_id,
                ProviderCredential(base_url=preset.base_url, api_key="", model=preset.default_model),
            )
            self._asr_key_edit.setText(cred.api_key)
            self._asr_url_edit.setText(cred.base_url or preset.base_url)
            self._asr_model_combo.clear()
            for m in preset.models:
                self._asr_model_combo.addItem(m)
            self._asr_model_combo.setCurrentText(cred.model or preset.default_model)
            self._asr_status_lbl.setText("填入该厂商 Key 后可先点「测试语音接口」，通过后一键启用。")
            self._asr_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; font-size: 12px; background: transparent;")
        else:
            self._asr_status_lbl.setText("本地 SenseVoiceSmall INT8 + Silero VAD 已就绪，零网络依赖。")
            self._asr_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.emerald_text}; font-size: 12px; font-weight: 600; background: transparent;")

    def _on_asr_card_clicked(self, provider_id: str) -> None:
        self._flush_current_provider_drafts()
        self._refresh_asr_card_panel(provider_id)

    def _on_test_asr_clicked(self) -> None:
        self._flush_current_provider_drafts()
        pid = self._selected_asr_card_id
        cred = self._draft_asr_creds.get(pid, ProviderCredential())
        self._asr_status_lbl.setText("正在测试云端语音接口…")
        self._asr_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.accent}; font-size: 12px; background: transparent;")
        self.test_asr_provider_requested.emit(pid, deepcopy(cred))

    def _on_enable_selected_asr(self) -> None:
        self._flush_current_provider_drafts()
        preset = get_asr_preset(self._selected_asr_card_id)
        if preset.engine_type == AsrEngine.CLOUD_API.value:
            self._config.asr.engine = AsrEngine.CLOUD_API.value
            self._config.asr.cloud_provider = preset.id
        else:
            self._config.asr.engine = AsrEngine.LOCAL_SENSEVOICE.value
        cred = self._draft_asr_creds.get(preset.id, ProviderCredential())
        if preset.requires_key and not cred.api_key.strip():
            self._on_save_all(
                toast_msg=f"⚠ 已切换至 {preset.name}，但尚未填写 API Key，触发时将自动回退本地兜底",
                toast_warn=True,
            )
            return
        self._on_save_all(toast_msg=f"✓ 已启用语音识别：{preset.name}")

    def _apply_llm_controls(self) -> None:
        self._ollama_url_edit.setText(self._config.ollama.base_url)
        self._ollama_model_combo.setCurrentText(self._config.ollama.model)
        self._ollama_timeout_spin.setValue(max(2.0, min(120.0, float(self._config.ollama.timeout_sec))))
        ctx_idx = self._ollama_ctx_combo.findData(int(self._config.ollama_num_ctx))
        self._ollama_ctx_combo.setCurrentIndex(ctx_idx if ctx_idx >= 0 else 0)

        self._select_style(self._config.polish_style if self._config.polish_style in self._style_cards else PolishStyle.AI_PROMPT.value)
        self._short_direct_cb.setChecked(self._config.short_text_direct_max_chars > 0)
        self._fallback_rules_cb.setChecked(bool(self._config.fallback_to_rules))
        self._refresh_llm_card_panel(self._selected_llm_card_id)

    def _refresh_llm_card_panel(self, provider_id: str) -> None:
        self._selected_llm_card_id = provider_id
        preset = get_llm_preset(provider_id)
        active_id = self._config.active_llm_provider or "local_ollama"
        for pid, card in self._llm_cards.items():
            cred = self._draft_llm_creds.get(pid)
            card.set_flags(
                selected=(pid == provider_id),
                active=(pid == active_id),
                has_key=bool(cred and cred.api_key.strip()),
            )

        self._llm_detail_title.setText(f"{preset.name}  —  {preset.price_hint}")
        is_ollama = preset.engine_type == PolishEngine.LOCAL_OLLAMA.value
        is_cloud = preset.engine_type == PolishEngine.DEEPSEEK_API.value
        is_rules = preset.engine_type == PolishEngine.OFFLINE_RULES.value

        self._ollama_panel.setVisible(is_ollama)
        self._cloud_llm_panel.setVisible(is_cloud)
        self._rules_hint_lbl.setVisible(is_rules)
        self._llm_test_btn.setVisible(is_ollama or is_cloud)
        self._llm_test_btn.setText("检测本地 Ollama" if is_ollama else "测试 API 连接")

        if is_cloud:
            cred = self._draft_llm_creds.get(
                provider_id,
                ProviderCredential(base_url=preset.base_url, api_key="", model=preset.default_model),
            )
            self._llm_key_edit.setText(cred.api_key)
            self._llm_url_edit.setText(cred.base_url or preset.base_url)
            self._llm_model_combo.clear()
            for m in preset.models:
                self._llm_model_combo.addItem(m)
            self._llm_model_combo.setCurrentText(cred.model or preset.default_model)
            self._llm_status_lbl.setText("填入 API Key 后可点击「测试 API 连接」，再点击「保存并设为当前主力」。")
        elif is_ollama:
            self._llm_status_lbl.setText("本地 Ollama 已绕过系统代理直连 127.0.0.1:11434，支持 KV 缓存提速。")
        else:
            self._llm_status_lbl.setText("极速离线规则无需任何模型配置。")
        self._llm_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; font-size: 12px; background: transparent;")

    def _on_llm_card_clicked(self, provider_id: str) -> None:
        self._flush_current_provider_drafts()
        self._refresh_llm_card_panel(provider_id)

    def _on_test_llm_clicked(self) -> None:
        self._flush_current_provider_drafts()
        pid = self._selected_llm_card_id
        preset = get_llm_preset(pid)
        self._llm_status_lbl.setText("正在检测连接…")
        self._llm_status_lbl.setStyleSheet(f"color: {STUDIO_THEME.accent}; font-size: 12px; background: transparent;")
        if preset.engine_type == PolishEngine.LOCAL_OLLAMA.value:
            self.test_ollama_requested.emit(self.build_config_from_ui())
        else:
            cred = self._draft_llm_creds.get(pid, ProviderCredential())
            self.test_llm_provider_requested.emit(pid, deepcopy(cred))

    def _on_enable_selected_llm(self) -> None:
        self._flush_current_provider_drafts()
        preset = get_llm_preset(self._selected_llm_card_id)
        self._config.active_llm_provider = preset.id
        self._config.polish_engine = preset.engine_type
        cred = self._draft_llm_creds.get(preset.id, ProviderCredential())
        if preset.requires_key and not cred.api_key.strip():
            self._on_save_all(
                toast_msg=f"⚠ 已切换至 {preset.name}，但尚未填写 API Key，触发时将自动回退离线兜底",
                toast_warn=True,
            )
            return
        self._on_save_all(toast_msg=f"✓ 已切换主力排版引擎：{preset.name}")

    def _apply_hotkey_controls(self) -> None:
        self._hotkey_widget.set_recording_state(False, emit_cancel=False)
        self._hotkey_widget.set_keys(self._config.hotkey.keys)
        self._select_trigger_mode(self._config.hotkey.mode if self._config.hotkey.mode in self._trigger_cards else "hold")
        idx = self._lock_key_combo.findData(self._config.hotkey.lock_key)
        self._lock_key_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self._min_hold_spin.setValue(max(80, min(1500, int(self._config.hotkey.min_hold_ms))))

        self._mic_combo.clear()
        self._mic_combo.addItem("系统默认麦克风", "")
        added = {""}
        for dev in self._audio_devices:
            name = str(dev).strip()
            if name and name not in added:
                self._mic_combo.addItem(name, name)
                added.add(name)
        cur = str(self._config.audio_device or "").strip()
        if cur and cur not in added:
            self._mic_combo.addItem(f"{cur}（已保存）", cur)
        m_idx = self._mic_combo.findData(cur)
        self._mic_combo.setCurrentIndex(m_idx if m_idx >= 0 else 0)

        self._restore_clipboard_cb.setChecked(bool(self._config.restore_clipboard))
        self._show_capsule_cb.setChecked(bool(self._config.show_capsule))
        self._open_on_start_cb.setChecked(bool(self._config.open_window_on_start))
        self._min_to_tray_cb.setChecked(bool(self._config.minimize_to_tray_on_close))

    def _select_trigger_mode(self, value: str) -> None:
        self._selected_trigger_mode = value
        for v, c in self._trigger_cards.items():
            c.set_selected(v == value)

    def _select_style(self, value: str) -> None:
        self._selected_style = value
        for v, c in self._style_cards.items():
            c.set_selected(v == value)

    def _toggle_llm_key_vis(self) -> None:
        self._llm_key_visible = not self._llm_key_visible
        self._llm_key_edit.setEchoMode(QLineEdit.EchoMode.Normal if self._llm_key_visible else QLineEdit.EchoMode.Password)
        self._llm_key_toggle.setText("隐藏" if self._llm_key_visible else "显示")

    def _toggle_asr_key_vis(self) -> None:
        self._asr_key_visible = not self._asr_key_visible
        self._asr_key_edit.setEchoMode(QLineEdit.EchoMode.Normal if self._asr_key_visible else QLineEdit.EchoMode.Password)
        self._asr_key_toggle.setText("隐藏" if self._asr_key_visible else "显示")

    def _quick_switch_mode(self, provider_id: str) -> None:
        self._flush_current_provider_drafts()
        preset = get_llm_preset(provider_id)
        self._config.active_llm_provider = preset.id
        self._config.polish_engine = preset.engine_type
        self._selected_llm_card_id = preset.id
        self._on_save_all(toast_msg=f"✓ 已切换到 {preset.name}")

    def _quick_switch_cloud(self) -> None:
        # 优先切到已填 Key 的云端厂商，否则跳到 API 中心让用户一键填 Key
        self._flush_current_provider_drafts()
        for pid, cred in self._draft_llm_creds.items():
            if cred.api_key.strip():
                self._quick_switch_mode(pid)
                return
        self.select_page(2)
        self._refresh_llm_card_panel("deepseek")
        self._show_toast("请先选择一个云端厂商并填入 API Key，点击「保存并设为当前主力」即可启用", info=True)

    def _on_save_all(
        self,
        _checked: bool = False,
        toast_msg: str = "✓ 全部配置与词典已保存并即时生效",
        toast_warn: bool = False,
    ) -> None:
        self.cancel_hotkey_recording(emit_cancel=True)
        cfg = self.build_config_from_ui()
        hw, ex, py = self.collect_hotwords_from_ui()
        self._config = deepcopy(cfg)
        self._refresh_asr_card_panel(self._selected_asr_card_id)
        self._refresh_llm_card_panel(self._selected_llm_card_id)
        self._sync_summary_badges()
        self.config_saved.emit(cfg)
        self.hotwords_saved.emit(hw, ex, py)
        self._show_toast(toast_msg, warn=toast_warn)

    def _sync_summary_badges(self) -> None:
        hk_txt = format_hotkey(self._config.hotkey.keys)
        self._dash_hk_badge.setText(hk_txt)
        self._dock_hk_lbl.setText(f"热键：{hk_txt}")

        asr_label = (
            _asr_display_name(self._config.asr.cloud_provider)
            if self._config.asr.engine == AsrEngine.CLOUD_API.value
            else "本地 SenseVoice"
        )
        llm_preset = get_llm_preset(self._config.active_llm_provider)
        if llm_preset.engine_type == PolishEngine.LOCAL_OLLAMA.value:
            llm_label = f"本地 Ollama ({self._config.ollama.model})"
        elif llm_preset.engine_type == PolishEngine.DEEPSEEK_API.value:
            llm_label = f"{llm_preset.name} ({self._config.api.model})"
        else:
            llm_label = "极速离线规则"

        self._dock_asr_lbl.setText(f"识别 · {_short_badge_name(asr_label)}")
        self._dock_llm_lbl.setText(f"排版 · {_short_badge_name(llm_preset.name)}")
        self._dock_hk_lbl.setText(f"热键  {hk_txt}")
        self._dash_pipeline_lbl.setText(f"{asr_label.split('（')[0]}  →  {llm_label}")

        is_ol = llm_preset.engine_type == PolishEngine.LOCAL_OLLAMA.value
        is_cloud = llm_preset.engine_type == PolishEngine.DEEPSEEK_API.value
        is_rules = llm_preset.engine_type == PolishEngine.OFFLINE_RULES.value
        self._quick_local_btn.setProperty("selected", is_ol)
        self._quick_cloud_btn.setProperty("selected", is_cloud)
        self._quick_rules_btn.setProperty("selected", is_rules)
        for btn in (self._quick_local_btn, self._quick_cloud_btn, self._quick_rules_btn):
            _refresh_style(btn)

    def _show_toast(self, text: str, info: bool = False, warn: bool = False) -> None:
        if warn:
            color = STUDIO_THEME.amber_text
        elif info:
            color = STUDIO_THEME.accent
        else:
            color = STUDIO_THEME.emerald_text
        self._toast_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")
        self._toast_label.setText(text)
        self._toast_timer.start(4500 if warn else 3500)

    def _copy_text(self, text: str, msg: str) -> None:
        if not text:
            return
        cb = QGuiApplication.clipboard()
        if cb is not None:
            cb.setText(text)
        self._show_toast(f"✓ {msg}")

    def _open_quick_correction(self, sample_raw: str = "") -> None:
        dlg = _QuickCorrectionDialog(sample_raw=sample_raw, parent=self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            wrong, right = dlg.pair()
            if wrong and right:
                self.quick_add_replacement_requested.emit(wrong, right)
                self._show_toast(f"✓ 已加入纠错词典：「{wrong}」→「{right}」")

    def _rebuild_stats_and_recent(self) -> None:
        recs = self._history_records
        self._stat_count_val.setText(f"{len(recs)} 次")
        if recs:
            avg_asr = int(sum(r.asr_ms for r in recs) / len(recs))
            avg_pol = int(sum(r.polish_ms for r in recs) / len(recs))
            self._stat_asr_val.setText(f"{avg_asr} ms")
            self._stat_polish_val.setText(f"{avg_pol} ms")
        else:
            self._stat_asr_val.setText("-- ms")
            self._stat_polish_val.setText("-- ms")

        self._latency_chart.set_records(recs)

        _clear_layout(self._recent_layout)
        if not recs:
            empty = QLabel("还没有历史语音记录，按住全局热键或点击上方「开始试说」立即体验。", self._recent_container)
            empty.setProperty("hintText", True)
            empty.setWordWrap(True)
            empty.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            self._recent_layout.addWidget(empty)
            return

        for rec in recs[:3]:
            row_frame = QFrame(self._recent_container)
            row_frame.setProperty("recentRow", True)
            rl = QHBoxLayout(row_frame)
            rl.setContentsMargins(4, 10, 4, 10)
            rl.setSpacing(12)

            snippet = rec.final_text.replace("\n", " ")
            if len(snippet) > 48:
                snippet = snippet[:48] + "…"
            txt = QLabel(snippet, row_frame)
            txt.setFont(make_font(9))
            txt.setWordWrap(True)
            txt.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            txt.setStyleSheet(f"color: {STUDIO_THEME.text_primary}; background: transparent;")
            rl.addWidget(txt, 1)

            meta = QLabel(f"{rec.asr_ms} + {rec.polish_ms} ms", row_frame)
            meta.setFont(make_mono_font(8))
            meta.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
            rl.addWidget(meta)

            cp_btn = QPushButton("复制", row_frame)
            cp_btn.setProperty("variant", "ghost")
            cp_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            cp_btn.clicked.connect(lambda _c=False, t=rec.final_text: self._copy_text(t, "已复制排版稿"))
            rl.addWidget(cp_btn)
            self._recent_layout.addWidget(row_frame)

    def _rebuild_history_list(self) -> None:
        _clear_layout(self._history_list_layout)
        if not self._history_records:
            card = _Card(parent=self._history_list_container)
            lbl = QLabel("暂无语音历史记录。按住快捷键说话或在首页试说后，原稿与排版稿会自动保存在这里。", card)
            lbl.setProperty("hintText", True)
            lbl.setWordWrap(True)
            lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            card.body.addWidget(lbl)
            self._history_list_layout.addWidget(card)
            return

        for rec in self._history_records:
            card = _Card(parent=self._history_list_container)
            card.body.setContentsMargins(16, 13, 16, 13)
            card.body.setSpacing(8)

            meta_row = QHBoxLayout()
            meta_row.setSpacing(6)
            ts = QLabel(rec.timestamp or "刚刚", card)
            ts.setFont(make_mono_font(9, bold=True))
            meta_row.addWidget(ts)

            asr_short = _short_badge_name(_asr_display_name(rec.asr_engine_used), "本地 SenseVoice")
            asr_b = QLabel(asr_short, card)
            asr_b.setProperty("badge", "emerald")
            meta_row.addWidget(asr_b)

            llm_short = _short_badge_name(_engine_display_name(rec.engine_used), "本地 Ollama")
            llm_b = QLabel(llm_short, card)
            llm_b.setProperty("badge", "engine")
            meta_row.addWidget(llm_b)

            if rec.fallback_used:
                fb_b = QLabel("已兜底", card)
                fb_b.setProperty("badge", "fallback")
                meta_row.addWidget(fb_b)

            meta_row.addStretch(1)
            card.body.addLayout(meta_row)

            sub_meta = QHBoxLayout()
            sub_meta.setSpacing(8)
            if rec.style_used:
                st_b = QLabel(_STYLE_LABELS.get(rec.style_used, rec.style_used), card)
                st_b.setProperty("badge", "style")
                sub_meta.addWidget(st_b, 0, Qt.AlignmentFlag.AlignVCenter)

            perf_parts = [f"音频 {rec.audio_duration_sec:.1f}s", f"识别 {rec.asr_ms}ms", f"排版 {rec.polish_ms}ms"]
            if rec.target_window:
                w_txt = rec.target_window if len(rec.target_window) <= 32 else rec.target_window[:32] + "…"
                perf_parts.append(f"窗口：{w_txt}")
            perf = QLabel(" · ".join(perf_parts), card)
            perf.setFont(make_mono_font(8))
            perf.setWordWrap(True)
            perf.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            perf.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
            sub_meta.addWidget(perf, 1)
            card.body.addLayout(sub_meta)

            cmp_row = QHBoxLayout()
            cmp_row.setSpacing(10)

            raw_box = QFrame(card)
            raw_box.setProperty("rawBox", True)
            rl = QVBoxLayout(raw_box)
            rl.setContentsMargins(11, 9, 11, 9)
            rl.setSpacing(4)
            rt = QLabel("原始识别稿", raw_box)
            rt.setFont(make_font(8, bold=True))
            rt.setStyleSheet(f"color: {STUDIO_THEME.text_muted}; background: transparent;")
            rb = QLabel(rec.raw_text or "（空）", raw_box)
            rb.setWordWrap(True)
            rb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            rb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            rb.setStyleSheet(f"color: {STUDIO_THEME.text_secondary}; background: transparent;")
            rl.addWidget(rt)
            rl.addWidget(rb)

            pol_box = QFrame(card)
            pol_box.setProperty("polishedBox", True)
            pl = QVBoxLayout(pol_box)
            pl.setContentsMargins(11, 9, 11, 9)
            pl.setSpacing(4)
            pt = QLabel("AI 排版稿", pol_box)
            pt.setFont(make_font(8, bold=True))
            pt.setStyleSheet(f"color: {STUDIO_THEME.accent}; background: transparent;")
            pb = QLabel(rec.final_text or "（空）", pol_box)
            pb.setWordWrap(True)
            pb.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            pb.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            pl.addWidget(pt)
            pl.addWidget(pb)

            cmp_row.addWidget(raw_box, 1)
            cmp_row.addWidget(pol_box, 1)
            card.body.addLayout(cmp_row)

            act_row = QHBoxLayout()
            act_row.setSpacing(8)
            act_row.addStretch(1)

            fix_btn = QPushButton("+ 纠错入库", card)
            fix_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            fix_btn.clicked.connect(lambda _c=False, raw=rec.raw_text: self._open_quick_correction(raw))

            cp_raw = QPushButton("复制原稿", card)
            cp_raw.setCursor(Qt.CursorShape.PointingHandCursor)
            cp_raw.clicked.connect(lambda _c=False, t=rec.raw_text: self._copy_text(t, "已复制原始识别稿"))

            cp_pol = QPushButton("复制排版稿", card)
            cp_pol.setProperty("variant", "softPrimary")
            cp_pol.setCursor(Qt.CursorShape.PointingHandCursor)
            cp_pol.clicked.connect(lambda _c=False, t=rec.final_text: self._copy_text(t, "已复制排版稿"))

            act_row.addWidget(fix_btn)
            act_row.addWidget(cp_raw)
            act_row.addWidget(cp_pol)
            card.body.addLayout(act_row)

            self._history_list_layout.addWidget(card)

    # ------------------------------------------------------------------
    # 表单与表格工具
    # ------------------------------------------------------------------
    @staticmethod
    def _make_form_row(label_text: str, parent: QWidget, label_w: int = 92) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        lbl = QLabel(label_text, parent)
        lbl.setProperty("fieldLabel", True)
        lbl.setFixedWidth(label_w)
        row.addWidget(lbl)
        return row

    @staticmethod
    def _create_pair_table(col0: str, col1: str, parent: QWidget) -> QTableWidget:
        table = QTableWidget(0, 2, parent)
        table.setHorizontalHeaderLabels([col0, col1])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(140)
        table.setMaximumHeight(210)
        return table

    @staticmethod
    def _populate_pair_table(table: QTableWidget, mapping: dict[str, str]) -> None:
        table.setRowCount(0)
        for src, dst in mapping.items():
            r = table.rowCount()
            table.insertRow(r)
            table.setItem(r, 0, QTableWidgetItem(str(src)))
            table.setItem(r, 1, QTableWidgetItem(str(dst)))

    @staticmethod
    def _read_pair_table(table: QTableWidget) -> dict[str, str]:
        result: dict[str, str] = {}
        for r in range(table.rowCount()):
            k_i = table.item(r, 0)
            v_i = table.item(r, 1)
            k = k_i.text().strip() if k_i else ""
            v = v_i.text().strip() if v_i else ""
            if k and v:
                result[k] = v
        return result

    @staticmethod
    def _add_table_row(table: QTableWidget) -> None:
        r = table.rowCount()
        table.insertRow(r)
        table.setItem(r, 0, QTableWidgetItem(""))
        table.setItem(r, 1, QTableWidgetItem(""))
        table.selectRow(r)
        table.scrollToBottom()
        item = table.item(r, 0)
        if item is not None:
            table.setCurrentCell(r, 0)
            table.editItem(item)

    @staticmethod
    def _delete_selected_rows(table: QTableWidget) -> None:
        rows = sorted({i.row() for i in table.selectionModel().selectedRows()}, reverse=True)
        if not rows and table.currentRow() >= 0:
            rows = [table.currentRow()]
        for r in rows:
            if 0 <= r < table.rowCount():
                table.removeRow(r)
