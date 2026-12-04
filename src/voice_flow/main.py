"""voice-flow-cn v2.0 主入口：启动即打开 Studio 工作台并支持托盘后台驻留与命令行自检。"""

from __future__ import annotations

import argparse
import ctypes
import logging
import sys
from logging.handlers import RotatingFileHandler

from .config import LOGS_DIR, ensure_data_dirs, load_config, models_ready


def setup_logging() -> None:
    """配置 UTF-8 滚动日志与控制台输出。"""
    ensure_data_dirs()
    log_file = LOGS_DIR / "voice_flow.log"
    handlers: list[logging.Handler] = [
        RotatingFileHandler(log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    ]
    if sys.stdout is not None:
        handlers.append(logging.StreamHandler(sys.stdout))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers,
    )


def acquire_single_instance_mutex() -> tuple[bool, object]:
    """Windows 单实例互斥锁，防止重复启动多个热键钩子。"""
    if sys.platform != "win32":
        return True, None
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, "Local\\VoiceFlowCN_SingleInstance_Mutex")
    ERROR_ALREADY_EXISTS = 183
    already_exists = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
    return (not already_exists), mutex


def run_diagnostics() -> int:
    """运行环境、麦克风、ASR（本地/云端）与多厂商 LLM 诊断自检。"""
    from .audio import list_input_devices
    from .dictionary import HotwordDictionary
    from .hotkey import format_hotkey
    from .polisher import TextPolisher
    from .presets import get_asr_preset, get_llm_preset
    from .types import AsrEngine

    cfg = load_config()
    cfg.sync_active_api_from_provider()
    llm_preset = get_llm_preset(cfg.active_llm_provider)
    asr_preset = (
        get_asr_preset(cfg.asr.cloud_provider)
        if cfg.asr.engine == AsrEngine.CLOUD_API.value
        else get_asr_preset("local_sensevoice")
    )

    print("=== Voice Flow CN Studio v2.0 运行环境诊断 ===")
    print(f"Python: {sys.version.split()[0]}")
    print(f"当前快捷键: {format_hotkey(cfg.hotkey.keys)} (模式: {cfg.hotkey.mode}, 锁麦键: {cfg.hotkey.lock_key or '无'})")
    print(f"当前语音识别: {asr_preset.name} (静音裁剪: {cfg.asr.trim_silence})")
    print(f"当前排版引擎: {llm_preset.name} ({cfg.polish_engine}) | 风格: {cfg.polish_style}")
    print(f"提速策略: 短句直出 <= {cfg.short_text_direct_max_chars} 字 | Ollama num_ctx={cfg.ollama_num_ctx}")

    devices = list_input_devices()
    print(f"检测到麦克风输入设备 ({len(devices)} 个): {devices[:5]}")

    ready, missing = models_ready()
    if ready:
        print("本地 SenseVoice + Silero VAD 模型: [OK] 已就绪")
    else:
        print(f"本地模型缺失: {missing}")

    polisher = TextPolisher(cfg, HotwordDictionary())
    ol_ok, ol_msg = polisher.test_ollama_connection()
    print(f"本地 Ollama ({cfg.ollama.model}): {'[OK]' if ol_ok else '[WARN]'} {ol_msg}")

    configured_llms = [pid for pid, cred in cfg.llm_providers.items() if cred.api_key.strip()]
    if configured_llms:
        print(f"已配置 Key 的云端排版厂商: {', '.join(configured_llms)}")
    else:
        print("云端排版 API: 尚未填入 Key（打开工作台 -> API 与排版中心 即可一键粘贴启用）")

    return 0 if ready else 1


def run_gui(open_window: bool | None = None) -> int:
    """启动 Qt 桌面工作台应用（默认直接展示主界面，点关闭最小化到托盘）。"""
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("VoiceFlowCN.Studio.2")
        except Exception:
            pass

    from PySide6.QtWidgets import QApplication, QMessageBox

    from .controller import VoiceFlowController
    from .ui_icons import build_app_icon
    from .ui_theme import make_font

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Voice Flow CN Studio")
    app.setWindowIcon(build_app_icon())
    app.setFont(make_font(10))

    acquired, _mutex = acquire_single_instance_mutex()
    if not acquired:
        QMessageBox.information(
            None,
            "Voice Flow CN 已在运行中",
            "中文语音排版工作台已在后台运行。\n请单击右下角系统托盘图标重新打开工作台主界面。",
        )
        return 0

    controller = VoiceFlowController()
    controller.quit_requested.connect(app.quit)
    controller.start()

    should_open = controller.config.open_window_on_start if open_window is None else open_window
    if should_open:
        controller.open_studio(page_index=0)

    return app.exec()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Voice Flow CN Studio — 中文实时语音输入与 AI 需求排版工作台")
    parser.add_argument("--check", action="store_true", help="运行环境与模型诊断")
    parser.add_argument("--settings", action="store_true", help="启动时强制打开工作台主窗口")
    parser.add_argument("--tray", action="store_true", help="静默启动到系统托盘，不立即弹窗")
    args = parser.parse_args(argv)

    setup_logging()
    if args.check:
        return run_diagnostics()
    if args.tray:
        return run_gui(open_window=False)
    if args.settings:
        return run_gui(open_window=True)
    return run_gui(open_window=None)


if __name__ == "__main__":
    raise SystemExit(main())
