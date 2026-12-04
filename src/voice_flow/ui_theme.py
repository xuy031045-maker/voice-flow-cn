"""统一视觉令牌、QSS 样式与精致基础控件（浅色工作室设置面板 + 深色磨砂胶囊）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QFontMetrics,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .types import AppState

FONT_FAMILY = "Noto Sans SC"
FONT_STACK = '"Segoe UI Variable Text", "Noto Sans SC", "HarmonyOS Sans SC", "MiSans", "PingFang SC", "Microsoft YaHei UI", sans-serif'
DISPLAY_FONT_STACK = '"DIN Next LT Pro", "Segoe UI Variable Display", "Noto Sans SC", "PingFang SC", "Microsoft YaHei UI", sans-serif'
MONO_FONT_FAMILY = "Cascadia Mono"
MONO_FONT_STACK = '"Cascadia Mono", "JetBrains Mono", "Consolas", monospace'

_UI_FAMILIES_CACHE: Optional[list[str]] = None
_DISPLAY_FAMILIES_CACHE: Optional[list[str]] = None
_MONO_FAMILIES_CACHE: Optional[list[str]] = None


def _pick_available_families(candidates: tuple[str, ...]) -> list[str]:
    """按优先级筛选当前系统已安装的字体族，确保无缺失回退。"""
    try:
        installed = set(QFontDatabase.families())
    except Exception:
        return list(candidates)
    found = [f for f in candidates if f in installed]
    return found if found else list(candidates)


def get_ui_font_families() -> list[str]:
    global _UI_FAMILIES_CACHE
    if _UI_FAMILIES_CACHE is None:
        _UI_FAMILIES_CACHE = _pick_available_families(
            (
                "Segoe UI Variable Text",
                "Noto Sans SC",
                "HarmonyOS Sans SC",
                "MiSans",
                "PingFang SC",
                "Microsoft YaHei UI",
            )
        )
    return list(_UI_FAMILIES_CACHE)


def get_display_font_families() -> list[str]:
    global _DISPLAY_FAMILIES_CACHE
    if _DISPLAY_FAMILIES_CACHE is None:
        _DISPLAY_FAMILIES_CACHE = _pick_available_families(
            (
                "DIN Next LT Pro",
                "Segoe UI Variable Display",
                "Noto Sans SC",
                "HarmonyOS Sans SC",
                "PingFang SC",
                "Microsoft YaHei UI",
            )
        )
    return list(_DISPLAY_FAMILIES_CACHE)


def get_mono_font_families() -> list[str]:
    global _MONO_FAMILIES_CACHE
    if _MONO_FAMILIES_CACHE is None:
        _MONO_FAMILIES_CACHE = _pick_available_families(
            ("Cascadia Mono", "JetBrains Mono", "Consolas")
        )
    return list(_MONO_FAMILIES_CACHE)


def _format_qss_stack(families: list[str], generic: str) -> str:
    quoted = ", ".join(f'"{f}"' for f in families)
    return f"{quoted}, {generic}" if quoted else generic


@dataclass(frozen=True)
class ThemeTokens:
    """应用全局设计令牌。"""

    # 浅色工作室面板
    bg_app: str = "#F8FAFC"
    bg_sidebar: str = "#FFFFFF"
    bg_card: str = "#FFFFFF"
    bg_subtle: str = "#F1F5F9"
    bg_hover: str = "#F1F5F9"
    bg_input: str = "#FFFFFF"

    border: str = "#E2E8F0"
    border_strong: str = "#CBD5E1"

    text_primary: str = "#0F172A"
    text_secondary: str = "#475569"
    text_muted: str = "#64748B"

    accent: str = "#2563EB"
    accent_hover: str = "#1D4ED8"
    accent_pressed: str = "#1E40AF"
    accent_soft: str = "#EFF6FF"
    accent_border: str = "#BFDBFE"

    success: str = "#10B981"
    success_soft: str = "#ECFDF5"
    success_text: str = "#047857"

    warning: str = "#F59E0B"
    warning_soft: str = "#FFFBEB"
    warning_text: str = "#B45309"

    error: str = "#EF4444"
    error_soft: str = "#FEF2F2"
    error_text: str = "#B91C1C"

    cyan: str = "#06B6D4"

    # 深色磨砂悬浮胶囊
    capsule_bg: str = "#14171F"
    capsule_bg_top: str = "#1E2330"
    capsule_border: str = "#323A4D"
    capsule_text: str = "#F8FAFC"
    capsule_text_muted: str = "#94A3B8"


THEME = ThemeTokens()

# 胶囊不同状态的强调色
CAPSULE_STATE_COLORS: dict[AppState, str] = {
    AppState.LOADING: "#60A5FA",
    AppState.IDLE: "#3B82F6",
    AppState.LISTENING: "#10B981",
    AppState.LOCKED: "#F59E0B",
    AppState.TRANSCRIBING: "#38BDF8",
    AppState.POLISHING: "#60A5FA",
    AppState.INJECTED: "#10B981",
    AppState.CANCELLED: "#94A3B8",
    AppState.ERROR: "#EF4444",
}

# 托盘角标状态色（待机蓝 / 聆听绿 / 处理青 / 暂停灰 / 异常红）
TRAY_COLOR_IDLE = "#2563EB"
TRAY_COLOR_LISTENING = "#10B981"
TRAY_COLOR_PROCESSING = "#06B6D4"
TRAY_COLOR_PAUSED = "#94A3B8"
TRAY_COLOR_ERROR = "#EF4444"


def make_font(
    point_size: int = 10,
    bold: bool = False,
    weight: Optional[QFont.Weight] = None,
    letter_spacing: float = 0.0,
) -> QFont:
    """构造高定现代中英文混排无衬线字体（英文 Segoe UI Variable + 中文思源黑体 Noto Sans SC，精准 Medium 字重）。"""
    families = get_ui_font_families()
    font = QFont(families[0], point_size)
    font.setFamilies(families)
    if weight is not None:
        font.setWeight(weight)
    elif bold:
        # 思源黑体与 Segoe UI Variable 用 Medium (500) 呈现最修长克制的标题质感，避免 Windows 700 粗体发钝
        font.setWeight(QFont.Weight.Medium)
    else:
        font.setWeight(QFont.Weight.Normal)
    if letter_spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def make_display_font(
    point_size: int = 18,
    weight: QFont.Weight = QFont.Weight.Medium,
    letter_spacing: float = -0.3,
) -> QFont:
    """构造工业设计感展示与数字指标字体（拉丁/数字 DIN Next LT Pro + 中文思源黑体 Noto Sans SC）。"""
    families = get_display_font_families()
    font = QFont(families[0], point_size)
    font.setFamilies(families)
    font.setWeight(weight)
    if letter_spacing:
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def make_mono_font(
    point_size: int = 9,
    bold: bool = False,
    weight: Optional[QFont.Weight] = None,
) -> QFont:
    """构造纤细雅致的等宽字体（耗时毫秒 / 键帽 / 模型 ID / Base URL 专用）。"""
    families = get_mono_font_families()
    font = QFont(families[0], point_size)
    font.setFamilies(families)
    font.setStyleHint(QFont.StyleHint.Monospace)
    if weight is not None:
        font.setWeight(weight)
    elif bold:
        font.setWeight(QFont.Weight.Medium)
    else:
        font.setWeight(QFont.Weight.Normal)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


@dataclass(frozen=True)
class StudioTokens:
    """Voice Flow CN Studio 极简轻奢声学工作室令牌（统一浅色建筑感：珠光浅灰侧栏 + 纯白画布 + 黑曜石主交互）。"""

    # 左侧珠光浅灰导航栏（轻盈通透、与纯白工作区融为一体）
    sidebar_bg: str = "#F5F6F8"
    sidebar_border: str = "#E8EBF0"
    sidebar_hover: str = "#ECEFF4"
    sidebar_active: str = "#FFFFFF"
    sidebar_dock_bg: str = "#FFFFFF"
    sidebar_dock_border: str = "#E6E9EF"
    sidebar_text: str = "#14171F"
    sidebar_text_muted: str = "#6B7280"

    # 右侧纯白建筑画布
    canvas_bg: str = "#FFFFFF"
    card_bg: str = "#FFFFFF"
    subtle_bg: str = "#F7F8FA"
    input_bg: str = "#FFFFFF"
    card_border: str = "#EAEDF2"
    input_border: str = "#DCE1E8"
    border_hover: str = "#B8C0CC"

    text_primary: str = "#14171F"
    text_secondary: str = "#525B6C"
    text_muted: str = "#8A93A5"

    # 克制三色系：黑曜石主色 / 精准钴蓝（AI 排版）/ 翡翠青（声学识别）
    ink: str = "#14171F"
    ink_hover: str = "#262B38"
    ink_pressed: str = "#0B0D12"

    accent: str = "#2F5BFF"
    accent_hover: str = "#2348D6"
    accent_pressed: str = "#1D3BB3"
    accent_soft: str = "#F2F5FF"
    accent_border: str = "#D4DFFE"

    emerald: str = "#0D9488"
    emerald_soft: str = "#F0FDFA"
    emerald_border: str = "#CCFBF1"
    emerald_text: str = "#0F766E"

    amber: str = "#D97706"
    amber_soft: str = "#FFFBEB"
    amber_border: str = "#FDE68A"
    amber_text: str = "#B45309"

    danger: str = "#E11D48"
    danger_hover: str = "#BE123C"
    danger_soft: str = "#FFF1F2"
    danger_border: str = "#FECDD3"
    danger_text: str = "#BE123C"

    # 试说声学控制台（柔和轻盈陶瓷灰面板）
    console_bg: str = "#F7F8FA"
    console_border: str = "#E8EBF0"


STUDIO_THEME = StudioTokens()


def build_settings_qss() -> str:
    """构建浅色工作室质感设置窗口 QSS。"""
    t = THEME
    return f"""
    QDialog#SettingsWindow {{
        background-color: {t.bg_app};
        color: {t.text_primary};
        font-family: {FONT_STACK};
        font-size: 13px;
    }}

    QWidget {{
        font-family: {FONT_STACK};
        color: {t.text_primary};
    }}

    /* 左侧导航栏 */
    QFrame#Sidebar {{
        background-color: {t.bg_sidebar};
        border-right: 1px solid {t.border};
    }}

    QLabel#BrandTitle {{
        font-size: 15px;
        font-weight: 700;
        color: {t.text_primary};
        background: transparent;
    }}

    QLabel#BrandSub {{
        font-size: 11px;
        color: {t.text_muted};
        background: transparent;
    }}

    QLabel#SidebarFooter {{
        font-size: 11px;
        color: {t.text_muted};
        background: transparent;
    }}

    QPushButton[navItem="true"] {{
        background-color: transparent;
        color: {t.text_secondary};
        border: 1px solid transparent;
        border-radius: 9px;
        padding: 10px 14px;
        text-align: left;
        font-size: 13px;
        font-weight: 500;
        min-height: 22px;
    }}

    QPushButton[navItem="true"]:hover {{
        background-color: {t.bg_subtle};
        color: {t.text_primary};
    }}

    QPushButton[navItem="true"][active="true"] {{
        background-color: {t.accent_soft};
        color: {t.accent};
        border: 1px solid {t.accent_border};
        font-weight: 600;
    }}

    /* 右侧内容与滚动区域 */
    QScrollArea {{
        background-color: {t.bg_app};
        border: none;
    }}

    QWidget#ScrollContent {{
        background-color: {t.bg_app};
    }}

    QLabel#PageTitle {{
        font-size: 19px;
        font-weight: 700;
        color: {t.text_primary};
        background: transparent;
    }}

    QLabel#PageSubtitle {{
        font-size: 13px;
        color: {t.text_secondary};
        background: transparent;
    }}

    /* 卡片容器 */
    QFrame[card="true"] {{
        background-color: {t.bg_card};
        border: 1px solid {t.border};
        border-radius: 12px;
    }}

    QLabel[cardTitle="true"] {{
        font-size: 14px;
        font-weight: 600;
        color: {t.text_primary};
        background: transparent;
    }}

    QLabel[fieldLabel="true"] {{
        font-size: 13px;
        font-weight: 500;
        color: {t.text_primary};
        background: transparent;
    }}

    QLabel[hintText="true"] {{
        font-size: 12px;
        color: {t.text_muted};
        background: transparent;
    }}

    /* 提示信息条 */
    QFrame[tipBox="true"] {{
        background-color: {t.accent_soft};
        border: 1px solid {t.accent_border};
        border-radius: 9px;
    }}

    QLabel[tipText="true"] {{
        font-size: 12px;
        color: #1E3A8A;
        background: transparent;
    }}

    /* 输入控件 */
    QLineEdit, QPlainTextEdit {{
        background-color: {t.bg_input};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 7px 11px;
        font-size: 13px;
        selection-background-color: {t.accent};
        selection-color: #FFFFFF;
    }}

    QLineEdit:focus, QPlainTextEdit:focus {{
        border: 1.5px solid {t.accent};
        background-color: #FFFFFF;
    }}

    QLineEdit:disabled {{
        background-color: {t.bg_subtle};
        color: {t.text_muted};
    }}

    QComboBox, QSpinBox, QDoubleSpinBox {{
        background-color: {t.bg_input};
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 13px;
        min-height: 22px;
    }}

    QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
        border-color: #94A3B8;
    }}

    QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border: 1.5px solid {t.accent};
    }}

    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 26px;
        border-left: 1px solid {t.border};
        border-top-right-radius: 7px;
        border-bottom-right-radius: 7px;
        background-color: {t.bg_app};
    }}

    QSpinBox, QDoubleSpinBox {{
        padding-right: 26px;
    }}

    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 24px;
        border-left: 1px solid {t.border};
        border-bottom: 1px solid {t.border};
        border-top-right-radius: 7px;
        background-color: {t.bg_app};
    }}

    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 24px;
        border-left: 1px solid {t.border};
        border-bottom-right-radius: 7px;
        background-color: {t.bg_app};
    }}

    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
        background-color: {t.bg_subtle};
    }}

    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
        width: 0px;
        height: 0px;
        border: none;
        image: none;
    }}

    QComboBox QAbstractItemView {{
        background-color: #FFFFFF;
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 4px;
        outline: none;
        selection-background-color: {t.accent_soft};
        selection-color: {t.accent};
    }}

    /* 按钮体系 */
    QPushButton {{
        background-color: #FFFFFF;
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 8px;
        padding: 7px 15px;
        font-size: 13px;
        font-weight: 500;
        min-height: 20px;
    }}

    QPushButton:hover {{
        background-color: {t.bg_subtle};
        border-color: #94A3B8;
    }}

    QPushButton:pressed {{
        background-color: #E2E8F0;
    }}

    QPushButton:disabled {{
        background-color: {t.bg_subtle};
        color: #94A3B8;
        border-color: {t.border};
    }}

    QPushButton[variant="primary"] {{
        background-color: {t.accent};
        color: #FFFFFF;
        border: 1px solid {t.accent};
        font-weight: 600;
        padding: 8px 18px;
    }}

    QPushButton[variant="primary"]:hover {{
        background-color: {t.accent_hover};
        border-color: {t.accent_hover};
    }}

    QPushButton[variant="primary"]:pressed {{
        background-color: {t.accent_pressed};
    }}

    QPushButton[variant="softPrimary"] {{
        background-color: {t.accent_soft};
        color: {t.accent};
        border: 1px solid {t.accent_border};
        font-weight: 600;
    }}

    QPushButton[variant="softPrimary"]:hover {{
        background-color: #DBEAFE;
        border-color: #93C5FD;
    }}

    QPushButton[variant="ghost"] {{
        background-color: transparent;
        color: {t.text_secondary};
        border: 1px solid transparent;
    }}

    QPushButton[variant="ghost"]:hover {{
        background-color: {t.bg_subtle};
        color: {t.text_primary};
    }}

    QPushButton[variant="dangerGhost"] {{
        background-color: #FFFFFF;
        color: {t.error_text};
        border: 1px solid #FECACA;
    }}

    QPushButton[variant="dangerGhost"]:hover {{
        background-color: {t.error_soft};
        border-color: #FCA5A5;
    }}

    QPushButton[variant="recording"] {{
        background-color: #FEF3C7;
        color: #92400E;
        border: 1.5px solid {t.warning};
        font-weight: 600;
    }}

    QPushButton[presetChip="true"] {{
        background-color: {t.bg_app};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 7px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 500;
        min-height: 18px;
    }}

    QPushButton[presetChip="true"]:hover {{
        background-color: {t.bg_subtle};
        border-color: {t.border_strong};
        color: {t.text_primary};
    }}

    QPushButton[presetChip="true"][selected="true"] {{
        background-color: {t.accent_soft};
        color: {t.accent};
        border: 1px solid {t.accent};
        font-weight: 600;
    }}

    /* 键帽徽章 */
    QLabel[keycap="true"] {{
        background-color: #FFFFFF;
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-bottom: 2px solid #94A3B8;
        border-radius: 7px;
        padding: 5px 12px;
        font-size: 13px;
        font-weight: 700;
        min-height: 20px;
    }}

    QLabel[keycapRecording="true"] {{
        background-color: #FFFBEB;
        color: #92400E;
        border: 1.5px solid {t.warning};
        border-radius: 7px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 600;
        min-height: 20px;
    }}

    /* 表格样式 */
    QTableWidget {{
        background-color: #FFFFFF;
        color: {t.text_primary};
        border: 1px solid {t.border};
        border-radius: 8px;
        gridline-color: {t.border};
        selection-background-color: {t.accent_soft};
        selection-color: {t.text_primary};
        font-size: 13px;
    }}

    QTableWidget::item {{
        padding: 6px 10px;
    }}

    QHeaderView::section {{
        background-color: {t.bg_app};
        color: {t.text_secondary};
        font-size: 12px;
        font-weight: 600;
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid {t.border};
        border-right: 1px solid {t.border};
    }}

    QHeaderView::section:last {{
        border-right: none;
    }}

    /* 底部保存栏 */
    QFrame#FooterBar {{
        background-color: #FFFFFF;
        border-top: 1px solid {t.border};
    }}

    /* 历史记录对比块 */
    QFrame[rawBox="true"] {{
        background-color: {t.bg_app};
        border: 1px solid {t.border};
        border-radius: 8px;
    }}

    QFrame[polishedBox="true"] {{
        background-color: #F8FBFF;
        border: 1.5px solid #93C5FD;
        border-radius: 8px;
    }}

    QLabel[badge="engine"] {{
        background-color: {t.accent_soft};
        color: {t.accent};
        border: 1px solid {t.accent_border};
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 600;
    }}

    QLabel[badge="style"] {{
        background-color: {t.bg_subtle};
        color: {t.text_secondary};
        border: 1px solid {t.border};
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 500;
    }}

    QLabel[badge="fallback"] {{
        background-color: {t.warning_soft};
        color: {t.warning_text};
        border: 1px solid #FDE68A;
        border-radius: 10px;
        padding: 2px 9px;
        font-size: 11px;
        font-weight: 600;
    }}

    /* 现代细滚动条 */
    QScrollBar:vertical {{
        background: transparent;
        width: 8px;
        margin: 4px 2px 4px 0px;
    }}

    QScrollBar::handle:vertical {{
        background: #CBD5E1;
        border-radius: 4px;
        min-height: 28px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: #94A3B8;
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    """


def build_menu_qss() -> str:
    """构建托盘右键菜单浅色现代 QSS。"""
    t = THEME
    return f"""
    QMenu {{
        background-color: #FFFFFF;
        color: {t.text_primary};
        border: 1px solid {t.border_strong};
        border-radius: 10px;
        padding: 6px;
        font-family: {FONT_STACK};
        font-size: 13px;
    }}

    QMenu::item {{
        padding: 7px 26px 7px 14px;
        border-radius: 6px;
        margin: 1px 0px;
    }}

    QMenu::item:selected {{
        background-color: {t.accent_soft};
        color: {t.accent};
    }}

    QMenu::item:disabled {{
        color: {t.text_muted};
        background-color: transparent;
        font-weight: 600;
    }}

    QMenu::separator {{
        height: 1px;
        background-color: {t.border};
        margin: 5px 8px;
    }}
    """


class ModernCheckBox(QCheckBox):
    """自绘矢量对勾复选框，不依赖外部图标文件，高 DPI 下清晰锐利且不截断中文。"""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFont(make_font(10))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._hovered = False

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        text_w = fm.horizontalAdvance(self.text())
        text_h = fm.height()
        return QSize(18 + 10 + text_w + 16, max(28, text_h + 10))

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def enterEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # type: ignore[override]
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        box_size = 18
        y_box = (self.height() - box_size) / 2.0
        box_rect = QRectF(1.0, y_box, box_size, box_size)

        checked = self.isChecked()
        enabled = self.isEnabled()

        if checked:
            fill = QColor(THEME.accent if enabled else "#93C5FD")
            if self._hovered and enabled:
                fill = QColor(THEME.accent_hover)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(fill)
            painter.drawRoundedRect(box_rect, 5.0, 5.0)

            # 精致白色对勾
            pen = QPen(QColor("#FFFFFF"), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(box_rect.left() + 4.3, box_rect.top() + 9.2)
            path.lineTo(box_rect.left() + 7.6, box_rect.top() + 12.6)
            path.lineTo(box_rect.left() + 13.8, box_rect.top() + 5.8)
            painter.drawPath(path)
        else:
            bg = QColor("#FFFFFF" if enabled else THEME.bg_subtle)
            border_color = QColor(THEME.accent if (self._hovered and enabled) else THEME.border_strong)
            painter.setPen(QPen(border_color, 1.5))
            painter.setBrush(bg)
            painter.drawRoundedRect(box_rect, 5.0, 5.0)

        # 绘制文字
        painter.setFont(self.font())
        painter.setPen(QColor(THEME.text_primary if enabled else THEME.text_muted))
        text_rect = QRect(int(box_size + 11), 0, max(10, self.width() - box_size - 12), self.height())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())


class _RadioDot(QWidget):
    """卡片左侧精致单选圆点指示器。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._selected = False
        self.setFixedSize(20, 20)

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.update()

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        outer = QRectF(2.0, 2.0, 16.0, 16.0)
        if self._selected:
            painter.setPen(QPen(QColor(THEME.accent), 2.0))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(outer)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(THEME.accent))
            painter.drawEllipse(QRectF(6.0, 6.0, 8.0, 8.0))
        else:
            painter.setPen(QPen(QColor(THEME.border_strong), 1.6))
            painter.setBrush(QColor("#FFFFFF"))
            painter.drawEllipse(outer)


class SelectionCard(QFrame):
    """整卡可点击的精致单选卡片（用于引擎选择、排版风格选择与触发模式）。"""

    clicked = Signal(str)

    def __init__(
        self,
        value: str,
        title: str,
        description: str,
        badge: str = "",
        badge_accent: bool = False,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.value = value
        self._selected = False
        self._hovered = False
        self._badge_accent = badge_accent

        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 11, 14, 11)
        root.setSpacing(12)

        self._dot = _RadioDot(self)
        root.addWidget(self._dot, 0, Qt.AlignmentFlag.AlignTop)

        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(3)

        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(8)

        self._title_label = QLabel(title, self)
        self._title_label.setFont(make_font(10, bold=True))
        self._title_label.setStyleSheet(f"color: {THEME.text_primary}; background: transparent;")
        top_row.addWidget(self._title_label)

        if badge:
            self._badge_label = QLabel(badge, self)
            self._badge_label.setFont(make_font(8, bold=True))
            if badge_accent:
                self._badge_label.setStyleSheet(
                    f"background-color: {THEME.accent_soft}; color: {THEME.accent}; "
                    f"border: 1px solid {THEME.accent_border}; border-radius: 9px; padding: 2px 8px;"
                )
            else:
                self._badge_label.setStyleSheet(
                    f"background-color: {THEME.bg_subtle}; color: {THEME.text_secondary}; "
                    f"border: 1px solid {THEME.border}; border-radius: 9px; padding: 2px 8px;"
                )
            top_row.addWidget(self._badge_label)
        else:
            self._badge_label = None

        top_row.addStretch(1)
        body.addLayout(top_row)

        self._desc_label = QLabel(description, self)
        self._desc_label.setFont(make_font(9))
        self._desc_label.setWordWrap(True)
        self._desc_label.setStyleSheet(f"color: {THEME.text_secondary}; background: transparent;")
        body.addWidget(self._desc_label)

        root.addLayout(body, 1)
        self._apply_style()

    def is_selected(self) -> bool:
        return self._selected

    def set_selected(self, selected: bool) -> None:
        if self._selected == selected:
            return
        self._selected = selected
        self._dot.set_selected(selected)
        self._apply_style()

    def _apply_style(self) -> None:
        if self._selected:
            self.setStyleSheet(
                f"SelectionCard {{ background-color: {THEME.accent_soft}; "
                f"border: 1.5px solid {THEME.accent}; border-radius: 10px; }}"
            )
        elif self._hovered:
            self.setStyleSheet(
                f"SelectionCard {{ background-color: {THEME.bg_app}; "
                f"border: 1px solid #94A3B8; border-radius: 10px; }}"
            )
        else:
            self.setStyleSheet(
                f"SelectionCard {{ background-color: #FFFFFF; "
                f"border: 1px solid {THEME.border}; border-radius: 10px; }}"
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
            self.clicked.emit(self.value)
        super().mousePressEvent(event)


def build_studio_qss() -> str:
    """构建 Voice Flow CN Studio 极简建筑感 QSS（珠光浅灰侧栏 + 纯白宽裕工作区 + 思源黑体/DIN 精致字体体系）。"""
    s = STUDIO_THEME
    ui_stack = _format_qss_stack(get_ui_font_families(), "sans-serif")
    display_stack = _format_qss_stack(get_display_font_families(), "sans-serif")
    mono_stack = _format_qss_stack(get_mono_font_families(), "monospace")
    return f"""
    QMainWindow#StudioMainWindow {{
        background-color: {s.canvas_bg};
        color: {s.text_primary};
        font-family: {ui_stack};
        font-size: 13px;
    }}

    QWidget {{
        font-family: {ui_stack};
        color: {s.text_primary};
    }}

    /* 左侧珠光浅灰导航栏 */
    QFrame#StudioSidebar {{
        background-color: {s.sidebar_bg};
        border-right: 1px solid {s.sidebar_border};
    }}

    QFrame#StudioSidebar QLabel {{
        color: {s.sidebar_text};
        background: transparent;
    }}

    QLabel[studioRailSub="true"] {{
        color: {s.sidebar_text_muted};
        font-size: 11px;
        font-weight: 400;
        background: transparent;
    }}

    QPushButton[studioNav="true"] {{
        text-align: left;
        padding: 9px 12px;
        border-radius: 9px;
        border: 1px solid transparent;
        background-color: transparent;
        color: {s.text_secondary};
        font-size: 13px;
        font-weight: 400;
    }}

    QPushButton[studioNav="true"]:hover {{
        background-color: {s.sidebar_hover};
        color: {s.text_primary};
    }}

    QPushButton[studioNav="true"][active="true"] {{
        background-color: {s.sidebar_active};
        color: {s.text_primary};
        border: 1px solid {s.sidebar_dock_border};
        font-weight: 500;
    }}

    QFrame#SidebarDock {{
        background-color: {s.sidebar_dock_bg};
        border: 1px solid {s.sidebar_dock_border};
        border-radius: 12px;
    }}

    QPushButton[dockToggle="true"] {{
        background-color: {s.subtle_bg};
        color: {s.text_primary};
        border: 1px solid {s.card_border};
        border-radius: 8px;
        padding: 6px 10px;
        font-size: 12px;
        font-weight: 500;
    }}

    QPushButton[dockToggle="true"]:hover {{
        background-color: {s.sidebar_hover};
        border-color: {s.input_border};
    }}

    QPushButton[dockToggle="true"][paused="true"] {{
        background-color: {s.amber_soft};
        color: {s.amber_text};
        border-color: {s.amber_border};
    }}

    /* 右侧纯白主工作区 */
    QScrollArea {{
        border: none;
        background-color: {s.canvas_bg};
    }}

    QWidget#StudioPageContainer {{
        background-color: {s.canvas_bg};
    }}

    QFrame[card="true"] {{
        background-color: {s.card_bg};
        border: 1px solid {s.card_border};
        border-radius: 14px;
    }}

    QFrame[surface="quiet"] {{
        background-color: {s.subtle_bg};
        border: 1px solid {s.card_border};
        border-radius: 14px;
    }}

    QFrame[heroConsole="true"] {{
        background-color: {s.console_bg};
        border: 1px solid {s.console_border};
        border-radius: 12px;
    }}

    QFrame[heroConsole="true"][recording="true"] {{
        background-color: #14171F;
        border: 1px solid #262D3D;
        border-radius: 12px;
    }}

    QFrame[segmentTrack="true"] {{
        background-color: #F2F4F7;
        border: 1px solid #E6E9EF;
        border-radius: 10px;
    }}

    QPushButton[segmentBtn="true"] {{
        background-color: transparent;
        color: {s.text_secondary};
        border: 1px solid transparent;
        border-radius: 7px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 400;
        min-height: 18px;
    }}

    QPushButton[segmentBtn="true"]:hover {{
        color: {s.text_primary};
    }}

    QPushButton[segmentBtn="true"][selected="true"] {{
        background-color: #FFFFFF;
        color: {s.text_primary};
        border: 1px solid #E2E6ED;
        font-weight: 500;
    }}

    QFrame[statTile="true"] {{
        background-color: {s.subtle_bg};
        border: 1px solid {s.card_border};
        border-radius: 12px;
    }}

    QLabel[pageTitle="true"] {{
        font-family: {display_stack};
        font-size: 24px;
        font-weight: 500;
        letter-spacing: -0.3px;
        color: {s.text_primary};
        background: transparent;
    }}

    QLabel[pageSubtitle="true"] {{
        font-size: 13px;
        font-weight: 400;
        color: {s.text_muted};
        background: transparent;
    }}

    QLabel[cardTitle="true"] {{
        font-size: 14px;
        font-weight: 500;
        letter-spacing: -0.1px;
        color: {s.text_primary};
        background: transparent;
    }}

    QLabel[fieldLabel="true"] {{
        font-size: 13px;
        font-weight: 400;
        color: {s.text_secondary};
        background: transparent;
    }}

    QLabel[hintText="true"] {{
        font-size: 12px;
        font-weight: 400;
        color: {s.text_muted};
        background: transparent;
    }}

    QFrame[tipBox="true"] {{
        background-color: {s.subtle_bg};
        border: 1px solid {s.card_border};
        border-radius: 10px;
    }}

    QLabel[tipText="true"] {{
        font-size: 12px;
        color: {s.text_secondary};
        background: transparent;
    }}

    /* 输入框与微调控件 */
    QLineEdit, QPlainTextEdit {{
        background-color: {s.input_bg};
        color: {s.text_primary};
        border: 1px solid {s.input_border};
        border-radius: 9px;
        padding: 8px 12px;
        font-size: 13px;
        selection-background-color: {s.ink};
        selection-color: #FFFFFF;
    }}

    QLineEdit:hover, QPlainTextEdit:hover {{
        border-color: {s.border_hover};
    }}

    QLineEdit:focus, QPlainTextEdit:focus {{
        border: 1.5px solid {s.ink};
    }}

    QComboBox, QSpinBox, QDoubleSpinBox {{
        background-color: {s.input_bg};
        color: {s.text_primary};
        border: 1px solid {s.input_border};
        border-radius: 9px;
        padding: 6px 11px;
        font-size: 13px;
        min-height: 22px;
    }}

    QComboBox:hover, QSpinBox:hover, QDoubleSpinBox:hover {{
        border-color: {s.border_hover};
    }}

    QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
        border: 1.5px solid {s.ink};
    }}

    QComboBox::drop-down {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        width: 26px;
        border-left: 1px solid {s.card_border};
        border-top-right-radius: 8px;
        border-bottom-right-radius: 8px;
        background-color: {s.subtle_bg};
    }}

    QComboBox::down-arrow {{
        width: 0px;
        height: 0px;
        border: none;
        image: none;
    }}

    QComboBox QAbstractItemView {{
        background-color: #FFFFFF;
        color: {s.text_primary};
        border: 1px solid {s.input_border};
        border-radius: 10px;
        padding: 4px;
        outline: none;
        selection-background-color: {s.subtle_bg};
        selection-color: {s.text_primary};
    }}

    QSpinBox, QDoubleSpinBox {{
        padding-right: 26px;
    }}

    QSpinBox::up-button, QDoubleSpinBox::up-button {{
        subcontrol-origin: border;
        subcontrol-position: top right;
        width: 24px;
        border-left: 1px solid {s.card_border};
        border-bottom: 1px solid {s.card_border};
        border-top-right-radius: 8px;
        background-color: {s.subtle_bg};
    }}

    QSpinBox::down-button, QDoubleSpinBox::down-button {{
        subcontrol-origin: border;
        subcontrol-position: bottom right;
        width: 24px;
        border-left: 1px solid {s.card_border};
        border-bottom-right-radius: 8px;
        background-color: {s.subtle_bg};
    }}

    QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
    QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
        background-color: {s.sidebar_hover};
    }}

    QSpinBox::up-arrow, QDoubleSpinBox::up-arrow,
    QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
        width: 0px;
        height: 0px;
        border: none;
        image: none;
    }}

    /* 按钮体系（黑曜石高定主按钮 + 修长 Medium 字重） */
    QPushButton {{
        background-color: #FFFFFF;
        color: {s.text_primary};
        border: 1px solid {s.input_border};
        border-radius: 9px;
        padding: 7px 14px;
        font-size: 13px;
        font-weight: 400;
        min-height: 20px;
    }}

    QPushButton:hover {{
        background-color: {s.subtle_bg};
        border-color: {s.border_hover};
    }}

    QPushButton:pressed {{
        background-color: #ECEFF4;
    }}

    QPushButton[variant="primary"] {{
        background-color: {s.ink};
        color: #FFFFFF;
        border: 1px solid {s.ink};
        font-weight: 500;
        letter-spacing: 0.2px;
        padding: 8px 18px;
    }}

    QPushButton[variant="primary"]:hover {{
        background-color: {s.ink_hover};
        border-color: {s.ink_hover};
    }}

    QPushButton[variant="primary"]:pressed {{
        background-color: {s.ink_pressed};
    }}

    QPushButton[variant="emerald"] {{
        background-color: {s.ink};
        color: #FFFFFF;
        border: 1px solid {s.ink};
        border-radius: 10px;
        font-weight: 500;
        letter-spacing: 0.2px;
        padding: 8px 18px;
    }}

    QPushButton[variant="emerald"]:hover {{
        background-color: {s.ink_hover};
        border-color: {s.ink_hover};
    }}

    QPushButton[variant="danger"] {{
        background-color: {s.danger};
        color: #FFFFFF;
        border: 1px solid {s.danger};
        border-radius: 10px;
        font-weight: 500;
        letter-spacing: 0.2px;
        padding: 8px 18px;
    }}

    QPushButton[variant="danger"]:hover {{
        background-color: {s.danger_hover};
        border-color: {s.danger_hover};
    }}

    QPushButton[variant="softPrimary"] {{
        background-color: {s.subtle_bg};
        color: {s.text_primary};
        border: 1px solid {s.card_border};
        font-weight: 500;
    }}

    QPushButton[variant="softPrimary"]:hover {{
        background-color: {s.sidebar_hover};
        border-color: {s.input_border};
    }}

    QPushButton[variant="ghost"] {{
        background-color: transparent;
        color: {s.text_secondary};
        border: 1px solid transparent;
        padding: 5px 10px;
        font-size: 12px;
        font-weight: 400;
    }}

    QPushButton[variant="ghost"]:hover {{
        background-color: {s.subtle_bg};
        color: {s.text_primary};
    }}

    QPushButton[variant="dangerGhost"] {{
        background-color: #FFFFFF;
        color: {s.danger_text};
        border: 1px solid {s.danger_border};
    }}

    QPushButton[variant="dangerGhost"]:hover {{
        background-color: {s.danger_soft};
    }}

    QPushButton[variant="recording"] {{
        background-color: {s.amber_soft};
        color: {s.amber_text};
        border: 1.5px solid {s.amber};
        font-weight: 500;
    }}

    QPushButton[presetChip="true"] {{
        background-color: {s.subtle_bg};
        color: {s.text_secondary};
        border: 1px solid {s.card_border};
        border-radius: 8px;
        padding: 5px 12px;
        font-size: 12px;
        font-weight: 400;
        min-height: 18px;
    }}

    QPushButton[presetChip="true"]:hover {{
        background-color: {s.sidebar_hover};
        border-color: {s.input_border};
        color: {s.text_primary};
    }}

    QPushButton[presetChip="true"][selected="true"] {{
        background-color: {s.ink};
        color: #FFFFFF;
        border: 1px solid {s.ink};
        font-weight: 500;
    }}

    QLabel[keycap="true"] {{
        background-color: #FFFFFF;
        color: {s.text_primary};
        border: 1px solid {s.input_border};
        border-bottom: 2px solid #C5CCD6;
        border-radius: 8px;
        padding: 4px 11px;
        font-family: {mono_stack};
        font-size: 12px;
        font-weight: 500;
        min-height: 20px;
    }}

    QLabel[keycapRecording="true"] {{
        background-color: {s.amber_soft};
        color: {s.amber_text};
        border: 1.5px solid {s.amber};
        border-radius: 8px;
        padding: 4px 12px;
        font-size: 12px;
        font-weight: 500;
        min-height: 20px;
    }}

    /* 表格与对照区 */
    QTableWidget {{
        background-color: #FFFFFF;
        color: {s.text_primary};
        border: 1px solid {s.card_border};
        border-radius: 10px;
        gridline-color: #F0F2F5;
        selection-background-color: {s.subtle_bg};
        selection-color: {s.text_primary};
        font-size: 13px;
    }}

    QTableWidget::item {{
        padding: 6px 10px;
    }}

    QHeaderView::section {{
        background-color: {s.subtle_bg};
        color: {s.text_secondary};
        font-size: 12px;
        font-weight: 500;
        padding: 8px 10px;
        border: none;
        border-bottom: 1px solid {s.card_border};
        border-right: 1px solid {s.card_border};
    }}

    QHeaderView::section:last {{
        border-right: none;
    }}

    QFrame[rawBox="true"] {{
        background-color: {s.subtle_bg};
        border: 1px solid {s.card_border};
        border-radius: 10px;
    }}

    QFrame[polishedBox="true"] {{
        background-color: #FFFFFF;
        border: 1.5px solid #D5DFEE;
        border-radius: 10px;
    }}

    QFrame[recentRow="true"] {{
        background-color: transparent;
        border: none;
        border-bottom: 1px solid #F0F2F5;
        border-radius: 0px;
    }}

    QLabel[badge="engine"] {{
        background-color: {s.accent_soft};
        color: {s.accent};
        border: 1px solid {s.accent_border};
        border-radius: 6px;
        padding: 2px 7px;
        font-size: 11px;
        font-weight: 500;
    }}

    QLabel[badge="emerald"] {{
        background-color: {s.emerald_soft};
        color: {s.emerald_text};
        border: 1px solid {s.emerald_border};
        border-radius: 6px;
        padding: 2px 7px;
        font-size: 11px;
        font-weight: 500;
    }}

    QLabel[badge="style"] {{
        background-color: {s.subtle_bg};
        color: {s.text_secondary};
        border: 1px solid {s.card_border};
        border-radius: 6px;
        padding: 2px 7px;
        font-size: 11px;
        font-weight: 400;
    }}

    QLabel[badge="fallback"] {{
        background-color: {s.amber_soft};
        color: {s.amber_text};
        border: 1px solid {s.amber_border};
        border-radius: 6px;
        padding: 2px 7px;
        font-size: 11px;
        font-weight: 500;
    }}

    QFrame#StudioToastBar {{
        background-color: rgba(255, 255, 255, 248);
        border-top: 1px solid {s.card_border};
    }}

    QScrollBar:vertical {{
        background: transparent;
        width: 7px;
        margin: 6px 2px 6px 0px;
    }}

    QScrollBar::handle:vertical {{
        background: #DCE1E8;
        border-radius: 3px;
        min-height: 28px;
    }}

    QScrollBar::handle:vertical:hover {{
        background: #B8C0CC;
    }}

    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
        background: transparent;
        height: 0px;
    }}
    """


class StyledComboBox(QComboBox):
    """自绘细腻下拉尖角的下拉框（支持普通与可编辑模式）。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() - 13.5
        cy = self.height() / 2.0
        pen = QPen(
            QColor(STUDIO_THEME.text_secondary),
            1.6,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        path = QPainterPath()
        path.moveTo(QPointF(cx - 3.6, cy - 1.6))
        path.lineTo(QPointF(cx, cy + 2.2))
        path.lineTo(QPointF(cx + 3.6, cy - 1.6))
        painter.drawPath(path)


def _paint_spin_chevrons(widget: QWidget) -> None:
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = widget.width() - 12.5
    h = float(widget.height())
    up_cy = h * 0.27
    down_cy = h * 0.73
    pen = QPen(
        QColor(STUDIO_THEME.text_secondary),
        1.5,
        Qt.PenStyle.SolidLine,
        Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin,
    )
    painter.setPen(pen)
    up_path = QPainterPath()
    up_path.moveTo(QPointF(cx - 3.2, up_cy + 1.5))
    up_path.lineTo(QPointF(cx, up_cy - 1.7))
    up_path.lineTo(QPointF(cx + 3.2, up_cy + 1.5))
    painter.drawPath(up_path)

    down_path = QPainterPath()
    down_path.moveTo(QPointF(cx - 3.2, down_cy - 1.5))
    down_path.lineTo(QPointF(cx, down_cy + 1.7))
    down_path.lineTo(QPointF(cx + 3.2, down_cy - 1.5))
    painter.drawPath(down_path)


class StyledSpinBox(QSpinBox):
    """自绘矢量上下尖角的整数微调框。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        _paint_spin_chevrons(self)


class StyledDoubleSpinBox(QDoubleSpinBox):
    """自绘矢量上下尖角的浮点微调框。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        _paint_spin_chevrons(self)
