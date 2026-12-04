"""内置一键调用的语音识别 (ASR) 与中文润色 (LLM) 厂商预设目录。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LLMProviderPreset:
    """排版润色厂商预设。"""

    id: str
    name: str
    badge: str
    description: str
    engine_type: str  # "local_ollama" | "deepseek_api" | "offline_rules"
    base_url: str
    default_model: str
    models: tuple[str, ...]
    requires_key: bool
    price_hint: str


@dataclass(frozen=True)
class ASRProviderPreset:
    """语音识别 (ASR) 厂商预设。"""

    id: str
    name: str
    badge: str
    description: str
    engine_type: str  # "local_sensevoice" | "cloud_api"
    base_url: str
    default_model: str
    models: tuple[str, ...]
    requires_key: bool
    price_hint: str


LLM_PRESETS: tuple[LLMProviderPreset, ...] = (
    LLMProviderPreset(
        id="local_ollama",
        name="本地 Ollama（离线免费）",
        badge="默认 · 零费用",
        description="运行在本机显卡上，断网可用、数据不出电脑",
        engine_type="local_ollama",
        base_url="http://127.0.0.1:11434",
        default_model="qwen2.5:3b",
        models=("qwen2.5:3b", "qwen2.5:1.5b", "qwen3:1.7b", "qwen3:4b"),
        requires_key=False,
        price_hint="免费 · 本机显卡离线运行",
    ),
    LLMProviderPreset(
        id="deepseek",
        name="DeepSeek 官方",
        badge="高精推荐",
        description="中文语境与同音错字纠偏极强，AI 提需求分点利落",
        engine_type="deepseek_api",
        base_url="https://api.deepseek.com",
        default_model="deepseek-flash",
        models=("deepseek-flash", "deepseek-chat"),
        requires_key=True,
        price_hint="高峰 < 1 厘/次 · 空闲 5 折",
    ),
    LLMProviderPreset(
        id="zhipu",
        name="智谱 BigModel",
        badge="免费极速",
        description="国产极速中文模型，glm-4-flash 响应快且支持免费额度",
        engine_type="deepseek_api",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-flash",
        models=("glm-4-flash", "glm-4-air", "glm-4-flashx"),
        requires_key=True,
        price_hint="glm-4-flash 免费高速",
    ),
    LLMProviderPreset(
        id="siliconflow",
        name="硅基流动 SiliconFlow",
        badge="国内直连",
        description="国内极速节点，与硅基流动云端 ASR 可共用同一个 API Key",
        engine_type="deepseek_api",
        base_url="https://api.siliconflow.cn/v1",
        default_model="Qwen/Qwen2.5-7B-Instruct",
        models=(
            "Qwen/Qwen2.5-7B-Instruct",
            "Qwen/Qwen3-8B",
            "deepseek-ai/DeepSeek-V3",
        ),
        requires_key=True,
        price_hint="极低价 / 新手赠送额度",
    ),
    LLMProviderPreset(
        id="dashscope",
        name="阿里云百炼 DashScope",
        badge="稳定高速",
        description="通义千问官方 OpenAI 兼容接口，中文术语与口语理解扎实",
        engine_type="deepseek_api",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-turbo",
        models=("qwen-turbo", "qwen-plus", "qwen-flash"),
        requires_key=True,
        price_hint="按量极低价",
    ),
    LLMProviderPreset(
        id="moonshot",
        name="Kimi / Moonshot",
        badge="中文流畅",
        description="中文润色自然度高，适合长段口述与文档整理",
        engine_type="deepseek_api",
        base_url="https://api.moonshot.cn/v1",
        default_model="moonshot-v1-8k",
        models=("moonshot-v1-8k", "kimi-k2-turbo-preview"),
        requires_key=True,
        price_hint="按量计费",
    ),
    LLMProviderPreset(
        id="custom_openai",
        name="自定义 OpenAI 兼容",
        badge="自由接入",
        description="支持任意中转站、OpenRouter、vLLM 或私有部署服务",
        engine_type="deepseek_api",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        models=("gpt-4o-mini",),
        requires_key=True,
        price_hint="取决于自定义服务商",
    ),
    LLMProviderPreset(
        id="offline_rules",
        name="极速离线规则",
        badge="0.1s 秒出",
        description="跳过大模型，仅用本地规则去口头禅 + 个人热词词典纠错",
        engine_type="offline_rules",
        base_url="",
        default_model="",
        models=(),
        requires_key=False,
        price_hint="免费 · 几乎零延迟",
    ),
)


ASR_PRESETS: tuple[ASRProviderPreset, ...] = (
    ASRProviderPreset(
        id="local_sensevoice",
        name="本地 SenseVoiceSmall（离线）",
        badge="默认 · 免费",
        description="CPU 本地极速识别（~0.15s），完全离线零费用",
        engine_type="local_sensevoice",
        base_url="",
        default_model="sense-voice-int8",
        models=("sense-voice-int8",),
        requires_key=False,
        price_hint="免费 · 音频不出电脑",
    ),
    ASRProviderPreset(
        id="siliconflow_asr",
        name="硅基流动云端 ASR",
        badge="中文高精推荐",
        description="国内直连 OpenAI 语音接口，支持 TeleSpeechASR 与完整版 SenseVoice",
        engine_type="cloud_api",
        base_url="https://api.siliconflow.cn/v1",
        default_model="TeleAI/TeleSpeechASR",
        models=("TeleAI/TeleSpeechASR", "FunAudioLLM/SenseVoiceSmall"),
        requires_key=True,
        price_hint="中文高精度 · 低成本",
    ),
    ASRProviderPreset(
        id="groq_asr",
        name="Groq Whisper Turbo",
        badge="极致高速",
        description="LPU 硬件加速 Whisper Large v3 Turbo，中英混说极准极快",
        engine_type="cloud_api",
        base_url="https://api.groq.com/openai/v1",
        default_model="whisper-large-v3-turbo",
        models=("whisper-large-v3-turbo", "whisper-large-v3"),
        requires_key=True,
        price_hint="极速 · 含免费额度",
    ),
    ASRProviderPreset(
        id="openai_asr",
        name="OpenAI Audio API",
        badge="全能高精",
        description="官方 gpt-4o-mini-transcribe / whisper-1，抗噪与中英术语稳健",
        engine_type="cloud_api",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini-transcribe",
        models=("gpt-4o-mini-transcribe", "whisper-1"),
        requires_key=True,
        price_hint="按音频时长计费",
    ),
    ASRProviderPreset(
        id="custom_asr",
        name="自定义语音 API",
        badge="OpenAI 协议",
        description="兼容任意支持 /v1/audio/transcriptions 的中转站或私有服务",
        engine_type="cloud_api",
        base_url="https://api.openai.com/v1",
        default_model="whisper-1",
        models=("whisper-1",),
        requires_key=True,
        price_hint="取决于自定义服务商",
    ),
)

LLM_PRESETS_BY_ID: dict[str, LLMProviderPreset] = {p.id: p for p in LLM_PRESETS}
ASR_PRESETS_BY_ID: dict[str, ASRProviderPreset] = {p.id: p for p in ASR_PRESETS}


def get_llm_preset(provider_id: str) -> LLMProviderPreset:
    return LLM_PRESETS_BY_ID.get(provider_id, LLM_PRESETS_BY_ID["local_ollama"])


def get_asr_preset(provider_id: str) -> ASRProviderPreset:
    return ASR_PRESETS_BY_ID.get(provider_id, ASR_PRESETS_BY_ID["local_sensevoice"])
