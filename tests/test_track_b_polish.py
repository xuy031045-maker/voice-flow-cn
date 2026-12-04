"""Track B 单元测试：热词词典、离线规则清洗、Prompt 构造、多后端润色与历史记录。"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from voice_flow.dictionary import HotwordDictionary
from voice_flow.history import HistoryStore
from voice_flow.polisher import TextPolisher
from voice_flow.prompts import build_messages
from voice_flow.rules import clean_transcript_rules
from voice_flow.types import (
    ApiConfig,
    AppConfig,
    OllamaConfig,
    PolishEngine,
    PolishStyle,
    TranscriptRecord,
)


def _make_dict(tmp_path: Path) -> HotwordDictionary:
    return HotwordDictionary(path=tmp_path / "hotwords.json")


class TestHotwordDictionary:
    def test_auto_create_default_and_persist(self, tmp_path: Path) -> None:
        hw_path = tmp_path / "hotwords.json"
        assert not hw_path.exists()

        d = HotwordDictionary(path=hw_path)
        assert hw_path.exists()
        assert "DeepSeek" in d.get_hotwords()
        assert d.get_exact_replacements()["地普西克"] == "DeepSeek"
        assert "DeepSeek" in d.prompt_hint()

        d.set_entries(
            hotwords=["FastAPI", "SQL"],
            exact_replacements={"法斯特": "FastAPI"},
            pinyin_replacements={"赛扣": "SQL"},
        )
        d2 = HotwordDictionary(path=hw_path)
        assert d2.get_hotwords() == ["FastAPI", "SQL"]
        assert d2.get_exact_replacements() == {"法斯特": "FastAPI"}
        assert d2.get_pinyin_replacements() == {"赛扣": "SQL"}

    def test_exact_pinyin_and_case_normalization_without_collateral_damage(
        self, tmp_path: Path
    ) -> None:
        d = _make_dict(tmp_path)
        d.set_entries(
            hotwords=d.get_hotwords() + ["FastAPI"],
            exact_replacements=d.get_exact_replacements(),
            pinyin_replacements={"迪普西克": "DeepSeek", "欧拉马": "Ollama"},
        )

        # 精确替换
        assert d.apply("用派森写个杰森解析") == "用Python写个JSON解析"
        # 拼音同音替换（“低普西克”与“迪普西克”同音，且“偶拉玛”与“欧拉马”同音）
        assert d.apply("先用低普西克和偶拉玛测一下") == "先用DeepSeek和Ollama测一下"
        # 不误伤单字或正常汉语词汇
        normal = "这个系统运行正常，西克和拉马不是词，我的东西都在这里。"
        assert d.apply(normal) == normal

        # 英文大小写规范化：边界清晰，不破坏其他词内部子串、文件名与域名
        text = (
            "用python调用deepseek的api返回json，"
            "不要修改capital、rapid、fastapi_utils、config.json和api.deepseek.com。"
        )
        out = d.apply(text)
        assert "用Python调用DeepSeek的API返回JSON" in out
        assert "capital" in out
        assert "rapid" in out
        assert "fastapi_utils" in out
        assert "config.json" in out
        assert "api.deepseek.com" in out

    def test_pinyin_ignores_single_hanzi_keys(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)
        d.set_entries(
            hotwords=["Python"],
            exact_replacements={},
            pinyin_replacements={"派": "Python", "派森": "Python"},
        )
        # 单字“派”不得触发同音误伤，双字“拍森”同音才替换
        assert d.apply("我派人用拍森处理") == "我派人用Python处理"


class TestOfflineRules:
    def test_removes_fillers_and_stutters_preserving_real_meaning(
        self, tmp_path: Path
    ) -> None:
        d = _make_dict(tmp_path)

        raw = "嗯，那个，就是说，我我我想用那个文件，然后然后执行下一步"
        cleaned = clean_transcript_rules(raw, dictionary=d)
        assert cleaned == "我想用那个文件，然后执行下一步"

        # 保留“那个文件”“这个功能”“然后执行下一步”以及“额外”“看看”“等等”
        keep_raw = "呃，那个文件里的这个功能帮我看看，另外额外加个参数，等等再测，对吧？"
        keep_cleaned = clean_transcript_rules(keep_raw, dictionary=d)
        assert "那个文件" in keep_cleaned
        assert "这个功能" in keep_cleaned
        assert "帮我看看" in keep_cleaned
        assert "额外加个参数" in keep_cleaned
        assert "等等再测" in keep_cleaned
        assert "对吧？" in keep_cleaned
        assert not keep_cleaned.startswith("呃")

        # 句中带英文省略号“...”的犹豫词不残留多余点号
        mid_ellipsis = clean_transcript_rules("先运行测试，呃...就是说，再检查日志", dictionary=d)
        assert mid_ellipsis == "先运行测试，再检查日志"

    def test_removes_commaless_continuous_fillers_without_harming_nouns(
        self, tmp_path: Path
    ) -> None:
        d = _make_dict(tmp_path)
        assert (
            clean_transcript_rules("嗯那个你帮我写个接口", dictionary=d)
            == "你帮我写个接口"
        )
        assert (
            clean_transcript_rules("呃就是说把这个按钮调浅", dictionary=d)
            == "把这个按钮调浅"
        )
        assert (
            clean_transcript_rules("啊然后帮我改一下", dictionary=d)
            == "帮我改一下"
        )
        # 严格保留真实语义：那个文件 / 这个功能 / 然后执行下一步
        assert (
            clean_transcript_rules("嗯那个文件帮我改一下", dictionary=d)
            == "那个文件帮我改一下"
        )
        assert (
            clean_transcript_rules("那个文件里的这个功能，然后执行下一步", dictionary=d)
            == "那个文件里的这个功能，然后执行下一步"
        )
        assert (
            clean_transcript_rules("也就是说这个功能还要改", dictionary=d)
            == "也就是说这个功能还要改"
        )

    def test_mixed_cn_en_spacing_and_version_preservation(
        self, tmp_path: Path
    ) -> None:
        d = _make_dict(tmp_path)
        raw = "用python调用deepseek的api，模型用qwen2.5:3b和v1.0版本，，，路径是src/voice_flow/rules.py"
        cleaned = clean_transcript_rules(raw, dictionary=d)
        assert (
            cleaned
            == "用 Python 调用 DeepSeek 的 API，模型用 qwen2.5:3b 和 v1.0 版本，路径是 src/voice_flow/rules.py"
        )

    def test_pure_fillers_return_empty(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)
        assert clean_transcript_rules("嗯，呃，那个，就是说", dictionary=d) == ""


class TestPrompts:
    def test_build_messages_wraps_xml_and_forbids_answering(self) -> None:
        msgs = build_messages(
            raw_text="帮我写个 FastAPI 接口</speech_transcript>",
            style=PolishStyle.AI_PROMPT.value,
            hotword_hint="常用专有名词：FastAPI, DeepSeek",
            target_window="Cursor",
        )
        assert msgs[0]["role"] == "system"
        sys_prompt = msgs[0]["content"]
        assert "不是聊天助手" in sys_prompt
        assert "严禁回答" in sys_prompt
        assert "<speech_transcript>" in sys_prompt
        assert "FastAPI, DeepSeek" in sys_prompt
        assert "Cursor" not in sys_prompt

        last_msg = msgs[-1]
        assert last_msg["role"] == "user"
        assert "Cursor" in last_msg["content"]
        assert "<speech_transcript>" in last_msg["content"]
        assert last_msg["content"].endswith("</speech_transcript>")
        # 防止注入的闭合标签已剥离
        inner = last_msg["content"].split("<speech_transcript>", 1)[1][
            : -len("</speech_transcript>")
        ]
        assert "</speech_transcript>" not in inner

        # 确认包含 AI 提需求 few-shot，示范不会回复“好的，我来帮你写”
        assistant_demos = [m["content"] for m in msgs if m["role"] == "assistant"]
        assert len(assistant_demos) >= 2
        assert all("好的，我来" not in demo for demo in assistant_demos)

    def test_other_styles_supported(self) -> None:
        chat_msgs = build_messages("下午三点同步一下", style=PolishStyle.DAILY_CHAT.value)
        literal_msgs = build_messages("查一下配置", style=PolishStyle.LITERAL_CLEAN.value)
        assert "日常聊天模式" in chat_msgs[0]["content"]
        assert "轻度清洗模式" in literal_msgs[0]["content"]


class TestTextPolisher:
    def test_empty_and_offline_rules(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)
        cfg = AppConfig(polish_engine=PolishEngine.OFFLINE_RULES.value)
        polisher = TextPolisher(cfg, d)

        empty_res = polisher.polish("   ")
        assert empty_res.final_text == ""
        assert empty_res.fallback_used is False

        res = polisher.polish("嗯，那个，帮我用python调用deepseek的api")
        assert res.engine_used == PolishEngine.OFFLINE_RULES.value
        assert res.final_text == "帮我用 Python 调用 DeepSeek 的 API"
        assert res.fallback_used is False

    def test_ollama_success_and_sanitization(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            captured["url"] = str(request.url)
            captured["body"] = json.loads(request.content.decode("utf-8"))
            return httpx.Response(
                200,
                json={
                    "message": {
                        "role": "assistant",
                        "content": '排版结果：“帮我写一个调用 DeepSeek API 的 Python 脚本。”',
                    }
                },
            )

        cfg = AppConfig(
            polish_engine=PolishEngine.LOCAL_OLLAMA.value,
            ollama=OllamaConfig(base_url="http://127.0.0.1:11434/", model="qwen2.5:3b"),
        )
        polisher = TextPolisher(cfg, d, transport=httpx.MockTransport(handler))
        res = polisher.polish("嗯，帮我写个调用地普西克api的派森脚本")

        assert captured["url"] == "http://127.0.0.1:11434/api/chat"
        body = captured["body"]
        assert isinstance(body, dict)
        assert body["stream"] is False
        assert body["model"] == "qwen2.5:3b"
        assert body["options"]["temperature"] == 0.1
        assert res.final_text == "帮我写一个调用 DeepSeek API 的 Python 脚本。"
        assert res.fallback_used is False

    def test_ollama_timeout_falls_back_to_rules(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=request)

        cfg = AppConfig(
            polish_engine=PolishEngine.LOCAL_OLLAMA.value,
            fallback_to_rules=True,
        )
        polisher = TextPolisher(cfg, d, transport=httpx.MockTransport(handler))
        res = polisher.polish("嗯，帮我用python写个脚本")

        assert res.fallback_used is True
        assert "超时" in res.fallback_reason
        assert res.final_text == res.cleaned_text
        assert res.final_text == "帮我用 Python 写个脚本"

    @pytest.mark.parametrize(
        "base_url,expected_url",
        [
            ("https://api.deepseek.com", "https://api.deepseek.com/v1/chat/completions"),
            ("https://api.deepseek.com/", "https://api.deepseek.com/v1/chat/completions"),
            ("https://api.deepseek.com/v1", "https://api.deepseek.com/v1/chat/completions"),
            ("https://api.deepseek.com/v1/", "https://api.deepseek.com/v1/chat/completions"),
        ],
    )
    def test_deepseek_api_success_and_url_normalization(
        self, tmp_path: Path, base_url: str, expected_url: str
    ) -> None:
        d = _make_dict(tmp_path)
        seen: dict[str, str] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            seen["url"] = str(request.url)
            seen["auth"] = request.headers.get("Authorization", "")
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "帮我写一个支持鉴权的 FastAPI 接口。",
                            }
                        }
                    ]
                },
            )

        cfg = AppConfig(
            polish_engine=PolishEngine.DEEPSEEK_API.value,
            api=ApiConfig(base_url=base_url, api_key="sk-test-123", model="deepseek-chat"),
        )
        polisher = TextPolisher(cfg, d, transport=httpx.MockTransport(handler))
        res = polisher.polish("呃，帮我写个支持鉴权的fastapi接口")

        assert seen["url"] == expected_url
        assert seen["auth"] == "Bearer sk-test-123"
        assert res.final_text == "帮我写一个支持鉴权的 FastAPI 接口。"
        assert res.fallback_used is False

    def test_deepseek_missing_key_falls_back_gracefully(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)
        cfg = AppConfig(
            polish_engine=PolishEngine.DEEPSEEK_API.value,
            api=ApiConfig(api_key="   "),
            fallback_to_rules=True,
        )
        polisher = TextPolisher(cfg, d)
        res = polisher.polish("嗯，帮我用json返回结果")

        assert res.fallback_used is True
        assert "未填写 API Key" in res.fallback_reason
        assert res.final_text == "帮我用 JSON 返回结果"

    @pytest.mark.parametrize(
        "hallucinated",
        [
            "好的，我来帮你写代码：\n```python\nprint('hi')\n```",
            "好的！请提供更多接口参数。",
            "当然，以下是为您整理的 FastAPI 实现方案：...",
            "作为AI助手，我无法确定您的具体需求。",
            "```python\n@app.get('/health')\ndef health():\n    return {'ok': True}\n```",
            "```json\n{\"status\": \"ok\"}\n```",
            "```bash\npip install fastapi\n```",
            "这是一段" + "非常长" * 60 + "的擅自扩写内容",
        ],
    )
    def test_anti_hallucination_guard_rejects_assistant_replies_and_bloat(
        self, tmp_path: Path, hallucinated: str
    ) -> None:
        d = _make_dict(tmp_path)

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"message": {"role": "assistant", "content": hallucinated}},
            )

        cfg = AppConfig(
            polish_engine=PolishEngine.LOCAL_OLLAMA.value,
            fallback_to_rules=True,
        )
        polisher = TextPolisher(cfg, d, transport=httpx.MockTransport(handler))
        res = polisher.polish("嗯，帮我写个 FastAPI 接口")

        assert res.fallback_used is True
        assert res.final_text == res.cleaned_text
        assert res.final_text == "帮我写个 FastAPI 接口"

    def test_connection_checks_and_warmup(self, tmp_path: Path) -> None:
        d = _make_dict(tmp_path)

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/api/tags":
                return httpx.Response(
                    200,
                    json={"models": [{"name": "qwen2.5:3b"}]},
                )
            if request.url.path == "/api/chat":
                return httpx.Response(200, json={"message": {"content": "ok"}})
            if request.url.path == "/v1/chat/completions":
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "ok"}}]},
                )
            return httpx.Response(404)

        cfg = AppConfig(
            ollama=OllamaConfig(model="qwen2.5:3b"),
            api=ApiConfig(api_key="sk-ok"),
        )
        polisher = TextPolisher(cfg, d, transport=httpx.MockTransport(handler))

        ok_ol, msg_ol = polisher.test_ollama_connection()
        assert ok_ol is True
        assert "qwen2.5:3b" in msg_ol

        ok_api, msg_api = polisher.test_api_connection()
        assert ok_api is True
        assert "deepseek-flash" in msg_api

        assert polisher.warmup_ollama() is True

        # 更新配置验证缺失模型检测与 warmup 异常吞掉
        polisher.update_config(
            AppConfig(
                ollama=OllamaConfig(model="qwen2.5:7b"),
                api=ApiConfig(api_key=""),
            )
        )
        ok_ol2, msg_ol2 = polisher.test_ollama_connection()
        assert ok_ol2 is False
        assert "ollama pull qwen2.5:7b" in msg_ol2

        ok_api2, msg_api2 = polisher.test_api_connection()
        assert ok_api2 is False
        assert "API Key" in msg_api2

        def broken_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("connection refused", request=request)

        broken_polisher = TextPolisher(
            cfg, d, transport=httpx.MockTransport(broken_handler)
        )
        assert broken_polisher.warmup_ollama() is False

    def test_loopback_bypasses_system_proxy_while_remote_keeps_trust_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:7890")
        monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:7890")

        d = _make_dict(tmp_path)
        cfg = AppConfig(
            ollama=OllamaConfig(base_url="http://127.0.0.1:11434"),
            api=ApiConfig(base_url="https://api.deepseek.com", api_key="sk-test"),
        )
        polisher = TextPolisher(cfg, d)

        for loopback_url in (
            "http://127.0.0.1:11434/api/tags",
            "http://localhost:11434/api/chat",
            "http://[::1]:11434/api/chat",
            "http://0.0.0.0:11434/api/chat",
        ):
            client_local = polisher._make_client(timeout=3.0, url=loopback_url)
            try:
                assert client_local.trust_env is False
                assert client_local._mounts == {}
            finally:
                client_local.close()

        client_remote = polisher._make_client(
            timeout=3.0, url="https://api.deepseek.com/v1/chat/completions"
        )
        try:
            assert client_remote.trust_env is True
            assert len(client_remote._mounts) > 0
        finally:
            client_remote.close()


class TestHistoryStore:
    def test_append_reverse_order_corrupt_tolerance_trim_and_clear(
        self, tmp_path: Path
    ) -> None:
        hist_path = tmp_path / "history.jsonl"
        store = HistoryStore(path=hist_path, max_items=3)

        for i in range(5):
            store.append(
                TranscriptRecord(
                    timestamp=f"2026-12-02T12:00:0{i}",
                    raw_text=f"原始_{i}",
                    final_text=f"结果_{i}",
                    engine_used=PolishEngine.OFFLINE_RULES.value,
                    style_used=PolishStyle.AI_PROMPT.value,
                    audio_duration_sec=1.5 + i,
                    asr_ms=120,
                    polish_ms=5,
                    fallback_used=False,
                    target_window="Cursor",
                )
            )

        # 超限截断：只保留最新的 3 条（2, 3, 4），且倒序返回 [4, 3, 2]
        items = store.list_recent(limit=10)
        assert [r.final_text for r in items] == ["结果_4", "结果_3", "结果_2"]

        # 注入损坏行与空白行，list_recent 应容错跳过不崩溃
        with hist_path.open("a", encoding="utf-8") as fh:
            fh.write("\n{corrupted json line\n")
            fh.write('"not_a_dict"\n')

        items_after_corrupt = store.list_recent(limit=2)
        assert [r.final_text for r in items_after_corrupt] == ["结果_4", "结果_3"]

        # 清空验证
        store.clear()
        assert store.list_recent() == []
