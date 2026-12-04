"""v2.0 轨道 A 测试：静音首尾裁剪、WAV 内存编码、云端高精 ASR 与本地回退路由。"""

from __future__ import annotations

import io
import wave
from pathlib import Path
from unittest.mock import MagicMock

import httpx
import numpy as np
import pytest

from voice_flow.asr import LocalSenseVoiceASR, trim_silence
from voice_flow.cloud_asr import (
    CloudAsrClient,
    UnifiedAsrRouter,
    _is_loopback_url,
    _resolve_transcriptions_url,
    encode_wav_bytes,
)
from voice_flow.types import AppConfig, AsrConfig, AsrEngine, AsrResult, ProviderCredential


def test_trim_silence_trims_padding_and_preserves_speech_and_quiet_audio() -> None:
    sr = 16000
    # 1.2s 开头静音 + 0.6s 有声正弦波 + 1.2s 结尾静音 = 3.0s
    t = np.linspace(0.0, 0.6, int(sr * 0.6), dtype=np.float32)
    speech = 0.25 * np.sin(2.0 * np.pi * 440.0 * t).astype(np.float32)
    padded = np.concatenate([
        np.zeros(int(sr * 1.2), dtype=np.float32),
        speech,
        np.zeros(int(sr * 1.2), dtype=np.float32),
    ])

    trimmed = trim_silence(padded, sample_rate=sr, threshold=0.012, pad_ms=160)
    # 裁剪后应显著短于原 3.0s，同时保留 >= 0.6s 的完整语音及缓冲
    assert 0.80 * sr <= trimmed.size <= 1.15 * sr
    assert float(np.max(np.abs(trimmed))) >= 0.20

    # 极轻语音（非全零但低于阈值）保守返回原数组，不把轻声裁没
    quiet = np.full(int(sr * 1.0), 0.003, dtype=np.float32)
    quiet_out = trim_silence(quiet, sample_rate=sr, threshold=0.012, pad_ms=160)
    assert quiet_out.size == quiet.size

    # 纯全零静音返回空数组（避免空录触发识别），短于 0.6s 的有声音频不做激进裁剪
    pure_zero = np.zeros(int(sr * 0.4), dtype=np.float32)
    assert trim_silence(pure_zero, sample_rate=sr).size == 0
    short_audio = np.full(int(sr * 0.4), 0.005, dtype=np.float32)
    assert trim_silence(short_audio, sample_rate=sr).size == short_audio.size


def test_encode_wav_bytes_produces_valid_16bit_mono_wav() -> None:
    sr = 16000
    samples = np.array([0.0, 0.5, -0.5, 1.5, -1.5], dtype=np.float32)
    raw = encode_wav_bytes(samples, sample_rate=sr)
    assert raw[:4] == b"RIFF"
    with wave.open(io.BytesIO(raw), "rb") as wf:
        assert wf.getnchannels() == 1
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == sr
        assert wf.getnframes() == 5


@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("https://api.siliconflow.cn/v1", "https://api.siliconflow.cn/v1/audio/transcriptions"),
        ("https://api.siliconflow.cn/v1/", "https://api.siliconflow.cn/v1/audio/transcriptions"),
        ("https://api.siliconflow.cn", "https://api.siliconflow.cn/v1/audio/transcriptions"),
        ("https://api.groq.com/openai/v1", "https://api.groq.com/openai/v1/audio/transcriptions"),
        ("https://api.openai.com/v1/audio/transcriptions", "https://api.openai.com/v1/audio/transcriptions"),
        ("http://127.0.0.1:8000/v1", "http://127.0.0.1:8000/v1/audio/transcriptions"),
    ],
)
def test_resolve_transcriptions_url(base_url: str, expected: str) -> None:
    assert _resolve_transcriptions_url(base_url) == expected


def test_loopback_url_bypasses_system_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")
    assert _is_loopback_url("http://127.0.0.1:8000/v1/audio/transcriptions") is True
    assert _is_loopback_url("http://localhost:8000/v1") is True
    assert _is_loopback_url("https://api.siliconflow.cn/v1") is False

    client = CloudAsrClient()
    with client._make_client(5.0, "http://127.0.0.1:8000/v1/audio/transcriptions") as c_local:
        assert c_local._trust_env is False
    with client._make_client(5.0, "https://api.siliconflow.cn/v1/audio/transcriptions") as c_remote:
        assert c_remote._trust_env is True


def test_cloud_asr_client_success_auth_error_and_test_connection() -> None:
    seen_urls: list[str] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        auth = request.headers.get("authorization", "")
        if auth == "Bearer sk-bad":
            return httpx.Response(401, json={"error": "invalid key"})
        if "notfound" in str(request.url):
            return httpx.Response(404, json={"error": "not found"})
        body = request.content.decode("latin1", errors="ignore")
        assert "TeleAI/TeleSpeechASR" in body
        assert "speech.wav" in body
        return httpx.Response(200, json={"text": "帮我重构这个接口，不要修改原有参数。"})

    client = CloudAsrClient(transport=httpx.MockTransport(_handler))
    cred = ProviderCredential(
        base_url="https://api.siliconflow.cn/v1",
        api_key="sk-ok",
        model="TeleAI/TeleSpeechASR",
        timeout_sec=5.0,
    )
    samples = np.full(8000, 0.05, dtype=np.float32)
    res = client.transcribe(samples, cred, sample_rate=16000, hotword_hint="DeepSeek")
    assert res.text == "帮我重构这个接口，不要修改原有参数。"
    assert "TeleSpeechASR" in res.engine_used
    assert seen_urls[-1] == "https://api.siliconflow.cn/v1/audio/transcriptions"

    ok, msg = client.test_connection(cred)
    assert ok is True
    assert "TeleSpeechASR" in msg or "连接成功" in msg

    ok_bad, msg_bad = client.test_connection(
        ProviderCredential(base_url=cred.base_url, api_key="sk-bad", model=cred.model)
    )
    assert ok_bad is False
    assert "401" in msg_bad or "无效" in msg_bad

    ok_empty, msg_empty = client.test_connection(
        ProviderCredential(base_url=cred.base_url, api_key="", model=cred.model)
    )
    assert ok_empty is False
    assert "Key" in msg_empty


def test_unified_asr_router_cloud_success_and_local_fallback() -> None:
    fake_local = MagicMock(spec=LocalSenseVoiceASR)
    fake_local.is_loaded = True
    fake_local.transcribe.return_value = AsrResult(
        text="本地回退识别文本",
        duration_sec=1.0,
        elapsed_ms=95,
        engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
    )

    # 1. 云端超时 -> 自动无缝回退本地 SenseVoice
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timeout")

    cfg = AppConfig(
        asr=AsrConfig(
            engine=AsrEngine.CLOUD_API.value,
            cloud_provider="siliconflow_asr",
            trim_silence=True,
            fallback_to_local=True,
            providers={
                "siliconflow_asr": ProviderCredential(
                    base_url="https://api.siliconflow.cn/v1",
                    api_key="sk-ok",
                    model="TeleAI/TeleSpeechASR",
                    timeout_sec=2.0,
                )
            },
        )
    )
    router = UnifiedAsrRouter(
        config=cfg,
        local_asr=fake_local,
        cloud_client=CloudAsrClient(transport=httpx.MockTransport(_timeout_handler)),
    )
    samples = np.full(16000, 0.05, dtype=np.float32)
    res_fb = router.transcribe(samples, sample_rate=16000)
    assert res_fb.text == "本地回退识别文本"
    assert res_fb.fallback_used is True
    assert res_fb.fallback_reason

    # 2. 云端正常 -> 直接返回云端高精结果，不触发本地回退
    def _ok_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"text": "云端高精识别结果"})

    router_ok = UnifiedAsrRouter(
        config=cfg,
        local_asr=fake_local,
        cloud_client=CloudAsrClient(transport=httpx.MockTransport(_ok_handler)),
    )
    res_ok = router_ok.transcribe(samples, sample_rate=16000)
    assert res_ok.text == "云端高精识别结果"
    assert res_ok.fallback_used is False
    assert res_ok.engine_used == "siliconflow_asr"


def test_unified_asr_router_lazy_loads_local_asr_on_cloud_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_local = MagicMock(spec=LocalSenseVoiceASR)
    state = {"loaded": False}
    fake_local.is_loaded = False

    def fake_load() -> None:
        state["loaded"] = True
        fake_local.is_loaded = True

    fake_local.load.side_effect = fake_load
    fake_local.transcribe.return_value = AsrResult(
        text="懒加载后本地兜底识别成功",
        duration_sec=1.0,
        elapsed_ms=110,
        engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
    )
    monkeypatch.setattr("voice_flow.config.models_ready", lambda: (True, []))

    def _err_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("cloud down")

    cfg = AppConfig(
        asr=AsrConfig(
            engine=AsrEngine.CLOUD_API.value,
            cloud_provider="siliconflow_asr",
            fallback_to_local=True,
            providers={
                "siliconflow_asr": ProviderCredential(
                    base_url="https://api.siliconflow.cn/v1",
                    api_key="sk-ok",
                    model="TeleAI/TeleSpeechASR",
                    timeout_sec=2.0,
                )
            },
        )
    )
    router = UnifiedAsrRouter(
        config=cfg,
        local_asr=fake_local,
        cloud_client=CloudAsrClient(transport=httpx.MockTransport(_err_handler)),
    )
    res = router.transcribe(np.full(16000, 0.05, dtype=np.float32), sample_rate=16000)
    assert state["loaded"] is True
    fake_local.load.assert_called_once()
    assert res.text == "懒加载后本地兜底识别成功"
    assert res.fallback_used is True
