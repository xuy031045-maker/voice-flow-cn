"""端到端全链路集成测试：真实中文音频识别 -> 热词与规则清洗 -> 润色/降级 -> 历史记录 -> 诊断命令。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from voice_flow.asr import LocalSenseVoiceASR
from voice_flow.config import MODELS_DIR, SENSEVOICE_DIR_NAME, models_ready
from voice_flow.dictionary import HotwordDictionary
from voice_flow.history import HistoryStore
from voice_flow.main import run_diagnostics
from voice_flow.polisher import TextPolisher
from voice_flow.types import (
    ApiConfig,
    AppConfig,
    OllamaConfig,
    PolishEngine,
    PolishStyle,
    TranscriptRecord,
)

ZH_SAMPLE_WAV = MODELS_DIR / SENSEVOICE_DIR_NAME / "test_wavs" / "zh.wav"


def test_real_asr_to_polish_and_history_e2e(tmp_path: Path) -> None:
    ready, missing = models_ready()
    assert ready, f"本地开源模型缺失: {missing}"
    assert ZH_SAMPLE_WAV.exists(), f"样例中文音频缺失: {ZH_SAMPLE_WAV}"

    # 1. 真实本地 SenseVoiceSmall INT8 识别
    asr = LocalSenseVoiceASR(num_threads=4)
    asr.load()
    assert asr.is_loaded
    asr_res = asr.transcribe_wav(ZH_SAMPLE_WAV)
    assert asr_res.text.strip(), "真实中文语音识别结果为空"
    assert "早上" in asr_res.text or "9点" in asr_res.text or "下午" in asr_res.text
    assert asr_res.elapsed_ms < 5000

    # 2. 离线规则 + 词典直出
    dictionary = HotwordDictionary(path=tmp_path / "hotwords.json")
    cfg = AppConfig(polish_engine=PolishEngine.OFFLINE_RULES.value, polish_style=PolishStyle.AI_PROMPT.value)
    polisher = TextPolisher(cfg, dictionary)
    res_rules = polisher.polish(asr_res.text)
    assert res_rules.final_text.strip()
    assert not res_rules.fallback_used

    # 3. 模拟 DeepSeek API 成功排版「给 AI 提需求」
    def _deepseek_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        body = json.loads(request.content.decode("utf-8"))
        assert "<speech_transcript>" in body["messages"][-1]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": "请帮我编写一个数据同步接口，要求如下：\n1. 查询数据库\n2. 返回 JSON\n3. 不修改原有表结构"
                        }
                    }
                ]
            },
        )

    cfg_api = AppConfig(
        polish_engine=PolishEngine.DEEPSEEK_API.value,
        polish_style=PolishStyle.AI_PROMPT.value,
        api=ApiConfig(base_url="https://api.deepseek.com", api_key="sk-test-key", model="deepseek-chat"),
    )
    polisher_api = TextPolisher(cfg_api, dictionary, transport=httpx.MockTransport(_deepseek_handler))
    res_api = polisher_api.polish("嗯那个你帮我写个接口，主要三件事，第一查数据库，第二返回杰森，第三别改原来的表结构")
    assert "1. 查询数据库" in res_api.final_text
    assert not res_api.fallback_used

    # 4. 模拟 Ollama 超时自动兜底到离线规则，绝不丢字
    def _timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("simulated timeout")

    cfg_ol = AppConfig(
        polish_engine=PolishEngine.LOCAL_OLLAMA.value,
        ollama=OllamaConfig(model="qwen2.5:3b", timeout_sec=1.0),
        fallback_to_rules=True,
    )
    polisher_ol = TextPolisher(cfg_ol, dictionary, transport=httpx.MockTransport(_timeout_handler))
    res_fb = polisher_ol.polish("嗯，那个，用派森调用地普西克的api")
    assert res_fb.fallback_used is True
    assert "Python" in res_fb.final_text
    assert "DeepSeek" in res_fb.final_text
    assert "API" in res_fb.final_text

    # 5. 写入并读出历史记录
    history = HistoryStore(path=tmp_path / "history.jsonl")
    history.append(
        TranscriptRecord(
            timestamp="2026-12-02 23:55:00",
            raw_text=asr_res.text,
            final_text=res_rules.final_text,
            engine_used=res_rules.engine_used,
            style_used=res_rules.style_used,
            audio_duration_sec=asr_res.duration_sec,
            asr_ms=asr_res.elapsed_ms,
            polish_ms=res_rules.elapsed_ms,
        )
    )
    items = history.list_recent(10)
    assert len(items) == 1
    assert items[0].final_text == res_rules.final_text


def test_diagnostics_cli_returns_zero() -> None:
    code = run_diagnostics()
    assert code == 0
