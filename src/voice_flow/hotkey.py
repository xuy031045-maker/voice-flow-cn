"""Win32 底层全局热键引擎与纯 Python 状态机。

核心特性：
- 纯状态机 `HotkeyStateMachine` 独立于 Win32 API，便于完整单元测试。
- `GlobalHotkeyManager` 使用 `WH_KEYBOARD_LL` 低级键盘钩子，支持任意组合（含 Win 键）。
- 含 Win 键触发时自动注入无害掩码键（0xE8），彻底抑制 Windows 开始菜单弹出。
- 严格过滤 `LLKHF_INJECTED` 注入按键避免死循环；回调通过独立 FIFO 队列线程异步派发，防止钩子超时失效。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import queue
import sys
import threading
import time
from typing import Callable, Iterable, Optional

from .types import AppState, HotkeyConfig

logger = logging.getLogger(__name__)

# 规范键名集合与显示格式映射
MODIFIER_ORDER: tuple[str, ...] = ("ctrl", "win", "alt", "shift")
MODIFIER_KEYS: frozenset[str] = frozenset(MODIFIER_ORDER)
# 抬起前需要注入无害掩码键（0xE8）的修饰键：Win 防开始菜单、Alt 防应用菜单栏抢焦
MENU_MASK_KEYS: frozenset[str] = frozenset({"win", "alt"})

KEY_DISPLAY_MAP: dict[str, str] = {
    "ctrl": "Ctrl",
    "win": "Win",
    "alt": "Alt",
    "shift": "Shift",
    "space": "Space",
    "capslock": "CapsLock",
    "tab": "Tab",
    "esc": "Esc",
    **{f"f{i}": f"F{i}" for i in range(1, 13)},
    **{chr(c): chr(c).upper() for c in range(ord("a"), ord("z") + 1)},
    **{str(d): str(d) for d in range(10)},
}

CANONICAL_KEYS: frozenset[str] = frozenset(KEY_DISPLAY_MAP.keys())

_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "lcontrol": "ctrl",
    "rcontrol": "ctrl",
    "left ctrl": "ctrl",
    "right ctrl": "ctrl",
    "lwin": "win",
    "rwin": "win",
    "windows": "win",
    "super": "win",
    "meta": "win",
    "cmd": "win",
    "lalt": "alt",
    "ralt": "alt",
    "menu": "alt",
    "lmenu": "alt",
    "rmenu": "alt",
    "lshift": "shift",
    "rshift": "shift",
    "escape": "esc",
    "caps": "capslock",
    "caps_lock": "capslock",
    "capital": "capslock",
    "spacebar": "space",
}

# Win32 虚拟键码 -> 规范键名
VK_TO_CANONICAL: dict[int, str] = {
    0x11: "ctrl",    # VK_CONTROL
    0xA2: "ctrl",    # VK_LCONTROL
    0xA3: "ctrl",    # VK_RCONTROL
    0x5B: "win",     # VK_LWIN
    0x5C: "win",     # VK_RWIN
    0x12: "alt",     # VK_MENU
    0xA4: "alt",     # VK_LMENU
    0xA5: "alt",     # VK_RMENU
    0x10: "shift",   # VK_SHIFT
    0xA0: "shift",   # VK_LSHIFT
    0xA1: "shift",   # VK_RSHIFT
    0x20: "space",   # VK_SPACE
    0x14: "capslock",  # VK_CAPITAL
    0x09: "tab",     # VK_TAB
    0x1B: "esc",     # VK_ESCAPE
    **{0x70 + i - 1: f"f{i}" for i in range(1, 13)},
    **{ord("A") + i: chr(ord("a") + i) for i in range(26)},
    **{ord("0") + i: str(i) for i in range(10)},
}


def normalize_key_name(key: str) -> str:
    """将输入键名归一化为受支持的规范键名；不支持的键返回空字符串。"""
    if not isinstance(key, str):
        return ""
    cleaned = key.strip().lower()
    if not cleaned:
        return ""
    cleaned = _KEY_ALIASES.get(cleaned, cleaned)
    return cleaned if cleaned in CANONICAL_KEYS else ""


def sort_hotkey_keys(keys: Iterable[str]) -> list[str]:
    """去重并按标准修饰键顺序（Ctrl, Win, Alt, Shift, 其他键）排列。"""
    seen: list[str] = []
    for k in keys:
        canon = normalize_key_name(k)
        if canon and canon not in seen:
            seen.append(canon)
    order_index = {k: idx for idx, k in enumerate(MODIFIER_ORDER)}
    modifiers = sorted(
        (k for k in seen if k in MODIFIER_KEYS),
        key=lambda k: order_index[k],
    )
    others = [k for k in seen if k not in MODIFIER_KEYS]
    return modifiers + others


def format_hotkey(keys: list[str]) -> str:
    """将规范键名列表格式化为可读快捷键文本，如 ['ctrl', 'win'] -> 'Ctrl + Win'。"""
    if not keys:
        return ""
    parts: list[str] = []
    seen: set[str] = set()
    for raw in keys:
        canon = normalize_key_name(raw)
        if canon and canon not in seen:
            seen.add(canon)
            parts.append(KEY_DISPLAY_MAP[canon])
    return " + ".join(parts)


class HotkeyStateMachine:
    """无 Win32 依赖的纯热键状态机。

    支持：
    - mode == "hold"：按住全部主热键开始，短于 min_hold_ms 松手取消，达标松手停止；
      按住期间按 lock_key 进入 LOCKED 锁麦态，锁麦态再按主热键停止，按 Esc 取消。
    - mode == "toggle"：按主热键在 IDLE 与 LISTENING 之间切换，按 Esc 取消。
    """

    def __init__(
        self,
        config: HotkeyConfig,
        on_start: Optional[Callable[[], None]],
        on_stop: Optional[Callable[[], None]],
        on_lock: Optional[Callable[[], None]],
        on_cancel: Optional[Callable[[], None]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._on_start = on_start
        self._on_stop = on_stop
        self._on_lock = on_lock
        self._on_cancel = on_cancel
        self._clock = clock

        self._config: HotkeyConfig = HotkeyConfig()
        self._target_keys: frozenset[str] = frozenset({"ctrl", "win"})
        self._lock_key: str = "space"
        self._mode: str = "hold"
        self._min_hold_ms: int = 260

        self._state: AppState = AppState.IDLE
        self._pressed: set[str] = set()
        self._started_at: Optional[float] = None
        self._block_retrigger: bool = False

        self.update_config(config)

    @property
    def state(self) -> AppState:
        """当前状态（AppState.IDLE / LISTENING / LOCKED）。"""
        return self._state

    @property
    def target_keys(self) -> frozenset[str]:
        return self._target_keys

    @property
    def lock_key(self) -> str:
        return self._lock_key

    def update_config(self, config: HotkeyConfig) -> None:
        """热更新热键配置并重置状态机。"""
        normalized_keys = [
            canon for k in (config.keys or []) if (canon := normalize_key_name(k))
        ]
        if not normalized_keys:
            normalized_keys = ["ctrl", "win"]

        target_set = frozenset(normalized_keys)
        lock_canon = normalize_key_name(config.lock_key)
        if lock_canon in target_set:
            lock_canon = ""

        mode = str(config.mode or "hold").strip().lower()
        if mode not in ("hold", "toggle"):
            mode = "hold"

        min_hold_ms = max(0, int(config.min_hold_ms))

        self._config = HotkeyConfig(
            mode=mode,
            keys=list(dict.fromkeys(normalized_keys)),
            lock_key=lock_canon,
            min_hold_ms=min_hold_ms,
        )
        self._target_keys = target_set
        self._lock_key = lock_canon
        self._mode = mode
        self._min_hold_ms = min_hold_ms
        self.reset()

    def reset(self) -> None:
        """清空当前按键和录音状态（不触发回调）。"""
        self._state = AppState.IDLE
        self._pressed.clear()
        self._started_at = None
        self._block_retrigger = False

    def _emit(self, cb: Optional[Callable[[], None]]) -> None:
        if cb is not None:
            cb()

    def handle_key_down(self, key: str) -> bool:
        """处理按键按下事件；返回是否被热键状态机消费。"""
        canon = normalize_key_name(key)
        if not canon:
            return False

        is_repeat = canon in self._pressed
        self._pressed.add(canon)

        if is_repeat:
            if self._state in (AppState.LISTENING, AppState.LOCKED):
                return canon in self._target_keys or canon == self._lock_key or canon == "esc"
            if self._block_retrigger and canon in self._target_keys:
                return True
            return False

        # Esc 在录音态/锁麦态始终触发取消
        if canon == "esc" and self._state in (AppState.LISTENING, AppState.LOCKED):
            self._state = AppState.IDLE
            self._started_at = None
            if self._target_keys.issubset(self._pressed):
                self._block_retrigger = True
            self._emit(self._on_cancel)
            return True

        if self._mode == "hold":
            if self._state == AppState.IDLE:
                if not self._block_retrigger and self._pressed == self._target_keys:
                    self._state = AppState.LISTENING
                    self._started_at = self._clock()
                    self._emit(self._on_start)
                    return True
            elif self._state == AppState.LISTENING:
                if self._lock_key and canon == self._lock_key:
                    self._state = AppState.LOCKED
                    self._started_at = None
                    self._emit(self._on_lock)
                    return True
            elif self._state == AppState.LOCKED:
                if self._pressed == self._target_keys:
                    self._state = AppState.IDLE
                    self._started_at = None
                    self._block_retrigger = True
                    self._emit(self._on_stop)
                    return True
        else:
            # toggle 模式
            if self._state == AppState.IDLE:
                if not self._block_retrigger and self._pressed == self._target_keys:
                    self._state = AppState.LISTENING
                    self._started_at = self._clock()
                    self._emit(self._on_start)
                    return True
            elif self._state in (AppState.LISTENING, AppState.LOCKED):
                if self._pressed == self._target_keys:
                    self._state = AppState.IDLE
                    self._started_at = None
                    self._block_retrigger = True
                    self._emit(self._on_stop)
                    return True

        return False

    def handle_key_up(self, key: str) -> bool:
        """处理按键抬起事件；返回是否被热键状态机消费。"""
        canon = normalize_key_name(key)
        if not canon:
            return False

        was_pressed = canon in self._pressed
        self._pressed.discard(canon)

        if self._block_retrigger and not self._target_keys.issubset(self._pressed):
            self._block_retrigger = False

        if not was_pressed:
            return False

        if (
            self._mode == "hold"
            and self._state == AppState.LISTENING
            and canon in self._target_keys
        ):
            started_at = self._started_at
            elapsed_ms = (
                round((self._clock() - started_at) * 1000.0, 3)
                if started_at is not None
                else 0.0
            )
            self._state = AppState.IDLE
            self._started_at = None
            if elapsed_ms < self._min_hold_ms:
                self._emit(self._on_cancel)
            else:
                self._emit(self._on_stop)
            return True

        return False


# =============================================================================
# Win32 WH_KEYBOARD_LL 全局钩子封装
# =============================================================================

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012

LLKHF_INJECTED = 0x00000010
LLKHF_LOWER_IL_INJECTED = 0x00000002

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
# Windows 未分配虚拟键码（与 AutoHotkey #MenuMaskKey 同款），用于静默取消 Win 键弹开始菜单
WIN_MASK_VK = 0xE8

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32
LRESULT = ctypes.c_ssize_t


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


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


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    _user32.SetWindowsHookExW.argtypes = [
        ctypes.c_int,
        HOOKPROC,
        wintypes.HINSTANCE,
        wintypes.DWORD,
    ]
    _user32.SetWindowsHookExW.restype = wintypes.HHOOK

    _user32.CallNextHookEx.argtypes = [
        wintypes.HHOOK,
        ctypes.c_int,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.CallNextHookEx.restype = LRESULT

    _user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
    _user32.UnhookWindowsHookEx.restype = wintypes.BOOL

    _user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.GetMessageW.restype = wintypes.BOOL

    _user32.PeekMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
        wintypes.UINT,
    ]
    _user32.PeekMessageW.restype = wintypes.BOOL

    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.TranslateMessage.restype = wintypes.BOOL

    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    _user32.DispatchMessageW.restype = LRESULT

    _user32.PostThreadMessageW.argtypes = [
        wintypes.DWORD,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    _user32.PostThreadMessageW.restype = wintypes.BOOL

    _user32.SendInput.argtypes = [
        wintypes.UINT,
        ctypes.POINTER(_INPUT),
        ctypes.c_int,
    ]
    _user32.SendInput.restype = wintypes.UINT

    _kernel32.GetCurrentThreadId.argtypes = []
    _kernel32.GetCurrentThreadId.restype = wintypes.DWORD
else:  # pragma: no cover
    _user32 = None
    _kernel32 = None


def _send_win_mask_key() -> None:
    """向 Windows 发送一次无害未分配掩码键（0xE8），阻止释放 Win 键弹开始菜单或释放 Alt 键激活菜单栏。"""
    if _user32 is None:
        return
    inputs = (_INPUT * 2)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].ki.wVk = WIN_MASK_VK
    inputs[0].ki.dwFlags = 0

    inputs[1].type = INPUT_KEYBOARD
    inputs[1].ki.wVk = WIN_MASK_VK
    inputs[1].ki.dwFlags = KEYEVENTF_KEYUP

    _user32.SendInput(2, inputs, ctypes.sizeof(_INPUT))


class GlobalHotkeyManager:
    """基于 Win32 `WH_KEYBOARD_LL` 的全局热键管理器。"""

    def __init__(
        self,
        config: HotkeyConfig,
        on_start: Optional[Callable[[], None]],
        on_stop: Optional[Callable[[], None]],
        on_lock: Optional[Callable[[], None]],
        on_cancel: Optional[Callable[[], None]],
    ) -> None:
        self._lock = threading.RLock()
        self._user_on_start = on_start
        self._user_on_stop = on_stop
        self._user_on_lock = on_lock
        self._user_on_cancel = on_cancel

        self._callback_queue: queue.Queue[Optional[Callable[[], None]]] = queue.Queue()
        self._dispatcher_thread: Optional[threading.Thread] = None

        self._state_machine = HotkeyStateMachine(
            config=config,
            on_start=self._enqueue_start,
            on_stop=self._enqueue_stop,
            on_lock=self._enqueue_lock,
            on_cancel=self._enqueue_cancel,
        )

        self._running = False
        self._paused = False
        self._hook_thread: Optional[threading.Thread] = None
        self._hook_thread_id: Optional[int] = None
        self._hook_handle: Optional[wintypes.HHOOK] = None
        self._hook_proc: Optional[HOOKPROC] = None
        self._ready_event = threading.Event()
        self._start_error: Optional[Exception] = None

        # 记录物理按下的 VK 集合（区分左右修饰键），以及被吞掉的非修饰键
        self._held_vks: dict[str, set[int]] = {}
        self._suppressed_vks: set[int] = set()
        self._ignore_until_up_vks: set[int] = set()
        self._mask_on_release_keys: set[str] = set()

        # 热键录制模式状态
        self._capturing: bool = False
        self._capture_callback: Optional[Callable[[list[str]], None]] = None
        self._capture_cancel_callback: Optional[Callable[[], None]] = None
        self._capture_keys: list[str] = []
        self._capture_active_keys: set[str] = set()
        self._capture_down_vks: set[int] = set()

    def _enqueue(self, cb: Optional[Callable[[], None]]) -> None:
        if cb is not None:
            self._callback_queue.put(cb)

    def _enqueue_start(self) -> None:
        self._enqueue(self._user_on_start)

    def _enqueue_stop(self) -> None:
        self._enqueue(self._user_on_stop)

    def _enqueue_lock(self) -> None:
        self._enqueue(self._user_on_lock)

    def _enqueue_cancel(self) -> None:
        self._enqueue(self._user_on_cancel)

    def _dispatch_loop(self) -> None:
        while True:
            task = self._callback_queue.get()
            if task is None:
                break
            try:
                task()
            except Exception:
                logger.exception("全局热键回调执行异常")

    def start(self) -> None:
        """启动后台低级键盘钩子线程与回调派发线程。"""
        with self._lock:
            if self._running:
                return
            if sys.platform != "win32" or _user32 is None:
                raise RuntimeError("GlobalHotkeyManager 仅支持 Windows 平台")

            self._running = True
            self._start_error = None
            self._ready_event.clear()

            self._dispatcher_thread = threading.Thread(
                target=self._dispatch_loop,
                name="voice-flow-hotkey-dispatch",
                daemon=True,
            )
            self._dispatcher_thread.start()

            self._hook_thread = threading.Thread(
                target=self._hook_loop,
                name="voice-flow-hotkey-hook",
                daemon=True,
            )
            self._hook_thread.start()

        self._ready_event.wait(timeout=3.0)
        if self._start_error is not None:
            self.stop()
            raise self._start_error

    def stop(self) -> None:
        """卸载底层键盘钩子并停止后台线程。"""
        with self._lock:
            if not self._running and self._hook_thread is None:
                return
            self._running = False
            thread_id = self._hook_thread_id
            hook_thread = self._hook_thread
            dispatcher_thread = self._dispatcher_thread
            self._hook_thread = None
            self._hook_thread_id = None
            self._dispatcher_thread = None
            self._state_machine.reset()
            self._held_vks.clear()
            self._suppressed_vks.clear()
            self._ignore_until_up_vks.clear()
            self._mask_on_release_keys.clear()
            self._capturing = False
            self._capture_callback = None
            self._capture_cancel_callback = None
            self._capture_keys.clear()
            self._capture_active_keys.clear()
            self._capture_down_vks.clear()

        if thread_id is not None and _user32 is not None:
            _user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)

        if hook_thread is not None and hook_thread is not threading.current_thread():
            hook_thread.join(timeout=2.0)

        if dispatcher_thread is not None:
            self._callback_queue.put(None)
            if dispatcher_thread is not threading.current_thread():
                dispatcher_thread.join(timeout=2.0)

    def update_config(self, config: HotkeyConfig) -> None:
        """热更新热键配置。"""
        with self._lock:
            self._state_machine.update_config(config)
            self._held_vks.clear()
            self._mask_on_release_keys.clear()

    def set_paused(self, paused: bool) -> None:
        """暂停或恢复全局热键响应（暂停时自动清理状态机）。"""
        with self._lock:
            self._paused = bool(paused)
            if self._paused:
                self._state_machine.reset()
                self._held_vks.clear()
                self._mask_on_release_keys.clear()

    def start_recording_hotkey(
        self,
        on_captured: Callable[[list[str]], None],
        on_cancelled: Optional[Callable[[], None]] = None,
    ) -> None:
        """进入热键录制模式（最多 3 键，含 Win/Alt 键，松开首个主键时完成捕获，按 Esc 取消）。"""
        with self._lock:
            self._capturing = True
            self._capture_callback = on_captured
            self._capture_cancel_callback = on_cancelled
            self._capture_keys = []
            self._capture_active_keys = set()
            self._capture_down_vks = set()
            self._state_machine.reset()
            self._held_vks.clear()

    def cancel_recording_hotkey(self) -> None:
        """取消当前热键录制模式并清空状态与回调引用。"""
        with self._lock:
            self._capturing = False
            self._capture_callback = None
            self._capture_cancel_callback = None
            self._capture_keys = []
            self._capture_active_keys = set()
            self._ignore_until_up_vks.update(self._capture_down_vks)
            self._capture_down_vks.clear()

    def _handle_capture_event(
        self, vk: int, canon: str, is_down: bool
    ) -> tuple[bool, bool]:
        """处理热键录制模式事件，返回 (是否吞掉该非修饰键, 是否立即发送掩码键)。"""
        if is_down:
            if canon == "esc":
                cancel_cb = self._capture_cancel_callback
                self._capturing = False
                self._capture_callback = None
                self._capture_cancel_callback = None
                self._capture_keys.clear()
                self._capture_active_keys.clear()
                self._ignore_until_up_vks.update(self._capture_down_vks)
                self._ignore_until_up_vks.add(vk)
                self._capture_down_vks.clear()
                if cancel_cb is not None:
                    self._enqueue(cancel_cb)
                return True, False

            self._capture_down_vks.add(vk)
            if canon not in self._capture_keys and len(self._capture_keys) < 3:
                self._capture_keys.append(canon)
            self._capture_active_keys.add(canon)

            send_mask = False
            for mask_key in MENU_MASK_KEYS:
                if mask_key in self._capture_keys:
                    self._mask_on_release_keys.add(mask_key)
                    send_mask = True

            return (canon not in MODIFIER_KEYS), send_mask
        else:
            self._capture_down_vks.discard(vk)
            if canon in self._capture_active_keys and self._capture_keys:
                captured = sort_hotkey_keys(self._capture_keys)
                cb = self._capture_callback
                self._capturing = False
                self._capture_callback = None
                self._capture_cancel_callback = None
                self._capture_keys = []
                self._capture_active_keys = set()
                # 录制完成后，仍在按住的其他键在松手前忽略连发，避免误触主热键
                self._ignore_until_up_vks.update(self._capture_down_vks)
                self._capture_down_vks.clear()
                if cb is not None and captured:
                    self._enqueue(lambda keys=captured, fn=cb: fn(keys))
            return False, False

    def _low_level_keyboard_proc(
        self, n_code: int, w_param: int, l_param: int
    ) -> int:
        if n_code < 0 or _user32 is None:
            return _user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param)

        try:
            kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
            # 忽略自身或其他程序通过 SendInput 注入的按键，防止死循环
            if kb.flags & (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED):
                return _user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param)

            is_down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)
            is_up = w_param in (WM_KEYUP, WM_SYSKEYUP)
            if not (is_down or is_up):
                return _user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param)

            vk = int(kb.vkCode)
            canon = VK_TO_CANONICAL.get(vk, "")
            if not canon:
                return _user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param)

            suppress = False
            send_mask_now = False

            with self._lock:
                # 若在抬起前已标记需要掩码 Win 或 Alt 键，立即在抬起前注入无害掩码键
                if is_up and canon in self._mask_on_release_keys:
                    send_mask_now = True
                    held_for_canon = self._held_vks.get(canon)
                    if not held_for_canon or held_for_canon <= {vk}:
                        self._mask_on_release_keys.discard(canon)

                if self._capturing:
                    if is_down:
                        cap_suppress, cap_mask = self._handle_capture_event(
                            vk, canon, True
                        )
                        if cap_mask:
                            send_mask_now = True
                        if cap_suppress:
                            self._suppressed_vks.add(vk)
                            suppress = True
                    else:
                        self._handle_capture_event(vk, canon, False)
                        if vk in self._suppressed_vks:
                            self._suppressed_vks.discard(vk)
                            suppress = True
                elif vk in self._ignore_until_up_vks:
                    if is_up:
                        self._ignore_until_up_vks.discard(vk)
                        if vk in self._suppressed_vks:
                            self._suppressed_vks.discard(vk)
                            suppress = True
                    elif vk in self._suppressed_vks:
                        suppress = True
                elif not self._paused:
                    if is_down:
                        held = self._held_vks.setdefault(canon, set())
                        held.add(vk)
                        consumed = self._state_machine.handle_key_down(canon)
                        if consumed:
                            for mask_key in MENU_MASK_KEYS:
                                if (
                                    mask_key in self._state_machine.target_keys
                                    or mask_key in self._held_vks
                                ):
                                    self._mask_on_release_keys.add(mask_key)
                                    send_mask_now = True
                            if canon not in MODIFIER_KEYS:
                                self._suppressed_vks.add(vk)
                                suppress = True
                        elif vk in self._suppressed_vks:
                            # 初次按下已被吞掉的键，在物理松手前的自动连发也必须持续吞掉
                            suppress = True
                    else:
                        held = self._held_vks.get(canon)
                        still_held = False
                        if held is not None:
                            held.discard(vk)
                            if not held:
                                del self._held_vks[canon]
                            else:
                                still_held = True
                        if not still_held:
                            self._state_machine.handle_key_up(canon)
                        if vk in self._suppressed_vks:
                            self._suppressed_vks.discard(vk)
                            suppress = True
                else:
                    # 暂停状态下持续吞掉已压制的连发并在松手时释放，避免卡键或漏键
                    if is_down and vk in self._suppressed_vks:
                        suppress = True
                    elif is_up and vk in self._suppressed_vks:
                        self._suppressed_vks.discard(vk)
                        suppress = True

            if send_mask_now:
                _send_win_mask_key()

            if suppress:
                return 1
        except Exception:
            logger.exception("底层键盘钩子处理异常")

        return _user32.CallNextHookEx(self._hook_handle, n_code, w_param, l_param)

    def _hook_loop(self) -> None:
        assert _user32 is not None and _kernel32 is not None
        self._hook_thread_id = int(_kernel32.GetCurrentThreadId())
        # 必须持有 HOOKPROC 引用防止被 GC 回收导致崩溃
        self._hook_proc = HOOKPROC(self._low_level_keyboard_proc)

        hook = _user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc, None, 0)
        if not hook:
            err = ctypes.get_last_error()
            self._start_error = OSError(err, f"SetWindowsHookExW 安装失败 (Win32 error={err})")
            self._ready_event.set()
            return

        self._hook_handle = hook
        # 强制初始化线程消息队列，确保外部立即 stop() 时 PostThreadMessageW(WM_QUIT) 必能送达
        msg = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
        self._ready_event.set()
        logger.debug("全局低级键盘钩子已启动 (thread_id=%s)", self._hook_thread_id)

        try:
            while True:
                res = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if res <= 0:
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self._hook_handle:
                _user32.UnhookWindowsHookEx(self._hook_handle)
                self._hook_handle = None
            self._hook_proc = None
            logger.debug("全局低级键盘钩子已卸载")
