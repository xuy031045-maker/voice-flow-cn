"""轨道 A（核心语音与 Windows 系统引擎）自动化测试套件。"""

from __future__ import annotations

import ctypes
import io
from pathlib import Path
import tarfile
from unittest.mock import patch

import numpy as np
import pytest
from scipy.io import wavfile
from scipy.signal import resample_poly

from voice_flow.asr import (
    LocalSenseVoiceASR,
    strip_sensevoice_tags,
    to_native_path,
)
from voice_flow.audio import AudioRecorder, list_input_devices
from voice_flow.config import (
    MODELS_DIR,
    SENSEVOICE_DIR_NAME,
    SENSEVOICE_MODEL_PATH,
    SENSEVOICE_TOKENS_PATH,
    SILERO_VAD_PATH,
    models_ready,
)
from voice_flow.hotkey import (
    GlobalHotkeyManager,
    HotkeyStateMachine,
    KBDLLHOOKSTRUCT,
    WM_KEYDOWN,
    WM_KEYUP,
    WM_SYSKEYDOWN,
    WM_SYSKEYUP,
    format_hotkey,
    normalize_key_name,
)
from voice_flow.injector import (
    get_clipboard_text,
    get_foreground_window_title,
    inject_text,
    set_clipboard_text,
)
from voice_flow.model_downloader import (
    _safe_extract_tar_bz2,
    download_models,
    verify_models,
)
from voice_flow.types import AppState, HotkeyConfig


# =============================================================================
# 1. 热键格式化与纯状态机测试
# =============================================================================


class FakeClock:
    def __init__(self, start: float = 10.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance_ms(self, ms: float) -> None:
        self.now += ms / 1000.0


def _make_sm(
    config: HotkeyConfig | None = None,
) -> tuple[HotkeyStateMachine, list[str], FakeClock]:
    events: list[str] = []
    clock = FakeClock(10.0)
    sm = HotkeyStateMachine(
        config=config or HotkeyConfig(keys=["ctrl", "win"], lock_key="space"),
        on_start=lambda: events.append("start"),
        on_stop=lambda: events.append("stop"),
        on_lock=lambda: events.append("lock"),
        on_cancel=lambda: events.append("cancel"),
        clock=clock,
    )
    return sm, events, clock


def test_default_hotkey_ctrl_space_and_tab_lock() -> None:
    cfg = HotkeyConfig()
    assert cfg.keys == ["ctrl", "space"]
    assert cfg.lock_key == "tab"
    sm, events, clock = _make_sm(cfg)
    assert sm.handle_key_down("ctrl") is False
    assert sm.handle_key_down("space") is True
    assert sm.state == AppState.LISTENING
    assert sm.handle_key_down("tab") is True
    assert sm.state == AppState.LOCKED
    sm.handle_key_up("tab")
    sm.handle_key_up("space")
    sm.handle_key_up("ctrl")
    assert sm.state == AppState.LOCKED
    sm.handle_key_down("ctrl")
    assert sm.handle_key_down("space") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "lock", "stop"]


def test_format_hotkey_and_normalize() -> None:
    assert format_hotkey(["ctrl", "win"]) == "Ctrl + Win"
    assert format_hotkey(["LControl", "rwin", "SPACE"]) == "Ctrl + Win + Space"
    assert format_hotkey(["capslock"]) == "CapsLock"
    assert format_hotkey(["ctrl", "shift", "f12"]) == "Ctrl + Shift + F12"
    assert format_hotkey(["ctrl", "ctrl", "a"]) == "Ctrl + A"
    assert format_hotkey([]) == ""
    assert normalize_key_name("escape") == "esc"
    assert normalize_key_name("super") == "win"
    assert normalize_key_name("unknown_key_xyz") == ""


def test_hotkey_hold_both_orders_and_normal_release() -> None:
    sm, events, clock = _make_sm()

    # 顺序 1: Ctrl -> Win
    assert sm.handle_key_down("ctrl") is False
    assert sm.handle_key_down("win") is True
    assert sm.state == AppState.LISTENING
    assert events == ["start"]

    # 自动连发不应重复触发 start
    assert sm.handle_key_down("win") is True
    assert events == ["start"]

    clock.advance_ms(400)
    assert sm.handle_key_up("win") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "stop"]

    # 松开剩余主键不应二次触发
    assert sm.handle_key_up("ctrl") is False
    assert events == ["start", "stop"]

    # 顺序 2: Win -> Ctrl
    assert sm.handle_key_down("win") is False
    assert sm.handle_key_down("ctrl") is True
    assert sm.state == AppState.LISTENING
    assert events == ["start", "stop", "start"]

    # 精确边界：260ms（浮点 10.0 + 0.26）应视为有效 stop 而非 cancel
    clock.now = 10.0
    sm._started_at = 10.0  # noqa: SLF001 - 验证浮点边界精度
    clock.now = 10.26
    assert sm.handle_key_up("ctrl") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "stop", "start", "stop"]
    sm.handle_key_up("win")


def test_hotkey_hold_short_press_cancels() -> None:
    sm, events, clock = _make_sm()

    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    assert events == ["start"]

    clock.advance_ms(120)  # < 260ms
    assert sm.handle_key_up("win") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "cancel"]

    sm.handle_key_up("ctrl")
    assert events == ["start", "cancel"]


def test_hotkey_hold_space_lock_and_repress_stop() -> None:
    sm, events, clock = _make_sm()

    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    assert sm.state == AppState.LISTENING

    # 按住期间按 Space 切入锁麦态
    assert sm.handle_key_down("space") is True
    assert sm.state == AppState.LOCKED
    assert events == ["start", "lock"]

    # 全部松手后保持 LOCKED，不得触发 stop 或 cancel
    sm.handle_key_up("space")
    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")
    assert sm.state == AppState.LOCKED
    assert events == ["start", "lock"]

    # 再次按主热键停止录音
    sm.handle_key_down("ctrl")
    assert sm.handle_key_down("win") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "lock", "stop"]

    # 停止后未松手的连发不得立即重启录音
    sm.handle_key_down("win")
    assert sm.state == AppState.IDLE
    assert events == ["start", "lock", "stop"]

    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")


def test_hotkey_esc_cancels_in_listening_and_locked() -> None:
    sm, events, _ = _make_sm()

    # LISTENING 态按 Esc 取消
    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    assert sm.handle_key_down("esc") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "cancel"]

    # 随后松开热键不应重复触发
    sm.handle_key_up("esc")
    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")
    assert events == ["start", "cancel"]

    # LOCKED 态按 Esc 取消
    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    sm.handle_key_down("space")
    sm.handle_key_up("space")
    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")
    assert sm.state == AppState.LOCKED

    assert sm.handle_key_down("esc") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "cancel", "start", "lock", "cancel"]
    sm.handle_key_up("esc")


def test_hotkey_toggle_mode_and_extra_modifier_guard() -> None:
    cfg = HotkeyConfig(mode="toggle", keys=["ctrl", "win"], lock_key="space")
    sm, events, _ = _make_sm(cfg)

    # 多按一个无关修饰键不应误触发
    sm.handle_key_down("ctrl")
    sm.handle_key_down("shift")
    assert sm.handle_key_down("win") is False
    assert sm.state == AppState.IDLE
    sm.handle_key_up("win")
    sm.handle_key_up("shift")
    sm.handle_key_up("ctrl")

    # Toggle 第一次按主热键开始
    sm.handle_key_down("ctrl")
    assert sm.handle_key_down("win") is True
    assert sm.state == AppState.LISTENING
    assert events == ["start"]

    # 松手保持 LISTENING
    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")
    assert sm.state == AppState.LISTENING

    # 再次按主热键停止
    sm.handle_key_down("win")
    assert sm.handle_key_down("ctrl") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "stop"]

    # 再次开始并用 Esc 取消
    sm.handle_key_up("ctrl")
    sm.handle_key_up("win")
    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    sm.handle_key_up("win")
    sm.handle_key_up("ctrl")
    assert sm.state == AppState.LISTENING
    assert sm.handle_key_down("esc") is True
    assert sm.state == AppState.IDLE
    assert events == ["start", "stop", "start", "cancel"]


def test_hotkey_update_config_and_reset() -> None:
    sm, events, _ = _make_sm()
    sm.handle_key_down("ctrl")
    sm.handle_key_down("win")
    assert sm.state == AppState.LISTENING

    sm.reset()
    assert sm.state == AppState.IDLE

    sm.update_config(HotkeyConfig(mode="hold", keys=["capslock"], lock_key=""))
    assert sm.handle_key_down("capslock") is True
    assert sm.state == AppState.LISTENING
    assert events == ["start", "start"]


def test_global_hotkey_manager_lifecycle() -> None:
    mgr = GlobalHotkeyManager(
        config=HotkeyConfig(),
        on_start=lambda: None,
        on_stop=lambda: None,
        on_lock=lambda: None,
        on_cancel=lambda: None,
    )
    mgr.start()
    try:
        mgr.set_paused(True)
        mgr.start_recording_hotkey(lambda keys: None)
        mgr.cancel_recording_hotkey()
        mgr.update_config(HotkeyConfig(mode="toggle", keys=["ctrl", "space"]))
        mgr.set_paused(False)
    finally:
        mgr.stop()


def _simulate_ll_key(
    mgr: GlobalHotkeyManager, vk: int, msg: int, flags: int = 0
) -> int:
    """在内存中构造 KBDLLHOOKSTRUCT 直接喂给钩子处理函数，不向 OS 注入真实按键。"""
    kb = KBDLLHOOKSTRUCT(vkCode=vk, scanCode=0, flags=flags, time=0, dwExtraInfo=0)
    return mgr._low_level_keyboard_proc(0, msg, ctypes.addressof(kb))  # noqa: SLF001


def _drain_callback_queue(mgr: GlobalHotkeyManager) -> None:
    """同步执行已排入异步队列的回调，便于确定性断言。"""
    while not mgr._callback_queue.empty():  # noqa: SLF001
        task = mgr._callback_queue.get_nowait()  # noqa: SLF001
        if task is not None:
            task()


def test_hotkey_recording_esc_cancels_and_fires_on_cancelled() -> None:
    mgr = GlobalHotkeyManager(
        config=HotkeyConfig(),
        on_start=lambda: None,
        on_stop=lambda: None,
        on_lock=lambda: None,
        on_cancel=lambda: None,
    )
    captured: list[list[str]] = []
    cancelled_count = 0

    def on_cancelled() -> None:
        nonlocal cancelled_count
        cancelled_count += 1

    with (
        patch("voice_flow.hotkey._user32.CallNextHookEx", return_value=0),
        patch("voice_flow.hotkey._send_win_mask_key"),
    ):
        # 场景 1：录制态直接按 Esc -> 吞掉 Esc、退出录制、异步触发一次 on_cancelled
        mgr.start_recording_hotkey(captured.append, on_cancelled=on_cancelled)
        assert mgr._capturing is True  # noqa: SLF001

        assert _simulate_ll_key(mgr, 0x1B, WM_KEYDOWN) == 1
        assert mgr._capturing is False  # noqa: SLF001
        assert mgr._capture_callback is None  # noqa: SLF001
        assert mgr._capture_cancel_callback is None  # noqa: SLF001
        assert mgr._capture_keys == []  # noqa: SLF001

        _drain_callback_queue(mgr)
        assert cancelled_count == 1
        assert captured == []

        # Esc 抬起同样应被吞掉，且不重复触发 on_cancelled
        assert _simulate_ll_key(mgr, 0x1B, WM_KEYUP) == 1
        _drain_callback_queue(mgr)
        assert cancelled_count == 1

        # 场景 2：先按下 Ctrl 再按 Esc -> 取消录制并触发 on_cancelled，松开 Ctrl 不误捕获
        mgr.start_recording_hotkey(captured.append, on_cancelled=on_cancelled)
        _simulate_ll_key(mgr, 0xA2, WM_KEYDOWN)  # VK_LCONTROL
        assert _simulate_ll_key(mgr, 0x1B, WM_KEYDOWN) == 1
        assert mgr._capturing is False  # noqa: SLF001
        _simulate_ll_key(mgr, 0x1B, WM_KEYUP)
        _simulate_ll_key(mgr, 0xA2, WM_KEYUP)
        _drain_callback_queue(mgr)
        assert cancelled_count == 2
        assert captured == []

        # 场景 3：向后兼容不传 on_cancelled 时按 Esc 也不抛异常
        mgr.start_recording_hotkey(captured.append)
        assert _simulate_ll_key(mgr, 0x1B, WM_KEYDOWN) == 1
        assert mgr._capturing is False  # noqa: SLF001
        _simulate_ll_key(mgr, 0x1B, WM_KEYUP)
        _drain_callback_queue(mgr)
        assert captured == []


def test_hotkey_cancel_recording_clears_state_without_firing_callbacks() -> None:
    mgr = GlobalHotkeyManager(
        config=HotkeyConfig(),
        on_start=lambda: None,
        on_stop=lambda: None,
        on_lock=lambda: None,
        on_cancel=lambda: None,
    )
    captured: list[list[str]] = []
    cancelled: list[bool] = []

    with (
        patch("voice_flow.hotkey._user32.CallNextHookEx", return_value=0),
        patch("voice_flow.hotkey._send_win_mask_key"),
    ):
        mgr.start_recording_hotkey(
            captured.append,
            on_cancelled=lambda: cancelled.append(True),
        )
        _simulate_ll_key(mgr, 0xA2, WM_KEYDOWN)  # VK_LCONTROL
        assert mgr._capturing is True  # noqa: SLF001
        assert mgr._capture_keys == ["ctrl"]  # noqa: SLF001

        mgr.cancel_recording_hotkey()
        assert mgr._capturing is False  # noqa: SLF001
        assert mgr._capture_callback is None  # noqa: SLF001
        assert mgr._capture_cancel_callback is None  # noqa: SLF001
        assert mgr._capture_keys == []  # noqa: SLF001

        # 随后抬起按键不应触发 on_captured 也不应触发 on_cancelled
        _simulate_ll_key(mgr, 0xA2, WM_KEYUP)
        _drain_callback_queue(mgr)
        assert captured == []
        assert cancelled == []


def test_hotkey_alt_space_sends_mask_before_alt_release() -> None:
    events: list[str] = []
    order_log: list[str] = []

    mgr = GlobalHotkeyManager(
        config=HotkeyConfig(mode="hold", keys=["alt", "space"], lock_key="", min_hold_ms=0),
        on_start=lambda: events.append("start"),
        on_stop=lambda: events.append("stop"),
        on_lock=lambda: events.append("lock"),
        on_cancel=lambda: events.append("cancel"),
    )

    def fake_mask() -> None:
        order_log.append("mask")

    def fake_next_hook(*args: object) -> int:
        order_log.append("next_hook")
        return 0

    with (
        patch("voice_flow.hotkey._send_win_mask_key", side_effect=fake_mask) as mock_mask,
        patch("voice_flow.hotkey._user32.CallNextHookEx", side_effect=fake_next_hook),
    ):
        # 单纯按下并松开 Alt（未触发热键）不应发送掩码键
        _simulate_ll_key(mgr, 0xA4, WM_SYSKEYDOWN)  # VK_LMENU
        _simulate_ll_key(mgr, 0xA4, WM_KEYUP)
        assert mock_mask.call_count == 0

        # 按下 Alt + Space 触发录音：吞掉 Space 并立即标记/发送掩码
        order_log.clear()
        assert _simulate_ll_key(mgr, 0xA4, WM_SYSKEYDOWN) == 0
        assert _simulate_ll_key(mgr, 0x20, WM_SYSKEYDOWN) == 1  # Space 被吞掉
        _drain_callback_queue(mgr)
        assert events == ["start"]
        assert "alt" in mgr._mask_on_release_keys  # noqa: SLF001
        assert mock_mask.call_count == 1

        # 松开 Space 停止录音
        assert _simulate_ll_key(mgr, 0x20, WM_SYSKEYUP) == 1
        _drain_callback_queue(mgr)
        assert events == ["start", "stop"]

        # 松开 Alt 前必须先发送 0xE8 掩码，再放行 CallNextHookEx
        order_log.clear()
        mock_mask.reset_mock()
        assert _simulate_ll_key(mgr, 0xA4, WM_KEYUP) == 0
        assert mock_mask.call_count == 1
        assert order_log == ["mask", "next_hook"]
        assert "alt" not in mgr._mask_on_release_keys  # noqa: SLF001


# =============================================================================
# 2. 音频模块测试
# =============================================================================


def test_list_input_devices_and_fallback() -> None:
    devices = list_input_devices()
    assert isinstance(devices, list)
    assert all(isinstance(d, str) and d.strip() for d in devices)
    assert len(devices) == len(set(devices))

    with patch("voice_flow.audio.sd.query_devices", side_effect=RuntimeError("mock fail")):
        assert list_input_devices() == []


def test_audio_recorder_idle_contract() -> None:
    levels: list[float] = []
    rec = AudioRecorder(sample_rate=16000, device_name="", on_level=levels.append)
    assert rec.is_recording is False
    rec.set_device("不存在的测试设备")

    samples, dur = rec.stop()
    assert isinstance(samples, np.ndarray)
    assert samples.dtype == np.float32
    assert samples.size == 0
    assert dur == 0.0

    rec.cancel()
    assert rec.is_recording is False


# =============================================================================
# 3. 剪贴板与前景窗口测试（绝不触发真实 Ctrl+V）
# =============================================================================


def test_get_foreground_window_title() -> None:
    title = get_foreground_window_title()
    assert isinstance(title, str)


def test_clipboard_roundtrip_and_restore() -> None:
    original = get_clipboard_text()
    try:
        for payload in (
            "中文语音排版测试：保留 GPU、DeepSeek API 与换行\n第二行 🚀",
            "",
            "Plain ASCII 12345",
        ):
            assert set_clipboard_text(payload) is True
            assert get_clipboard_text() == payload
    finally:
        if original is not None:
            assert set_clipboard_text(original) is True
            assert get_clipboard_text() == original


def test_inject_text_orchestration_without_real_ctrl_v() -> None:
    original = get_clipboard_text()
    sentinel = "voice-flow-cn 原始剪贴板内容测试_保留"
    observed_during_paste: list[str | None] = []

    def fake_send_ctrl_v() -> bool:
        observed_during_paste.append(get_clipboard_text())
        return True

    try:
        assert set_clipboard_text(sentinel) is True
        with (
            patch("voice_flow.injector._send_ctrl_v", side_effect=fake_send_ctrl_v),
            patch("voice_flow.injector.wait_modifiers_released") as mock_wait,
        ):
            # 空文本直接返回 False 且不改动剪贴板
            assert inject_text("", restore_clipboard=True, paste_delay_ms=10) is False
            assert get_clipboard_text() == sentinel

            # 正常注入 + 恢复剪贴板
            ok = inject_text(
                "这是模拟上屏的中文排版文本。",
                restore_clipboard=True,
                paste_delay_ms=10,
            )
            assert ok is True
            mock_wait.assert_called_once()
            assert observed_during_paste == ["这是模拟上屏的中文排版文本。"]
            assert get_clipboard_text() == sentinel

            # restore_clipboard=False 时保留新写入内容
            ok2 = inject_text(
                "不恢复剪贴板文本",
                restore_clipboard=False,
                paste_delay_ms=5,
            )
            assert ok2 is True
            assert get_clipboard_text() == "不恢复剪贴板文本"
    finally:
        if original is not None:
            set_clipboard_text(original)
        else:
            # 若原先剪贴板非文本，至少不保留测试字符串
            set_clipboard_text("")


# =============================================================================
# 4. ASR 辅助函数、模型校验与本地真实推理测试
# =============================================================================


def test_strip_sensevoice_tags() -> None:
    raw = "<|zh|><|NEUTRAL|><|Speech|><|woitn|>  你好，请帮我写一个 Python 脚本。  "
    assert strip_sensevoice_tags(raw) == "你好，请帮我写一个 Python 脚本。"

    raw_en = "<|en|><|HAPPY|><|Speech|><|withitn|>  Hello   world  "
    assert strip_sensevoice_tags(raw_en) == "Hello world"

    assert strip_sensevoice_tags("<|zh|><|BGM|><|woitn|>") == ""
    assert strip_sensevoice_tags("") == ""


def test_to_native_path_chinese_directory() -> None:
    # 已存在的中文目录文件
    if SILERO_VAD_PATH.exists():
        native = to_native_path(SILERO_VAD_PATH)
        assert isinstance(native, str) and len(native) > 0
        assert Path(native).exists()

    # 不存在的中文路径也应安全回退而非抛异常
    fake_path = MODELS_DIR / "不存在的中文子目录" / "测试模型.onnx"
    fallback = to_native_path(fake_path)
    assert isinstance(fallback, str) and "测试模型.onnx" in fallback


def test_model_downloader_safe_extract_rejects_traversal(tmp_path: Path) -> None:
    bad_tar = tmp_path / "evil.tar.bz2"
    with tarfile.open(bad_tar, "w:bz2") as tar:
        data = b"evil"
        info = tarfile.TarInfo(name="../escape.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))

    out_dir = tmp_path / "extract"
    out_dir.mkdir()
    with pytest.raises(RuntimeError, match="越界"):
        _safe_extract_tar_bz2(bad_tar, out_dir)


def test_local_sensevoice_real_inference_if_models_ready(tmp_path: Path) -> None:
    ready, missing = models_ready()
    if not ready:
        pytest.skip(f"本地 SenseVoice/VAD 模型尚未就绪，跳过真实推理测试: {missing}")

    # 模型就绪时 verify_models 与 download_models(force=False) 应直接通过
    ok, issues = verify_models()
    assert ok is True, f"模型校验失败: {issues}"
    progress_log: list[tuple[str, float]] = []
    assert download_models(progress_cb=lambda m, p: progress_log.append((m, p)), force=False) is True
    assert progress_log and progress_log[-1][1] == 1.0

    asr = LocalSenseVoiceASR(
        model_path=SENSEVOICE_MODEL_PATH,
        tokens_path=SENSEVOICE_TOKENS_PATH,
        vad_path=SILERO_VAD_PATH,
        num_threads=4,
    )
    assert asr.is_loaded is False
    asr.load()
    assert asr.is_loaded is True

    # 空音频
    empty_res = asr.transcribe(np.zeros(0, dtype=np.float32))
    assert empty_res.text == ""
    assert empty_res.duration_sec == 0.0

    # 纯静音 1 秒
    silence_res = asr.transcribe(np.zeros(16000, dtype=np.float32))
    assert silence_res.text == ""
    assert silence_res.duration_sec == pytest.approx(1.0, abs=0.01)

    # 真实中文样例 WAV 识别
    zh_wav = MODELS_DIR / SENSEVOICE_DIR_NAME / "test_wavs" / "zh.wav"
    if zh_wav.exists():
        zh_res = asr.transcribe_wav(zh_wav)
        assert len(zh_res.text) > 0
        assert "<|" not in zh_res.text
        assert zh_res.duration_sec > 0.5
        assert zh_res.elapsed_ms >= 0

        # 多声道 48kHz WAV 重采样测试
        sr, data = wavfile.read(str(zh_wav))
        mono_f32 = data.astype(np.float32) / 32768.0
        up_48k = resample_poly(mono_f32, 48000, sr).astype(np.float32)
        stereo_i16 = np.clip(
            np.stack([up_48k, up_48k], axis=1) * 32767.0, -32768, 32767
        ).astype(np.int16)
        stereo_wav = tmp_path / "中文测试_48k_stereo.wav"
        wavfile.write(str(stereo_wav), 48000, stereo_i16)

        stereo_res = asr.transcribe_wav(stereo_wav)
        assert len(stereo_res.text) > 0
        assert "<|" not in stereo_res.text

        # 长音频（> 25s）Silero VAD 分段识别测试
        silence_gap = np.zeros(16000 * 2, dtype=np.float32)
        # 构造 ~28 秒音频：zh_wav + 2s 静音 + zh_wav + 补足静音 + zh_wav
        zh_16k = (
            resample_poly(mono_f32, 16000, sr).astype(np.float32)
            if sr != 16000
            else mono_f32
        )
        pieces = [zh_16k, silence_gap, zh_16k, np.zeros(16000 * 14, dtype=np.float32), zh_16k]
        long_audio = np.concatenate(pieces)
        assert len(long_audio) / 16000.0 > 25.0

        long_res = asr.transcribe(long_audio, sample_rate=16000)
        assert len(long_res.text) > 0
        assert "<|" not in long_res.text
        assert len(long_res.segments) >= 2
