"""低延迟麦克风录音与音量监测模块（基于 sounddevice）。"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Callable, Optional

import numpy as np
from scipy.signal import resample_poly
import sounddevice as sd

logger = logging.getLogger(__name__)

# 音量回调节流间隔（约 30Hz，足够流畅驱动悬浮胶囊波形且不拖慢 UI）
_LEVEL_THROTTLE_SEC = 0.033
_NOISE_FLOOR_RMS = 0.002
_FULL_SCALE_RMS = 0.12


def list_input_devices() -> list[str]:
    """枚举当前系统可用麦克风输入设备名称（去重、保持稳定顺序），异常时安全返回空列表。"""
    try:
        devices = sd.query_devices()
    except Exception:
        logger.exception("枚举音频输入设备失败")
        return []

    result: list[str] = []
    seen: set[str] = set()
    for dev in devices:
        try:
            max_in = int(dev.get("max_input_channels", 0))
            name = str(dev.get("name", "")).strip()
        except Exception:
            continue
        if max_in > 0 and name and name not in seen:
            seen.add(name)
            result.append(name)
    return result


def _resolve_input_device(device_name: str) -> Optional[int]:
    """将设备名称解析为 sounddevice 输入设备索引；空字符串或未找到时返回 None（系统默认）。"""
    target = (device_name or "").strip()
    if not target:
        return None
    try:
        devices = sd.query_devices()
        default_hostapi = getattr(sd.default, "hostapi", -1)
    except Exception:
        return None

    exact_matches: list[tuple[int, int]] = []
    partial_matches: list[tuple[int, int]] = []
    target_lower = target.lower()

    for idx, dev in enumerate(devices):
        try:
            if int(dev.get("max_input_channels", 0)) <= 0:
                continue
            name = str(dev.get("name", "")).strip()
            hostapi = int(dev.get("hostapi", -1))
        except Exception:
            continue
        priority = 0 if hostapi == default_hostapi else 1
        if name == target:
            exact_matches.append((priority, idx))
        elif target_lower in name.lower():
            partial_matches.append((priority, idx))

    if exact_matches:
        exact_matches.sort(key=lambda item: item[0])
        return exact_matches[0][1]
    if partial_matches:
        partial_matches.sort(key=lambda item: item[0])
        return partial_matches[0][1]

    logger.warning("未找到指定麦克风设备 %r，回退至系统默认麦克风", target)
    return None


def _compute_normalized_level(samples: np.ndarray) -> float:
    """将单块 float32 音频 RMS 映射为 0.0~1.0 的视觉平滑音量值。"""
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
    if not math.isfinite(rms) or rms <= _NOISE_FLOOR_RMS:
        return 0.0
    norm = (rms / _FULL_SCALE_RMS) ** 0.65
    return float(min(1.0, max(0.0, norm)))


class AudioRecorder:
    """线程安全的 16kHz 单声道实时麦克风录音器。"""

    def __init__(
        self,
        sample_rate: int = 16000,
        device_name: str = "",
        on_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self._device_name = (device_name or "").strip()
        self._on_level = on_level

        self._lock = threading.Lock()
        self._stream: Optional[sd.InputStream] = None
        self._chunks: list[np.ndarray] = []
        self._recording: bool = False
        self._actual_sample_rate: int = self.sample_rate
        self._last_level_ts: float = 0.0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._recording

    def set_device(self, device_name: str) -> None:
        """更新录音输入设备名称（下次 start() 生效）。"""
        with self._lock:
            self._device_name = (device_name or "").strip()

    def _emit_level_safe(self, level: float) -> None:
        cb = self._on_level
        if cb is None:
            return
        try:
            cb(float(min(1.0, max(0.0, level))))
        except Exception:
            logger.debug("音量回调执行异常", exc_info=True)

    def _audio_callback(
        self,
        indata: np.ndarray,
        frames: int,
        time_info: object,
        status: sd.CallbackFlags,
    ) -> None:
        if status:
            logger.debug("AudioRecorder 回调状态提示: %s", status)
        if indata is None or frames <= 0:
            return

        mono = np.asarray(indata[:, 0], dtype=np.float32).copy()
        should_emit = False
        now = time.monotonic()

        with self._lock:
            if not self._recording:
                return
            self._chunks.append(mono)
            if self._on_level is not None and (now - self._last_level_ts) >= _LEVEL_THROTTLE_SEC:
                self._last_level_ts = now
                should_emit = True

        if should_emit:
            self._emit_level_safe(_compute_normalized_level(mono))

    def _open_stream(self, device_idx: Optional[int]) -> tuple[sd.InputStream, int]:
        """优先以目标采样率（16kHz）打开流；驱动不支持时自动以设备默认采样率打开。"""
        try:
            stream = sd.InputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="float32",
                blocksize=512,
                device=device_idx,
                callback=self._audio_callback,
            )
            return stream, self.sample_rate
        except sd.PortAudioError:
            dev_info = sd.query_devices(device_idx, kind="input")
            fallback_sr = int(round(float(dev_info.get("default_samplerate", 48000))))
            if fallback_sr <= 0 or fallback_sr == self.sample_rate:
                raise
            logger.warning(
                "麦克风不支持 %dHz，回退使用设备默认采样率 %dHz 并在停止时重采样",
                self.sample_rate,
                fallback_sr,
            )
            blocksize = max(512, int(round(512 * fallback_sr / self.sample_rate)))
            stream = sd.InputStream(
                samplerate=fallback_sr,
                channels=1,
                dtype="float32",
                blocksize=blocksize,
                device=device_idx,
                callback=self._audio_callback,
            )
            return stream, fallback_sr

    def start(self) -> None:
        """启动麦克风录音流。"""
        with self._lock:
            if self._recording:
                return
            device_name = self._device_name

        device_idx = _resolve_input_device(device_name)
        stream, actual_sr = self._open_stream(device_idx)

        with self._lock:
            self._chunks = []
            self._stream = stream
            self._actual_sample_rate = actual_sr
            self._last_level_ts = 0.0
            self._recording = True

        try:
            stream.start()
        except Exception:
            with self._lock:
                self._recording = False
                self._stream = None
                self._chunks = []
            try:
                stream.close()
            except Exception:
                pass
            raise

    def stop(self) -> tuple[np.ndarray, float]:
        """停止录音并返回 (一维 float32 音频数组, 时长秒数)；未录音时返回空数组与 0.0。"""
        with self._lock:
            if not self._recording and self._stream is None:
                return np.zeros(0, dtype=np.float32), 0.0
            self._recording = False
            stream = self._stream
            self._stream = None
            actual_sr = self._actual_sample_rate

        # 必须在锁外停止和关闭 PortAudio 流，避免与 _audio_callback 产生死锁
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                logger.debug("停止音频流时发生异常", exc_info=True)
            try:
                stream.close()
            except Exception:
                logger.debug("关闭音频流时发生异常", exc_info=True)

        with self._lock:
            chunks = self._chunks
            self._chunks = []

        self._emit_level_safe(0.0)

        if not chunks:
            return np.zeros(0, dtype=np.float32), 0.0

        audio = np.concatenate(chunks).astype(np.float32, copy=False)
        if actual_sr != self.sample_rate and audio.size > 0:
            g = math.gcd(self.sample_rate, actual_sr)
            audio = resample_poly(audio, self.sample_rate // g, actual_sr // g).astype(
                np.float32, copy=False
            )

        duration_sec = float(audio.size) / float(self.sample_rate)
        return audio, duration_sec

    def cancel(self) -> None:
        """立即中止录音并丢弃已采集缓冲。"""
        with self._lock:
            self._recording = False
            stream = self._stream
            self._stream = None
            self._chunks = []

        if stream is not None:
            try:
                stream.abort()
            except Exception:
                try:
                    stream.stop()
                except Exception:
                    pass
            try:
                stream.close()
            except Exception:
                pass

        with self._lock:
            self._chunks = []

        self._emit_level_safe(0.0)
