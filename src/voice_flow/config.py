"""配置持久化与项目路径解析（全程 UTF-8，支持中文目录）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .types import AppConfig

# 项目根目录（自动基于当前包路径向上解析，兼容任意本地路径与中文目录）
PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"
DATA_DIR = PROJECT_ROOT / "data"
LOGS_DIR = DATA_DIR / "logs"

CONFIG_PATH = DATA_DIR / "config.json"
HOTWORDS_PATH = DATA_DIR / "hotwords.json"
HISTORY_PATH = DATA_DIR / "history.jsonl"

SENSEVOICE_DIR_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17"
SENSEVOICE_MODEL_PATH = MODELS_DIR / SENSEVOICE_DIR_NAME / "model.int8.onnx"
SENSEVOICE_TOKENS_PATH = MODELS_DIR / SENSEVOICE_DIR_NAME / "tokens.txt"
SILERO_VAD_PATH = MODELS_DIR / "silero_vad.onnx"


def ensure_data_dirs() -> None:
    """确保运行数据与日志目录存在。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)


def load_config(path: Optional[Path] = None) -> AppConfig:
    """加载用户配置；文件不存在或损坏时安全回退默认配置。"""
    ensure_data_dirs()
    cfg_path = path or CONFIG_PATH
    if not cfg_path.exists():
        cfg = AppConfig()
        save_config(cfg, cfg_path)
        return cfg
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        return AppConfig.from_dict(raw)
    except Exception:
        return AppConfig()


def save_config(config: AppConfig, path: Optional[Path] = None) -> Path:
    """以 UTF-8 原子写入方式保存用户配置。"""
    ensure_data_dirs()
    cfg_path = path or CONFIG_PATH
    tmp_path = cfg_path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(config.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    tmp_path.replace(cfg_path)
    return cfg_path


def models_ready() -> tuple[bool, list[str]]:
    """检查本地开源 ASR + VAD 模型是否就绪，返回 (是否就绪, 缺失文件说明列表)。"""
    missing: list[str] = []
    if not SENSEVOICE_MODEL_PATH.exists():
        missing.append(str(SENSEVOICE_MODEL_PATH))
    if not SENSEVOICE_TOKENS_PATH.exists():
        missing.append(str(SENSEVOICE_TOKENS_PATH))
    if not SILERO_VAD_PATH.exists():
        missing.append(str(SILERO_VAD_PATH))
    return (len(missing) == 0, missing)
