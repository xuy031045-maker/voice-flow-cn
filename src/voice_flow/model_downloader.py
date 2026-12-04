"""开源语音模型（SenseVoiceSmall INT8 + Silero VAD）自动下载、解压与校验脚本。"""

from __future__ import annotations

import argparse
import logging
import os
from pathlib import Path
import sys
import tarfile
from typing import Callable, Optional

import httpx

from .config import (
    MODELS_DIR,
    SENSEVOICE_DIR_NAME,
    SENSEVOICE_MODEL_PATH,
    SENSEVOICE_TOKENS_PATH,
    SILERO_VAD_PATH,
    ensure_data_dirs,
    models_ready,
)

logger = logging.getLogger(__name__)

SILERO_VAD_FILENAME = "silero_vad.onnx"
SENSEVOICE_ARCHIVE_FILENAME = f"{SENSEVOICE_DIR_NAME}.tar.bz2"

SILERO_VAD_URLS: tuple[str, ...] = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
)

SENSEVOICE_ARCHIVE_URLS: tuple[str, ...] = (
    f"https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/{SENSEVOICE_ARCHIVE_FILENAME}",
)

MIN_VAD_BYTES = 100_000
MIN_SENSEVOICE_MODEL_BYTES = 50_000_000
MIN_TOKENS_BYTES = 1_000


def _build_candidate_urls(base_urls: tuple[str, ...]) -> list[str]:
    """根据可选环境变量 VOICE_FLOW_MIRROR_PREFIX 组装下载地址列表。"""
    mirror_prefix = os.environ.get("VOICE_FLOW_MIRROR_PREFIX", "").strip()
    urls: list[str] = []
    if mirror_prefix:
        prefix = mirror_prefix.rstrip("/") + "/"
        for url in base_urls:
            urls.append(f"{prefix}{url}")
    urls.extend(base_urls)
    return urls


def _file_valid(path: Path, min_bytes: int) -> bool:
    try:
        return path.is_file() and path.stat().st_size >= min_bytes
    except OSError:
        return False


def verify_models() -> tuple[bool, list[str]]:
    """校验全部本地开源模型是否存在且文件大小正常。"""
    ready, missing = models_ready()
    issues = list(missing)
    if SILERO_VAD_PATH.exists() and not _file_valid(SILERO_VAD_PATH, MIN_VAD_BYTES):
        issues.append(f"文件疑似损坏或未下完: {SILERO_VAD_PATH}")
    if SENSEVOICE_MODEL_PATH.exists() and not _file_valid(
        SENSEVOICE_MODEL_PATH, MIN_SENSEVOICE_MODEL_BYTES
    ):
        issues.append(f"文件疑似损坏或未下完: {SENSEVOICE_MODEL_PATH}")
    if SENSEVOICE_TOKENS_PATH.exists() and not _file_valid(
        SENSEVOICE_TOKENS_PATH, MIN_TOKENS_BYTES
    ):
        issues.append(f"文件疑似损坏或未下完: {SENSEVOICE_TOKENS_PATH}")
    return (ready and len(issues) == 0, issues)


def _report(
    progress_cb: Optional[Callable[[str, float], None]],
    message: str,
    progress: float,
) -> None:
    if progress_cb is None:
        return
    try:
        clamped = float(min(1.0, max(0.0, progress)))
        progress_cb(message, clamped)
    except Exception:
        logger.debug("模型下载进度回调异常", exc_info=True)


def _download_file(
    urls: list[str],
    dest: Path,
    min_bytes: int,
    label: str,
    progress_cb: Optional[Callable[[str, float], None]],
    start_ratio: float,
    end_ratio: float,
) -> None:
    """流式下载单个文件到临时 .part，校验后原子替换目标文件。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part_path = dest.with_name(dest.name + ".part")
    last_err: Optional[Exception] = None

    timeout = httpx.Timeout(connect=20.0, read=60.0, write=30.0, pool=30.0)
    headers = {"User-Agent": "voice-flow-cn/0.1.0"}

    for url in urls:
        logger.info("开始下载 %s: %s", label, url)
        _report(progress_cb, f"正在连接并下载 {label}...", start_ratio)
        try:
            with httpx.Client(
                follow_redirects=True, timeout=timeout, headers=headers
            ) as client:
                with client.stream("GET", url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("Content-Length", "0") or 0)
                    downloaded = 0
                    last_reported = -1.0

                    with part_path.open("wb") as f:
                        for chunk in resp.iter_bytes(chunk_size=256 * 1024):
                            if not chunk:
                                continue
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total > 0:
                                frac = min(1.0, downloaded / total)
                                ratio = start_ratio + (end_ratio - start_ratio) * frac
                                if ratio - last_reported >= 0.01 or frac >= 1.0:
                                    last_reported = ratio
                                    mb_done = downloaded / (1024 * 1024)
                                    mb_total = total / (1024 * 1024)
                                    _report(
                                        progress_cb,
                                        f"正在下载 {label} ({mb_done:.1f} / {mb_total:.1f} MB)",
                                        ratio,
                                    )
                            else:
                                mb_done = downloaded / (1024 * 1024)
                                _report(
                                    progress_cb,
                                    f"正在下载 {label} ({mb_done:.1f} MB)...",
                                    (start_ratio + end_ratio) * 0.5,
                                )

            if not _file_valid(part_path, min_bytes):
                size = part_path.stat().st_size if part_path.exists() else 0
                raise RuntimeError(
                    f"{label} 下载不完整（仅 {size} 字节，预期 >= {min_bytes} 字节）"
                )

            part_path.replace(dest)
            _report(progress_cb, f"{label} 下载完成", end_ratio)
            return
        except Exception as exc:
            last_err = exc
            logger.warning("从 %s 下载 %s 失败: %s", url, label, exc)
            try:
                if part_path.exists():
                    part_path.unlink()
            except OSError:
                pass

    raise RuntimeError(f"下载 {label} 失败: {last_err}")


def _safe_extract_tar_bz2(archive_path: Path, target_dir: Path) -> None:
    """安全解压 tar.bz2 压缩包并防范路径穿越。"""
    base_dir = target_dir.resolve()
    with tarfile.open(archive_path, mode="r:bz2") as tar:
        members = tar.getmembers()
        for member in members:
            member_dest = (base_dir / member.name).resolve()
            try:
                member_dest.relative_to(base_dir)
            except ValueError as exc:
                raise RuntimeError(f"压缩包包含非法越界路径: {member.name}") from exc
            if member.issym() or member.islnk():
                raise RuntimeError(f"压缩包包含不安全链接条目: {member.name}")

        extract_kwargs: dict[str, object] = {}
        if sys.version_info >= (3, 12):
            extract_kwargs["filter"] = "data"
        tar.extractall(path=base_dir, members=members, **extract_kwargs)


def download_models(
    progress_cb: Optional[Callable[[str, float], None]] = None,
    force: bool = False,
) -> bool:
    """按需下载并校验 Silero VAD 与 SenseVoiceSmall INT8 开源中文模型。

    参数:
        progress_cb: 可选进度回调 (stage_message: str, progress: float in [0.0, 1.0])。
        force: 为 True 时强制重新下载并覆盖本地模型。

    返回:
        True 表示全部模型已就绪且校验通过；False 表示下载或校验失败。
    """
    ensure_data_dirs()

    if not force:
        ok, _ = verify_models()
        if ok:
            _report(progress_cb, "本地语音模型已就绪", 1.0)
            return True

    try:
        # 1. 下载 Silero VAD
        if force or not _file_valid(SILERO_VAD_PATH, MIN_VAD_BYTES):
            _download_file(
                urls=_build_candidate_urls(SILERO_VAD_URLS),
                dest=SILERO_VAD_PATH,
                min_bytes=MIN_VAD_BYTES,
                label="Silero VAD 模型",
                progress_cb=progress_cb,
                start_ratio=0.0,
                end_ratio=0.10,
            )
        else:
            _report(progress_cb, "Silero VAD 模型已存在，跳过下载", 0.10)

        # 2. 下载并解压 SenseVoiceSmall INT8
        need_sv = force or not (
            _file_valid(SENSEVOICE_MODEL_PATH, MIN_SENSEVOICE_MODEL_BYTES)
            and _file_valid(SENSEVOICE_TOKENS_PATH, MIN_TOKENS_BYTES)
        )
        if need_sv:
            archive_path = MODELS_DIR / SENSEVOICE_ARCHIVE_FILENAME
            _download_file(
                urls=_build_candidate_urls(SENSEVOICE_ARCHIVE_URLS),
                dest=archive_path,
                min_bytes=MIN_SENSEVOICE_MODEL_BYTES,
                label="SenseVoiceSmall INT8 模型包",
                progress_cb=progress_cb,
                start_ratio=0.10,
                end_ratio=0.88,
            )

            _report(progress_cb, "正在解压 SenseVoiceSmall INT8 模型包...", 0.90)
            _safe_extract_tar_bz2(archive_path, MODELS_DIR)

            ok_after_extract, issues = verify_models()
            if not ok_after_extract:
                raise RuntimeError(f"模型解压后校验失败: {issues}")

            # 校验通过后清理已下载压缩包节省空间
            try:
                archive_path.unlink(missing_ok=True)
            except OSError:
                pass
            _report(progress_cb, "SenseVoiceSmall INT8 模型解压与校验完成", 0.98)

        ok, issues = verify_models()
        if ok:
            _report(progress_cb, "全部本地语音模型已就绪", 1.0)
            return True

        logger.error("本地语音模型校验未通过: %s", issues)
        _report(progress_cb, f"模型校验失败: {', '.join(issues)}", 1.0)
        return False
    except Exception as exc:
        logger.exception("下载或校验本地语音模型失败")
        _report(progress_cb, f"下载失败: {exc}", 0.0)
        return False


def _cli() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
    )
    parser = argparse.ArgumentParser(
        description="下载并校验 voice-flow-cn 所需的本地开源中文 ASR 与 VAD 模型"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="忽略本地缓存，强制重新下载模型",
    )
    args = parser.parse_args()

    def _print_progress(msg: str, ratio: float) -> None:
        pct = int(round(ratio * 100))
        print(f"[{pct:3d}%] {msg}", flush=True)

    ok = download_models(progress_cb=_print_progress, force=args.force)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(_cli())
