"""可视化快捷键录制组件（键帽徽章 + 4 个快捷预设 + Win32 钩子请求与 Qt 键盘兜底）。"""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from .ui_theme import THEME, make_font

# 规范修饰键顺序（与 hotkey.py 保持一致）
_MODIFIER_ORDER = ("ctrl", "win", "alt", "shift")

# 别名归一化映射
_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "meta": "win",
    "super": "win",
    "lwin": "win",
    "rwin": "win",
    "win_l": "win",
    "win_r": "win",
    "cmd": "win",
    "lalt": "alt",
    "ralt": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "lshift": "shift",
    "rshift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "caps": "capslock",
    "caps_lock": "capslock",
    "escape": "esc",
    "return": "enter",
}

# 界面展示键帽文字
_DISPLAY_NAMES: dict[str, str] = {
    "ctrl": "Ctrl",
    "win": "Win",
    "alt": "Alt",
    "shift": "Shift",
    "space": "Space",
    "capslock": "CapsLock",
    "tab": "Tab",
    "esc": "Esc",
    "enter": "Enter",
    "backspace": "Backspace",
    "insert": "Insert",
    "delete": "Delete",
    "pause": "Pause",
    "scrolllock": "ScrollLock",
}

# 4 个高频快捷预设
HOTKEY_PRESETS: tuple[tuple[str, list[str]], ...] = (
    ("Ctrl + Space", ["ctrl", "space"]),
    ("Ctrl + Win", ["ctrl", "win"]),
    ("Alt + Space", ["alt", "space"]),
    ("CapsLock", ["capslock"]),
)

_QT_MODIFIER_KEYS: dict[Qt.Key, str] = {
    Qt.Key.Key_Control: "ctrl",
    Qt.Key.Key_Alt: "alt",
    Qt.Key.Key_Shift: "shift",
    Qt.Key.Key_Meta: "win",
    Qt.Key.Key_Super_L: "win",
    Qt.Key.Key_Super_R: "win",
}

_QT_SPECIAL_KEYS: dict[Qt.Key, str] = {
    Qt.Key.Key_Space: "space",
    Qt.Key.Key_CapsLock: "capslock",
    Qt.Key.Key_Tab: "tab",
    Qt.Key.Key_Return: "enter",
    Qt.Key.Key_Enter: "enter",
    Qt.Key.Key_Backspace: "backspace",
    Qt.Key.Key_Insert: "insert",
    Qt.Key.Key_Delete: "delete",
    Qt.Key.Key_Pause: "pause",
    Qt.Key.Key_ScrollLock: "scrolllock",
    Qt.Key.Key_QuoteLeft: "`",
}


def normalize_keys(keys: list[str]) -> list[str]:
    """将按键列表归一化为标准小写并按修饰键优先排序。"""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in keys:
        token = str(raw).strip().lower()
        if not token:
            continue
        token = _KEY_ALIASES.get(token, token)
        if token not in seen:
            seen.add(token)
            cleaned.append(token)
    if not cleaned:
        return ["ctrl", "space"]

    mods = [m for m in _MODIFIER_ORDER if m in seen]
    others = [k for k in cleaned if k not in _MODIFIER_ORDER]
    return mods + others


def format_key_label(key: str) -> str:
    """将规范键名格式化为精致键帽标签。"""
    low = key.strip().lower()
    if low in _DISPLAY_NAMES:
        return _DISPLAY_NAMES[low]
    if low.startswith("f") and low[1:].isdigit():
        return low.upper()
    if len(low) == 1:
        return low.upper()
    return low.capitalize()


def _qt_key_to_canonical(key: int) -> Optional[str]:
    qt_key = Qt.Key(key)
    if qt_key in _QT_SPECIAL_KEYS:
        return _QT_SPECIAL_KEYS[qt_key]
    if Qt.Key.Key_F1 <= qt_key <= Qt.Key.Key_F12:
        num = int(qt_key) - int(Qt.Key.Key_F1) + 1
        return f"f{num}"
    if Qt.Key.Key_A <= qt_key <= Qt.Key.Key_Z:
        return chr(ord("a") + (int(qt_key) - int(Qt.Key.Key_A)))
    if Qt.Key.Key_0 <= qt_key <= Qt.Key.Key_9:
        return chr(ord("0") + (int(qt_key) - int(Qt.Key.Key_0)))
    return None


class HotkeyRecorderWidget(QWidget):
    """可视化快捷键显示、录制与预设切换控件。"""

    hotkey_changed = Signal(list)
    record_requested = Signal()
    record_cancelled = Signal()

    def __init__(
        self,
        initial_keys: Optional[list[str]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._keys: list[str] = normalize_keys(initial_keys or ["ctrl", "space"])
        self._recording: bool = False
        self._peak_modifiers: list[str] = []

        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)

        # 第一行：键帽展示槽 + 录制按钮
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(10)

        self._well = QFrame(self)
        self._well.setObjectName("HotkeyWell")
        self._well.setMinimumHeight(46)
        self._well.setStyleSheet(
            f"QFrame#HotkeyWell {{ background-color: {THEME.bg_app}; "
            f"border: 1px solid {THEME.border}; border-radius: 9px; }}"
        )
        self._well_layout = QHBoxLayout(self._well)
        self._well_layout.setContentsMargins(12, 6, 12, 6)
        self._well_layout.setSpacing(6)
        top_row.addWidget(self._well, 1)

        self._record_btn = QPushButton("录制快捷键", self)
        self._record_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._record_btn.setProperty("variant", "softPrimary")
        self._record_btn.setMinimumWidth(112)
        self._record_btn.setMinimumHeight(38)
        self._record_btn.clicked.connect(self._on_record_clicked)
        top_row.addWidget(self._record_btn)

        root.addLayout(top_row)

        # 第二行：4 个常用预设快捷按钮
        preset_row = QHBoxLayout()
        preset_row.setContentsMargins(0, 0, 0, 0)
        preset_row.setSpacing(8)

        preset_caption = QLabel("快捷预设：", self)
        preset_caption.setFont(make_font(9))
        preset_caption.setStyleSheet(f"color: {THEME.text_muted}; background: transparent;")
        preset_row.addWidget(preset_caption)

        self._preset_buttons: list[tuple[QPushButton, list[str]]] = []
        for label, preset_keys in HOTKEY_PRESETS:
            btn = QPushButton(label, self)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setProperty("presetChip", True)
            btn.setProperty("selected", False)
            btn.clicked.connect(lambda _checked=False, pk=list(preset_keys): self._apply_preset(pk))
            preset_row.addWidget(btn)
            self._preset_buttons.append((btn, normalize_keys(preset_keys)))

        preset_row.addStretch(1)
        root.addLayout(preset_row)

        self._rebuild_keycaps()
        self._sync_preset_selection()

    def set_keys(self, keys: list[str]) -> None:
        """设置当前显示的快捷键组合（不触发 hotkey_changed）。"""
        self._keys = normalize_keys(keys)
        self._rebuild_keycaps()
        self._sync_preset_selection()

    def get_keys(self) -> list[str]:
        """返回当前快捷键组合的规范键名列表副本。"""
        return list(self._keys)

    def set_recording_state(self, recording: bool, emit_cancel: bool = False) -> None:
        """切换录制状态；开启时同步启用 Qt 键盘捕获兜底。"""
        was_recording = self._recording
        self._recording = bool(recording)
        self._peak_modifiers = []

        if self._recording:
            self._record_btn.setText("取消录制")
            self._record_btn.setProperty("variant", "recording")
            self._well.setStyleSheet(
                f"QFrame#HotkeyWell {{ background-color: {THEME.warning_soft}; "
                f"border: 1.5px solid {THEME.warning}; border-radius: 9px; }}"
            )
            self.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self._record_btn.setText("录制快捷键")
            self._record_btn.setProperty("variant", "softPrimary")
            self._well.setStyleSheet(
                f"QFrame#HotkeyWell {{ background-color: {THEME.bg_app}; "
                f"border: 1px solid {THEME.border}; border-radius: 9px; }}"
            )

        self._refresh_widget_style(self._record_btn)
        self._rebuild_keycaps()
        if was_recording and not self._recording and emit_cancel:
            self.record_cancelled.emit()

    def is_recording(self) -> bool:
        return self._recording

    def _on_record_clicked(self) -> None:
        if self._recording:
            self.set_recording_state(False, emit_cancel=True)
            return
        self.set_recording_state(True)
        self.record_requested.emit()

    def _apply_preset(self, preset_keys: list[str]) -> None:
        if self._recording:
            self.set_recording_state(False, emit_cancel=True)
        normalized = normalize_keys(preset_keys)
        self.set_keys(normalized)
        self.hotkey_changed.emit(self.get_keys())

    def _clear_well(self) -> None:
        while self._well_layout.count():
            item = self._well_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _rebuild_keycaps(self, preview_keys: Optional[list[str]] = None) -> None:
        self._clear_well()

        if self._recording:
            if preview_keys:
                self._add_keycap_badges(preview_keys)
                plus = QLabel("+", self._well)
                plus.setStyleSheet(f"color: {THEME.warning_text}; font-weight: 700; background: transparent;")
                self._well_layout.addWidget(plus)
            hint = QLabel("请按下快捷键组合（Esc 取消）", self._well)
            hint.setProperty("keycapRecording", True)
            self._well_layout.addWidget(hint)
            self._well_layout.addStretch(1)
            return

        self._add_keycap_badges(self._keys)
        self._well_layout.addStretch(1)

    def _add_keycap_badges(self, keys: list[str]) -> None:
        for idx, key in enumerate(keys):
            if idx > 0:
                plus = QLabel("+", self._well)
                plus.setFont(make_font(10, bold=True))
                plus.setStyleSheet(f"color: {THEME.text_muted}; background: transparent; padding: 0 2px;")
                self._well_layout.addWidget(plus)
            cap = QLabel(format_key_label(key), self._well)
            cap.setProperty("keycap", True)
            cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._well_layout.addWidget(cap)

    def _sync_preset_selection(self) -> None:
        for btn, preset_keys in self._preset_buttons:
            matched = preset_keys == self._keys
            btn.setProperty("selected", matched)
            self._refresh_widget_style(btn)

    @staticmethod
    def _refresh_widget_style(widget: QWidget) -> None:
        style = widget.style()
        if style is not None:
            style.unpolish(widget)
            style.polish(widget)
        widget.update()

    def _collect_qt_modifiers(self, event: QKeyEvent) -> list[str]:
        mods = event.modifiers()
        result: list[str] = []
        if mods & Qt.KeyboardModifier.ControlModifier:
            result.append("ctrl")
        if mods & Qt.KeyboardModifier.AltModifier:
            result.append("alt")
        if mods & Qt.KeyboardModifier.ShiftModifier:
            result.append("shift")
        if mods & Qt.KeyboardModifier.MetaModifier:
            result.append("win")
        qt_key = Qt.Key(event.key())
        if qt_key in _QT_MODIFIER_KEYS:
            mod_name = _QT_MODIFIER_KEYS[qt_key]
            if mod_name not in result:
                result.append(mod_name)
        return normalize_keys(result) if result else []

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Qt 键盘录制兜底：未挂载底层 Win32 钩子时亦可直接捕获按键组合。"""
        if not self._recording:
            super().keyPressEvent(event)
            return

        event.accept()
        if event.isAutoRepeat():
            return

        qt_key = Qt.Key(event.key())
        if qt_key == Qt.Key.Key_Escape:
            self.set_recording_state(False, emit_cancel=True)
            return

        current_mods = self._collect_qt_modifiers(event)
        if qt_key in _QT_MODIFIER_KEYS:
            if len(current_mods) >= len(self._peak_modifiers):
                self._peak_modifiers = list(current_mods)
            self._rebuild_keycaps(preview_keys=current_mods)
            return

        main_key = _qt_key_to_canonical(event.key())
        if main_key is None:
            return

        captured = normalize_keys(current_mods + [main_key])
        self.set_recording_state(False, emit_cancel=True)
        self.set_keys(captured)
        self.hotkey_changed.emit(self.get_keys())

    def keyReleaseEvent(self, event: QKeyEvent) -> None:
        """支持仅由 2 个及以上修饰键组成的组合键（如 Ctrl + Alt / Ctrl + Win）松手确认。"""
        if not self._recording:
            super().keyReleaseEvent(event)
            return

        event.accept()
        if event.isAutoRepeat():
            return

        qt_key = Qt.Key(event.key())
        if qt_key in _QT_MODIFIER_KEYS and len(self._peak_modifiers) >= 2:
            captured = normalize_keys(self._peak_modifiers)
            self.set_recording_state(False, emit_cancel=True)
            self.set_keys(captured)
            self.hotkey_changed.emit(self.get_keys())
