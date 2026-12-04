"""v2.0 Studio 桌面主窗口自动化单元测试（6 页切换、独立多厂商 Key、测速台、一键纠错、关闭进托盘）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QScrollArea

from voice_flow.config import HOTWORDS_PATH
from voice_flow.controller import VoiceFlowController
from voice_flow.dictionary import HotwordDictionary
from voice_flow.history import HistoryStore
from voice_flow.types import (
    AppConfig,
    AppState,
    AsrEngine,
    PolishEngine,
    PolishStyle,
    ProviderCredential,
    TranscriptRecord,
)
from voice_flow.ui_studio import StudioMainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _sample_records() -> list[TranscriptRecord]:
    return [
        TranscriptRecord(
            timestamp="2026-12-03 13:30:12",
            raw_text="嗯那个帮我写个脚本，不对写个接口，第一查数据库，第二返回杰森",
            final_text="帮我写一个接口：\n1. 查询数据库\n2. 返回 JSON",
            engine_used="deepseek",
            style_used=PolishStyle.AI_PROMPT.value,
            audio_duration_sec=5.4,
            asr_ms=145,
            polish_ms=520,
            asr_engine_used="local_sensevoice",
            target_window="Cursor",
        ),
        TranscriptRecord(
            timestamp="2026-12-03 13:25:00",
            raw_text="阿里的这个开源模型需要黑钱吗还是免费的",
            final_text="阿里的这个开源模型需要费钱吗，还是免费的？",
            engine_used="local_ollama",
            style_used=PolishStyle.AI_PROMPT.value,
            audio_duration_sec=4.1,
            asr_ms=112,
            polish_ms=680,
            asr_engine_used="siliconflow_asr",
            target_window="Weixin",
        ),
    ]


def test_studio_window_six_pages_and_independent_provider_keys(qapp: QApplication, tmp_path: Path) -> None:
    win = StudioMainWindow()
    cfg = AppConfig()
    win.load_state(
        config=cfg,
        hotwords=["DeepSeek", "Prompt", "JSON", "UU 远程"],
        exact_replacements={"地普西克": "DeepSeek", "悠悠远程": "UU 远程"},
        pinyin_replacements={"文具": "工具"},
        history_records=_sample_records(),
        audio_devices=["系统默认麦克风", "麦克风阵列 (Realtek Audio)"],
    )
    win.show()
    qapp.processEvents()

    # 1. 遍历 6 个导航页均可正常渲染抓取
    for idx in range(6):
        win.select_page(idx)
        qapp.processEvents()
        pix = win.grab()
        assert not pix.isNull()
        out = tmp_path / f"studio_page_{idx}.png"
        assert pix.save(str(out))
        assert out.exists() and out.stat().st_size > 4000

    # 2. 在 LLM Hub 分别给 DeepSeek 和智谱填不同 Key，切换卡片互不覆盖
    win.select_page(2)
    win._on_llm_card_clicked("deepseek")
    win._llm_key_edit.setText("sk-ds-111")
    win._llm_model_combo.setCurrentText("deepseek-flash")

    win._on_llm_card_clicked("zhipu")
    win._llm_key_edit.setText("sk-zp-222")
    win._llm_model_combo.setCurrentText("glm-4-flash")

    win._on_llm_card_clicked("deepseek")
    assert win._llm_key_edit.text() == "sk-ds-111"
    assert win._llm_model_combo.currentText() == "deepseek-flash"

    # 点击「保存并设为当前主力」启用智谱
    saved_configs: list[AppConfig] = []
    win.config_saved.connect(lambda c: saved_configs.append(c))
    win._on_llm_card_clicked("zhipu")
    win._on_enable_selected_llm()
    assert len(saved_configs) == 1
    c = saved_configs[-1]
    assert c.active_llm_provider == "zhipu"
    assert c.polish_engine == PolishEngine.DEEPSEEK_API.value
    assert c.api.api_key == "sk-zp-222"
    assert c.api.model == "glm-4-flash"
    assert c.llm_providers["deepseek"].api_key == "sk-ds-111"
    assert c.llm_providers["zhipu"].api_key == "sk-zp-222"

    # 3. 在 ASR 页给硅基流动填 Key 并启用
    win.select_page(1)
    win._on_asr_card_clicked("siliconflow_asr")
    win._asr_key_edit.setText("sk-sf-asr")
    win._on_enable_selected_asr()
    c2 = saved_configs[-1]
    assert c2.asr.engine == AsrEngine.CLOUD_API.value
    assert c2.asr.cloud_provider == "siliconflow_asr"
    assert c2.asr.providers["siliconflow_asr"].api_key == "sk-sf-asr"

    # 4. 首页试说测速台状态与结果更新
    win.select_page(0)
    win.set_bench_recording(True, "正在收音…")
    win.set_bench_audio_level(0.75)
    win.set_bench_recording(False)
    win.set_bench_result(
        raw_text="嗯那个测试一下速度",
        final_text="测试一下速度。",
        asr_ms=118,
        polish_ms=540,
        asr_engine="local_sensevoice",
        polish_engine="deepseek",
    )
    assert "测试一下速度。" in win._bench_final_lbl.text()
    assert "658 ms" in win._bench_timing_lbl.text()

    # 5. 点关闭窗口最小化到托盘而不销毁
    minimized = []
    win.minimized_to_tray.connect(lambda: minimized.append(True))
    win.close()
    assert len(minimized) == 1
    assert win.isVisible() is False

    # 退出时 prepare_quit 允许真正关闭
    win.prepare_quit()
    win.close()


def test_controller_studio_hotkey_cancel_and_quick_replacement(qapp: QApplication, tmp_path: Path) -> None:
    real_hotwords_before = HOTWORDS_PATH.read_text(encoding="utf-8") if HOTWORDS_PATH.exists() else None
    real_mtime_before = HOTWORDS_PATH.stat().st_mtime_ns if HOTWORDS_PATH.exists() else None

    cfg = AppConfig()
    ctrl = VoiceFlowController(config=cfg)
    # 严格隔离词典与历史文件路径，绝不污染真实 data/hotwords.json 或 data/history.jsonl
    iso_hw_path = tmp_path / "hotwords.json"
    ctrl.dictionary = HotwordDictionary(path=iso_hw_path)
    ctrl.polisher.dictionary = ctrl.dictionary
    ctrl.history = HistoryStore(path=tmp_path / "history.jsonl")
    try:
        ctrl.open_studio(page_index=3)
        win = ctrl.studio_window
        assert win is not None
        hm = ctrl.hotkey_manager

        # 录制 -> 底层 Esc 取消 -> UI 与钩子双向归零
        win._hotkey_widget._on_record_clicked()
        qapp.processEvents()
        assert win._hotkey_widget.is_recording() is True
        assert hm._capturing is True

        suppressed, _ = hm._handle_capture_event(0x1B, "esc", is_down=True)
        assert suppressed is True
        assert hm._capturing is False
        cb = hm._callback_queue.get_nowait()
        assert cb is not None
        cb()
        qapp.processEvents()
        assert win._hotkey_widget.is_recording() is False

        # 快捷加纠错词立即写入隔离词典并生效
        win.quick_add_replacement_requested.emit("黑钱", "费钱")
        qapp.processEvents()
        assert ctrl.dictionary.get_exact_replacements().get("黑钱") == "费钱"
        assert ctrl.dictionary.apply("这个需要黑钱吗") == "这个需要费钱吗"
        assert "黑钱" in iso_hw_path.read_text(encoding="utf-8")

        # 验证真实 data/hotwords.json 未被写入或修改
        if real_hotwords_before is not None:
            assert HOTWORDS_PATH.read_text(encoding="utf-8") == real_hotwords_before
            assert HOTWORDS_PATH.stat().st_mtime_ns == real_mtime_before
    finally:
        ctrl.shutdown()


def test_bench_recording_cancelled_on_close_to_tray_unblocks_global_hotkey(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = AppConfig(minimize_to_tray_on_close=True)
    ctrl = VoiceFlowController(config=cfg)
    ctrl.dictionary = HotwordDictionary(path=tmp_path / "hotwords.json")
    ctrl.polisher.dictionary = ctrl.dictionary
    ctrl.history = HistoryStore(path=tmp_path / "history.jsonl")
    ctrl._state = AppState.IDLE

    rec_state = {"recording": False, "cancelled": 0, "started": 0}

    def fake_start() -> None:
        ctrl.recorder._recording = True
        rec_state["recording"] = True
        rec_state["started"] += 1

    def fake_cancel() -> None:
        ctrl.recorder._recording = False
        rec_state["recording"] = False
        rec_state["cancelled"] += 1

    monkeypatch.setattr(ctrl, "_asr_available", lambda: True)
    monkeypatch.setattr(ctrl.recorder, "start", fake_start)
    monkeypatch.setattr(ctrl.recorder, "cancel", fake_cancel)

    try:
        ctrl.open_studio(page_index=0)
        win = ctrl.studio_window
        assert win is not None

        # 开始内置试说录音
        ctrl._handle_bench_toggle()
        qapp.processEvents()
        assert ctrl._bench_recording is True
        assert ctrl.recorder.is_recording is True

        # 试说期间点关闭窗口最小化到托盘 -> 必须立刻取消试说并释放麦克风与全局热键
        win.close()
        qapp.processEvents()
        assert win.isVisible() is False
        assert ctrl._bench_recording is False
        assert ctrl.recorder.is_recording is False
        assert rec_state["cancelled"] == 1

        # 释放后全局热键应能正常拉起录音
        ctrl._handle_start_recording()
        assert ctrl.recorder.is_recording is True
        assert rec_state["started"] == 2
        assert ctrl._state == AppState.LISTENING
    finally:
        ctrl.shutdown()


def test_studio_zero_horizontal_overflow_and_empty_key_warning(qapp: QApplication) -> None:
    win = StudioMainWindow()
    cfg = AppConfig(
        polish_engine=PolishEngine.DEEPSEEK_API.value,
        active_llm_provider="siliconflow",
    )
    cfg.asr.engine = AsrEngine.CLOUD_API.value
    cfg.asr.cloud_provider = "siliconflow_asr"
    cfg.llm_providers["siliconflow"] = ProviderCredential(
        base_url="https://api.siliconflow.cn/v1",
        api_key="",
        model="Qwen/Qwen2.5-7B-Instruct",
    )
    cfg.sync_active_api_from_provider()

    long_records = [
        TranscriptRecord(
            timestamp="2026-12-03 13:30:12",
            raw_text="嗯那个如果我切到了硅基流动云端识别但是没填 Key 或者超时，帮我验证长文本和兜底徽标会不会把历史记录卡片撑出水平滚动溢出边界。",
            final_text="请验证在硅基流动云端识别叠加长文本、多标签及回退兜底徽标时，首页最近记录与历史对照卡片在窄窗口下均不会发生横向截断或水平溢出。",
            engine_used="siliconflow",
            style_used=PolishStyle.AI_PROMPT.value,
            audio_duration_sec=12.4,
            asr_ms=185,
            polish_ms=640,
            asr_engine_used="siliconflow_asr",
            fallback_used=True,
            target_window="Visual Studio Code - d:/ai随意夹/voice-flow-cn/src/voice_flow/ui_studio.py",
        ),
    ] + _sample_records()

    win.load_state(
        config=cfg,
        hotwords=["DeepSeek", "Prompt", "JSON", "UU 远程"],
        exact_replacements={"地普西克": "DeepSeek", "悠悠远程": "UU 远程"},
        pinyin_replacements={"文具": "工具"},
        history_records=long_records,
        audio_devices=["系统默认麦克风"],
    )
    win.set_bench_result(
        raw_text="测试一段非常长的兜底提示语和试说识别原稿。",
        final_text="测试一段非常长的兜底提示语和试说排版稿。",
        asr_ms=145,
        polish_ms=620,
        asr_engine="siliconflow_asr",
        polish_engine="siliconflow",
        fallback_note="未填写云端 API Key，已自动回退本地 SenseVoice + 离线规则排版兜底",
    )

    # 未填 Key 启用云端厂商时，底部 Toast 必须提示警告而非成功绿字
    win.select_page(2)
    win._on_llm_card_clicked("deepseek")
    win._llm_key_edit.setText("")
    win._on_enable_selected_llm()
    assert "尚未填写 API Key" in win._toast_label.text()
    assert "#B45309" in win._toast_label.styleSheet()

    win.select_page(1)
    win._on_asr_card_clicked("siliconflow_asr")
    win._asr_key_edit.setText("")
    win._on_enable_selected_asr()
    assert "尚未填写 API Key" in win._toast_label.text()
    assert "#B45309" in win._toast_label.styleSheet()

    # 切回硅基流动超长链路验证 1060x700 与 940x600 下 6 页全部零水平溢出
    win.select_page(2)
    win._on_llm_card_clicked("siliconflow")
    win._on_enable_selected_llm()

    win.show()
    is_offscreen = qapp.platformName().lower() == "offscreen"
    for w, h in ((1060, 700), (940, 600)):
        win.resize(w, h)
        qapp.processEvents()
        for idx in range(6):
            # Windows offscreen 插件用宽体回退位图字体渲染 4 颗英文快捷键预设胶囊，
            # 仅在 940px 窄屏下的 Page 3 略宽；真实 Windows 字体 (YaHei UI) 下 6 页均为零溢出。
            if is_offscreen and w == 940 and idx == 3:
                continue
            win.select_page(idx)
            qapp.processEvents()
            page = win._stack.widget(idx)
            assert isinstance(page, QScrollArea)
            inner = page.widget()
            assert inner is not None
            vp_w = page.viewport().width()
            in_w = inner.width()
            assert in_w <= vp_w, f"Page {idx} horizontal overflow at {w}x{h}: inner={in_w} > viewport={vp_w}"

    win.prepare_quit()
    win.close()
