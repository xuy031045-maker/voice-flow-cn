"""热词词典、确定性替换与拼音同音纠错引擎。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Optional

from pypinyin import Style, lazy_pinyin

from .config import HOTWORDS_PATH

_HANZI_RUN_RE = re.compile(r"[\u4e00-\u9fff]+")
_PURE_HANZI_2PLUS_RE = re.compile(r"^[\u4e00-\u9fff]{2,}$")
_ASCII_TERM_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]*[A-Za-z0-9]$|^[A-Za-z0-9]+$")

DEFAULT_HOTWORDS: list[str] = [
    "DeepSeek",
    "Claude",
    "Gemini",
    "GPT",
    "Prompt",
    "API",
    "JSON",
    "Python",
    "GitHub",
    "Docker",
    "Ollama",
    "Cursor",
    "FastAPI",
    "React",
    "TypeScript",
    "SQL",
    "Markdown",
    "Agent",
    "Skill",
    "MCP",
    "Wispr Flow",
    "PySide6",
    "Windows",
]

DEFAULT_EXACT_REPLACEMENTS: dict[str, str] = {
    "地普西克": "DeepSeek",
    "迪普西克": "DeepSeek",
    "派森": "Python",
    "杰森": "JSON",
    "吉特哈布": "GitHub",
    "欧拉马": "Ollama",
    "维斯普": "Wispr Flow",
    "扛架": "Ctrl 加",
    "悠悠远程": "UU 远程",
}

DEFAULT_PINYIN_REPLACEMENTS: dict[str, str] = {
    "迪普西克": "DeepSeek",
    "吉特哈布": "GitHub",
    "欧拉马": "Ollama",
    "维斯普": "Wispr Flow",
}


class HotwordDictionary:
    """管理中文开发与 AI 提需求场景热词、精确纠错与拼音同音纠错。"""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path: Path = Path(path) if path is not None else HOTWORDS_PATH
        self._hotwords: list[str] = []
        self._exact_replacements: dict[str, str] = {}
        self._pinyin_replacements: dict[str, str] = {}
        self._exact_pattern: Optional[re.Pattern[str]] = None
        self._exact_lookup: dict[str, str] = {}
        self._pinyin_index: dict[int, dict[tuple[str, ...], str]] = {}
        self._pinyin_lengths: list[int] = []
        self._case_pattern: Optional[re.Pattern[str]] = None
        self._case_lookup: dict[str, str] = {}
        self.load()

    def load(self) -> dict[str, Any]:
        """加载热词词典；文件不存在时自动生成默认词典。"""
        if not self.path.exists():
            self._set_raw_entries(
                DEFAULT_HOTWORDS,
                DEFAULT_EXACT_REPLACEMENTS,
                DEFAULT_PINYIN_REPLACEMENTS,
            )
            self.save()
            return self._snapshot()

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}

        if not isinstance(raw, dict):
            raw = {}

        hotwords = raw.get("hotwords")
        exact = raw.get("exact_replacements")
        pinyin = raw.get("pinyin_replacements")

        if not isinstance(hotwords, list):
            hotwords = list(DEFAULT_HOTWORDS)
        if not isinstance(exact, dict):
            exact = dict(DEFAULT_EXACT_REPLACEMENTS)
        if not isinstance(pinyin, dict):
            pinyin = dict(DEFAULT_PINYIN_REPLACEMENTS)

        self._set_raw_entries(hotwords, exact, pinyin)
        return self._snapshot()

    def save(self) -> None:
        """以 UTF-8 原子写入方式持久化热词词典。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(self._snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.path)

    def get_hotwords(self) -> list[str]:
        return list(self._hotwords)

    def get_exact_replacements(self) -> dict[str, str]:
        return dict(self._exact_replacements)

    def get_pinyin_replacements(self) -> dict[str, str]:
        return dict(self._pinyin_replacements)

    def set_entries(
        self,
        hotwords: list[str],
        exact_replacements: dict[str, str],
        pinyin_replacements: Optional[dict[str, str]] = None,
    ) -> None:
        """更新词典条目并持久化到磁盘。"""
        next_pinyin = (
            self._pinyin_replacements
            if pinyin_replacements is None
            else pinyin_replacements
        )
        self._set_raw_entries(hotwords, exact_replacements, next_pinyin)
        self.save()

    def add_exact_replacement(self, wrong: str, right: str) -> bool:
        """新增或更新单条精确替换规则并持久化到磁盘，即时重建索引。"""
        w = (wrong or "").strip()
        r = (right or "").strip()
        if not w or not r:
            return False
        next_exact = dict(self._exact_replacements)
        next_exact[w] = r
        self._set_raw_entries(self._hotwords, next_exact, self._pinyin_replacements)
        self.save()
        return True

    def add_hotword(self, word: str) -> bool:
        """新增热词条目并持久化到磁盘，即时生效。"""
        w = (word or "").strip()
        if not w:
            return False
        next_hotwords = list(self._hotwords)
        if w not in next_hotwords:
            next_hotwords.append(w)
            self._set_raw_entries(
                next_hotwords,
                self._exact_replacements,
                self._pinyin_replacements,
            )
            self.save()
        return True

    def apply(self, text: str) -> str:
        """依次执行精确替换、拼音同音替换与英文技术词大小写规范化。"""
        if not text:
            return ""

        result = self._apply_exact_replacements(text)
        result = self._apply_pinyin_replacements(result)
        result = self._apply_case_normalization(result)
        return result

    def prompt_hint(self) -> str:
        """拼接紧凑的热词提示，供 LLM Prompt 参考。"""
        if not self._hotwords:
            return ""
        joined = ", ".join(self._hotwords)
        return f"常用专有名词与技术热词（请保持准确拼写）：{joined}"

    def _snapshot(self) -> dict[str, Any]:
        return {
            "hotwords": list(self._hotwords),
            "exact_replacements": dict(self._exact_replacements),
            "pinyin_replacements": dict(self._pinyin_replacements),
        }

    def _set_raw_entries(
        self,
        hotwords: list[Any],
        exact_replacements: dict[Any, Any],
        pinyin_replacements: dict[Any, Any],
    ) -> None:
        cleaned_hotwords: list[str] = []
        seen_hw: set[str] = set()
        for item in hotwords:
            val = str(item).strip()
            if val and val not in seen_hw:
                cleaned_hotwords.append(val)
                seen_hw.add(val)

        cleaned_exact: dict[str, str] = {}
        for k, v in exact_replacements.items():
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                cleaned_exact[ks] = vs

        cleaned_pinyin: dict[str, str] = {}
        for k, v in pinyin_replacements.items():
            ks = str(k).strip()
            vs = str(v).strip()
            if ks and vs:
                cleaned_pinyin[ks] = vs

        self._hotwords = cleaned_hotwords
        self._exact_replacements = cleaned_exact
        self._pinyin_replacements = cleaned_pinyin
        self._rebuild_indexes()

    def _rebuild_indexes(self) -> None:
        # 1. 精确替换索引（按长度降序，单遍正则避免链式误替换）
        self._exact_lookup = {}
        parts: list[str] = []
        for key in sorted(self._exact_replacements.keys(), key=len, reverse=True):
            val = self._exact_replacements[key]
            if _ASCII_TERM_RE.match(key):
                parts.append(
                    rf"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]\.){re.escape(key)}(?![A-Za-z0-9_])(?![.][A-Za-z0-9_])"
                )
                self._exact_lookup[key.lower()] = val
            else:
                parts.append(re.escape(key))
                self._exact_lookup[key] = val
        self._exact_pattern = (
            re.compile("|".join(parts), re.IGNORECASE) if parts else None
        )

        # 2. 拼音同音索引（仅收录 >= 2 个纯汉字词，按字长分桶降序匹配）
        pinyin_index: dict[int, dict[tuple[str, ...], str]] = {}
        for key, val in self._pinyin_replacements.items():
            if not _PURE_HANZI_2PLUS_RE.match(key):
                continue
            py_seq = tuple(
                p.lower() for p in lazy_pinyin(key, style=Style.NORMAL, errors="ignore")
            )
            if len(py_seq) != len(key) or len(py_seq) < 2:
                continue
            bucket = pinyin_index.setdefault(len(py_seq), {})
            bucket.setdefault(py_seq, val)

        self._pinyin_index = pinyin_index
        self._pinyin_lengths = sorted(pinyin_index.keys(), reverse=True)

        # 3. 英文技术词大小写规范化（按词长降序单遍匹配，严格边界防破坏子串/路径/文件名）
        case_parts: list[str] = []
        case_lookup: dict[str, str] = {}
        for hw in sorted(self._hotwords, key=len, reverse=True):
            if not re.search(r"[A-Za-z]", hw):
                continue
            # 仅针对包含 ASCII 字母与数字/空格/连字符的术语
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .\-]*", hw):
                continue
            if hw.isdigit():
                continue
            # 允许在中文前后直接匹配，但不匹配英文/数字/下划线内部子串、文件扩展名或域名段
            case_parts.append(
                rf"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_]\.)"
                rf"{re.escape(hw)}"
                rf"(?![A-Za-z0-9_])(?![.][A-Za-z0-9_])"
            )
            case_lookup.setdefault(hw.lower(), hw)
        self._case_pattern = (
            re.compile("|".join(case_parts), re.IGNORECASE) if case_parts else None
        )
        self._case_lookup = case_lookup

    def _apply_exact_replacements(self, text: str) -> str:
        if self._exact_pattern is None:
            return text

        def _replace(match: re.Match[str]) -> str:
            token = match.group(0)
            if token in self._exact_lookup:
                return self._exact_lookup[token]
            return self._exact_lookup.get(token.lower(), token)

        return self._exact_pattern.sub(_replace, text)

    def _apply_pinyin_replacements(self, text: str) -> str:
        if not self._pinyin_lengths:
            return text

        def _replace_hanzi_run(match: re.Match[str]) -> str:
            run = match.group(0)
            if len(run) < 2:
                return run
            run_py = [
                p.lower() for p in lazy_pinyin(run, style=Style.NORMAL, errors="ignore")
            ]
            if len(run_py) != len(run):
                return run

            out: list[str] = []
            idx = 0
            n = len(run)
            while idx < n:
                matched = False
                for length in self._pinyin_lengths:
                    if idx + length > n:
                        continue
                    key_py = tuple(run_py[idx : idx + length])
                    replacement = self._pinyin_index[length].get(key_py)
                    if replacement is not None:
                        out.append(replacement)
                        idx += length
                        matched = True
                        break
                if not matched:
                    out.append(run[idx])
                    idx += 1
            return "".join(out)

        return _HANZI_RUN_RE.sub(_replace_hanzi_run, text)

    def _apply_case_normalization(self, text: str) -> str:
        if self._case_pattern is None:
            return text
        return self._case_pattern.sub(
            lambda m: self._case_lookup.get(m.group(0).lower(), m.group(0)),
            text,
        )
