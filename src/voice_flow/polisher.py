"""多后端中文文本润色引擎：离线规则、本地 Ollama (qwen2.5:3b) 与 DeepSeek/OpenAI 兼容 API。"""

from __future__ import annotations

import re
import time
from typing import Any, Optional
from urllib.parse import urlparse

import httpx

from .dictionary import HotwordDictionary
from .presets import get_llm_preset
from .prompts import build_messages
from .rules import clean_transcript_rules
from .types import (
    AppConfig,
    PolishEngine,
    PolishResult,
    PolishStyle,
    ProviderCredential,
)

_PREFIX_CLEAN_RE = re.compile(
    r"^(?:排版结果|整理结果|润色结果|输出|结果)\s*[：:]\s*"
)
_XML_TAG_RE = re.compile(r"</?speech_transcript>", re.IGNORECASE)
_LANG_CODE_FENCE_RE = re.compile(r"```[A-Za-z0-9_+#.\-]+")
_PUNCT_SPACE_RE = re.compile(
    r"[\s，,。\.！？!\?；;：:、…·~`'\"“”‘’（）()【】\[\]《》<>—\-_/\\]+"
)
_SELF_CORRECTION_MARKERS: tuple[str, ...] = ("不对", "改成", "错了", "重说")
_VERSION_PATH_RE = re.compile(r"/v\d+(?:[a-z0-9_-]*)?$", re.IGNORECASE)

_ASSISTANT_REPLY_PREFIXES: tuple[str, ...] = (
    "好的，我来",
    "好的, 我来",
    "好的我来",
    "好的，请",
    "好的, 请",
    "好的，以下",
    "好的, 以下",
    "好的，没问题",
    "好的，当然",
    "好的！",
    "好的。",
    "好的\n",
    "当然，以下",
    "当然，我",
    "当然可以",
    "当然！",
    "没问题，我",
    "没问题，以下",
    "没问题！",
    "作为AI",
    "作为 AI",
    "作为一个AI",
    "作为一个 AI",
    "作为人工智能",
    "请问您",
    "请提供",
    "请告诉我",
    "以下是为您",
    "以下是我为您",
    "下面为您",
    "根据您的需求",
    "很高兴为您",
    "我很乐意",
    "抱歉，我无法",
    "对不起，我无法",
    "Sure,",
    "Certainly,",
    "Here is",
    "As an AI",
    "I can help",
)

_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ('"', '"'),
    ("“", "”"),
    ("'", "'"),
    ("‘", "’"),
)


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0"})


def _is_loopback_url(url: str) -> bool:
    """判断 URL 是否指向本机回环地址，以便绕过系统代理直连。"""
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").strip().lower()
    except Exception:
        return False
    return host in _LOOPBACK_HOSTS


def _normalize_ollama_base(base_url: str) -> str:
    cleaned = (base_url or "").strip().rstrip("/")
    return cleaned or "http://127.0.0.1:11434"


def _resolve_chat_completions_url(base_url: str) -> str:
    """智能规范化 OpenAI 兼容 Chat Completions 地址，兼容 /v1、/v4（智谱）、/compatible-mode/v1 与根路径。"""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        cleaned = "https://api.deepseek.com"
    if cleaned.endswith("/chat/completions"):
        return cleaned
    try:
        path = (urlparse(cleaned).path or "").rstrip("/")
    except Exception:
        path = ""
    if not path:
        return f"{cleaned}/v1/chat/completions"
    if _VERSION_PATH_RE.search(path) or path.endswith("/compatible-mode/v1"):
        return f"{cleaned}/chat/completions"
    return f"{cleaned}/v1/chat/completions"


_normalize_openai_chat_url = _resolve_chat_completions_url


class TextPolisher:
    """统一封装三档中文润色后端、防幻觉护栏与超时自动降级。"""

    def __init__(
        self,
        config: AppConfig,
        dictionary: HotwordDictionary,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.config = config
        self.dictionary = dictionary
        self._transport = transport

    def update_config(self, config: AppConfig) -> None:
        """热更新运行配置。"""
        self.config = config

    def polish(self, raw_text: str, target_window: str = "") -> PolishResult:
        """执行规则预清洗 + 选定后端润色，并在异常或幻觉时按策略降级。"""
        t0 = time.perf_counter()
        engine = self.config.polish_engine or PolishEngine.LOCAL_OLLAMA.value
        style = self.config.polish_style or PolishStyle.AI_PROMPT.value

        if not raw_text or not raw_text.strip():
            return PolishResult(
                raw_text=raw_text or "",
                cleaned_text="",
                final_text="",
                engine_used=engine,
                style_used=style,
                elapsed_ms=0,
                fallback_used=False,
                fallback_reason="",
            )

        cleaned_text = clean_transcript_rules(
            raw_text,
            style=style,
            dictionary=self.dictionary,
        )

        if not cleaned_text:
            return PolishResult(
                raw_text=raw_text,
                cleaned_text="",
                final_text="",
                engine_used=engine,
                style_used=style,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                fallback_used=False,
                fallback_reason="",
            )

        if engine == PolishEngine.OFFLINE_RULES.value:
            return PolishResult(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                final_text=cleaned_text,
                engine_used=PolishEngine.OFFLINE_RULES.value,
                style_used=style,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                fallback_used=False,
                fallback_reason="",
            )

        if self._should_bypass_llm_for_short_text(cleaned_text):
            return PolishResult(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                final_text=cleaned_text,
                engine_used=PolishEngine.OFFLINE_RULES.value,
                style_used=style,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                fallback_used=False,
                fallback_reason="",
            )

        use_compact = engine == PolishEngine.LOCAL_OLLAMA.value
        messages = build_messages(
            raw_text=cleaned_text,
            style=style,
            hotword_hint=self.dictionary.prompt_hint(),
            target_window=target_window,
            compact=use_compact,
        )

        try:
            if engine == PolishEngine.LOCAL_OLLAMA.value:
                candidate = self._call_ollama_chat(messages)
            elif engine == PolishEngine.DEEPSEEK_API.value:
                base_url, api_key, model, timeout_sec = (
                    self._resolve_active_api_credential()
                )
                if not api_key:
                    return self._fallback_or_raise(
                        raw_text=raw_text,
                        cleaned_text=cleaned_text,
                        engine=engine,
                        style=style,
                        t0=t0,
                        reason="未填写 API Key，已自动使用离线规则排版",
                    )
                candidate = self._call_openai_compatible_chat(
                    messages,
                    api_key,
                    base_url=base_url,
                    model=model,
                    timeout_sec=timeout_sec,
                )
            else:
                return PolishResult(
                    raw_text=raw_text,
                    cleaned_text=cleaned_text,
                    final_text=cleaned_text,
                    engine_used=PolishEngine.OFFLINE_RULES.value,
                    style_used=style,
                    elapsed_ms=int((time.perf_counter() - t0) * 1000),
                    fallback_used=True,
                    fallback_reason=f"未知润色引擎 {engine}，已回退离线规则排版",
                )
        except httpx.TimeoutException:
            return self._fallback_or_raise(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                engine=engine,
                style=style,
                t0=t0,
                reason="润色请求超时，已自动回退离线规则排版",
            )
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else "未知"
            return self._fallback_or_raise(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                engine=engine,
                style=style,
                t0=t0,
                reason=f"润色接口返回 HTTP {code}，已自动回退离线规则排版",
            )
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            return self._fallback_or_raise(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                engine=engine,
                style=style,
                t0=t0,
                reason=f"润色服务异常（{exc}），已自动回退离线规则排版",
            )

        validated = self._sanitize_and_validate(cleaned_text, candidate)
        if validated is None:
            return self._fallback_or_raise(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                engine=engine,
                style=style,
                t0=t0,
                reason="检测到模型疑似聊天回复或偏离原文，已拦截并回退离线规则排版",
            )

        return PolishResult(
            raw_text=raw_text,
            cleaned_text=cleaned_text,
            final_text=validated,
            engine_used=engine,
            style_used=style,
            elapsed_ms=int((time.perf_counter() - t0) * 1000),
            fallback_used=False,
            fallback_reason="",
        )

    def _sanitize_and_validate(
        self,
        cleaned_text: str,
        candidate: str,
    ) -> Optional[str]:
        """清理模型输出格式残余并拦截对话回复型幻觉或过度扩写。"""
        if not isinstance(candidate, str):
            return None

        text = candidate.strip()
        if not text:
            return None

        text = _XML_TAG_RE.sub("", text).strip()
        text = _PREFIX_CLEAN_RE.sub("", text).strip()

        # 若输出包含带明确语言标记的代码块围栏且原文不含反引号，判定为越界写代码/回答问题
        if "`" not in cleaned_text and _LANG_CODE_FENCE_RE.search(text):
            return None

        # 剥离模型误包的无语言标记 Markdown 代码块围栏
        if text.startswith("```") and text.endswith("```") and "```" not in cleaned_text:
            lines = text.splitlines()
            if len(lines) >= 3:
                text = "\n".join(lines[1:-1]).strip()

        # 剥离模型误加的首尾成对引号（仅当原文未带该引号时）
        for left_q, right_q in _QUOTE_PAIRS:
            if (
                len(text) >= 2
                and text.startswith(left_q)
                and text.endswith(right_q)
                and not (cleaned_text.startswith(left_q) and cleaned_text.endswith(right_q))
            ):
                text = text[len(left_q) : len(text) - len(right_q)].strip()
                break

        if not text:
            return None

        lower_text = text.lower()
        lower_cleaned = cleaned_text.lower()
        for prefix in _ASSISTANT_REPLY_PREFIXES:
            lower_prefix = prefix.lower()
            if lower_text.startswith(lower_prefix) and lower_prefix not in lower_cleaned:
                return None

        max_allowed = max(len(cleaned_text) * 2.2 + 30, 80)
        if len(text) > max_allowed:
            return None

        return text

    def _should_bypass_llm_for_short_text(self, cleaned_text: str) -> bool:
        """超短句（去掉标点空格后 <= short_text_direct_max_chars 且无口误修正词）直接跳过 LLM。"""
        max_chars = int(getattr(self.config, "short_text_direct_max_chars", 0) or 0)
        if max_chars <= 0:
            return False
        if any(marker in cleaned_text for marker in _SELF_CORRECTION_MARKERS):
            return False
        effective = _PUNCT_SPACE_RE.sub("", cleaned_text)
        return len(effective) <= max_chars

    def _resolve_active_api_credential(self) -> tuple[str, str, str, float]:
        """解析当前生效的云端 API 凭据：显式 api.api_key 优先，否则回退读取 active_llm_provider。"""
        explicit_key = (self.config.api.api_key or "").strip()
        if explicit_key:
            return (
                (self.config.api.base_url or "https://api.deepseek.com").strip(),
                explicit_key,
                (self.config.api.model or "").strip() or "deepseek-flash",
                float(self.config.api.timeout_sec or 10.0),
            )

        active_id = (getattr(self.config, "active_llm_provider", "") or "").strip()
        providers = getattr(self.config, "llm_providers", {}) or {}
        if active_id and active_id in providers:
            cred = providers[active_id]
            preset = get_llm_preset(active_id)
            is_known = preset.id == active_id
            base_url = (
                cred.base_url
                or (preset.base_url if is_known else "")
                or self.config.api.base_url
                or "https://api.deepseek.com"
            ).strip()
            api_key = (cred.api_key or "").strip()
            model = (
                cred.model
                or (preset.default_model if is_known else "")
                or self.config.api.model
                or "deepseek-flash"
            ).strip()
            timeout_sec = float(cred.timeout_sec or self.config.api.timeout_sec or 10.0)
            return (base_url, api_key, model, timeout_sec)

        return (
            (self.config.api.base_url or "https://api.deepseek.com").strip(),
            "",
            (self.config.api.model or "").strip() or "deepseek-flash",
            float(self.config.api.timeout_sec or 10.0),
        )

    def test_ollama_connection(self) -> tuple[bool, str]:
        """检查本地 Ollama 连通性以及目标模型是否已拉取。"""
        return self._probe_ollama_connection(
            base_url=self.config.ollama.base_url,
            model=self.config.ollama.model,
            timeout_sec=self.config.ollama.timeout_sec,
        )

    def _probe_ollama_connection(
        self,
        base_url: str,
        model: str,
        timeout_sec: float,
    ) -> tuple[bool, str]:
        base = _normalize_ollama_base(base_url)
        tags_url = f"{base}/api/tags"
        target_model = (model or "").strip() or "qwen2.5:3b"
        timeout = min(max(float(timeout_sec), 1.0), 5.0)
        try:
            with self._make_client(timeout=timeout, url=tags_url) as client:
                resp = client.get(tags_url)
                resp.raise_for_status()
                data = resp.json()
        except httpx.TimeoutException:
            return (False, f"连接本地 Ollama 超时（{base}）")
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else "未知"
            return (False, f"本地 Ollama 返回 HTTP {code}")
        except Exception as exc:
            return (False, f"无法连接本地 Ollama（{exc}）")

        models_raw = data.get("models") if isinstance(data, dict) else None
        available: list[str] = []
        if isinstance(models_raw, list):
            for item in models_raw:
                if isinstance(item, dict):
                    name = str(item.get("name") or item.get("model") or "").strip()
                    if name:
                        available.append(name)

        target_candidates = {target_model}
        if ":" not in target_model:
            target_candidates.add(f"{target_model}:latest")

        if any(m in target_candidates for m in available):
            return (True, f"Ollama 已连接，模型 {target_model} 已就绪")

        return (
            False,
            f"Ollama 服务已连接，但未找到模型 {target_model}（请先执行 ollama pull {target_model}）",
        )

    def test_api_connection(self) -> tuple[bool, str]:
        """校验 API Key 并发送极短探测请求验证连通与鉴权。"""
        base_url, api_key, model, timeout_sec = self._resolve_active_api_credential()
        if not api_key:
            return (False, "未填写 API Key")
        return self._probe_openai_compat(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_sec=timeout_sec,
        )

    def test_provider_connection(
        self,
        provider_id: str,
        cred: ProviderCredential,
    ) -> tuple[bool, str]:
        """测试指定厂商卡片凭据的连通性与鉴权（兼容 Ollama 与多种 OpenAI 协议路径）。"""
        preset = get_llm_preset(provider_id)
        is_known = preset.id == provider_id
        if is_known and preset.engine_type == PolishEngine.OFFLINE_RULES.value:
            return (True, "离线规则引擎无需联网，随时可用")
        if is_known and preset.engine_type == PolishEngine.LOCAL_OLLAMA.value:
            return self._probe_ollama_connection(
                base_url=cred.base_url or preset.base_url or self.config.ollama.base_url,
                model=cred.model or preset.default_model or self.config.ollama.model,
                timeout_sec=float(cred.timeout_sec or self.config.ollama.timeout_sec or 5.0),
            )

        api_key = (cred.api_key or "").strip()
        if not api_key:
            return (False, "未填写 API Key")

        base_url = (
            cred.base_url
            or (preset.base_url if is_known else "")
            or self.config.api.base_url
        ).strip()
        model = (
            cred.model
            or (preset.default_model if is_known else "")
            or self.config.api.model
            or "deepseek-flash"
        ).strip()
        timeout_sec = float(cred.timeout_sec or self.config.api.timeout_sec or 10.0)
        return self._probe_openai_compat(
            base_url=base_url,
            api_key=api_key,
            model=model,
            timeout_sec=timeout_sec,
        )

    def _probe_openai_compat(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_sec: float,
    ) -> tuple[bool, str]:
        url = _resolve_chat_completions_url(base_url)
        resolved_model = (model or "").strip() or "deepseek-flash"
        timeout = min(max(float(timeout_sec), 1.0), 8.0)

        payload = {
            "model": resolved_model,
            "messages": [{"role": "user", "content": "hi"}],
            "max_tokens": 1,
            "temperature": 0,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        try:
            with self._make_client(timeout=timeout, url=url) as client:
                resp = client.post(url, json=payload, headers=headers)
                if resp.status_code in (401, 403):
                    return (False, f"API Key 无效或无权限（HTTP {resp.status_code}）")
                resp.raise_for_status()
                data = resp.json()
        except httpx.TimeoutException:
            return (False, "API 连接超时，请检查网络或 Base URL")
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else "未知"
            return (False, f"API 连接失败（HTTP {code}）")
        except Exception as exc:
            return (False, f"API 连接失败：{exc}")

        if isinstance(data, dict) and (data.get("choices") or data.get("id")):
            return (True, f"API 连接成功（模型：{resolved_model}）")
        return (False, "API 返回格式异常，请检查 Base URL 是否兼容 OpenAI 协议")

    def warmup_ollama(self) -> bool:
        """以与真实推理完全一致的 num_ctx 与紧凑系统前缀预热本地 Ollama 模型与 KV 缓存。"""
        base = _normalize_ollama_base(self.config.ollama.base_url)
        chat_url = f"{base}/api/chat"
        model = (self.config.ollama.model or "").strip() or "qwen2.5:3b"
        timeout = max(float(self.config.ollama.timeout_sec), 30.0)
        num_ctx = max(512, int(getattr(self.config, "ollama_num_ctx", 1024) or 1024))
        warmup_messages = build_messages(
            raw_text="测试",
            style=self.config.polish_style,
            hotword_hint=self.dictionary.prompt_hint(),
            target_window="",
            compact=True,
        )
        payload = {
            "model": model,
            "messages": warmup_messages,
            "stream": False,
            "keep_alive": self.config.ollama.keep_alive,
            "options": {"num_predict": 1, "temperature": 0.0, "num_ctx": num_ctx},
        }
        try:
            with self._make_client(timeout=timeout, url=chat_url) as client:
                resp = client.post(chat_url, json=payload)
                return resp.status_code == 200
        except Exception:
            return False

    def _make_client(self, timeout: float, url: str = "") -> httpx.Client:
        kwargs: dict[str, Any] = {
            "timeout": timeout,
            "trust_env": not _is_loopback_url(url),
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def _call_ollama_chat(self, messages: list[dict[str, str]]) -> str:
        base = _normalize_ollama_base(self.config.ollama.base_url)
        chat_url = f"{base}/api/chat"
        timeout = max(float(self.config.ollama.timeout_sec), 1.0)
        num_ctx = max(512, int(getattr(self.config, "ollama_num_ctx", 1024) or 1024))
        payload = {
            "model": self.config.ollama.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self.config.ollama.keep_alive,
            "options": {
                "temperature": 0.1,
                "num_predict": 512,
                "num_ctx": num_ctx,
            },
        }
        with self._make_client(timeout=timeout, url=chat_url) as client:
            resp = client.post(chat_url, json=payload)
            resp.raise_for_status()
            data = resp.json()

        if isinstance(data, dict):
            msg = data.get("message")
            if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                return msg["content"]
            choices = data.get("choices")
            if isinstance(choices, list) and choices:
                c0 = choices[0]
                if isinstance(c0, dict):
                    cmsg = c0.get("message")
                    if isinstance(cmsg, dict) and isinstance(cmsg.get("content"), str):
                        return cmsg["content"]
        raise ValueError("Ollama 响应缺少 message.content")

    def _call_openai_compatible_chat(
        self,
        messages: list[dict[str, str]],
        api_key: str,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: Optional[float] = None,
    ) -> str:
        resolved_url, resolved_key, resolved_model, resolved_timeout = (
            self._resolve_active_api_credential()
        )
        url = _resolve_chat_completions_url(base_url or resolved_url)
        final_key = (api_key or resolved_key).strip()
        final_model = (model or resolved_model).strip() or "deepseek-flash"
        timeout = max(
            float(timeout_sec if timeout_sec is not None else resolved_timeout),
            1.0,
        )
        payload = {
            "model": final_model,
            "messages": messages,
            "temperature": 0.1,
            "max_tokens": 1024,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {final_key}",
            "Content-Type": "application/json",
        }
        with self._make_client(timeout=timeout, url=url) as client:
            resp = client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        if isinstance(data, dict):
            choices = data.get("choices")
            if isinstance(choices, list) and choices:
                c0 = choices[0]
                if isinstance(c0, dict):
                    msg = c0.get("message")
                    if isinstance(msg, dict) and isinstance(msg.get("content"), str):
                        return msg["content"]
        raise ValueError("API 响应缺少 choices[0].message.content")

    _call_openai_compat_chat = _call_openai_compatible_chat

    def _fallback_or_raise(
        self,
        raw_text: str,
        cleaned_text: str,
        engine: str,
        style: str,
        t0: float,
        reason: str,
    ) -> PolishResult:
        if self.config.fallback_to_rules:
            return PolishResult(
                raw_text=raw_text,
                cleaned_text=cleaned_text,
                final_text=cleaned_text,
                engine_used=engine,
                style_used=style,
                elapsed_ms=int((time.perf_counter() - t0) * 1000),
                fallback_used=True,
                fallback_reason=reason,
            )
        raise RuntimeError(reason)
