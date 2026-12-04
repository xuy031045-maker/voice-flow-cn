"""总控状态机 v2.0：桥接全局热键、录音、统一 ASR 路由（本地/云端）、多厂商润色、试说测速台与 Studio 工作台。"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from typing import Optional

import numpy as np
from PySide6.QtCore import QObject, Signal

from .asr import LocalSenseVoiceASR
from .audio import AudioRecorder, list_input_devices
from .cloud_asr import CloudAsrClient, UnifiedAsrRouter
from .config import load_config, models_ready, save_config
from .dictionary import HotwordDictionary
from .history import HistoryStore
from .hotkey import GlobalHotkeyManager, format_hotkey
from .injector import get_foreground_window_title, inject_text
from .polisher import TextPolisher
from .presets import get_llm_preset
from .types import (
    AppConfig,
    AppState,
    AsrEngine,
    PolishEngine,
    ProviderCredential,
    TranscriptRecord,
)
from .ui_capsule import FloatingCapsule
from .ui_settings import SettingsWindow
from .ui_studio import StudioMainWindow
from .ui_tray import VoiceTrayIcon

logger = logging.getLogger("voice_flow.controller")


class VoiceFlowController(QObject):
    """线程安全主控协调器（所有 UI 更新通过 Qt Signal 投递到主线程）。"""

    _sig_hotkey_start = Signal()
    _sig_hotkey_stop = Signal()
    _sig_hotkey_lock = Signal()
    _sig_hotkey_cancel = Signal()
    _sig_hotkey_captured = Signal(list)
    _sig_hotkey_record_cancelled = Signal()

    _sig_audio_level = Signal(float)
    _sig_state_update = Signal(object, str)
    _sig_models_loaded = Signal(bool, str)
    _sig_history_updated = Signal()
    _sig_ollama_test_done = Signal(bool, str)
    _sig_api_test_done = Signal(bool, str)
    _sig_llm_test_done = Signal(str, bool, str)
    _sig_asr_test_done = Signal(str, bool, str)
    _sig_bench_result = Signal(str, str, int, int, str, str, str)

    quit_requested = Signal()

    def __init__(self, config: Optional[AppConfig] = None, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self.config = config or load_config()
        self.config.sync_active_api_from_provider()
        self._state = AppState.LOADING
        self._paused = False
        self._processing = False
        self._bench_recording = False
        self._target_window = ""
        self._minimized_notified = False
        self._state_lock = threading.Lock()

        # 核心引擎
        self.dictionary = HotwordDictionary()
        self.history = HistoryStore()
        self.polisher = TextPolisher(self.config, self.dictionary)
        self.asr = LocalSenseVoiceASR(num_threads=self.config.asr_num_threads)
        self.asr_router = UnifiedAsrRouter(
            config=self.config,
            local_asr=self.asr,
            cloud_client=CloudAsrClient(),
        )
        self.recorder = AudioRecorder(
            sample_rate=16000,
            device_name=self.config.audio_device,
            on_level=self._on_audio_level_thread,
        )
        self.hotkey_manager = GlobalHotkeyManager(
            config=self.config.hotkey,
            on_start=lambda: self._sig_hotkey_start.emit(),
            on_stop=lambda: self._sig_hotkey_stop.emit(),
            on_lock=lambda: self._sig_hotkey_lock.emit(),
            on_cancel=lambda: self._sig_hotkey_cancel.emit(),
        )

        # UI 组件（主线程持有）
        self.capsule = FloatingCapsule()
        self.tray = VoiceTrayIcon()
        self.studio_window: Optional[StudioMainWindow] = None
        self.settings_window: Optional[SettingsWindow] = None

        self._connect_signals()

    def _connect_signals(self) -> None:
        self._sig_hotkey_start.connect(self._handle_start_recording)
        self._sig_hotkey_stop.connect(self._handle_stop_recording)
        self._sig_hotkey_lock.connect(self._handle_lock_recording)
        self._sig_hotkey_cancel.connect(self._handle_cancel_recording)
        self._sig_hotkey_captured.connect(self._handle_hotkey_captured)
        self._sig_hotkey_record_cancelled.connect(self._handle_hotkey_record_cancelled)

        self._sig_audio_level.connect(self._handle_audio_level_ui)
        self._sig_state_update.connect(self._apply_ui_state)
        self._sig_models_loaded.connect(self._handle_models_loaded)
        self._sig_history_updated.connect(self._refresh_all_history_views)
        self._sig_ollama_test_done.connect(self._handle_ollama_test_done)
        self._sig_api_test_done.connect(self._handle_api_test_done)
        self._sig_llm_test_done.connect(self._handle_llm_test_done)
        self._sig_asr_test_done.connect(self._handle_asr_test_done)
        self._sig_bench_result.connect(self._handle_bench_result_ui)

        # 托盘交互：默认打开 Studio 工作台主窗口
        self.tray.open_settings_requested.connect(lambda: self.open_studio(page_index=0))
        self.tray.open_history_requested.connect(lambda: self.open_studio(page_index=5))
        self.tray.engine_selected.connect(self._handle_tray_engine_selected)
        self.tray.style_selected.connect(self._handle_tray_style_selected)
        self.tray.toggle_pause_requested.connect(self._handle_toggle_pause)
        self.tray.quit_requested.connect(self.shutdown)

    def start(self) -> None:
        """启动托盘、全局热键并后台预热离线中文语音模型。"""
        self.tray.sync_config(self.config)
        self.tray.show()
        self._apply_ui_state(AppState.LOADING, "正在加载本地中文语音模型…")

        try:
            self.hotkey_manager.start()
        except Exception as exc:
            logger.exception("全局热键启动失败: %s", exc)
            self._apply_ui_state(AppState.ERROR, f"热键注册失败：{exc}")

        threading.Thread(target=self._warmup_worker, name="voice-flow-warmup", daemon=True).start()

    def shutdown(self) -> None:
        """优雅释放全局热键、录音设备、工作台窗口与托盘资源。"""
        logger.info("正在关闭 voice-flow-cn")
        self._cancel_bench_recording()
        try:
            self.hotkey_manager.stop()
        except Exception:
            logger.exception("停止全局热键异常")
        try:
            self.recorder.cancel()
        except Exception:
            logger.exception("停止录音流异常")
        try:
            self.capsule.hide()
            self.tray.hide()
            if self.studio_window is not None:
                self.studio_window.prepare_quit()
                self.studio_window.close()
            if self.settings_window is not None:
                self.settings_window.close()
        except Exception:
            pass
        self.quit_requested.emit()

    # ------------------------------------------------------------------
    # 后台初始化与模型预热
    # ------------------------------------------------------------------
    def _warmup_worker(self) -> None:
        ready, missing = models_ready()
        if not ready:
            if self.config.asr.engine == AsrEngine.CLOUD_API.value:
                hk_text = format_hotkey(self.config.hotkey.keys)
                self._sig_models_loaded.emit(True, f"云端 ASR 已就绪：按住 {hk_text} 说话")
                return
            self._sig_models_loaded.emit(
                False,
                f"缺少本地模型文件（共 {len(missing)} 项），请先运行模型下载脚本。",
            )
            return
        try:
            self.asr_router.load_local()
        except Exception as exc:
            logger.exception("本地 SenseVoice 模型加载失败")
            self._sig_models_loaded.emit(False, f"语音模型加载失败：{exc}")
            return

        hk_text = format_hotkey(self.config.hotkey.keys)
        self._sig_models_loaded.emit(True, f"已就绪：按住 {hk_text} 说话")

        if self.config.polish_engine == PolishEngine.LOCAL_OLLAMA.value:
            threading.Thread(
                target=self.polisher.warmup_ollama,
                name="voice-flow-ollama-warmup",
                daemon=True,
            ).start()

    def _handle_models_loaded(self, ok: bool, message: str) -> None:
        if ok:
            self._apply_ui_state(AppState.IDLE, message)
            self.tray.showMessage("Voice Flow CN 已就绪", message, self.tray.icon(), 2200)
        else:
            self._apply_ui_state(AppState.ERROR, message)
            self.tray.showMessage("语音模型未就绪", message, self.tray.icon(), 4000)

    # ------------------------------------------------------------------
    # 音频电平与全局热键录音主链路
    # ------------------------------------------------------------------
    def _on_audio_level_thread(self, level: float) -> None:
        self._sig_audio_level.emit(level)

    def _handle_audio_level_ui(self, level: float) -> None:
        if self._bench_recording:
            if self.studio_window is not None:
                self.studio_window.set_bench_audio_level(level)
        else:
            self.capsule.set_audio_level(level)

    def _asr_available(self) -> bool:
        if self.config.asr.engine == AsrEngine.CLOUD_API.value:
            return True
        return self.asr_router.is_local_loaded

    def _handle_start_recording(self) -> None:
        if self._paused or self._bench_recording:
            return
        if not self._asr_available():
            self._apply_ui_state(AppState.ERROR, "语音模型正在加载，请稍候…")
            return
        with self._state_lock:
            if self._processing or self.recorder.is_recording:
                return
        self._target_window = get_foreground_window_title()
        try:
            self.recorder.start()
        except Exception as exc:
            logger.exception("启动麦克风录音失败")
            self._apply_ui_state(AppState.ERROR, f"麦克风启动失败：{exc}")
            return

        hint = "正在聆听…"
        lock_key = (self.config.hotkey.lock_key or "").strip().lower()
        primary_keys = {k.strip().lower() for k in self.config.hotkey.keys}
        if self.config.hotkey.mode == "hold" and lock_key and lock_key not in primary_keys:
            hint = f"正在聆听…（按 {lock_key.capitalize()} 锁麦）"
        self._apply_ui_state(AppState.LISTENING, hint)

    def _handle_lock_recording(self) -> None:
        if not self.recorder.is_recording or self._bench_recording:
            return
        hk_text = format_hotkey(self.config.hotkey.keys)
        self._apply_ui_state(AppState.LOCKED, f"锁麦长录音中（再按 {hk_text} 结束 / Esc 取消）")

    def _handle_cancel_recording(self) -> None:
        if self._bench_recording:
            return
        if self.recorder.is_recording:
            self.recorder.cancel()
        self._apply_ui_state(AppState.CANCELLED, "已取消本次录音")

    def _handle_stop_recording(self) -> None:
        if self._bench_recording or not self.recorder.is_recording:
            return
        samples, duration = self.recorder.stop()
        if duration < self.config.min_audio_sec or samples.size == 0:
            self._apply_ui_state(AppState.CANCELLED, "说话太短，已忽略")
            return

        with self._state_lock:
            self._processing = True

        target_window = self._target_window
        asr_hint = "云端识别中…" if self.config.asr.engine == AsrEngine.CLOUD_API.value else "本地语音识别中…"
        self._apply_ui_state(AppState.TRANSCRIBING, asr_hint)
        threading.Thread(
            target=self._process_pipeline_worker,
            args=(samples, duration, target_window, False),
            name="voice-flow-pipeline",
            daemon=True,
        ).start()

    # ------------------------------------------------------------------
    # 工作台内置「试说测速台」录音（不触发全局粘贴）
    # ------------------------------------------------------------------
    def _handle_bench_toggle(self) -> None:
        if self._bench_recording:
            self._bench_recording = False
            samples, duration = self.recorder.stop()
            if self.studio_window is not None:
                self.studio_window.set_bench_recording(False, "识别排版中…")
            if duration < self.config.min_audio_sec or samples.size == 0:
                if self.studio_window is not None:
                    self.studio_window.set_bench_recording(False, "说话太短，请重试")
                return
            with self._state_lock:
                self._processing = True
            threading.Thread(
                target=self._process_pipeline_worker,
                args=(samples, duration, "Voice Flow CN 试说测速台", True),
                name="voice-flow-bench",
                daemon=True,
            ).start()
            return

        if not self._asr_available():
            if self.studio_window is not None:
                self.studio_window.set_bench_recording(False, "模型加载中，请稍候…")
            return
        with self._state_lock:
            if self._processing or self.recorder.is_recording:
                return
        try:
            self.recorder.start()
        except Exception as exc:
            logger.exception("试说测速台麦克风启动失败")
            if self.studio_window is not None:
                self.studio_window.set_bench_recording(False, f"麦克风错误：{exc}")
            return
        self._bench_recording = True
        if self.studio_window is not None:
            self.studio_window.set_bench_recording(True, "正在收音…再点停止")

    def _process_pipeline_worker(
        self,
        samples: np.ndarray,
        duration: float,
        target_window: str,
        bench_only: bool = False,
    ) -> None:
        try:
            hw_hint = " ".join(self.dictionary.get_hotwords()[:20])
            asr_res = self.asr_router.transcribe(samples, sample_rate=16000, hotword_hint=hw_hint)
            raw_text = asr_res.text.strip()
            if not raw_text:
                if bench_only:
                    self._sig_bench_result.emit("", "", asr_res.elapsed_ms, 0, asr_res.engine_used, "", "未检测到清晰语音")
                else:
                    self._sig_state_update.emit(AppState.CANCELLED, "未识别到清晰语音")
                return

            if not bench_only:
                preset = get_llm_preset(self.config.active_llm_provider)
                if preset.engine_type == PolishEngine.LOCAL_OLLAMA.value:
                    polish_hint = f"本地排版中（{self.config.ollama.model}）…"
                elif preset.engine_type == PolishEngine.DEEPSEEK_API.value:
                    polish_hint = f"{preset.name} 排版中…"
                else:
                    polish_hint = "离线规则整理中…"
                self._sig_state_update.emit(AppState.POLISHING, polish_hint)

            polish_res = self.polisher.polish(raw_text, target_window=target_window)
            final_text = polish_res.final_text.strip()
            if not final_text:
                if bench_only:
                    self._sig_bench_result.emit(raw_text, "", asr_res.elapsed_ms, polish_res.elapsed_ms, asr_res.engine_used, polish_res.engine_used, "排版结果为空")
                else:
                    self._sig_state_update.emit(AppState.CANCELLED, "识别结果为空")
                return

            engine_label_id = (
                self.config.active_llm_provider
                if polish_res.engine_used == PolishEngine.DEEPSEEK_API.value
                else polish_res.engine_used
            )
            fallback_notes = []
            if asr_res.fallback_used and asr_res.fallback_reason:
                fallback_notes.append(asr_res.fallback_reason)
            if polish_res.fallback_used and polish_res.fallback_reason:
                fallback_notes.append(polish_res.fallback_reason)
            combined_fallback = "；".join(fallback_notes)

            record = TranscriptRecord(
                timestamp=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                raw_text=raw_text,
                final_text=final_text,
                engine_used=engine_label_id,
                style_used=polish_res.style_used,
                audio_duration_sec=round(duration, 2),
                asr_ms=asr_res.elapsed_ms,
                polish_ms=polish_res.elapsed_ms,
                fallback_used=bool(asr_res.fallback_used or polish_res.fallback_used),
                target_window=target_window,
                asr_engine_used=asr_res.engine_used,
            )
            self.history.append(record)
            self._sig_history_updated.emit()

            if bench_only:
                self._sig_bench_result.emit(
                    raw_text,
                    final_text,
                    asr_res.elapsed_ms,
                    polish_res.elapsed_ms,
                    asr_res.engine_used,
                    engine_label_id,
                    combined_fallback,
                )
                return

            pasted = inject_text(
                final_text,
                restore_clipboard=self.config.restore_clipboard,
                paste_delay_ms=self.config.paste_delay_ms,
            )
            if pasted:
                msg = f"已上屏（兜底：{combined_fallback}）" if combined_fallback else "已排版上屏"
                self._sig_state_update.emit(AppState.INJECTED, msg)
            else:
                self._sig_state_update.emit(AppState.ERROR, "已存入历史，但自动粘贴失败")
        except Exception as exc:
            logger.exception("语音识别/排版链路异常")
            if bench_only:
                self._sig_bench_result.emit("", "", 0, 0, "", "", f"处理异常：{exc}")
            else:
                self._sig_state_update.emit(AppState.ERROR, f"处理失败：{exc}")
        finally:
            with self._state_lock:
                self._processing = False

    def _handle_bench_result_ui(
        self,
        raw_text: str,
        final_text: str,
        asr_ms: int,
        polish_ms: int,
        asr_engine: str,
        polish_engine: str,
        fallback_note: str,
    ) -> None:
        if self.studio_window is not None:
            self.studio_window.set_bench_recording(False)
            self.studio_window.set_bench_result(
                raw_text=raw_text,
                final_text=final_text,
                asr_ms=asr_ms,
                polish_ms=polish_ms,
                asr_engine=asr_engine,
                polish_engine=polish_engine,
                fallback_note=fallback_note,
            )

    # ------------------------------------------------------------------
    # Studio 工作台与兼容设置窗口管理
    # ------------------------------------------------------------------
    def _apply_ui_state(self, state: AppState, message: str = "") -> None:
        self._state = state
        self.tray.set_state(state, paused=self._paused)
        if self.studio_window is not None:
            self.studio_window.set_app_state(state, message=message, paused=self._paused)
        if self.config.show_capsule or state in (AppState.ERROR, AppState.LOADING):
            self.capsule.set_state(state, message)
        else:
            self.capsule.hide()

    def open_studio(self, page_index: int = 0) -> None:
        """打开（或置前）Voice Flow CN Studio 主工作台窗口。"""
        if self.studio_window is None:
            self.studio_window = StudioMainWindow()
            self.studio_window.config_saved.connect(self._handle_config_saved)
            self.studio_window.hotwords_saved.connect(self._handle_hotwords_saved)
            self.studio_window.quick_add_replacement_requested.connect(self._handle_quick_add_replacement)
            self.studio_window.test_ollama_requested.connect(self._handle_test_ollama)
            self.studio_window.test_llm_provider_requested.connect(self._handle_test_llm_provider)
            self.studio_window.test_asr_provider_requested.connect(self._handle_test_asr_provider)
            self.studio_window.clear_history_requested.connect(self._handle_clear_history)
            self.studio_window.refresh_history_requested.connect(self._refresh_all_history_views)
            self.studio_window.record_hotkey_requested.connect(self._handle_record_hotkey_requested)
            self.studio_window.record_hotkey_cancelled.connect(self._handle_cancel_hotkey_recording)
            self.studio_window.bench_record_toggled.connect(self._handle_bench_toggle)
            self.studio_window.toggle_pause_requested.connect(self._handle_toggle_pause)
            self.studio_window.minimized_to_tray.connect(self._handle_studio_minimized_to_tray)

        self.studio_window.load_state(
            config=self.config,
            hotwords=self.dictionary.get_hotwords(),
            exact_replacements=self.dictionary.get_exact_replacements(),
            pinyin_replacements=self.dictionary.get_pinyin_replacements(),
            history_records=self.history.list_recent(limit=80),
            audio_devices=list_input_devices(),
        )
        self.studio_window.set_app_state(self._state, paused=self._paused)
        self.studio_window.select_page(page_index)
        self.studio_window.showNormal()
        self.studio_window.raise_()
        self.studio_window.activateWindow()

    def _cancel_bench_recording(self) -> None:
        """中止首页试说测速台录音并释放麦克风，避免关窗进托盘后锁死全局热键。"""
        if not self._bench_recording:
            return
        self._bench_recording = False
        try:
            self.recorder.cancel()
        except Exception:
            logger.exception("中止试说测速台录音异常")
        if self.studio_window is not None:
            self.studio_window.set_bench_recording(False, "待机就绪")

    def _handle_studio_minimized_to_tray(self) -> None:
        self._cancel_bench_recording()
        if not self._minimized_notified:
            self._minimized_notified = True
            hk = format_hotkey(self.config.hotkey.keys)
            self.tray.showMessage(
                "已最小化到系统托盘",
                f"后台仍正常运行：随时按住 {hk} 说话；单击右下角托盘图标可重新打开工作台。",
                self.tray.icon(),
                3000,
            )

    def open_settings(self, tab_index: int = 0) -> None:
        """保留 v1 经典设置对话框入口，确保既有调用与单测完全兼容。"""
        if self.settings_window is None:
            self.settings_window = SettingsWindow()
            self.settings_window.config_saved.connect(self._handle_config_saved)
            self.settings_window.hotwords_saved.connect(self._handle_hotwords_saved)
            self.settings_window.test_ollama_requested.connect(self._handle_test_ollama)
            self.settings_window.test_api_requested.connect(self._handle_test_api)
            self.settings_window.clear_history_requested.connect(self._handle_clear_history)
            self.settings_window.refresh_history_requested.connect(self._refresh_all_history_views)
            self.settings_window.record_hotkey_requested.connect(self._handle_record_hotkey_requested)
            self.settings_window.record_hotkey_cancelled.connect(self._handle_cancel_hotkey_recording)

        self.settings_window.load_state(
            config=self.config,
            hotwords=self.dictionary.get_hotwords(),
            exact_replacements=self.dictionary.get_exact_replacements(),
            pinyin_replacements=self.dictionary.get_pinyin_replacements(),
            history_records=self.history.list_recent(limit=50),
            audio_devices=list_input_devices(),
        )
        self.settings_window.select_tab(tab_index)
        self.settings_window.show()
        self.settings_window.raise_()
        self.settings_window.activateWindow()

    def _handle_config_saved(self, new_config: AppConfig) -> None:
        new_config.sync_active_api_from_provider()
        self.config = new_config
        save_config(self.config)
        self.hotkey_manager.update_config(self.config.hotkey)
        self.recorder.set_device(self.config.audio_device)
        self.asr_router.update_config(self.config)
        self.polisher.update_config(self.config)
        self.tray.sync_config(self.config)
        logger.info(
            "配置已更新：热键=%s ASR=%s 排版=%s(%s) 风格=%s",
            format_hotkey(self.config.hotkey.keys),
            self.config.asr.engine,
            self.config.active_llm_provider,
            self.config.polish_engine,
            self.config.polish_style,
        )

    def _handle_hotwords_saved(
        self,
        hotwords: list[str],
        exact_replacements: dict[str, str],
        pinyin_replacements: dict[str, str],
    ) -> None:
        self.dictionary.set_entries(
            hotwords=hotwords,
            exact_replacements=exact_replacements,
            pinyin_replacements=pinyin_replacements,
        )

    def _handle_quick_add_replacement(self, wrong: str, right: str) -> None:
        if self.dictionary.add_exact_replacement(wrong, right):
            logger.info("已快捷添加纠错词：%s -> %s", wrong, right)
            if self.studio_window is not None:
                self.studio_window.load_state(
                    config=self.config,
                    hotwords=self.dictionary.get_hotwords(),
                    exact_replacements=self.dictionary.get_exact_replacements(),
                    pinyin_replacements=self.dictionary.get_pinyin_replacements(),
                    history_records=self.history.list_recent(limit=80),
                    audio_devices=list_input_devices(),
                )

    def _handle_tray_engine_selected(self, engine: str) -> None:
        if engine == PolishEngine.LOCAL_OLLAMA.value:
            self.config.active_llm_provider = "local_ollama"
        elif engine == PolishEngine.OFFLINE_RULES.value:
            self.config.active_llm_provider = "offline_rules"
        else:
            # 若当前不是云端厂商，自动选用已填 Key 的首个云端厂商（否则 deepseek）
            cur_preset = get_llm_preset(self.config.active_llm_provider)
            if cur_preset.engine_type != PolishEngine.DEEPSEEK_API.value:
                picked = "deepseek"
                for pid, cred in self.config.llm_providers.items():
                    if cred.api_key.strip():
                        picked = pid
                        break
                self.config.active_llm_provider = picked
        self.config.sync_active_api_from_provider()
        save_config(self.config)
        self.polisher.update_config(self.config)
        self.tray.sync_config(self.config)
        if self.studio_window is not None and self.studio_window.isVisible():
            self.studio_window.load_state(
                config=self.config,
                hotwords=self.dictionary.get_hotwords(),
                exact_replacements=self.dictionary.get_exact_replacements(),
                pinyin_replacements=self.dictionary.get_pinyin_replacements(),
                history_records=self.history.list_recent(limit=80),
                audio_devices=list_input_devices(),
            )

    def _handle_tray_style_selected(self, style: str) -> None:
        self.config.polish_style = style
        save_config(self.config)
        self.polisher.update_config(self.config)
        self.tray.sync_config(self.config)
        if self.studio_window is not None and self.studio_window.isVisible():
            self.studio_window.load_state(
                config=self.config,
                hotwords=self.dictionary.get_hotwords(),
                exact_replacements=self.dictionary.get_exact_replacements(),
                pinyin_replacements=self.dictionary.get_pinyin_replacements(),
                history_records=self.history.list_recent(limit=80),
                audio_devices=list_input_devices(),
            )

    def _handle_toggle_pause(self) -> None:
        self._paused = not self._paused
        self.hotkey_manager.set_paused(self._paused)
        self.tray.set_state(self._state, paused=self._paused)
        if self.studio_window is not None:
            self.studio_window.set_app_state(self._state, paused=self._paused)

    def _handle_record_hotkey_requested(self) -> None:
        self.hotkey_manager.start_recording_hotkey(
            lambda keys: self._sig_hotkey_captured.emit(keys),
            on_cancelled=lambda: self._sig_hotkey_record_cancelled.emit(),
        )

    def _handle_cancel_hotkey_recording(self) -> None:
        self.hotkey_manager.cancel_recording_hotkey()

    def _handle_hotkey_captured(self, keys: list[str]) -> None:
        if self.studio_window is not None:
            self.studio_window.set_captured_hotkey(keys)
        if self.settings_window is not None:
            self.settings_window.set_captured_hotkey(keys)

    def _handle_hotkey_record_cancelled(self) -> None:
        if self.studio_window is not None:
            self.studio_window.cancel_hotkey_recording(emit_cancel=False)
        if self.settings_window is not None:
            self.settings_window.cancel_hotkey_recording(emit_cancel=False)

    def _handle_test_ollama(self, draft_config: AppConfig) -> None:
        def _run() -> None:
            temp_polisher = TextPolisher(draft_config, self.dictionary)
            ok, msg = temp_polisher.test_ollama_connection()
            self._sig_ollama_test_done.emit(ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _handle_ollama_test_done(self, ok: bool, msg: str) -> None:
        if self.studio_window is not None:
            self.studio_window.set_ollama_status(ok, msg)
        if self.settings_window is not None:
            self.settings_window.set_ollama_status(ok, msg)

    def _handle_test_api(self, draft_config: AppConfig) -> None:
        def _run() -> None:
            temp_polisher = TextPolisher(draft_config, self.dictionary)
            ok, msg = temp_polisher.test_api_connection()
            self._sig_api_test_done.emit(ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _handle_api_test_done(self, ok: bool, msg: str) -> None:
        if self.settings_window is not None:
            self.settings_window.set_api_status(ok, msg)

    def _handle_test_llm_provider(self, provider_id: str, cred: ProviderCredential) -> None:
        def _run() -> None:
            ok, msg = self.polisher.test_provider_connection(provider_id, cred)
            self._sig_llm_test_done.emit(provider_id, ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _handle_llm_test_done(self, provider_id: str, ok: bool, msg: str) -> None:
        if self.studio_window is not None:
            self.studio_window.set_llm_test_status(provider_id, ok, msg)

    def _handle_test_asr_provider(self, provider_id: str, cred: ProviderCredential) -> None:
        def _run() -> None:
            ok, msg = self.asr_router.test_cloud_connection(cred)
            self._sig_asr_test_done.emit(provider_id, ok, msg)

        threading.Thread(target=_run, daemon=True).start()

    def _handle_asr_test_done(self, provider_id: str, ok: bool, msg: str) -> None:
        if self.studio_window is not None:
            self.studio_window.set_asr_test_status(provider_id, ok, msg)

    def _handle_clear_history(self) -> None:
        self.history.clear()
        self._refresh_all_history_views()

    def _refresh_all_history_views(self) -> None:
        recs = self.history.list_recent(limit=80)
        if self.studio_window is not None:
            self.studio_window.update_history(recs)
        if self.settings_window is not None and self.settings_window.isVisible():
            self.settings_window.update_history(recs[:50])
