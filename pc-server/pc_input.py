"""Windows mouse (SendInput), Game Bar (Win+G), and Game Mode registry helpers.

Falls back cleanly to no-op logging on non-Windows platforms so tests run everywhere.
"""

from __future__ import annotations

import logging
import sys
from typing import Protocol

from protocol import MouseAction, SystemCommand

logger = logging.getLogger(__name__)

GAME_BAR_REG_KEY = r"Software\Microsoft\GameBar"
GAME_MODE_VALUE = "AutoGameModeEnabled"

# Win32 constants
_INPUT_MOUSE = 0
_INPUT_KEYBOARD = 1

_MOUSEEVENTF_MOVE = 0x0001
_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004
_MOUSEEVENTF_RIGHTDOWN = 0x0008
_MOUSEEVENTF_RIGHTUP = 0x0010
_MOUSEEVENTF_WHEEL = 0x0800

_KEYEVENTF_KEYUP = 0x0002
_VK_LWIN = 0x5B
_VK_G = 0x47


class PCInputBackend(Protocol):
    """Protocol for injecting mouse/keyboard commands and toggling Windows Game Mode."""

    def move_mouse(self, dx: int, dy: int) -> None: ...

    def left_click(self) -> None: ...

    def right_click(self) -> None: ...

    def scroll_wheel(self, delta: int) -> None: ...

    def send_game_bar(self) -> tuple[bool, str]: ...

    def toggle_game_mode(self) -> tuple[bool, bool, str]: ...


class NullPCInputBackend:
    """Cross-platform fallback backend used on Linux/macOS or dry tests."""

    def __init__(self) -> None:
        self.game_mode_enabled = True

    def move_mouse(self, dx: int, dy: int) -> None:
        logger.debug("[PCInput:noop] move_mouse(dx=%d, dy=%d)", dx, dy)

    def left_click(self) -> None:
        logger.debug("[PCInput:noop] left_click()")

    def right_click(self) -> None:
        logger.debug("[PCInput:noop] right_click()")

    def scroll_wheel(self, delta: int) -> None:
        logger.debug("[PCInput:noop] scroll_wheel(delta=%d)", delta)

    def send_game_bar(self) -> tuple[bool, str]:
        logger.info("[PCInput:noop] Game Bar shortcut (Win+G) is Windows-only.")
        return False, "Game Bar (Win+G) is only supported on Windows."

    def toggle_game_mode(self) -> tuple[bool, bool, str]:
        logger.info("[PCInput:noop] Windows Game Mode toggle is Windows-only.")
        return False, self.game_mode_enabled, "Game Mode toggle is only supported on Windows."


class WindowsPCInputBackend:
    """Win32 SendInput and HKCU Game Mode registry controller."""

    def __init__(self) -> None:
        import ctypes
        from ctypes import wintypes

        self._ctypes = ctypes
        self._user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        ulong_ptr = wintypes.WPARAM  # pointer-sized unsigned int on both 32-bit and 64-bit Windows

        class _MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
            ]

        class _KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ulong_ptr),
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
            _anonymous_ = ("u",)
            _fields_ = [
                ("type", wintypes.DWORD),
                ("u", _INPUT_UNION),
            ]

        self._MOUSEINPUT = _MOUSEINPUT
        self._KEYBDINPUT = _KEYBDINPUT
        self._INPUT = _INPUT
        self._user32.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int)
        self._user32.SendInput.restype = wintypes.UINT

    def _send_inputs(self, inputs: list[object]) -> int:
        array_type = self._INPUT * len(inputs)
        arr = array_type(*inputs)
        return int(self._user32.SendInput(len(inputs), arr, self._ctypes.sizeof(self._INPUT)))

    def _mouse_input(self, dx: int = 0, dy: int = 0, mouse_data: int = 0, flags: int = 0) -> object:
        inp = self._INPUT()
        inp.type = _INPUT_MOUSE
        inp.mi = self._MOUSEINPUT(
            dx=int(dx),
            dy=int(dy),
            mouseData=int(mouse_data) & 0xFFFFFFFF,
            dwFlags=int(flags),
            time=0,
            dwExtraInfo=0,
        )
        return inp

    def _key_input(self, vk: int, flags: int = 0) -> object:
        inp = self._INPUT()
        inp.type = _INPUT_KEYBOARD
        inp.ki = self._KEYBDINPUT(wVk=int(vk), wScan=0, dwFlags=int(flags), time=0, dwExtraInfo=0)
        return inp

    def move_mouse(self, dx: int, dy: int) -> None:
        if dx == 0 and dy == 0:
            return
        self._send_inputs([self._mouse_input(dx=dx, dy=dy, flags=_MOUSEEVENTF_MOVE)])

    def left_click(self) -> None:
        self._send_inputs(
            [
                self._mouse_input(flags=_MOUSEEVENTF_LEFTDOWN),
                self._mouse_input(flags=_MOUSEEVENTF_LEFTUP),
            ]
        )

    def right_click(self) -> None:
        self._send_inputs(
            [
                self._mouse_input(flags=_MOUSEEVENTF_RIGHTDOWN),
                self._mouse_input(flags=_MOUSEEVENTF_RIGHTUP),
            ]
        )

    def scroll_wheel(self, delta: int) -> None:
        if delta == 0:
            return
        self._send_inputs([self._mouse_input(mouse_data=delta, flags=_MOUSEEVENTF_WHEEL)])

    def send_game_bar(self) -> tuple[bool, str]:
        sent = self._send_inputs(
            [
                self._key_input(_VK_LWIN),
                self._key_input(_VK_G),
                self._key_input(_VK_G, _KEYEVENTF_KEYUP),
                self._key_input(_VK_LWIN, _KEYEVENTF_KEYUP),
            ]
        )
        if sent == 4:
            logger.info("Sent Windows Game Bar shortcut (Win+G).")
            return True, "Opened Xbox Game Bar (Win+G)."
        logger.warning("SendInput sent %d/4 key events for Win+G.", sent)
        return False, f"Win+G partially sent ({sent}/4)."

    def get_game_mode_enabled(self) -> bool:
        import winreg  # type: ignore[import-not-found]

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, GAME_BAR_REG_KEY, 0, winreg.KEY_READ
            ) as k:
                value, _reg_type = winreg.QueryValueEx(k, GAME_MODE_VALUE)
                return bool(int(value))
        except FileNotFoundError:
            # Windows 10/11 default to Game Mode ON when the value is unset.
            return True

    def toggle_game_mode(self) -> tuple[bool, bool, str]:
        import winreg  # type: ignore[import-not-found]

        try:
            current = self.get_game_mode_enabled()
            new_state = not current
            with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, GAME_BAR_REG_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.SetValueEx(key, GAME_MODE_VALUE, 0, winreg.REG_DWORD, 1 if new_state else 0)
            label = "ON" if new_state else "OFF"
            logger.info("Windows Game Mode toggled: %s (AutoGameModeEnabled=%d).", label, new_state)
            return True, new_state, f"Windows Game Mode: {label}"
        except OSError as exc:
            logger.warning("Failed to toggle Windows Game Mode: %s", exc)
            return False, False, f"Failed to toggle Game Mode: {exc}"


def create_pc_input_backend() -> PCInputBackend:
    """Instantiate the appropriate PC input backend for the current OS."""
    if sys.platform == "win32":
        try:
            return WindowsPCInputBackend()
        except Exception as exc:
            logger.warning("Win32 SendInput unavailable (%s); using no-op backend.", exc)
    return NullPCInputBackend()


def dispatch_mouse_action(
    backend: PCInputBackend, action_code: int, dx: int, dy: int, scroll_delta: int
) -> bool:
    """Dispatch a PacketType.MOUSE command to the PC input backend."""
    try:
        action = MouseAction(action_code)
    except ValueError:
        logger.debug("Ignoring unknown mouse action code: %d", action_code)
        return False

    if action == MouseAction.MOVE:
        backend.move_mouse(dx, dy)
    elif action == MouseAction.LEFT_CLICK:
        backend.left_click()
    elif action == MouseAction.RIGHT_CLICK:
        backend.right_click()
    elif action == MouseAction.SCROLL:
        backend.scroll_wheel(scroll_delta)
    return True


def dispatch_system_command(
    backend: PCInputBackend, command_code: int
) -> tuple[bool, bool, str]:
    """Dispatch a PacketType.SYSTEM_CMD command. Returns (ok, game_mode_enabled, message)."""
    try:
        command = SystemCommand(command_code)
    except ValueError:
        return False, False, f"Unknown system command: {command_code}"

    if command == SystemCommand.GAME_BAR:
        ok, msg = backend.send_game_bar()
        return ok, False, msg
    if command == SystemCommand.TOGGLE_GAME_MODE:
        return backend.toggle_game_mode()
    return False, False, f"Unhandled system command: {command_code}"
