"""基于 sherpa-onnx 的本地 SenseVoiceSmall INT8 + Silero VAD 中文语音识别引擎。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import math
from pathlib import Path
import re
import sys
import threading
import time
from typing import Union

import numpy as np
from scipy.io import wavfile
from scipy.signal import resample_poly
import sherpa_onnx

from .config import SENSEVOICE_MODEL_PATH, SENSEVOICE_TOKENS_PATH, SILERO_VAD_PATH
from .types import AsrEngine, AsrResult

logger = logging.getLogger(__name__)

TARGET_SAMPLE_RATE = 16000
DIRECT_MAX_DURATION_SEC = 25.0
FALLBACK_WINDOW_SEC = 24.0
VAD_WINDOW_SIZE = 512
SILENCE_PEAK_THRESHOLD = 1e-4
SILENCE_RMS_THRESHOLD = 1e-4
TRIM_MIN_DURATION_SEC = 0.6
TRIM_FRAME_SEC = 0.02

_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]*\|>")
_MULTI_SPACE_RE = re.compile(r"[ \t]+")
_ASCII_WORD_CHAR_RE = re.compile(r"[A-Za-z0-9]")

if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.GetShortPathNameW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    _kernel32.GetShortPathNameW.restype = wintypes.DWORD
else:  # pragma: no cover
    _kernel32 = None


def strip_sensevoice_tags(text: str) -> str:
    """清理 SenseVoice 输出中的 <|zh|>、<|NEUTRAL|>、<|Speech|>、<|woitn|> 等特殊标签及多余空白。"""
    if not text:
        return ""
    cleaned = _SENSEVOICE_TAG_RE.sub("", str(text))
    cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
    lines = [_MULTI_SPACE_RE.sub(" ", line).strip() for line in cleaned.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def to_native_path(path: Union[Path, str]) -> str:
    """将路径转换为适合底层 C++ 库读取的本地路径。

    在 Windows 上优先通过 GetShortPathNameW 获取 8.3 短路径，避免中文目录
    引发 ONNX/sherpa-onnx C++ 层路径编码问题；若分区未开启 8.3 短路径或路径尚不存在，
    则安全回退为原规范化路径字符串。
    """
    p = Path(path)
    raw = str(p.resolve()) if p.exists() else str(p)

    if sys.platform != "win32" or _kernel32 is None or not p.exists():
        return raw

    try:
        needed = int(_kernel32.GetShortPathNameW(raw, None, 0))
        if needed > 0:
            buf = ctypes.create_unicode_buffer(needed)
            written = int(_kernel32.GetShortPathNameW(raw, buf, needed))
            if 0 < written < needed and buf.value:
                return buf.value
    except Exception:
        logger.debug("GetShortPathNameW 转换失败，回退原路径: %s", raw, exc_info=True)
    return raw


def _resample_to_16k(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    """使用多相滤波重采样至 16kHz float32。"""
    sr = int(sample_rate)
    if sr == TARGET_SAMPLE_RATE or samples.size == 0:
        return np.ascontiguousarray(samples, dtype=np.float32)
    if sr <= 0:
        raise ValueError(f"无效的采样率: {sample_rate}")
    g = math.gcd(TARGET_SAMPLE_RATE, sr)
    resampled = resample_poly(samples, TARGET_SAMPLE_RATE // g, sr // g)
    return np.ascontiguousarray(resampled, dtype=np.float32)


def _normalize_samples(samples: np.ndarray) -> np.ndarray:
    """将任意通道/常见 PCM 类型的数组规整为一维连续 float32（[-1.0, 1.0]）。"""
    arr = np.asarray(samples)
    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)

    if arr.ndim > 1:
        arr = arr.mean(axis=1)

    if np.issubdtype(arr.dtype, np.integer):
        if arr.dtype == np.uint8:
            arr = (arr.astype(np.float32) - 128.0) / 128.0
        else:
            info = np.iinfo(arr.dtype)
            scale = float(max(abs(info.min), abs(info.max)))
            arr = arr.astype(np.float32) / scale
    else:
        arr = arr.astype(np.float32, copy=False)

    arr = np.nan_to_num(arr, nan=0.0, posinf=0.0, neginf=0.0)
    return np.ascontiguousarray(arr, dtype=np.float32)


def trim_silence(
    samples: np.ndarray,
    sample_rate: int = TARGET_SAMPLE_RATE,
    threshold: float = 0.012,
    pad_ms: int = 160,
) -> np.ndarray:
    """裁剪录音首尾静音段，保留前后缓冲避免切掉轻声字头/字尾。

    仅当音频长度 > 0.6s 且存在超过阈值的有效语音帧时执行裁剪；
    全零静音安全返回空数组；短音频或全段低于阈值的极轻语音保守返回原数组。
    """
    if samples is None:
        return np.zeros(0, dtype=np.float32)

    sr = int(sample_rate)
    if sr <= 0:
        raise ValueError(f"无效的采样率: {sample_rate}")

    arr = _normalize_samples(samples)
    if arr.size == 0:
        return arr

    # 全零静音直接返回空数组，避免无意义推理或上传空白音频
    if float(np.max(np.abs(arr))) == 0.0:
        return np.zeros(0, dtype=np.float32)

    # 短音频保守不裁剪，防止误切轻声短词
    duration_sec = float(arr.size) / float(sr)
    if duration_sec <= TRIM_MIN_DURATION_SEC or float(threshold) <= 0.0:
        return arr

    frame_len = max(1, int(round(sr * TRIM_FRAME_SEC)))  # 20ms 帧长
    n_full = arr.size // frame_len
    rms_parts: list[np.ndarray] = []
    if n_full > 0:
        frames = arr[: n_full * frame_len].reshape(n_full, frame_len)
        rms_parts.append(np.sqrt(np.mean(np.square(frames, dtype=np.float64), axis=1)))
    rem = arr.size - n_full * frame_len
    if rem > 0:
        tail = arr[n_full * frame_len :]
        tail_rms = float(np.sqrt(np.mean(np.square(tail, dtype=np.float64))))
        rms_parts.append(np.array([tail_rms], dtype=np.float64))

    frame_rms = np.concatenate(rms_parts) if len(rms_parts) > 1 else rms_parts[0]
    active = np.flatnonzero(frame_rms > float(threshold))
    if active.size == 0:
        # 非全零但全段低于阈值（如极轻声说话）：保守返回原数组，避免把语音裁没
        return arr

    first_frame = int(active[0])
    last_frame = int(active[-1])
    pad_samples = max(0, int(round(sr * max(0, int(pad_ms)) / 1000.0)))

    start_idx = max(0, first_frame * frame_len - pad_samples)
    end_idx = min(arr.size, (last_frame + 1) * frame_len + pad_samples)
    if start_idx == 0 and end_idx == arr.size:
        return arr

    return np.ascontiguousarray(arr[start_idx:end_idx], dtype=np.float32)


def _join_segments(segments: list[str]) -> str:
    """将多段中文/中英混排识别结果自然拼接。"""
    cleaned = [s.strip() for s in segments if s and s.strip()]
    if not cleaned:
        return ""
    merged = cleaned[0]
    for seg in cleaned[1:]:
        if _ASCII_WORD_CHAR_RE.match(merged[-1]) and _ASCII_WORD_CHAR_RE.match(seg[0]):
            merged = f"{merged} {seg}"
        else:
            merged = f"{merged}{seg}"
    return merged


class LocalSenseVoiceASR:
    """本地 SenseVoiceSmall INT8 + Silero VAD 语音识别封装。"""

    def __init__(
        self,
        model_path: Path = SENSEVOICE_MODEL_PATH,
        tokens_path: Path = SENSEVOICE_TOKENS_PATH,
        vad_path: Path = SILERO_VAD_PATH,
        num_threads: int = 4,
    ) -> None:
        self.model_path = Path(model_path)
        self.tokens_path = Path(tokens_path)
        self.vad_path = Path(vad_path)
        self.num_threads = max(1, int(num_threads))

        self._lock = threading.Lock()
        self._recognizer: sherpa_onnx.OfflineRecognizer | None = None

    @property
    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def load(self) -> None:
        """加载本地 SenseVoiceSmall ONNX 模型到内存。"""
        with self._lock:
            if self._recognizer is not None:
                return
            if not self.model_path.exists():
                raise FileNotFoundError(
                    f"未找到 SenseVoice 模型文件: {self.model_path}，请先运行模型下载脚本。"
                )
            if not self.tokens_path.exists():
                raise FileNotFoundError(
                    f"未找到 SenseVoice 词表文件: {self.tokens_path}，请先运行模型下载脚本。"
                )

            native_model = to_native_path(self.model_path)
            native_tokens = to_native_path(self.tokens_path)
            logger.info(
                "正在加载本地 SenseVoice 模型 (threads=%d): %s",
                self.num_threads,
                native_model,
            )
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=native_model,
                tokens=native_tokens,
                language="zh",
                use_itn=True,
                num_threads=self.num_threads,
                provider="cpu",
            )
            logger.info("本地 SenseVoice 模型加载完成")

    def _decode_chunk(self, chunk: np.ndarray) -> str:
        """对单段 <= 25s 的 16kHz float32 音频执行 SenseVoice 解码。"""
        assert self._recognizer is not None
        stream = self._recognizer.create_stream()
        stream.accept_waveform(TARGET_SAMPLE_RATE, chunk)
        self._recognizer.decode_stream(stream)
        return strip_sensevoice_tags(getattr(stream.result, "text", ""))

    def _split_fixed_windows(
        self, samples: np.ndarray, window_sec: float = FALLBACK_WINDOW_SEC
    ) -> list[np.ndarray]:
        """按固定时长切分音频（VAD 不可用或未切出分段时的兜底策略）。"""
        win_len = max(TARGET_SAMPLE_RATE, int(round(window_sec * TARGET_SAMPLE_RATE)))
        return [
            samples[i : i + win_len]
            for i in range(0, samples.size, win_len)
            if samples[i : i + win_len].size > 0
        ]

    def _split_with_vad(self, samples: np.ndarray) -> list[np.ndarray]:
        """使用 Silero VAD 按自然静音段切分长音频，单段不超过 25s。"""
        if not self.vad_path.exists():
            return []

        silero_cfg = sherpa_onnx.SileroVadModelConfig(
            model=to_native_path(self.vad_path),
            threshold=0.45,
            min_silence_duration=0.4,
            min_speech_duration=0.2,
            window_size=VAD_WINDOW_SIZE,
            max_speech_duration=DIRECT_MAX_DURATION_SEC,
        )
        vad_cfg = sherpa_onnx.VadModelConfig(
            silero_vad=silero_cfg,
            sample_rate=TARGET_SAMPLE_RATE,
            num_threads=1,
            provider="cpu",
            debug=False,
        )
        vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=60.0)

        raw_segments: list[np.ndarray] = []
        total = samples.size
        for start in range(0, total, VAD_WINDOW_SIZE):
            frame = samples[start : start + VAD_WINDOW_SIZE]
            if frame.size < VAD_WINDOW_SIZE:
                frame = np.pad(frame, (0, VAD_WINDOW_SIZE - frame.size))
            vad.accept_waveform(frame)
            while not vad.empty():
                seg = np.asarray(vad.front.samples, dtype=np.float32)
                if seg.size > 0:
                    raw_segments.append(seg)
                vad.pop()

        vad.flush()
        while not vad.empty():
            seg = np.asarray(vad.front.samples, dtype=np.float32)
            if seg.size > 0:
                raw_segments.append(seg)
            vad.pop()

        # 二次防线：确保任意分段均不超过 25s
        max_len = int(DIRECT_MAX_DURATION_SEC * TARGET_SAMPLE_RATE)
        bounded: list[np.ndarray] = []
        for seg in raw_segments:
            if seg.size <= max_len:
                bounded.append(seg)
            else:
                bounded.extend(self._split_fixed_windows(seg, FALLBACK_WINDOW_SEC))
        return bounded

    def transcribe(
        self,
        samples: np.ndarray,
        sample_rate: int = TARGET_SAMPLE_RATE,
        trim: bool = False,
    ) -> AsrResult:
        """将内存中的音频波形识别为中文文本。"""
        t0 = time.perf_counter()
        if samples is None:
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=0,
                segments=[],
                engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
            )

        audio = _normalize_samples(samples)
        if audio.size == 0:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            return AsrResult(
                text="",
                duration_sec=0.0,
                elapsed_ms=elapsed_ms,
                segments=[],
                engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
            )

        if int(sample_rate) != TARGET_SAMPLE_RATE:
            audio = _resample_to_16k(audio, int(sample_rate))

        duration_sec = float(audio.size) / float(TARGET_SAMPLE_RATE)

        if trim:
            audio = trim_silence(audio, sample_rate=TARGET_SAMPLE_RATE)
            if audio.size == 0:
                elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
                return AsrResult(
                    text="",
                    duration_sec=round(duration_sec, 3),
                    elapsed_ms=elapsed_ms,
                    segments=[],
                    engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
                )

        # 空音频或纯静音快速返回，避免无意义推理与幻觉输出
        peak = float(np.max(np.abs(audio)))
        rms = float(np.sqrt(np.mean(np.square(audio, dtype=np.float64))))
        if peak < SILENCE_PEAK_THRESHOLD or rms < SILENCE_RMS_THRESHOLD:
            elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
            return AsrResult(
                text="",
                duration_sec=round(duration_sec, 3),
                elapsed_ms=elapsed_ms,
                segments=[],
                engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
            )

        if not self.is_loaded:
            self.load()

        decode_duration_sec = float(audio.size) / float(TARGET_SAMPLE_RATE)

        with self._lock:
            if decode_duration_sec <= DIRECT_MAX_DURATION_SEC:
                text = self._decode_chunk(audio)
                segments = [text] if text else []
                final_text = text
            else:
                chunks: list[np.ndarray] = []
                if self.vad_path.exists():
                    try:
                        chunks = self._split_with_vad(audio)
                    except Exception:
                        logger.warning(
                            "Silero VAD 分段失败，回退至固定 %.0fs 滑窗切分",
                            FALLBACK_WINDOW_SEC,
                            exc_info=True,
                        )
                if not chunks:
                    chunks = self._split_fixed_windows(audio, FALLBACK_WINDOW_SEC)

                segments = []
                for chunk in chunks:
                    if chunk.size == 0:
                        continue
                    seg_peak = float(np.max(np.abs(chunk)))
                    if seg_peak < SILENCE_PEAK_THRESHOLD:
                        continue
                    seg_text = self._decode_chunk(chunk)
                    if seg_text:
                        segments.append(seg_text)
                final_text = _join_segments(segments)

        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return AsrResult(
            text=final_text,
            duration_sec=round(duration_sec, 3),
            elapsed_ms=elapsed_ms,
            segments=segments,
            engine_used=AsrEngine.LOCAL_SENSEVOICE.value,
        )

    def transcribe_wav(self, wav_path: Union[Path, str], trim: bool = False) -> AsrResult:
        """读取单声道或多声道 WAV 文件，必要时重采样到 16kHz 后识别。"""
        path = Path(wav_path)
        if not path.exists():
            raise FileNotFoundError(f"音频文件不存在: {path}")

        sr, data = wavfile.read(str(path))
        audio = _normalize_samples(data)
        if int(sr) != TARGET_SAMPLE_RATE and audio.size > 0:
            audio = _resample_to_16k(audio, int(sr))
        return self.transcribe(audio, sample_rate=TARGET_SAMPLE_RATE, trim=trim)
