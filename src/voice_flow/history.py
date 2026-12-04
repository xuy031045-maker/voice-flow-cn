"""本地 UTF-8 JSONL 语音输入历史记录存储。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from .config import HISTORY_PATH
from .types import TranscriptRecord


class HistoryStore:
    """管理本地语音转写与排版历史（JSONL 格式，支持容量截断与损坏行容错）。"""

    def __init__(self, path: Optional[Path] = None, max_items: int = 300) -> None:
        self.path: Path = Path(path) if path is not None else HISTORY_PATH
        self.max_items: int = max(1, int(max_items))

    def append(self, record: TranscriptRecord) -> None:
        """追加一条历史记录；若超过 max_items 则截断保留最新记录。"""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record.to_dict(), ensure_ascii=False)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

        self._trim_if_needed()

    def list_recent(self, limit: int = 50) -> list[TranscriptRecord]:
        """按最新在前返回最近 limit 条有效记录，自动跳过损坏行。"""
        if limit <= 0 or not self.path.exists():
            return []

        records: list[TranscriptRecord] = []
        with self.path.open("r", encoding="utf-8") as fh:
            for raw_line in fh:
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    data = json.loads(stripped)
                except Exception:
                    continue
                if not isinstance(data, dict):
                    continue
                try:
                    records.append(TranscriptRecord.from_dict(data))
                except Exception:
                    continue

        records.reverse()
        return records[:limit]

    def clear(self) -> None:
        """清空历史记录文件。"""
        if self.path.exists():
            self.path.write_text("", encoding="utf-8")

    def _trim_if_needed(self) -> None:
        lines = [
            ln.strip()
            for ln in self.path.read_text(encoding="utf-8").splitlines()
            if ln.strip()
        ]
        if len(lines) <= self.max_items:
            return

        kept = lines[-self.max_items :]
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text("\n".join(kept) + "\n", encoding="utf-8")
        tmp_path.replace(self.path)
