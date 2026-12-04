"""Voice Flow CN 统一矢量图标体系（品牌徽标、侧栏线性图标、厂商字母徽章与多分辨率 Windows .ico 生成）。"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from .ui_theme import make_display_font, make_font


def render_brand_pixmap(
    size: int,
    *,
    paused: bool = False,
    badge_color: str = "",
) -> QPixmap:
    """绘制高定极简黑曜石声学方圆徽标（16px 托盘到 256px 桌面图标全分辨率清晰）。"""
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.scale(size / 64.0, size / 64.0)

    # 1. 黑曜石亚光方圆底座（外扩微距留白，视觉重心居中）
    bg_rect = QRectF(3.0, 3.0, 58.0, 58.0)
    bg_grad = QLinearGradient(8.0, 3.0, 56.0, 61.0)
    if paused:
        bg_grad.setColorAt(0.0, QColor("#3C4453"))
        bg_grad.setColorAt(1.0, QColor("#252B36"))
    else:
        bg_grad.setColorAt(0.0, QColor("#222836"))
        bg_grad.setColorAt(0.55, QColor("#141821"))
        bg_grad.setColorAt(1.0, QColor("#0C0F16"))

    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(bg_grad)
    painter.drawRoundedRect(bg_rect, 15.5, 15.5)

    # 微妙的翡翠声学环境微光（仅在正常态中心背后隐约可见）
    if not paused:
        glow = QRadialGradient(32.0, 32.0, 24.0)
        glow.setColorAt(0.0, QColor(20, 184, 166, 46))
        glow.setColorAt(0.65, QColor(59, 102, 245, 16))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.setBrush(glow)
        painter.drawRoundedRect(bg_rect, 15.5, 15.5)

    # 1px 细腻内高光描边（高级工业质感）
    rim_grad = QLinearGradient(0.0, 3.0, 0.0, 61.0)
    rim_grad.setColorAt(0.0, QColor(255, 255, 255, 58 if not paused else 36))
    rim_grad.setColorAt(0.45, QColor(255, 255, 255, 14))
    rim_grad.setColorAt(1.0, QColor(255, 255, 255, 6))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(rim_grad, 1.3))
    painter.drawRoundedRect(QRectF(3.7, 3.7, 56.6, 56.6), 14.8, 14.8)

    # 2. 极简五柱对称声波字形（几何黄金比例）
    bars = (
        (16.0, 11.0, False),
        (24.0, 22.0, False),
        (32.0, 32.0, True),
        (40.0, 20.0, False),
        (48.0, 10.5, False),
    )
    cy = 32.0
    bar_w = 4.6
    painter.setPen(Qt.PenStyle.NoPen)
    for cx, h, is_center in bars:
        if paused:
            painter.setBrush(QColor("#CBD5E1" if is_center else "#94A3B8"))
        elif is_center:
            center_grad = QLinearGradient(cx, cy - h / 2.0, cx, cy + h / 2.0)
            center_grad.setColorAt(0.0, QColor("#5EEAD4"))
            center_grad.setColorAt(1.0, QColor("#0D9488"))
            painter.setBrush(center_grad)
        else:
            painter.setBrush(QColor("#F8FAFC"))
        painter.drawRoundedRect(
            QRectF(cx - bar_w / 2.0, cy - h / 2.0, bar_w, h),
            bar_w / 2.0,
            bar_w / 2.0,
        )

    # 3. 可选右下角托盘实时状态角标
    if badge_color:
        dot_cx, dot_cy = 50.5, 50.5
        painter.setBrush(QColor("#0E1117"))
        painter.drawEllipse(QRectF(dot_cx - 10.2, dot_cy - 10.2, 20.4, 20.4))
        painter.setBrush(QColor(badge_color))
        painter.drawEllipse(QRectF(dot_cx - 7.4, dot_cy - 7.4, 14.8, 14.8))

    painter.end()
    return pixmap


def build_app_icon() -> QIcon:
    """构建应用主窗口与任务栏多分辨率 QIcon。"""
    icon = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(render_brand_pixmap(sz))
    return icon


def export_windows_ico(target_path: Path) -> Path:
    """将多分辨率高清 PNG 帧打包写入标准 Windows .ico 文件（无外部库依赖）。"""
    sizes = (16, 24, 32, 48, 64, 128, 256)
    png_frames: list[tuple[int, bytes]] = []
    for sz in sizes:
        pix = render_brand_pixmap(sz)
        buf = QBuffer()
        buf.open(QIODevice.OpenModeFlag.WriteOnly)
        pix.save(buf, "PNG")
        png_frames.append((sz, bytes(buf.data())))
        buf.close()

    count = len(png_frames)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries: list[bytes] = []
    blobs: list[bytes] = []
    for sz, blob in png_frames:
        dim = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset))
        blobs.append(blob)
        offset += len(blob)

    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_bytes(header + b"".join(entries) + b"".join(blobs))
    return target_path


def build_nav_icon(name: str, color: str = "#64748B", size: int = 18) -> QIcon:
    """绘制 1.65px 统一笔触的极简线性导航图标（支持高分屏 2x 抗锯齿）。"""
    icon = QIcon()
    for scale in (1, 2):
        px_size = size * scale
        pix = QPixmap(px_size, px_size)
        pix.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.scale(px_size / 24.0, px_size / 24.0)

        pen = QPen(
            QColor(color),
            1.8,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        if name == "dashboard":
            # 声学脉冲波形折线
            path = QPainterPath()
            path.moveTo(3.0, 12.0)
            path.lineTo(6.5, 12.0)
            path.lineTo(9.2, 5.5)
            path.lineTo(13.2, 18.5)
            path.lineTo(16.2, 10.0)
            path.lineTo(18.0, 12.0)
            path.lineTo(21.0, 12.0)
            painter.drawPath(path)

        elif name == "asr":
            # 极简录音棚电容麦克风
            painter.drawRoundedRect(QRectF(9.0, 3.5, 6.0, 10.5), 3.0, 3.0)
            arc = QPainterPath()
            arc.arcMoveTo(QRectF(5.8, 7.5, 12.4, 10.5), 180.0)
            arc.arcTo(QRectF(5.8, 7.5, 12.4, 10.5), 180.0, 180.0)
            painter.drawPath(arc)
            painter.drawLine(QPointF(12.0, 18.0), QPointF(12.0, 21.0))
            painter.drawLine(QPointF(8.8, 21.0), QPointF(15.2, 21.0))

        elif name == "api":
            # 四芒星智算节点
            star = QPainterPath()
            star.moveTo(12.0, 3.2)
            star.quadTo(12.0, 11.2, 20.2, 12.0)
            star.quadTo(12.0, 12.8, 12.0, 20.8)
            star.quadTo(12.0, 12.8, 3.8, 12.0)
            star.quadTo(12.0, 11.2, 12.0, 3.2)
            painter.drawPath(star)

        elif name == "hotkey":
            # 精致键盘键帽
            painter.drawRoundedRect(QRectF(3.5, 5.5, 17.0, 13.0), 3.5, 3.5)
            painter.drawLine(QPointF(7.2, 10.0), QPointF(8.4, 10.0))
            painter.drawLine(QPointF(11.4, 10.0), QPointF(12.6, 10.0))
            painter.drawLine(QPointF(15.6, 10.0), QPointF(16.8, 10.0))
            painter.drawLine(QPointF(8.2, 14.4), QPointF(15.8, 14.4))

        elif name == "dictionary":
            # 极简词典书页
            painter.drawRoundedRect(QRectF(4.8, 3.8, 14.4, 16.4), 2.4, 2.4)
            painter.drawLine(QPointF(8.4, 3.8), QPointF(8.4, 20.2))
            painter.drawLine(QPointF(11.4, 9.0), QPointF(16.0, 9.0))
            painter.drawLine(QPointF(11.4, 13.0), QPointF(15.2, 13.0))

        elif name == "history":
            # 精密时钟表盘
            painter.drawEllipse(QRectF(4.0, 4.0, 16.0, 16.0))
            painter.drawLine(QPointF(12.0, 8.0), QPointF(12.0, 12.2))
            painter.drawLine(QPointF(12.0, 12.2), QPointF(15.2, 14.0))

        painter.end()
        pix.setDevicePixelRatio(float(scale))
        icon.addPixmap(pix)

    return icon


# 厂商极简字母/汉字单色徽章配置：(文本, 柔和底色, 墨色文字)
_PROVIDER_MONOGRAMS: dict[str, tuple[str, str, str]] = {
    "local_sensevoice": ("SV", "#ECFDF5", "#0F766E"),
    "siliconflow_asr": ("硅", "#EEF2FF", "#3B5BDB"),
    "groq_asr": ("GQ", "#FFF7ED", "#C2410C"),
    "openai_asr": ("OA", "#F1F5F9", "#334155"),
    "custom_asr": ("API", "#F3F4F6", "#4B5563"),
    "local_ollama": ("OL", "#ECFDF5", "#0F766E"),
    "deepseek": ("DS", "#EEF2FF", "#2F5BFF"),
    "zhipu": ("智", "#EFF6FF", "#1D4ED8"),
    "siliconflow": ("硅", "#F3E8FF", "#6D28D9"),
    "dashscope": ("百", "#FFF7ED", "#C2410C"),
    "moonshot": ("K", "#F1F5F9", "#1E293B"),
    "custom_openai": ("API", "#F3F4F6", "#4B5563"),
    "offline_rules": ("速", "#FEFCE8", "#A16207"),
}


class ProviderMonogramWidget(QWidget):
    """28x28 极简几何厂商字母徽标（克制底色 + 细腻描边）。"""

    def __init__(self, provider_id: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._label, self._bg, self._fg = _PROVIDER_MONOGRAMS.get(
            provider_id,
            ("AI", "#F3F4F6", "#374151"),
        )
        self._active = False
        self.setFixedSize(28, 28)

    def set_active(self, active: bool) -> None:
        if self._active != active:
            self._active = active
            self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.75, 0.75, self.width() - 1.5, self.height() - 1.5)

        if self._active:
            painter.setBrush(QColor("#14171F"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 7.5, 7.5)
            fg = QColor("#FFFFFF")
        else:
            painter.setBrush(QColor(self._bg))
            painter.setPen(QPen(QColor(0, 0, 0, 14), 1.0))
            painter.drawRoundedRect(rect, 7.5, 7.5)
            fg = QColor(self._fg)

        pt = 8 if len(self._label) >= 3 else (10 if self._label.isascii() else 10)
        font: QFont = make_display_font(pt, letter_spacing=0.0) if self._label.isascii() else make_font(pt, bold=True)
        painter.setFont(font)
        painter.setPen(fg)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, self._label)
