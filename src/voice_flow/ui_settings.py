"""Voice Flow CN 设置与历史对照主面板（浅色工作室质感，4 页侧边导航 + 卡片滚动布局）。"""

from __future__ import annotations

from copy import deepcopy
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .types import (
    ApiConfig,
    AppConfig,
    HotkeyConfig,
    OllamaConfig,
    PolishEngine,
    PolishStyle,
    TranscriptRecord,
)
from .ui_hotkey_widget import HotkeyRecorderWidget
from .ui_theme import (
    THEME,
    ModernCheckBox,
    SelectionCard,
    build_settings_qss,
    make_font,
)

_ENGINE_LABELS: dict[str, str] = {
    PolishEngine.LOCAL_OLLAMA.value: "本地 Ollama",
    PolishEngine.DEEPSEEK_API.value: "DeepSeek API",
    PolishEngine.OFFLINE_RULES.value: "离线规则",
}

_STYLE_LABELS: dict[str, str] = {
    PolishStyle.AI_PROMPT.value: "给 AI 提需求",
    PolishStyle.DAILY_CHAT.value: "日常口语",
    PolishStyle.LITERAL_CLEAN.value: "轻度清洗",
}


class _BrandMark(QWidget):
    """左侧栏顶部 32x32 精致矢量声波徽标。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(34, 34)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 1.0, 32.0, 32.0)
        grad = QLinearGradient(0.0, 1.0, 32.0, 33.0)
        grad.setColorAt(0.0, QColor("#1E293B"))
        grad.setColorAt(1.0, QColor("#0F172A"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(grad)
        painter.drawRoundedRect(rect, 9.0, 9.0)

        # 5 根精致声波柱（中柱采用强调蓝绿渐变）
        bars = ((9.5, 9.0), (13.5, 15.0), (17.5, 19.0), (21.5, 13.0), (25.5, 8.5))
        cy = 17.0
        for idx, (cx, h) in enumerate(bars):
            color = QColor("#38BDF8") if idx == 2 else QColor("#F8FAFC")
            if idx in (1, 3):
                color = QColor("#93C5FD")
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(cx - 1.35, cy - h / 2.0, 2.7, h), 1.35, 1.35)


class _EmptyHistoryBadge(QWidget):
    """历史记录空态柔和矢量图标。"""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setFixedSize(54, 54)

    def paintEvent(self, event) -> None:  # type: ignore[override]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        painter.setPen(QPen(QColor(THEME.accent_border), 1.5))
        painter.setBrush(QColor(THEME.accent_soft))
        painter.drawEllipse(QRectF(3.0, 3.0, 48.0, 48.0))

        # 极简麦克风线条
        pen = QPen(QColor(THEME.accent), 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(QRectF(23.0, 15.0, 8.0, 14.0), 4.0, 4.0)

        arc = QPainterPath()
        arc.arcMoveTo(QRectF(19.0, 19.0, 16.0, 14.0), 180.0)
        arc.arcTo(QRectF(19.0, 19.0, 16.0, 14.0), 180.0, 180.0)
        painter.drawPath(arc)
        painter.drawLine(27, 33, 27, 38)
        painter.drawLine(23, 38, 31, 38)


class _StyledComboBox(QComboBox):
    """自绘细腻下拉箭头的下拉框，保证高 DPI 与无头渲染下视觉一致。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        cx = self.width() - 13.5
        cy = self.height() / 2.0
        pen = QPen(QColor(THEME.text_secondary), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        path = QPainterPath()
        path.moveTo(QPointF(cx - 3.6, cy - 1.6))
        path.lineTo(QPointF(cx, cy + 2.2))
        path.lineTo(QPointF(cx + 3.6, cy - 1.6))
        painter.drawPath(path)


def _paint_spin_chevrons(widget: QWidget) -> None:
    """在 SpinBox 右侧上下按钮区绘制清晰的矢量上下尖角，避免自定义 QSS 破坏原生箭头。"""
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    cx = widget.width() - 12.5
    h = float(widget.height())
    up_cy = h * 0.27
    down_cy = h * 0.73
    pen = QPen(
        QColor(THEME.text_secondary),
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


class _StyledSpinBox(QSpinBox):
    """自绘矢量上下箭头的整数微调框。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        _paint_spin_chevrons(self)


class _StyledDoubleSpinBox(QDoubleSpinBox):
    """自绘矢量上下箭头的浮点微调框。"""

    def paintEvent(self, event) -> None:  # type: ignore[override]
        super().paintEvent(event)
        _paint_spin_chevrons(self)


class _CardFrame(QFrame):
    """带标题与圆角白底的通用卡片容器。"""

    def __init__(self, title: str = "", subtitle: str = "", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setProperty("card", True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        self.body_layout = QVBoxLayout(self)
        self.body_layout.setContentsMargins(18, 16, 18, 16)
        self.body_layout.setSpacing(12)

        if title:
            title_lbl = QLabel(title, self)
            title_lbl.setProperty("cardTitle", True)
            self.body_layout.addWidget(title_lbl)
        if subtitle:
            sub_lbl = QLabel(subtitle, self)
            sub_lbl.setProperty("hintText", True)
            sub_lbl.setWordWrap(True)
            self.body_layout.addWidget(sub_lbl)


class SettingsWindow(QDialog):
    """Voice Flow CN 设置与历史对照主窗口。"""

    config_saved = Signal(object)
    hotwords_saved = Signal(list, dict, dict)
    test_ollama_requested = Signal(object)
    test_api_requested = Signal(object)
    clear_history_requested = Signal()
    refresh_history_requested = Signal()
    record_hotkey_requested = Signal()
    record_hotkey_cancelled = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("SettingsWindow")
        self.setWindowTitle("Voice Flow CN — 设置与历史对照")
        self.resize(880, 620)
        self.setMinimumSize(800, 540)
        self.setFont(make_font(10))
        self.setStyleSheet(build_settings_qss())

        self._base_config: AppConfig = AppConfig()
        self._audio_devices: list[str] = []
        self._selected_trigger_mode: str = "hold"
        self._selected_engine: str = PolishEngine.LOCAL_OLLAMA.value
        self._selected_style: str = PolishStyle.AI_PROMPT.value
        self._api_key_visible: bool = False

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._clear_toast)

        self._build_ui()
        # 以默认配置初始化控件状态，确保未调 load_state 时也能干净展示
        self.load_state(
            config=AppConfig(),
            hotwords=[],
            exact_replacements={},
            pinyin_replacements={},
            history_records=[],
            audio_devices=[],
        )
        self.select_tab(0)

    # ------------------------------------------------------------------
    # 主框架构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        # 左侧清爽导航栏
        sidebar = self._build_sidebar()
        body.addWidget(sidebar)

        # 右侧 4 页堆栈区
        self._stack = QStackedWidget(self)
        self._stack.addWidget(self._wrap_scroll(self._build_page_voice_hotkey()))
        self._stack.addWidget(self._wrap_scroll(self._build_page_polish()))
        self._stack.addWidget(self._wrap_scroll(self._build_page_hotwords()))
        self._stack.addWidget(self._wrap_scroll(self._build_page_history()))
        body.addWidget(self._stack, 1)

        outer.addLayout(body, 1)

        # 底部统一保存栏
        outer.addWidget(self._build_footer_bar())

    def _build_sidebar(self) -> QFrame:
        sidebar = QFrame(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(202)

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(14, 18, 14, 16)
        layout.setSpacing(6)

        # 品牌头
        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(4, 0, 4, 10)
        brand_row.setSpacing(10)
        brand_row.addWidget(_BrandMark(sidebar))

        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 0, 0, 0)
        brand_text.setSpacing(1)
        title = QLabel("Voice Flow CN", sidebar)
        title.setObjectName("BrandTitle")
        sub = QLabel("中文 AI 语音排版", sidebar)
        sub.setObjectName("BrandSub")
        brand_text.addWidget(title)
        brand_text.addWidget(sub)
        brand_row.addLayout(brand_text, 1)
        layout.addLayout(brand_row)

        divider = QFrame(sidebar)
        divider.setFixedHeight(1)
        divider.setStyleSheet(f"background-color: {THEME.border};")
        layout.addWidget(divider)
        layout.addSpacing(8)

        # 4 个导航项
        nav_labels = (
            "语音与快捷键",
            "润色与排版",
            "热词与纠错词典",
            "历史对照记录",
        )
        self._nav_buttons: list[QPushButton] = []
        for idx, text in enumerate(nav_labels):
            btn = QPushButton(text, sidebar)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("navItem", True)
            btn.setProperty("active", False)
            btn.clicked.connect(lambda _checked=False, i=idx: self.select_tab(i))
            layout.addWidget(btn)
            self._nav_buttons.append(btn)

        layout.addStretch(1)

        footer = QLabel("v0.1.0 · 本地优先 · 免费开源", sidebar)
        footer.setObjectName("SidebarFooter")
        footer.setContentsMargins(6, 0, 4, 0)
        layout.addWidget(footer)
        return sidebar

    def _wrap_scroll(self, page_widget: QWidget) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(page_widget)
        return scroll

    def _create_page_container(self, title: str, subtitle: str) -> tuple[QWidget, QVBoxLayout, QHBoxLayout]:
        container = QWidget(self)
        container.setObjectName("ScrollContent")
        layout = QVBoxLayout(container)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.setSpacing(14)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 4)
        header_row.setSpacing(10)

        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(3)
        title_lbl = QLabel(title, container)
        title_lbl.setObjectName("PageTitle")
        sub_lbl = QLabel(subtitle, container)
        sub_lbl.setObjectName("PageSubtitle")
        sub_lbl.setWordWrap(True)
        title_col.addWidget(title_lbl)
        title_col.addWidget(sub_lbl)
        header_row.addLayout(title_col, 1)

        layout.addLayout(header_row)
        return container, layout, header_row

    def _build_footer_bar(self) -> QFrame:
        bar = QFrame(self)
        bar.setObjectName("FooterBar")
        bar.setFixedHeight(60)

        row = QHBoxLayout(bar)
        row.setContentsMargins(20, 10, 20, 10)
        row.setSpacing(10)

        self._toast_label = QLabel("", bar)
        self._toast_label.setFont(make_font(9, bold=True))
        self._toast_label.setStyleSheet(f"color: {THEME.success_text}; background: transparent;")
        row.addWidget(self._toast_label, 1)

        self._reset_btn = QPushButton("恢复默认", bar)
        self._reset_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._reset_btn.setProperty("variant", "ghost")
        self._reset_btn.clicked.connect(self._on_reset_defaults)
        row.addWidget(self._reset_btn)

        self._cancel_btn = QPushButton("取消", bar)
        self._cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.setMinimumWidth(82)
        self._cancel_btn.clicked.connect(self.reject)
        row.addWidget(self._cancel_btn)

        self._save_btn = QPushButton("保存设置", bar)
        self._save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._save_btn.setProperty("variant", "primary")
        self._save_btn.setMinimumWidth(104)
        self._save_btn.clicked.connect(self._on_save_clicked)
        row.addWidget(self._save_btn)

        return bar

    # ------------------------------------------------------------------
    # Tab 0：语音与快捷键
    # ------------------------------------------------------------------
    def _build_page_voice_hotkey(self) -> QWidget:
        page, layout, _ = self._create_page_container(
            "语音与快捷键",
            "自定义全局呼出热键、锁麦长录音手势与音频输入偏好",
        )

        # 卡 1：全局快捷键
        hk_card = _CardFrame("全局触发快捷键", parent=page)
        self._hotkey_widget = HotkeyRecorderWidget(parent=hk_card)
        self._hotkey_widget.record_requested.connect(self.record_hotkey_requested.emit)
        self._hotkey_widget.record_cancelled.connect(self.record_hotkey_cancelled.emit)
        hk_card.body_layout.addWidget(self._hotkey_widget)

        tip_box = QFrame(hk_card)
        tip_box.setProperty("tipBox", True)
        tip_layout = QVBoxLayout(tip_box)
        tip_layout.setContentsMargins(12, 9, 12, 9)
        tip_lbl = QLabel(
            "使用小贴士：当前默认为 Ctrl + Space（Ctrl + 空格键，单手顺手且会自动拦截空格防止误切输入法）。"
            "长段口述需求时，按住主热键期间轻按 Tab 可锁定麦克风，说完再按主热键上屏或按 Esc 取消。",
            tip_box,
        )
        tip_lbl.setProperty("tipText", True)
        tip_lbl.setWordWrap(True)
        tip_layout.addWidget(tip_lbl)
        hk_card.body_layout.addWidget(tip_box)
        layout.addWidget(hk_card)

        # 卡 2：触发方式与防误触
        mode_card = _CardFrame("触发方式与锁麦设置", parent=page)

        mode_cards_row = QHBoxLayout()
        mode_cards_row.setContentsMargins(0, 0, 0, 0)
        mode_cards_row.setSpacing(10)

        self._trigger_cards: dict[str, SelectionCard] = {}
        hold_card = SelectionCard(
            value="hold",
            title="按住说话，松手出字",
            description="像对讲机一样按住录音、松手自动排版上屏",
            badge="推荐",
            badge_accent=True,
            parent=mode_card,
        )
        toggle_card = SelectionCard(
            value="toggle",
            title="按一下开始，再按结束",
            description="轻按开关录音，适合习惯免按住的长句表达",
            parent=mode_card,
        )
        for card in (hold_card, toggle_card):
            card.clicked.connect(self._select_trigger_mode)
            mode_cards_row.addWidget(card, 1)
            self._trigger_cards[card.value] = card
        mode_card.body_layout.addLayout(mode_cards_row)

        # 锁麦键行
        lock_row = QHBoxLayout()
        lock_row.setSpacing(12)
        lock_lbl = QLabel("按住时锁麦键", mode_card)
        lock_lbl.setProperty("fieldLabel", True)
        lock_lbl.setFixedWidth(116)
        self._lock_key_combo = _StyledComboBox(mode_card)
        self._lock_key_combo.addItem("Tab（制表键，配合 Ctrl + Space 推荐）", "tab")
        self._lock_key_combo.addItem("Space（空格键）", "space")
        self._lock_key_combo.addItem("无（禁用锁麦）", "")
        self._lock_key_combo.setMinimumWidth(210)
        lock_hint = QLabel("仅在“按住说话”模式下生效", mode_card)
        lock_hint.setProperty("hintText", True)
        lock_row.addWidget(lock_lbl)
        lock_row.addWidget(self._lock_key_combo)
        lock_row.addWidget(lock_hint, 1)
        mode_card.body_layout.addLayout(lock_row)

        # 最短防误触时长行
        min_hold_row = QHBoxLayout()
        min_hold_row.setSpacing(12)
        min_hold_lbl = QLabel("最短防误触时长", mode_card)
        min_hold_lbl.setProperty("fieldLabel", True)
        min_hold_lbl.setFixedWidth(116)
        self._min_hold_spin = _StyledSpinBox(mode_card)
        self._min_hold_spin.setRange(80, 1500)
        self._min_hold_spin.setSingleStep(20)
        self._min_hold_spin.setSuffix(" ms")
        self._min_hold_spin.setFixedWidth(128)
        min_hold_hint = QLabel("按键时长短于该值时视为误触并自动忽略", mode_card)
        min_hold_hint.setProperty("hintText", True)
        min_hold_row.addWidget(min_hold_lbl)
        min_hold_row.addWidget(self._min_hold_spin)
        min_hold_row.addWidget(min_hold_hint, 1)
        mode_card.body_layout.addLayout(min_hold_row)
        layout.addWidget(mode_card)

        # 卡 3：音频设备与上屏体验
        io_card = _CardFrame("麦克风与上屏体验", parent=page)

        mic_row = QHBoxLayout()
        mic_row.setSpacing(12)
        mic_lbl = QLabel("输入麦克风", io_card)
        mic_lbl.setProperty("fieldLabel", True)
        mic_lbl.setFixedWidth(116)
        self._mic_combo = _StyledComboBox(io_card)
        self._mic_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        mic_row.addWidget(mic_lbl)
        mic_row.addWidget(self._mic_combo, 1)
        io_card.body_layout.addLayout(mic_row)

        self._restore_clipboard_cb = ModernCheckBox("文字上屏后自动恢复原剪贴板内容", io_card)
        self._show_capsule_cb = ModernCheckBox("录音与排版时在屏幕底部显示深色悬浮波形胶囊", io_card)
        io_card.body_layout.addWidget(self._restore_clipboard_cb)
        io_card.body_layout.addWidget(self._show_capsule_cb)
        layout.addWidget(io_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 1：润色与排版
    # ------------------------------------------------------------------
    def _build_page_polish(self) -> QWidget:
        page, layout, _ = self._create_page_container(
            "润色与排版",
            "按需选择本地免费离线模型、DeepSeek 云端高精润色或极速规则清洗",
        )

        # 卡 1：三档润色引擎单选卡片
        engine_card = _CardFrame("润色引擎", parent=page)
        self._engine_cards: dict[str, SelectionCard] = {}
        engine_specs = (
            (
                PolishEngine.LOCAL_OLLAMA.value,
                "本地 Ollama 离线大模型（Qwen2.5-3B，零费用）",
                "本机免费运行，数据不出电脑，适合日常与给 AI 提需求",
                "默认 · 零费用",
                True,
            ),
            (
                PolishEngine.DEEPSEEK_API.value,
                "DeepSeek API（高精推荐）",
                "长段技术需求与复杂逻辑排版更精准，支持自定义 OpenAI 兼容接口",
                "高精推荐",
                True,
            ),
            (
                PolishEngine.OFFLINE_RULES.value,
                "极速离线规则（0.2s 秒出）",
                "纯本地规则去语气词 + 专词纠错，零模型延迟、极速直出",
                "0.2s 秒出",
                False,
            ),
        )
        for val, title, desc, badge, accent in engine_specs:
            card = SelectionCard(val, title, desc, badge=badge, badge_accent=accent, parent=engine_card)
            card.clicked.connect(self._select_engine)
            engine_card.body_layout.addWidget(card)
            self._engine_cards[val] = card
        layout.addWidget(engine_card)

        # 卡 2：排版风格单选
        style_card = _CardFrame("中文排版风格", parent=page)
        self._style_cards: dict[str, SelectionCard] = {}
        style_specs = (
            (
                PolishStyle.AI_PROMPT.value,
                "给 AI 提需求（默认）",
                "自动去除口头禅、纠正口误并智能分点整理，准确保留中英专业术语",
                "默认",
                True,
            ),
            (
                PolishStyle.DAILY_CHAT.value,
                "日常清晰口语",
                "去掉冗余语气词与重复停顿，输出自然顺畅的中文句子，不强行分点",
                "",
                False,
            ),
            (
                PolishStyle.LITERAL_CLEAN.value,
                "轻度清洗",
                "仅做基础标点整理与明显语气词清理，最大程度保留原话表达",
                "",
                False,
            ),
        )
        for val, title, desc, badge, accent in style_specs:
            card = SelectionCard(val, title, desc, badge=badge, badge_accent=accent, parent=style_card)
            card.clicked.connect(self._select_style)
            style_card.body_layout.addWidget(card)
            self._style_cards[val] = card
        layout.addWidget(style_card)

        # 卡 3：本地 Ollama 配置卡
        ollama_card = _CardFrame("本地 Ollama 配置", parent=page)

        ol_url_row = self._make_form_row("服务地址", ollama_card)
        self._ollama_url_edit = QLineEdit(ollama_card)
        self._ollama_url_edit.setPlaceholderText("http://127.0.0.1:11434")
        ol_url_row.addWidget(self._ollama_url_edit, 1)
        ollama_card.body_layout.addLayout(ol_url_row)

        ol_model_row = self._make_form_row("模型名称", ollama_card)
        self._ollama_model_edit = QLineEdit(ollama_card)
        self._ollama_model_edit.setPlaceholderText("qwen2.5:3b")
        ol_model_row.addWidget(self._ollama_model_edit, 1)
        ollama_card.body_layout.addLayout(ol_model_row)

        ol_timeout_row = self._make_form_row("超时时间", ollama_card)
        self._ollama_timeout_spin = _StyledDoubleSpinBox(ollama_card)
        self._ollama_timeout_spin.setRange(2.0, 120.0)
        self._ollama_timeout_spin.setSingleStep(1.0)
        self._ollama_timeout_spin.setDecimals(1)
        self._ollama_timeout_spin.setSuffix(" 秒")
        self._ollama_timeout_spin.setFixedWidth(128)
        ol_timeout_row.addWidget(self._ollama_timeout_spin)
        ol_timeout_row.addStretch(1)
        ollama_card.body_layout.addLayout(ol_timeout_row)

        ol_action_row = QHBoxLayout()
        ol_action_row.setSpacing(10)
        self._test_ollama_btn = QPushButton("检测本地 Ollama", ollama_card)
        self._test_ollama_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_ollama_btn.setProperty("variant", "softPrimary")
        self._test_ollama_btn.clicked.connect(self._on_test_ollama_clicked)
        self._ollama_status_label = QLabel("未检测（填写后可直接点击测试，无需先保存）", ollama_card)
        self._ollama_status_label.setProperty("hintText", True)
        self._ollama_status_label.setWordWrap(True)
        ol_action_row.addWidget(self._test_ollama_btn)
        ol_action_row.addWidget(self._ollama_status_label, 1)
        ollama_card.body_layout.addLayout(ol_action_row)
        layout.addWidget(ollama_card)

        # 卡 4：DeepSeek / OpenAI API 配置卡
        api_card = _CardFrame("DeepSeek / OpenAI 兼容 API 配置", parent=page)

        key_row = self._make_form_row("API Key", api_card)
        self._api_key_edit = QLineEdit(api_card)
        self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self._api_key_edit.setPlaceholderText("sk-...")
        self._toggle_api_key_btn = QPushButton("显示", api_card)
        self._toggle_api_key_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_api_key_btn.setFixedWidth(66)
        self._toggle_api_key_btn.clicked.connect(self._toggle_api_key_visibility)
        key_row.addWidget(self._api_key_edit, 1)
        key_row.addWidget(self._toggle_api_key_btn)
        api_card.body_layout.addLayout(key_row)

        api_url_row = self._make_form_row("Base URL", api_card)
        self._api_url_edit = QLineEdit(api_card)
        self._api_url_edit.setPlaceholderText("https://api.deepseek.com")
        api_url_row.addWidget(self._api_url_edit, 1)
        api_card.body_layout.addLayout(api_url_row)

        api_model_row = self._make_form_row("模型名称", api_card)
        self._api_model_edit = QLineEdit(api_card)
        self._api_model_edit.setPlaceholderText("deepseek-chat")
        api_model_row.addWidget(self._api_model_edit, 1)
        api_card.body_layout.addLayout(api_model_row)

        api_action_row = QHBoxLayout()
        api_action_row.setSpacing(10)
        self._test_api_btn = QPushButton("测试 API 连接", api_card)
        self._test_api_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._test_api_btn.setProperty("variant", "softPrimary")
        self._test_api_btn.clicked.connect(self._on_test_api_clicked)
        self._api_status_label = QLabel("未测试（填入 Key 后可直接点击测试连接）", api_card)
        self._api_status_label.setProperty("hintText", True)
        self._api_status_label.setWordWrap(True)
        api_action_row.addWidget(self._test_api_btn)
        api_action_row.addWidget(self._api_status_label, 1)
        api_card.body_layout.addLayout(api_action_row)
        layout.addWidget(api_card)

        # 卡 5：容错兜底开关
        fallback_card = _CardFrame("异常容错", parent=page)
        self._fallback_rules_cb = ModernCheckBox(
            "LLM 超时或连接失败时，自动回退离线规则直出（默认开启，确保不丢字）",
            fallback_card,
        )
        fallback_card.body_layout.addWidget(self._fallback_rules_cb)
        layout.addWidget(fallback_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 2：热词与纠错词典
    # ------------------------------------------------------------------
    def _build_page_hotwords(self) -> QWidget:
        page, layout, _ = self._create_page_container(
            "热词与纠错词典",
            "定制专属技术词汇与高频同音纠错映射，越用越懂你的表达习惯",
        )

        # 卡 1：专业热词
        hw_card = _CardFrame(
            "专业热词表",
            "每行填写一个词条（如 DeepSeek、Prompt、JSON、PySide6），优先保护专词大小写与拼写。",
            parent=page,
        )
        self._hotwords_edit = QPlainTextEdit(hw_card)
        self._hotwords_edit.setPlaceholderText("DeepSeek\nPrompt\nJSON\nWispr Flow")
        self._hotwords_edit.setMinimumHeight(112)
        self._hotwords_edit.setMaximumHeight(160)
        hw_card.body_layout.addWidget(self._hotwords_edit)
        layout.addWidget(hw_card)

        # 卡 2：固定错词替换表
        exact_card = _CardFrame(parent=page)
        exact_header = QHBoxLayout()
        exact_header.setContentsMargins(0, 0, 0, 0)
        exact_title = QLabel("固定错词替换（精确匹配）", exact_card)
        exact_title.setProperty("cardTitle", True)
        exact_add_btn = QPushButton("新增一行", exact_card)
        exact_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        exact_add_btn.setProperty("variant", "softPrimary")
        exact_del_btn = QPushButton("删除选中", exact_card)
        exact_del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        exact_del_btn.setProperty("variant", "dangerGhost")
        exact_header.addWidget(exact_title)
        exact_header.addStretch(1)
        exact_header.addWidget(exact_add_btn)
        exact_header.addWidget(exact_del_btn)
        exact_card.body_layout.addLayout(exact_header)

        self._exact_table = self._create_pair_table("识别错词", "正确词", exact_card)
        exact_add_btn.clicked.connect(lambda: self._add_table_row(self._exact_table))
        exact_del_btn.clicked.connect(lambda: self._delete_selected_rows(self._exact_table))
        exact_card.body_layout.addWidget(self._exact_table)
        layout.addWidget(exact_card)

        # 卡 3：拼音同音替换表
        pinyin_card = _CardFrame(parent=page)
        pinyin_header = QHBoxLayout()
        pinyin_header.setContentsMargins(0, 0, 0, 0)
        pinyin_title = QLabel("拼音同音替换", pinyin_card)
        pinyin_title.setProperty("cardTitle", True)
        pinyin_add_btn = QPushButton("新增一行", pinyin_card)
        pinyin_add_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pinyin_add_btn.setProperty("variant", "softPrimary")
        pinyin_del_btn = QPushButton("删除选中", pinyin_card)
        pinyin_del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        pinyin_del_btn.setProperty("variant", "dangerGhost")
        pinyin_header.addWidget(pinyin_title)
        pinyin_header.addStretch(1)
        pinyin_header.addWidget(pinyin_add_btn)
        pinyin_header.addWidget(pinyin_del_btn)
        pinyin_card.body_layout.addLayout(pinyin_header)

        pinyin_desc = QLabel(
            "按汉语拼音自动纠偏同音误识（例如“文具”→“工具”、“滴普希克”→“DeepSeek”），对未精确命中的同音字词也生效。",
            pinyin_card,
        )
        pinyin_desc.setProperty("hintText", True)
        pinyin_desc.setWordWrap(True)
        pinyin_card.body_layout.addWidget(pinyin_desc)

        self._pinyin_table = self._create_pair_table("同音错词", "正确词", pinyin_card)
        pinyin_add_btn.clicked.connect(lambda: self._add_table_row(self._pinyin_table))
        pinyin_del_btn.clicked.connect(lambda: self._delete_selected_rows(self._pinyin_table))
        pinyin_card.body_layout.addWidget(self._pinyin_table)
        layout.addWidget(pinyin_card)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # Tab 3：历史对照记录
    # ------------------------------------------------------------------
    def _build_page_history(self) -> QWidget:
        page, layout, header_row = self._create_page_container(
            "历史对照记录",
            "对比本地识别原稿与 AI 润色排版稿，随时一键复制复用",
        )

        self._refresh_history_btn = QPushButton("刷新", page)
        self._refresh_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._refresh_history_btn.clicked.connect(self.refresh_history_requested.emit)
        header_row.addWidget(self._refresh_history_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._clear_history_btn = QPushButton("清空历史", page)
        self._clear_history_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_history_btn.setProperty("variant", "dangerGhost")
        self._clear_history_btn.clicked.connect(self.clear_history_requested.emit)
        header_row.addWidget(self._clear_history_btn, 0, Qt.AlignmentFlag.AlignVCenter)

        self._history_list_container = QWidget(page)
        self._history_list_container.setStyleSheet("background: transparent;")
        self._history_list_layout = QVBoxLayout(self._history_list_container)
        self._history_list_layout.setContentsMargins(0, 0, 0, 0)
        self._history_list_layout.setSpacing(12)
        layout.addWidget(self._history_list_container)

        layout.addStretch(1)
        return page

    # ------------------------------------------------------------------
    # 公开接口实现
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
        """将完整配置、热词词典、历史记录与麦克风设备加载到面板。"""
        self._base_config = deepcopy(config)
        self._audio_devices = list(audio_devices or [])

        self._apply_config_to_controls(config)
        self._hotwords_edit.setPlainText("\n".join(str(w).strip() for w in (hotwords or []) if str(w).strip()))
        self._populate_pair_table(self._exact_table, exact_replacements or {})
        self._populate_pair_table(self._pinyin_table, pinyin_replacements or {})
        self.update_history(history_records or [])

    def update_history(self, history_records: list[TranscriptRecord]) -> None:
        """刷新历史对照列表；无记录时呈现友好空态。"""
        while self._history_list_layout.count():
            item = self._history_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

        records = list(history_records or [])
        if not records:
            empty_card = _CardFrame(parent=self._history_list_container)
            empty_card.body_layout.setContentsMargins(24, 42, 24, 42)
            empty_card.body_layout.setSpacing(10)
            empty_card.body_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

            badge = _EmptyHistoryBadge(empty_card)
            empty_card.body_layout.addWidget(badge, 0, Qt.AlignmentFlag.AlignHCenter)

            title = QLabel("暂无语音输入历史记录", empty_card)
            title.setFont(make_font(11, bold=True))
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_card.body_layout.addWidget(title)

            desc = QLabel(
                "按下全局快捷键说一段话后，本地识别原稿与 AI 润色排版对照会自动保存在这里。",
                empty_card,
            )
            desc.setProperty("hintText", True)
            desc.setWordWrap(True)
            desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty_card.body_layout.addWidget(desc)

            self._history_list_layout.addWidget(empty_card)
            return

        for rec in records:
            self._history_list_layout.addWidget(self._build_history_card(rec))

    def set_ollama_status(self, ok: bool, message: str) -> None:
        """更新本地 Ollama 连通性检测状态提示。"""
        prefix = "✓ " if ok else "✕ "
        color = THEME.success_text if ok else THEME.error_text
        self._ollama_status_label.setText(f"{prefix}{message}")
        self._ollama_status_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")

    def set_api_status(self, ok: bool, message: str) -> None:
        """更新 DeepSeek / OpenAI API 测试状态提示。"""
        prefix = "✓ " if ok else "✕ "
        color = THEME.success_text if ok else THEME.error_text
        self._api_status_label.setText(f"{prefix}{message}")
        self._api_status_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")

    def set_captured_hotkey(self, keys: list[str]) -> None:
        """接收底层 Win32 钩子录制完成的快捷键并结束录制态。"""
        self._hotkey_widget.set_recording_state(False, emit_cancel=False)
        if keys:
            self._hotkey_widget.set_keys(keys)

    def cancel_hotkey_recording(self, emit_cancel: bool = False) -> None:
        """外部或窗口关闭时退出快捷键录制态。"""
        if self._hotkey_widget.is_recording():
            self._hotkey_widget.set_recording_state(False, emit_cancel=emit_cancel)

    def reject(self) -> None:
        self.cancel_hotkey_recording(emit_cancel=True)
        super().reject()

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self.cancel_hotkey_recording(emit_cancel=True)
        super().closeEvent(event)

    def select_tab(self, index: int) -> None:
        """切换到指定索引的导航页（0~3）。"""
        if not (0 <= index < self._stack.count()):
            return
        self._stack.setCurrentIndex(index)
        for idx, btn in enumerate(self._nav_buttons):
            btn.setProperty("active", idx == index)
            style = btn.style()
            if style is not None:
                style.unpolish(btn)
                style.polish(btn)
            btn.update()

    # ------------------------------------------------------------------
    # 数据采集与内部交互
    # ------------------------------------------------------------------
    def build_config_from_ui(self) -> AppConfig:
        """从当前界面控件收集完整的 AppConfig（保留非 UI 展示的底层参数）。"""
        base = deepcopy(self._base_config)
        lock_key = str(self._lock_key_combo.currentData() or "")
        selected_mic = str(self._mic_combo.currentData() or "")

        return AppConfig(
            hotkey=HotkeyConfig(
                mode=self._selected_trigger_mode,
                keys=self._hotkey_widget.get_keys(),
                lock_key=lock_key,
                min_hold_ms=int(self._min_hold_spin.value()),
            ),
            polish_engine=self._selected_engine,
            polish_style=self._selected_style,
            ollama=OllamaConfig(
                base_url=self._ollama_url_edit.text().strip() or "http://127.0.0.1:11434",
                model=self._ollama_model_edit.text().strip() or "qwen2.5:3b",
                timeout_sec=float(self._ollama_timeout_spin.value()),
                keep_alive=base.ollama.keep_alive,
            ),
            api=ApiConfig(
                base_url=self._api_url_edit.text().strip() or "https://api.deepseek.com",
                api_key=self._api_key_edit.text().strip(),
                model=self._api_model_edit.text().strip() or "deepseek-chat",
                timeout_sec=base.api.timeout_sec,
            ),
            audio_device=selected_mic,
            asr_num_threads=base.asr_num_threads,
            restore_clipboard=self._restore_clipboard_cb.isChecked(),
            paste_delay_ms=base.paste_delay_ms,
            fallback_to_rules=self._fallback_rules_cb.isChecked(),
            show_capsule=self._show_capsule_cb.isChecked(),
            min_audio_sec=base.min_audio_sec,
        )

    def collect_hotwords_from_ui(self) -> tuple[list[str], dict[str, str], dict[str, str]]:
        """从热词文本框与两张纠错表格收集词典数据。"""
        # 确保正在编辑的单元格提交内容
        if self._exact_table.state() == QAbstractItemView.State.EditingState:
            self._exact_table.clearFocus()
        if self._pinyin_table.state() == QAbstractItemView.State.EditingState:
            self._pinyin_table.clearFocus()

        hotwords: list[str] = []
        seen: set[str] = set()
        for line in self._hotwords_edit.toPlainText().splitlines():
            word = line.strip()
            if word and word not in seen:
                seen.add(word)
                hotwords.append(word)

        exact_map = self._read_pair_table(self._exact_table)
        pinyin_map = self._read_pair_table(self._pinyin_table)
        return hotwords, exact_map, pinyin_map

    def _apply_config_to_controls(self, config: AppConfig) -> None:
        # Tab 0
        self._hotkey_widget.set_recording_state(False)
        self._hotkey_widget.set_keys(config.hotkey.keys)
        self._select_trigger_mode(config.hotkey.mode if config.hotkey.mode in self._trigger_cards else "hold")

        lock_idx = self._lock_key_combo.findData(config.hotkey.lock_key)
        self._lock_key_combo.setCurrentIndex(lock_idx if lock_idx >= 0 else 0)
        self._min_hold_spin.setValue(max(80, min(1500, int(config.hotkey.min_hold_ms))))

        self._rebuild_mic_combo(config.audio_device)
        self._restore_clipboard_cb.setChecked(bool(config.restore_clipboard))
        self._show_capsule_cb.setChecked(bool(config.show_capsule))

        # Tab 1
        engine = config.polish_engine if config.polish_engine in self._engine_cards else PolishEngine.LOCAL_OLLAMA.value
        self._select_engine(engine)
        style = config.polish_style if config.polish_style in self._style_cards else PolishStyle.AI_PROMPT.value
        self._select_style(style)

        self._ollama_url_edit.setText(config.ollama.base_url)
        self._ollama_model_edit.setText(config.ollama.model)
        self._ollama_timeout_spin.setValue(max(2.0, min(120.0, float(config.ollama.timeout_sec))))

        self._api_key_edit.setText(config.api.api_key)
        self._api_url_edit.setText(config.api.base_url)
        self._api_model_edit.setText(config.api.model)
        self._fallback_rules_cb.setChecked(bool(config.fallback_to_rules))

    def _rebuild_mic_combo(self, current_device: str) -> None:
        self._mic_combo.clear()
        self._mic_combo.addItem("系统默认麦克风", "")
        added: set[str] = {""}
        for dev in self._audio_devices:
            name = str(dev).strip()
            if name and name not in added:
                self._mic_combo.addItem(name, name)
                added.add(name)
        target = str(current_device or "").strip()
        if target and target not in added:
            self._mic_combo.addItem(f"{target}（当前已保存）", target)
        idx = self._mic_combo.findData(target)
        self._mic_combo.setCurrentIndex(idx if idx >= 0 else 0)

    def _select_trigger_mode(self, value: str) -> None:
        self._selected_trigger_mode = value
        for val, card in self._trigger_cards.items():
            card.set_selected(val == value)

    def _select_engine(self, value: str) -> None:
        self._selected_engine = value
        for val, card in self._engine_cards.items():
            card.set_selected(val == value)

    def _select_style(self, value: str) -> None:
        self._selected_style = value
        for val, card in self._style_cards.items():
            card.set_selected(val == value)

    def _toggle_api_key_visibility(self) -> None:
        self._api_key_visible = not self._api_key_visible
        if self._api_key_visible:
            self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Normal)
            self._toggle_api_key_btn.setText("隐藏")
        else:
            self._api_key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            self._toggle_api_key_btn.setText("显示")

    def _on_test_ollama_clicked(self) -> None:
        self._ollama_status_label.setText("正在检测本地 Ollama 服务…")
        self._ollama_status_label.setStyleSheet(f"color: {THEME.accent}; font-size: 12px; background: transparent;")
        self.test_ollama_requested.emit(self.build_config_from_ui())

    def _on_test_api_clicked(self) -> None:
        self._api_status_label.setText("正在测试 API 连接…")
        self._api_status_label.setStyleSheet(f"color: {THEME.accent}; font-size: 12px; background: transparent;")
        self.test_api_requested.emit(self.build_config_from_ui())

    def _on_reset_defaults(self) -> None:
        self.cancel_hotkey_recording(emit_cancel=True)
        defaults = AppConfig()
        self._base_config = deepcopy(defaults)
        self._apply_config_to_controls(defaults)
        self._show_toast("已恢复默认参数（点击“保存设置”正式生效）", is_info=True)

    def _on_save_clicked(self) -> None:
        self.cancel_hotkey_recording(emit_cancel=True)
        cfg = self.build_config_from_ui()
        hotwords, exact_map, pinyin_map = self.collect_hotwords_from_ui()
        self._base_config = deepcopy(cfg)
        self.config_saved.emit(cfg)
        self.hotwords_saved.emit(hotwords, exact_map, pinyin_map)
        self._show_toast("✓ 设置与纠错词典已保存", is_info=False)

    def _show_toast(self, text: str, is_info: bool = False) -> None:
        color = THEME.accent if is_info else THEME.success_text
        self._toast_label.setStyleSheet(f"color: {color}; font-size: 12px; font-weight: 600; background: transparent;")
        self._toast_label.setText(text)
        self._toast_timer.start(2600)

    def _clear_toast(self) -> None:
        self._toast_label.setText("")

    # ------------------------------------------------------------------
    # 辅助构建方法
    # ------------------------------------------------------------------
    @staticmethod
    def _make_form_row(label_text: str, parent: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        lbl = QLabel(label_text, parent)
        lbl.setProperty("fieldLabel", True)
        lbl.setFixedWidth(92)
        row.addWidget(lbl)
        return row

    @staticmethod
    def _create_pair_table(col0: str, col1: str, parent: QWidget) -> QTableWidget:
        table = QTableWidget(0, 2, parent)
        table.setHorizontalHeaderLabels([col0, col1])
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(34)
        table.setAlternatingRowColors(False)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table.setMinimumHeight(148)
        table.setMaximumHeight(220)
        return table

    @staticmethod
    def _populate_pair_table(table: QTableWidget, mapping: dict[str, str]) -> None:
        table.setRowCount(0)
        for src, dst in mapping.items():
            row = table.rowCount()
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(src)))
            table.setItem(row, 1, QTableWidgetItem(str(dst)))

    @staticmethod
    def _read_pair_table(table: QTableWidget) -> dict[str, str]:
        result: dict[str, str] = {}
        for r in range(table.rowCount()):
            k_item = table.item(r, 0)
            v_item = table.item(r, 1)
            k = k_item.text().strip() if k_item else ""
            v = v_item.text().strip() if v_item else ""
            if k and v:
                result[k] = v
        return result

    @staticmethod
    def _add_table_row(table: QTableWidget) -> None:
        row = table.rowCount()
        table.insertRow(row)
        table.setItem(row, 0, QTableWidgetItem(""))
        table.setItem(row, 1, QTableWidgetItem(""))
        table.selectRow(row)
        table.scrollToBottom()
        item = table.item(row, 0)
        if item is not None:
            table.setCurrentCell(row, 0)
            table.editItem(item)

    @staticmethod
    def _delete_selected_rows(table: QTableWidget) -> None:
        selected = sorted({idx.row() for idx in table.selectionModel().selectedRows()}, reverse=True)
        if not selected:
            cur = table.currentRow()
            if cur >= 0:
                selected = [cur]
        for row in selected:
            if 0 <= row < table.rowCount():
                table.removeRow(row)

    def _build_history_card(self, rec: TranscriptRecord) -> QFrame:
        card = _CardFrame(parent=self._history_list_container)
        card.body_layout.setContentsMargins(16, 14, 16, 14)
        card.body_layout.setSpacing(10)

        # 顶部元信息栏：时间 + 引擎徽章 + 风格徽章 + 耗时
        meta_row = QHBoxLayout()
        meta_row.setContentsMargins(0, 0, 0, 0)
        meta_row.setSpacing(8)

        ts_lbl = QLabel(rec.timestamp or "刚刚", card)
        ts_lbl.setFont(make_font(9, bold=True))
        ts_lbl.setStyleSheet(f"color: {THEME.text_primary}; background: transparent;")
        meta_row.addWidget(ts_lbl)

        engine_badge = QLabel(_ENGINE_LABELS.get(rec.engine_used, rec.engine_used or "未知引擎"), card)
        engine_badge.setProperty("badge", "engine")
        meta_row.addWidget(engine_badge)

        if rec.style_used:
            style_badge = QLabel(_STYLE_LABELS.get(rec.style_used, rec.style_used), card)
            style_badge.setProperty("badge", "style")
            meta_row.addWidget(style_badge)

        if rec.fallback_used:
            fb_badge = QLabel("已回退规则", card)
            fb_badge.setProperty("badge", "fallback")
            meta_row.addWidget(fb_badge)

        meta_row.addStretch(1)

        perf_parts: list[str] = []
        if rec.audio_duration_sec > 0:
            perf_parts.append(f"音频 {rec.audio_duration_sec:.1f}s")
        perf_parts.append(f"识别 {rec.asr_ms}ms")
        perf_parts.append(f"排版 {rec.polish_ms}ms")
        perf_lbl = QLabel(" · ".join(perf_parts), card)
        perf_lbl.setProperty("hintText", True)
        meta_row.addWidget(perf_lbl)
        card.body_layout.addLayout(meta_row)

        # 左右对照块：原始识别稿 vs 润色排版稿
        compare_row = QHBoxLayout()
        compare_row.setContentsMargins(0, 0, 0, 0)
        compare_row.setSpacing(10)

        raw_box = QFrame(card)
        raw_box.setProperty("rawBox", True)
        raw_layout = QVBoxLayout(raw_box)
        raw_layout.setContentsMargins(12, 10, 12, 10)
        raw_layout.setSpacing(6)
        raw_title = QLabel("原始识别稿", raw_box)
        raw_title.setFont(make_font(8, bold=True))
        raw_title.setStyleSheet(f"color: {THEME.text_muted}; background: transparent;")
        raw_body = QLabel(rec.raw_text or "（空）", raw_box)
        raw_body.setFont(make_font(9))
        raw_body.setWordWrap(True)
        raw_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        raw_body.setStyleSheet(f"color: {THEME.text_secondary}; background: transparent;")
        raw_layout.addWidget(raw_title)
        raw_layout.addWidget(raw_body)
        raw_layout.addStretch(1)

        polished_box = QFrame(card)
        polished_box.setProperty("polishedBox", True)
        polished_layout = QVBoxLayout(polished_box)
        polished_layout.setContentsMargins(12, 10, 12, 10)
        polished_layout.setSpacing(6)
        polished_title = QLabel("润色排版稿", polished_box)
        polished_title.setFont(make_font(8, bold=True))
        polished_title.setStyleSheet(f"color: {THEME.accent}; background: transparent;")
        polished_body = QLabel(rec.final_text or "（空）", polished_box)
        polished_body.setFont(make_font(9))
        polished_body.setWordWrap(True)
        polished_body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        polished_body.setStyleSheet(f"color: {THEME.text_primary}; background: transparent;")
        polished_layout.addWidget(polished_title)
        polished_layout.addWidget(polished_body)
        polished_layout.addStretch(1)

        compare_row.addWidget(raw_box, 10)
        compare_row.addWidget(polished_box, 11)
        card.body_layout.addLayout(compare_row)

        # 底部操作行
        act_row = QHBoxLayout()
        act_row.setContentsMargins(0, 2, 0, 0)
        act_row.setSpacing(8)
        if rec.target_window:
            win_lbl = QLabel(f"上屏窗口：{rec.target_window}", card)
            win_lbl.setProperty("hintText", True)
            act_row.addWidget(win_lbl)
        act_row.addStretch(1)

        copy_raw_btn = QPushButton("复制原稿", card)
        copy_raw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_raw_btn.clicked.connect(
            lambda _checked=False, txt=rec.raw_text, btn=copy_raw_btn: self._copy_with_feedback(txt, btn, "复制原稿")
        )
        act_row.addWidget(copy_raw_btn)

        copy_final_btn = QPushButton("复制润色稿", card)
        copy_final_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        copy_final_btn.setProperty("variant", "softPrimary")
        copy_final_btn.clicked.connect(
            lambda _checked=False, txt=rec.final_text, btn=copy_final_btn: self._copy_with_feedback(txt, btn, "复制润色稿")
        )
        act_row.addWidget(copy_final_btn)

        card.body_layout.addLayout(act_row)
        return card

    def _copy_with_feedback(self, text: str, button: QPushButton, original_label: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text or "")
        button.setText("已复制 ✓")
        QTimer.singleShot(1300, lambda: self._restore_button_label(button, original_label))

    @staticmethod
    def _restore_button_label(button: QPushButton, label: str) -> None:
        try:
            button.setText(label)
        except RuntimeError:
            pass
