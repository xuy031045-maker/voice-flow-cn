"""云端 OpenAI Audio 兼容语音识别客户端与本地/云端统一路由器。

支持硅基流动 (TeleSpeechASR / SenseVoiceSmall)、Groq (Whisper Large v3 Turbo)、
OpenAI (gpt-4o-mini-transcribe / whisper-1) 以及任意 `/v1/audio/transcriptions`
兼容服务，并在云端异常、超时或未填写 Key 时无缝回退至本地 SenseVoiceSmall。
"""

from __future__ import annotations

import io
import logging
import re
import time
from typing import Any, Optional
from urllib.parse import urlparse
import wave

import httpx
import numpy as np

from .asr import (
    LocalSenseVoiceASR,
    TARGET_SAMPLE_RATE,
    _normalize_samples,
    _resample_to_16k,
    strip_sensevoice_tags,
    trim_silence,
)
from .types import AppConfig, AsrEngine, AsrResult, ProviderCredential

logger = logging.getLogger(__name__)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})
_VERSION_SUFFIX_RE = re.compile(r"/v\d+$", re.IGNORECASE)
_HTML_PREFIX_RE = re.compile(r"^\s*<(?:!doctype\s+html|html)\b", re.IGNORECASE)

DEFAULT_CLOUD_TIMEOUT_SEC = 15.0
PROBE_DURATION_SEC = 0.4


def _is_loopback_url(url: str) -> bool:
    """判断 URL 是否指向本机回环地址，以便绕过系统代理直连。"""
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    return host in _LOOPBACK_HOSTS


def _resolve_transcriptions_url(base_url: str) -> str:
    """将厂商 Base URL 规范化为完整的 `/audio/transcriptions` 接口地址。

    兼容示例：
    - `https://api.siliconflow.cn/v1` -> `https://api.siliconflow.cn/v1/audio/transcriptions`
    - `https://api.siliconflow.cn` -> `https://api.siliconflow.cn/v1/audio/transcriptions`
    - `https://api.groq.com/openai/v1` -> `https://api.groq.com/openai/v1/audio/transcriptions`
    - `https://api.openai.com/v1/audio/transcriptions` -> 原样保留
    """
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        raise ValueError("未填写云端语音接口地址（Base URL）")

    lower = cleaned.lower()
    if not (lower.startswith("http://") or lower.startswith("https://")):
        raise ValueError("云端语音接口地址须以 http:// 或 https:// 开头")

    if lower.endswith("/audio/transcriptions"):
        return cleaned
    if lower.endswith("/audio"):
        return f"{cleaned}/transcriptions"
    if _VERSION_SUFFIX_RE.search(cleaned):
        return f"{cleaned}/audio/transcriptions"
    return f"{cleaned}/v1/audio/transcriptions"


def encode_wav_bytes(samples: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> bytes:
    """在内存中将 float32 [-1, 1] 单声道波形编码为 16-bit PCM WAV 字节流（不写临时文件）。"""
    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"无效的采样率: {sample_rate}")

    if samples is None:
        audio = np.zeros(0, dtype=np.float32)
    else:
        audio = _normalize_samples(samples)

    clipped = np.clip(audio, -1.0, 1.0)
    pcm16 = np.round(clipped * 32767.0).astype("<i2")

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())
    return buf.getvalue()


def _safe_timeout(value: float, default: float = DEFAULT_CLOUD_TIMEOUT_SEC) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed <= 0.0:
        return default
    return parsed


def _extract_error_detail(resp: httpx.Response, max_len: int = 80) -> str:
    """从错误响应体提取简短错误提示（用于诊断 400/500 等问题）。"""
    try:
        data = resp.json()
        if isinstance(data, dict):
            err = data.get("error")
            if isinstance(err, dict):
                msg = str(err.get("message") or "").strip()
            elif isinstance(err, str):
                msg = err.strip()
            else:
                msg = str(data.get("message") or data.get("detail") or "").strip()
            if msg:
                return msg[:max_len]
    except Exception:
        pass
    return ""


def _parse_transcription_response(resp: httpx.Response) -> str:
    """解析 OpenAI Audio 兼容接口返回（兼容 JSON `{"text": "..."}` 与纯文本）。"""
    body_text = resp.text or ""
    if _HTML_PREFIX_RE.match(body_text):
        raise ValueError("云端语音接口返回了 HTML 页面，请检查 Base URL 是否正确")

    try:
        payload = resp.json()
    except ValueError:
        return strip_sensevoice_tags(body_text)

    if isinstance(payload, dict):
        if "text" in payload and isinstance(payload["text"], str):
            return strip_sensevoice_tags(payload["text"])
        if "error" in payload:
            err = payload["error"]
            detail = err.get("message", str(err)) if isinstance(err, dict) else str(err)
            raise ValueError(f"云端语音接口返回错误：{str(detail).strip()[:80]}")
        raise ValueError("云端语音接口响应缺少 text 字段")

    if isinstance(payload, str):
        return strip_sensevoice_tags(payload)

    raise ValueError("云端语音接口返回格式异常")


class CloudAsrClient:
    """OpenAI `/v1/audio/transcriptions` 兼容协议异步/同步语音识别客户端。"""

    def __init__(self, transport: Optional[httpx.BaseTransport] = None) -> None:
        self._transport = transport

    def _make_client(self, timeout: float, url: str = "") -> httpx.Client:
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "trust_env": not _is_loopback_url(url),
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def transcribe(
        self,
        samples: np.ndarray,
        cred: ProviderCredential,
        sample_rate: int = TARGET_SAMPLE_RATE,
        hotword_hint: str = "",
    ) -> AsrResult:
        """将内存中的音频编码为 WAV 并提交至云端语音识别接口。"""
        t0 = time.perf_counter()

        api_key = (cred.api_key or "").strip()
        if not api_key:
            raise ValueError("未填写云端语音 API Key")

        url = _resolve_transcriptions_url(cred.base_url)
        model = (cred.model or "").strip()
        if not model:
            raise ValueError("未填写云端语音模型名称")

        engine_tag = f"cloud:{model}"
        if samples is None:
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=0,
                segments=[],
                engine_used=engine_tag,
            )

        sr = int(sample_rate)
        if sr <= 0:
            raise ValueError(f"无效的采样率: {sample_rate}")

        audio = _normalize_samples(samples)
        if audio.size == 0:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=elapsed_ms,
                segments=[],
                engine_used=engine_tag,
            )

        if sr != TARGET_SAMPLE_RATE:
            audio = _resample_to_16k(audio, sr)
            sr = TARGET_SAMPLE_RATE

        duration_sec = float(audio.size) / float(sr)
        wav_bytes = encode_wav_bytes(audio, sample_rate=sr)

        files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
        data: dict[str, str] = {"model": model, "language": "zh"}
        hint = (hotword_hint or "").strip()
        if hint:
            data["prompt"] = hint

        headers = {"Authorization": f"Bearer {api_key}"}
        timeout = _safe_timeout(cred.timeout_sec, default=DEFAULT_CLOUD_TIMEOUT_SEC)

        with self._make_client(timeout=timeout, url=url) as client:
            resp = client.post(url, files=files, data=data, headers=headers)
            resp.raise_for_status()

        text = _parse_transcription_response(resp)
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        segments = [text] if text else []
        return AsrResult(
            text=text,
            duration_sec=round(duration_sec, 3),
            elapsed_ms=elapsed_ms,
            segments=segments,
            engine_used=engine_tag,
            fallback_used=False,
            fallback_reason="",
        )

    def test_connection(self, cred: ProviderCredential) -> tuple[bool, str]:
        """校验 Key 与 URL，并发送一段 0.4s 极小静音 WAV 测试连通性与鉴权。"""
        api_key = (cred.api_key or "").strip()
        if not api_key:
            return (False, "未填写云端语音 API Key")

        try:
            url = _resolve_transcriptions_url(cred.base_url)
        except ValueError as exc:
            return (False, str(exc))

        model = (cred.model or "").strip()
        if not model:
            return (False, "未填写云端语音模型名称")

        probe_samples = np.zeros(int(TARGET_SAMPLE_RATE * PROBE_DURATION_SEC), dtype=np.float32)
        wav_bytes = encode_wav_bytes(probe_samples, sample_rate=TARGET_SAMPLE_RATE)
        files = {"file": ("speech.wav", wav_bytes, "audio/wav")}
        data = {"model": model, "language": "zh"}
        headers = {"Authorization": f"Bearer {api_key}"}
        timeout = min(_safe_timeout(cred.timeout_sec, default=10.0), 10.0)

        try:
            with self._make_client(timeout=timeout, url=url) as client:
                resp = client.post(url, files=files, data=data, headers=headers)
        except httpx.TimeoutException:
            return (False, "云端语音接口连接超时，请检查网络或 Base URL")
        except httpx.ConnectError as exc:
            return (False, f"无法连接云端语音服务，请检查网络或代理设置（{exc}）")
        except httpx.HTTPError as exc:
            return (False, f"云端语音网络请求失败：{exc}")
        except Exception as exc:
            return (False, f"云端语音连接测试失败：{exc}")

        status = resp.status_code
        if status == 200:
            if _HTML_PREFIX_RE.match(resp.text or ""):
                return (False, "接口返回了 HTML 页面，请检查 Base URL 是否正确")
            return (True, f"云端语音连接成功（模型：{model}）")
        if status in (401, 403):
            return (False, f"API Key 无效或无权限（HTTP {status}）")
        if status == 404:
            return (False, f"接口地址或模型名有误（HTTP 404，请检查 Base URL 与模型 {model}）")
        if status == 429:
            return (False, "接口请求过于频繁或额度不足（HTTP 429）")

        detail = _extract_error_detail(resp)
        if status == 400:
            suffix = f"：{detail}" if detail else ""
            return (False, f"请求参数或模型名有误（HTTP 400{suffix}）")
        suffix = f"：{detail}" if detail else ""
        return (False, f"云端语音接口异常（HTTP {status}{suffix}）")


def _format_cloud_failure_reason(exc: Exception) -> str:
    """将云端 ASR 异常转换为面向用户的简明中文回退原因。"""
    if isinstance(exc, ValueError):
        msg = str(exc).strip() or "云端语音配置无效"
        return f"{msg}，已自动回退本地 SenseVoice"
    if isinstance(exc, httpx.TimeoutException):
        return "云端语音识别超时，已自动回退本地 SenseVoice"
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code if exc.response is not None else "未知"
        if code in (401, 403):
            return f"云端语音 API Key 无效（HTTP {code}），已自动回退本地 SenseVoice"
        if code == 404:
            return "云端语音接口地址或模型有误（HTTP 404），已自动回退本地 SenseVoice"
        if code == 429:
            return "云端语音限流或额度不足（HTTP 429），已自动回退本地 SenseVoice"
        return f"云端语音接口返回 HTTP {code}，已自动回退本地 SenseVoice"
    if isinstance(exc, httpx.HTTPError):
        return f"云端语音网络异常（{exc}），已自动回退本地 SenseVoice"
    return f"云端语音识别失败（{exc}），已自动回退本地 SenseVoice"


class UnifiedAsrRouter:
    """统一语音识别路由器：自动静音裁剪、云端高精识别与本地 SenseVoice 无缝回退。"""

    def __init__(
        self,
        config: AppConfig,
        local_asr: Optional[LocalSenseVoiceASR] = None,
        cloud_client: Optional[CloudAsrClient] = None,
    ) -> None:
        self.config = config
        self.local_asr = local_asr or LocalSenseVoiceASR(
            num_threads=config.asr_num_threads
        )
        self.cloud_client = cloud_client or CloudAsrClient()

    @property
    def is_local_loaded(self) -> bool:
        return self.local_asr.is_loaded

    def load_local(self) -> None:
        """加载本地 SenseVoiceSmall 离线模型。"""
        self.local_asr.load()

    def update_config(self, config: AppConfig) -> None:
        """热更新应用配置。"""
        self.config = config

    def test_cloud_connection(self, cred: ProviderCredential) -> tuple[bool, str]:
        """测试指定云端语音服务商凭据的连通性与鉴权。"""
        return self.cloud_client.test_connection(cred)

    def transcribe(
        self,
        samples: np.ndarray,
        sample_rate: int = TARGET_SAMPLE_RATE,
        hotword_hint: str = "",
    ) -> AsrResult:
        """按配置执行静音裁剪、云端/本地语音识别及异常自动回退。"""
        t0 = time.perf_counter()
        asr_cfg = self.config.asr
        use_cloud = asr_cfg.engine == AsrEngine.CLOUD_API.value
        cloud_provider_id = (asr_cfg.cloud_provider or "").strip()
        default_engine = (
            cloud_provider_id or AsrEngine.CLOUD_API.value
            if use_cloud
            else AsrEngine.LOCAL_SENSEVOICE.value
        )

        if samples is None:
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=0,
                segments=[],
                engine_used=default_engine,
            )

        sr = int(sample_rate)
        if sr <= 0:
            raise ValueError(f"无效的采样率: {sample_rate}")

        audio = _normalize_samples(samples)
        if audio.size == 0:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=elapsed_ms,
                segments=[],
                engine_used=default_engine,
            )

        if sr != TARGET_SAMPLE_RATE:
            audio = _resample_to_16k(audio, sr)
            sr = TARGET_SAMPLE_RATE

        original_duration_sec = float(audio.size) / float(sr)

        if asr_cfg.trim_silence:
            audio = trim_silence(audio, sample_rate=sr)
            if audio.size == 0:
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                return AsrResult(
                    text="",
                    duration_sec=round(original_duration_sec, 3),
                    elapsed_ms=elapsed_ms,
                    segments=[],
                    engine_used=default_engine,
                )

        if use_cloud:
            cred = asr_cfg.active_cloud_credential()
            try:
                cloud_res = self.cloud_client.transcribe(
                    audio,
                    cred,
                    sample_rate=sr,
                    hotword_hint=hotword_hint,
                )
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                return AsrResult(
                    text=cloud_res.text,
                    duration_sec=round(original_duration_sec, 3),
                    elapsed_ms=cloud_res.elapsed_ms if cloud_res.elapsed_ms > 0 else elapsed_ms,
                    segments=cloud_res.segments,
                    engine_used=cloud_provider_id or cloud_res.engine_used,
                    fallback_used=False,
                    fallback_reason="",
                )
            except Exception as exc:
                reason = _format_cloud_failure_reason(exc)
                logger.warning("云端 ASR 识别异常: %s", reason)
                if asr_cfg.fallback_to_local:
                    if not self.local_asr.is_loaded:
                        try:
                            from .config import models_ready

                            if models_ready()[0]:
                                self.local_asr.load()
                        except Exception:
                            logger.warning("云端 ASR 回退时按需加载本地模型失败")
                    if self.local_asr.is_loaded:
                        local_res = self.local_asr.transcribe(audio, sample_rate=sr)
                        total_ms = int(round((time.perf_counter() - t0) * 1000))
                        return AsrResult(
                            text=local_res.text,
                            duration_sec=round(original_duration_sec, 3),
                            elapsed_ms=total_ms,
                            segments=local_res.segments,
                            engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
                            fallback_used=True,
                            fallback_reason=reason,
                        )
                raise

        local_res = self.local_asr.transcribe(audio, sample_rate=sr)
        total_ms = int(round((time.perf_counter() - t0) * 1000))
        return AsrResult(
            text=local_res.text,
            duration_sec=round(original_duration_sec, 3),
            elapsed_ms=local_res.elapsed_ms if local_res.elapsed_ms > 0 else total_ms,
            segments=local_res.segments,
            engine_used=local_res.engine_used or AsrEngine.LOCAL_SENSEVOICE.value,
            fallback_used=False,
            fallback_reason="",
        )
