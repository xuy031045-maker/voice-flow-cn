"""各模块共享的核心数据结构与枚举契约（保持 v1 配置与历史记录 100% 向后兼容）。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from .presets import ASR_PRESETS, LLM_PRESETS, get_llm_preset


class AppState(str, Enum):
    """应用运行状态机。"""

    LOADING = "loading"            # 正在预热本地语音模型
    IDLE = "idle"                  # 待机中
    LISTENING = "listening"        # 正在按住说话录音
    LOCKED = "locked"              # 锁麦长录音中（Hands-Free）
    TRANSCRIBING = "transcribing"  # 语音识别中
    POLISHING = "polishing"        # 润色排版中
    INJECTED = "injected"          # 已成功上屏
    CANCELLED = "cancelled"        # 短按/取消录音
    ERROR = "error"                # 错误提示


class AsrEngine(str, Enum):
    """语音识别后端模式。"""

    LOCAL_SENSEVOICE = "local_sensevoice"  # 本地 SenseVoiceSmall INT8 + Silero VAD
    CLOUD_API = "cloud_api"                # 云端 OpenAI Audio 兼容高精 ASR


class PolishEngine(str, Enum):
    """润色后端模式。"""

    LOCAL_OLLAMA = "local_ollama"    # 本地 Ollama (如 qwen2.5:3b)
    DEEPSEEK_API = "deepseek_api"    # DeepSeek / 多厂商 OpenAI 兼容 API
    OFFLINE_RULES = "offline_rules"  # 纯本地规则去语气词（零 LLM 延迟）


class PolishStyle(str, Enum):
    """中文排版风格。"""

    AI_PROMPT = "ai_prompt"          # 默认：给 AI 提需求（去口头禅 + 纠口误 + 清晰分点 + 保留术语）
    DAILY_CHAT = "daily_chat"        # 日常聊天（去语气词 + 自然顺畅，不强行分点）
    LITERAL_CLEAN = "literal_clean"  # 轻度清洗（仅去明显语气词与标点整理）


@dataclass
class HotkeyConfig:
    """全局热键配置。"""

    mode: str = "hold"
    keys: list[str] = field(default_factory=lambda: ["ctrl", "space"])
    lock_key: str = "tab"
    min_hold_ms: int = 260


@dataclass
class OllamaConfig:
    """本地 Ollama 离线大模型配置。"""

    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5:3b"
    timeout_sec: float = 12.0
    keep_alive: str = "10m"


@dataclass
class ApiConfig:
    """当前生效的云端 OpenAI 兼容 API 配置（向后兼容 v1 字段）。"""

    base_url: str = "https://api.deepseek.com"
    api_key: str = ""
    model: str = "deepseek-flash"
    timeout_sec: float = 10.0


@dataclass
class ProviderCredential:
    """单个云端厂商独立保存的连接凭据（切换厂商互不覆盖 Key）。"""

    base_url: str = ""
    api_key: str = ""
    model: str = ""
    timeout_sec: float = 10.0

    @classmethod
    def from_dict(cls, data: dict[str, Any], default_url: str = "", default_model: str = "") -> "ProviderCredential":
        if not isinstance(data, dict):
            return cls(base_url=default_url, model=default_model)
        return cls(
            base_url=str(data.get("base_url") or default_url),
            api_key=str(data.get("api_key") or ""),
            model=str(data.get("model") or default_model),
            timeout_sec=float(data.get("timeout_sec", 10.0)),
        )


def _default_llm_providers() -> dict[str, ProviderCredential]:
    return {
        p.id: ProviderCredential(
            base_url=p.base_url,
            api_key="",
            model=p.default_model,
            timeout_sec=10.0,
        )
        for p in LLM_PRESETS
        if p.engine_type == PolishEngine.DEEPSEEK_API.value
    }


def _default_asr_providers() -> dict[str, ProviderCredential]:
    return {
        p.id: ProviderCredential(
            base_url=p.base_url,
            api_key="",
            model=p.default_model,
            timeout_sec=15.0,
        )
        for p in ASR_PRESETS
        if p.engine_type == AsrEngine.CLOUD_API.value
    }


@dataclass
class AsrConfig:
    """语音识别 (ASR) 配置：支持本地 SenseVoice 与云端高精 API 一键切换。"""

    engine: str = AsrEngine.LOCAL_SENSEVOICE.value
    cloud_provider: str = "siliconflow_asr"
    trim_silence: bool = True
    fallback_to_local: bool = True
    providers: dict[str, ProviderCredential] = field(default_factory=_default_asr_providers)

    def active_cloud_credential(self) -> ProviderCredential:
        if self.cloud_provider in self.providers:
            return self.providers[self.cloud_provider]
        defaults = _default_asr_providers()
        return defaults.get(self.cloud_provider, ProviderCredential())

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AsrConfig":
        defaults = _default_asr_providers()
        if not isinstance(data, dict):
            return cls(providers=defaults)
        raw_providers = data.get("providers") or {}
        merged: dict[str, ProviderCredential] = {}
        for pid, default_cred in defaults.items():
            merged[pid] = ProviderCredential.from_dict(
                raw_providers.get(pid),
                default_url=default_cred.base_url,
                default_model=default_cred.model,
            )
        for pid, raw_cred in raw_providers.items():
            if pid not in merged and isinstance(raw_cred, dict):
                merged[pid] = ProviderCredential.from_dict(raw_cred)
        cloud_provider = str(data.get("cloud_provider", "siliconflow_asr"))
        if cloud_provider not in merged:
            cloud_provider = "siliconflow_asr"
        return cls(
            engine=str(data.get("engine", AsrEngine.LOCAL_SENSEVOICE.value)),
            cloud_provider=cloud_provider,
            trim_silence=bool(data.get("trim_silence", True)),
            fallback_to_local=bool(data.get("fallback_to_local", True)),
            providers=merged,
        )


@dataclass
class AppConfig:
    """应用主配置（序列化保存于 data/config.json）。"""

    hotkey: HotkeyConfig = field(default_factory=HotkeyConfig)
    polish_engine: str = PolishEngine.LOCAL_OLLAMA.value
    polish_style: str = PolishStyle.AI_PROMPT.value
    active_llm_provider: str = "local_ollama"
    ollama: OllamaConfig = field(default_factory=OllamaConfig)
    api: ApiConfig = field(default_factory=ApiConfig)
    llm_providers: dict[str, ProviderCredential] = field(default_factory=_default_llm_providers)
    asr: AsrConfig = field(default_factory=AsrConfig)

    audio_device: str = ""
    asr_num_threads: int = 4
    restore_clipboard: bool = True
    paste_delay_ms: int = 220
    fallback_to_rules: bool = True
    show_capsule: bool = True
    min_audio_sec: float = 0.25

    # v2.0 提速与桌面工作台行为
    short_text_direct_max_chars: int = 4
    ollama_num_ctx: int = 1024
    open_window_on_start: bool = True
    minimize_to_tray_on_close: bool = True

    def sync_active_api_from_provider(self) -> None:
        """根据 active_llm_provider 同步 polish_engine 与向后兼容的 api 字段。"""
        preset = get_llm_preset(self.active_llm_provider)
        self.polish_engine = preset.engine_type
        if preset.engine_type == PolishEngine.DEEPSEEK_API.value:
            cred = self.llm_providers.get(self.active_llm_provider)
            if cred is None:
                cred = ProviderCredential(
                    base_url=preset.base_url,
                    api_key="",
                    model=preset.default_model,
                    timeout_sec=self.api.timeout_sec,
                )
                self.llm_providers[self.active_llm_provider] = cred
            self.api = ApiConfig(
                base_url=cred.base_url or preset.base_url,
                api_key=cred.api_key,
                model=cred.model or preset.default_model,
                timeout_sec=cred.timeout_sec,
            )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        if not isinstance(data, dict):
            return cls()
        hk_raw = data.get("hotkey") or {}
        ol_raw = data.get("ollama") or {}
        api_raw = data.get("api") or {}

        api_cfg = ApiConfig(
            base_url=str(api_raw.get("base_url", "https://api.deepseek.com")),
            api_key=str(api_raw.get("api_key", "")),
            model=str(api_raw.get("model", "deepseek-flash")),
            timeout_sec=float(api_raw.get("timeout_sec", 10.0)),
        )

        # 合并并迁移各云端 LLM 独立凭据
        defaults = _default_llm_providers()
        raw_providers = data.get("llm_providers") or {}
        merged_llm: dict[str, ProviderCredential] = {}
        for pid, default_cred in defaults.items():
            merged_llm[pid] = ProviderCredential.from_dict(
                raw_providers.get(pid),
                default_url=default_cred.base_url,
                default_model=default_cred.model,
            )
        for pid, raw_cred in raw_providers.items():
            if pid not in merged_llm and isinstance(raw_cred, dict):
                merged_llm[pid] = ProviderCredential.from_dict(raw_cred)

        # 兼容 v1 旧配置：如果老 config.json 的 api 填了 Key 而 llm_providers 尚未迁移，自动迁入 deepseek
        if not raw_providers and api_cfg.api_key:
            merged_llm["deepseek"] = ProviderCredential(
                base_url=api_cfg.base_url,
                api_key=api_cfg.api_key,
                model=api_cfg.model,
                timeout_sec=api_cfg.timeout_sec,
            )

        polish_engine = str(data.get("polish_engine", PolishEngine.LOCAL_OLLAMA.value))
        active_provider = str(data.get("active_llm_provider") or "").strip()
        if not active_provider:
            if polish_engine == PolishEngine.LOCAL_OLLAMA.value:
                active_provider = "local_ollama"
            elif polish_engine == PolishEngine.OFFLINE_RULES.value:
                active_provider = "offline_rules"
            else:
                active_provider = "deepseek"

        cfg = cls(
            hotkey=HotkeyConfig(
                mode=str(hk_raw.get("mode", "hold")),
                keys=list(hk_raw.get("keys", ["ctrl", "space"])) or ["ctrl", "space"],
                lock_key=str(hk_raw.get("lock_key", "tab")),
                min_hold_ms=int(hk_raw.get("min_hold_ms", 260)),
            ),
            polish_engine=polish_engine,
            polish_style=str(data.get("polish_style", PolishStyle.AI_PROMPT.value)),
            active_llm_provider=active_provider,
            ollama=OllamaConfig(
                base_url=str(ol_raw.get("base_url", "http://127.0.0.1:11434")),
                model=str(ol_raw.get("model", "qwen2.5:3b")),
                timeout_sec=float(ol_raw.get("timeout_sec", 12.0)),
                keep_alive=str(ol_raw.get("keep_alive", "10m")),
            ),
            api=api_cfg,
            llm_providers=merged_llm,
            asr=AsrConfig.from_dict(data.get("asr") or {}),
            audio_device=str(data.get("audio_device", "")),
            asr_num_threads=int(data.get("asr_num_threads", 4)),
            restore_clipboard=bool(data.get("restore_clipboard", True)),
            paste_delay_ms=int(data.get("paste_delay_ms", 220)),
            fallback_to_rules=bool(data.get("fallback_to_rules", True)),
            show_capsule=bool(data.get("show_capsule", True)),
            min_audio_sec=float(data.get("min_audio_sec", 0.25)),
            short_text_direct_max_chars=int(data.get("short_text_direct_max_chars", 4)),
            ollama_num_ctx=int(data.get("ollama_num_ctx", 1024)),
            open_window_on_start=bool(data.get("open_window_on_start", True)),
            minimize_to_tray_on_close=bool(data.get("minimize_to_tray_on_close", True)),
        )
        return cfg


@dataclass
class AsrResult:
    """语音识别结果（本地或云端统一返回契约）。"""

    text: str
    duration_sec: float
    elapsed_ms: int
    segments: list[str] = field(default_factory=list)
    engine_used: str = AsrEngine.LOCAL_SENSEVOICE.value
    fallback_used: bool = False
    fallback_reason: str = ""


@dataclass
class PolishResult:
    """文本润色排版结果。"""

    raw_text: str
    cleaned_text: str
    final_text: str
    engine_used: str
    style_used: str
    elapsed_ms: int
    fallback_used: bool = False
    fallback_reason: str = ""


@dataclass
class TranscriptRecord:
    """单条语音输入历史记录。"""

    timestamp: str
    raw_text: str
    final_text: str
    engine_used: str
    style_used: str
    audio_duration_sec: float
    asr_ms: int
    polish_ms: int
    fallback_used: bool = False
    target_window: str = ""
    asr_engine_used: str = AsrEngine.LOCAL_SENSEVOICE.value

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TranscriptRecord":
        return cls(
            timestamp=str(data.get("timestamp", "")),
            raw_text=str(data.get("raw_text", "")),
            final_text=str(data.get("final_text", "")),
            engine_used=str(data.get("engine_used", "")),
            style_used=str(data.get("style_used", "")),
            audio_duration_sec=float(data.get("audio_duration_sec", 0.0)),
            asr_ms=int(data.get("asr_ms", 0)),
            polish_ms=int(data.get("polish_ms", 0)),
            fallback_used=bool(data.get("fallback_used", False)),
            target_window=str(data.get("target_window", "")),
            asr_engine_used=str(data.get("asr_engine_used", AsrEngine.LOCAL_SENSEVOICE.value)),
        )
