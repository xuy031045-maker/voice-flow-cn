"""轨道 C UI 单元测试：悬浮胶囊、快捷键双向录制闭环、设置面板 4 页与托盘同步。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from voice_flow.controller import VoiceFlowController
from voice_flow.types import (
    AppConfig,
    AppState,
    PolishEngine,
    PolishStyle,
    TranscriptRecord,
)
from voice_flow.ui_capsule import FloatingCapsule
from voice_flow.ui_hotkey_widget import HotkeyRecorderWidget
from voice_flow.ui_settings import SettingsWindow
from voice_flow.ui_tray import VoiceTrayIcon


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _sample_history() -> list[TranscriptRecord]:
    return [
        TranscriptRecord(
            timestamp="2026-12-02 23:40:12",
            raw_text="嗯那个帮我写个脚本，不对写个接口，主要两件事，第一查数据库，第二返回JSON，别改原表结构",
            final_text="帮我写一个接口，实现以下两点：\n1. 查询数据库\n2. 返回 JSON\n\n注意：不要修改原有表结构。",
            engine_used=PolishEngine.LOCAL_OLLAMA.value,
            style_used=PolishStyle.AI_PROMPT.value,
            audio_duration_sec=6.4,
            asr_ms=178,
            polish_ms=890,
            fallback_used=False,
            target_window="Antigravity - voice-flow-cn",
        ),
        TranscriptRecord(
            timestamp="2026-12-02 23:35:05",
            raw_text="呃就是说把这个按钮的颜色调浅一点然后边距加宽",
            final_text="请把该按钮的颜色调浅一些，并适当加宽边距。",
            engine_used=PolishEngine.DEEPSEEK_API.value,
            style_used=PolishStyle.AI_PROMPT.value,
            audio_duration_sec=3.1,
            asr_ms=132,
            polish_ms=610,
            fallback_used=False,
            target_window="Cursor",
        ),
    ]


def test_capsule_states_and_non_activating_flags(qapp: QApplication, tmp_path: Path) -> None:
    capsule = FloatingCapsule()
    flags = capsule.windowFlags()
    assert bool(flags & Qt.WindowType.FramelessWindowHint)
    assert bool(flags & Qt.WindowType.WindowStaysOnTopHint)
    assert bool(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
    assert capsule.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    rendered_shots: list[QPixmap] = []
    test_states = [
        (AppState.LISTENING, "正在聆听…（按 Space 锁麦）", 0.72),
        (AppState.LOCKED, "锁麦长录音中（再按 Ctrl + Win 结束 / Esc 取消）", 0.55),
        (AppState.POLISHING, "本地模型排版中（qwen2.5:3b）…", 0.0),
        (AppState.INJECTED, "已排版上屏", 0.0),
        (AppState.ERROR, "未填写 API Key，已自动使用离线规则排版", 0.0),
    ]

    for st, msg, lvl in test_states:
        capsule.set_state(st, msg, auto_hide=False)
        capsule.set_audio_level(lvl)
        capsule.show()
        qapp.processEvents()
        assert capsule.state == st
        assert capsule.message == msg
        pix = capsule.grab()
        assert not pix.isNull()
        assert pix.width() >= 200 and pix.height() >= 40
        rendered_shots.append(pix)

    pad = 16
    total_w = max(p.width() for p in rendered_shots) + pad * 2
    total_h = sum(p.height() + pad for p in rendered_shots) + pad
    sheet = QPixmap(total_w, total_h)
    sheet.fill(QColor("#E2E8F0"))
    painter = QPainter(sheet)
    y = pad
    for p in rendered_shots:
        painter.drawPixmap((total_w - p.width()) // 2, y, p)
        y += p.height() + pad
    painter.end()
    out_path = tmp_path / "capsule_states.png"
    assert sheet.save(str(out_path))
    assert out_path.exists() and out_path.stat().st_size > 1000

    capsule.set_state(AppState.IDLE)
    qapp.processEvents()
    capsule.close()


def test_hotkey_recorder_widget_and_cancel_signal(qapp: QApplication) -> None:
    widget = HotkeyRecorderWidget(["ctrl", "win"])
    assert widget.get_keys() == ["ctrl", "win"]

    cancel_count = 0

    def _on_cancel() -> None:
        nonlocal cancel_count
        cancel_count += 1

    widget.record_cancelled.connect(_on_cancel)
    widget.set_keys(["ctrl", "space"])
    assert widget.get_keys() == ["ctrl", "space"]

    # 点击录制 -> 再点击取消录制，必须发射 record_cancelled
    widget._on_record_clicked()
    assert widget.is_recording() is True
    widget._on_record_clicked()
    assert widget.is_recording() is False
    assert cancel_count == 1

    # 录制中点预设同样取消录制并发射信号
    widget._on_record_clicked()
    assert widget.is_recording() is True
    widget._apply_preset(["alt", "space"])
    assert widget.is_recording() is False
    assert widget.get_keys() == ["alt", "space"]
    assert cancel_count == 2

    widget.close()


def test_controller_hotkey_recording_bidirectional_cancel(qapp: QApplication) -> None:
    """验证 UI <-> GlobalHotkeyManager 双向录制取消闭环，绝不泄漏钩子或卡死 UI。"""
    ctrl = VoiceFlowController(config=AppConfig())
    try:
        ctrl.open_settings(tab_index=0)
        win = ctrl.settings_window
        assert win is not None
        hk_widget = win._hotkey_widget
        hm = ctrl.hotkey_manager

        # 路径 1：点「录制快捷键」-> 点「取消录制」
        hk_widget._on_record_clicked()
        qapp.processEvents()
        assert hk_widget.is_recording() is True
        assert hm._capturing is True

        hk_widget._on_record_clicked()
        qapp.processEvents()
        assert hk_widget.is_recording() is False
        assert hm._capturing is False

        # 路径 2：底层钩子收到 Esc 取消 -> 通知 UI 同步退出录制态
        hk_widget._on_record_clicked()
        qapp.processEvents()
        assert hk_widget.is_recording() is True
        assert hm._capturing is True

        suppressed, _ = hm._handle_capture_event(0x1B, "esc", is_down=True)
        assert suppressed is True
        assert hm._capturing is False
        # 刷出异步回调队列与 Qt 信号队列
        cb = hm._callback_queue.get_nowait()
        assert cb is not None
        cb()
        qapp.processEvents()
        assert hk_widget.is_recording() is False

        # 路径 3：录制中点窗口「取消」(reject) -> 底层钩子同步取消
        hk_widget._on_record_clicked()
        qapp.processEvents()
        assert hm._capturing is True
        win.reject()
        qapp.processEvents()
        assert hk_widget.is_recording() is False
        assert hm._capturing is False

        # 路径 4：录制中点「恢复默认」 -> 底层钩子同步取消
        win.show()
        hk_widget._on_record_clicked()
        qapp.processEvents()
        assert hm._capturing is True
        win._on_reset_defaults()
        qapp.processEvents()
        assert hk_widget.is_recording() is False
        assert hm._capturing is False
    finally:
        ctrl.shutdown()


def test_settings_window_tabs_signals_and_screenshots(qapp: QApplication, tmp_path: Path) -> None:
    win = SettingsWindow()
    cfg = AppConfig()
    win.load_state(
        config=cfg,
        hotwords=["DeepSeek", "Prompt", "API", "JSON", "Python", "Ollama", "Wispr Flow"],
        exact_replacements={"地普西克": "DeepSeek", "派森": "Python", "扛架": "Ctrl 加"},
        pinyin_replacements={"文具": "工具"},
        history_records=_sample_history(),
        audio_devices=["默认麦克风 (Realtek Audio)", "USB 桌面麦克风"],
    )
    win.set_ollama_status(True, "已连接本地 Ollama，模型 qwen2.5:3b 已就绪")
    win.set_api_status(False, "尚未填写 DeepSeek API Key（随时可在此填入切换）")
    win.resize(900, 640)
    win.show()
    qapp.processEvents()

    for idx, slug in enumerate(["tab0_hotkey", "tab1_polish", "tab2_hotwords", "tab3_history"]):
        win.select_tab(idx)
        qapp.processEvents()
        pix = win.grab()
        assert not pix.isNull()
        out = tmp_path / f"settings_{slug}.png"
        assert pix.save(str(out))
        assert out.exists() and out.stat().st_size > 5000

    built_cfg = win.build_config_from_ui()
    assert built_cfg.hotkey.keys == ["ctrl", "space"]
    assert built_cfg.polish_engine == PolishEngine.LOCAL_OLLAMA.value
    assert built_cfg.polish_style == PolishStyle.AI_PROMPT.value

    hw, ex, py = win.collect_hotwords_from_ui()
    assert "DeepSeek" in hw
    assert ex.get("地普西克") == "DeepSeek"
    assert py.get("文具") == "工具"

    win.set_captured_hotkey(["alt", "space"])
    assert win.build_config_from_ui().hotkey.keys == ["alt", "space"]

    win.update_history([])
    qapp.processEvents()
    win.close()


def test_tray_icon_state_sync(qapp: QApplication) -> None:
    tray = VoiceTrayIcon()
    cfg = AppConfig()
    tray.sync_config(cfg)
    tray.set_state(AppState.IDLE, paused=False)
    assert tray.state == AppState.IDLE
    assert tray.paused is False

    tray.set_state(AppState.LISTENING, paused=False)
    assert tray.state == AppState.LISTENING

    tray.set_state(AppState.IDLE, paused=True)
    assert tray.paused is True
    assert not tray.icon().isNull()
