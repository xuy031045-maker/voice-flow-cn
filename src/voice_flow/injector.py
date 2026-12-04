"""Windows 无损剪贴板粘贴注入与前景窗口识别模块。"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import sys
import time
from typing import Optional

logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002

VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_V = 0x56

_MODIFIER_VKS: tuple[int, ...] = (
    VK_CONTROL,
    VK_LCONTROL,
    VK_RCONTROL,
    VK_LWIN,
    VK_RWIN,
    VK_MENU,
    VK_LMENU,
    VK_RMENU,
    VK_SHIFT,
    VK_LSHIFT,
    VK_RSHIFT,
)

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", _MOUSEINPUT),
        ("ki", _KEYBDINPUT),
        ("hi", _HARDWAREINPUT),
    ]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("_u",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_u", _INPUT_UNION),
    ]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int

    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.OpenClipboard.argtypes = [wintypes.HWND]
    _user32.OpenClipboard.restype = wintypes.BOOL

    _user32.CloseClipboard.argtypes = []
    _user32.CloseClipboard.restype = wintypes.BOOL

    _user32.EmptyClipboard.argtypes = []
    _user32.EmptyClipboard.restype = wintypes.BOOL

    _user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    _user32.IsClipboardFormatAvailable.restype = wintypes.BOOL

    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = wintypes.HANDLE

    _user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    _user32.SetClipboardData.restype = wintypes.HANDLE

    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short

    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT

    _user32.SendInput.argtypes = [
        wintypes.UINT,
        ctypes.POINTER(_INPUT),
        ctypes.c_int,
    ]
    _user32.SendInput.restype = wintypes.UINT

    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = wintypes.HGLOBAL

    _kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalLock.restype = ctypes.c_void_p

    _kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL

    _kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    _kernel32.GlobalFree.restype = wintypes.HGLOBAL
else:  # pragma: no cover
    _user32 = None
    _kernel32 = None


def get_foreground_window_title() -> str:
    """获取当前 Windows 前景窗口标题；获取失败或无标题时返回空字符串。"""
    if sys.platform != "win32" or _user32 is None:
        return ""
    try:
        hwnd = _user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = int(_user32.GetWindowTextLengthW(hwnd))
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        copied = int(_user32.GetWindowTextW(hwnd, buf, length + 1))
        return buf.value[:copied] if copied > 0 else ""
    except Exception:
        logger.debug("获取前景窗口标题失败", exc_info=True)
        return ""


def _open_clipboard_with_retry(
    max_retries: int = 10, retry_delay_sec: float = 0.015
) -> bool:
    """带短重试打开系统剪贴板，应对剪贴板历史工具或浏览器短暂占用。"""
    if sys.platform != "win32" or _user32 is None:
        return False
    for attempt in range(max_retries):
        if _user32.OpenClipboard(None):
            return True
        if attempt + 1 < max_retries:
            time.sleep(retry_delay_sec)
    return False


def get_clipboard_text() -> Optional[str]:
    """读取系统剪贴板 UTF-16 文本；若剪贴板为空、非文本或占用超时则返回 None。"""
    if sys.platform != "win32" or _user32 is None or _kernel32 is None:
        return None
    if not _open_clipboard_with_retry():
        logger.warning("读取剪贴板失败：OpenClipboard 重试后仍被占用")
        return None

    try:
        if not _user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = _user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        ptr = _kernel32.GlobalLock(handle)
        if not ptr:
            return None
        try:
            return ctypes.wstring_at(ptr)
        finally:
            _kernel32.GlobalUnlock(handle)
    except Exception:
        logger.exception("读取剪贴板文本异常")
        return None
    finally:
        _user32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """将文本以 CF_UNICODETEXT (UTF-16LE) 安全写入系统剪贴板。"""
    if sys.platform != "win32" or _user32 is None or _kernel32 is None:
        return False
    if text is None:
        return False
    if not _open_clipboard_with_retry():
        logger.warning("写入剪贴板失败：OpenClipboard 重试后仍被占用")
        return False

    h_mem: Optional[int] = None
    ownership_transferred = False
    try:
        if not _user32.EmptyClipboard():
            return False

        raw_bytes = (str(text) + "\0").encode("utf-16-le")
        byte_len = len(raw_bytes)
        h_mem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, byte_len)
        if not h_mem:
            return False

        ptr = _kernel32.GlobalLock(h_mem)
        if not ptr:
            return False
        try:
            ctypes.memmove(ptr, raw_bytes, byte_len)
        finally:
            _kernel32.GlobalUnlock(h_mem)

        if not _user32.SetClipboardData(CF_UNICODETEXT, h_mem):
            return False

        # SetClipboardData 成功后内存所有权移交系统，切勿 GlobalFree
        ownership_transferred = True
        return True
    except Exception:
        logger.exception("写入剪贴板文本异常")
        return False
    finally:
        if h_mem and not ownership_transferred:
            _kernel32.GlobalFree(h_mem)
        _user32.CloseClipboard()


def wait_modifiers_released(timeout_ms: int = 450) -> None:
    """轮询 GetAsyncKeyState 等待 Ctrl / Win / Alt / Shift 物理松开。"""
    if sys.platform != "win32" or _user32 is None:
        return
    deadline = time.monotonic() + max(0, int(timeout_ms)) / 1000.0
    while True:
        any_down = any(
            (_user32.GetAsyncKeyState(vk) & 0x8000) != 0 for vk in _MODIFIER_VKS
        )
        if not any_down or time.monotonic() >= deadline:
            return
        time.sleep(0.01)


def _make_key_input(vk: int, key_up: bool = False) -> _INPUT:
    assert _user32 is not None
    inp = _INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki.wVk = vk
    inp.ki.wScan = int(_user32.MapVirtualKeyW(vk, 0))
    inp.ki.dwFlags = KEYEVENTF_KEYUP if key_up else 0
    return inp


def _send_ctrl_v() -> bool:
    """通过 Win32 SendInput 向当前光标焦点窗口发送一次 Ctrl + V 粘贴快捷键。"""
    if sys.platform != "win32" or _user32 is None:
        return False

    down_events = (_INPUT * 2)(
        _make_key_input(VK_CONTROL, key_up=False),
        _make_key_input(VK_V, key_up=False),
    )
    up_events = (_INPUT * 2)(
        _make_key_input(VK_V, key_up=True),
        _make_key_input(VK_CONTROL, key_up=True),
    )

    sent_down = int(_user32.SendInput(2, down_events, ctypes.sizeof(_INPUT)))
    time.sleep(0.015)
    sent_up = int(_user32.SendInput(2, up_events, ctypes.sizeof(_INPUT)))
    return sent_down == 2 and sent_up == 2


def inject_text(
    text: str,
    restore_clipboard: bool = True,
    paste_delay_ms: int = 220,
) -> bool:
    """将识别/润色后的中文文本无损粘贴至当前光标位置。

    流程：
    1. 若开启 restore_clipboard，先备份原剪贴板纯文本；
    2. 将目标文本写入剪贴板；
    3. 等待物理修饰键（尤其是 Win/Ctrl）完全松开，避免与 Ctrl+V 冲突；
    4. 使用 Win32 SendInput 发送 Ctrl+V；
    5. 等待 paste_delay_ms 确保目标软件完成读取；
    6. 若原剪贴板有文本则无损恢复。
    """
    if not text:
        return False

    original_text = get_clipboard_text() if restore_clipboard else None
    if not set_clipboard_text(text):
        return False

    wait_modifiers_released(timeout_ms=450)
    ok = _send_ctrl_v()

    delay_sec = max(0, int(paste_delay_ms)) / 1000.0
    if delay_sec > 0:
        time.sleep(delay_sec)

    if restore_clipboard and original_text is not None:
        try:
            set_clipboard_text(original_text)
        except Exception:
            logger.warning("恢复原剪贴板内容失败", exc_info=True)

    return ok
