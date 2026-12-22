"""Virtual Xbox 360 gamepad abstraction backed by vgamepad/ViGEmBus with dry-run support."""

from __future__ import annotations

import logging
import math
from typing import Protocol

from protocol import ButtonFlag, GamepadPacket

logger = logging.getLogger(__name__)


class ViGEmUnavailableError(RuntimeError):
    """Raised when vgamepad or the ViGEmBus driver is missing or cannot initialize."""


def apply_radial_deadzone(x: int, y: int, deadzone: float) -> tuple[int, int]:
    """Apply smooth radial deadzone with rescaling to a signed 16-bit stick pair."""
    if deadzone <= 0.0:
        return x, y
    dz = max(0.0, min(0.5, deadzone))
    nx = max(-1.0, min(1.0, x / 32767.0))
    ny = max(-1.0, min(1.0, y / 32767.0))
    magnitude = math.hypot(nx, ny)
    if magnitude <= dz:
        return 0, 0
    # Rescale so output ramps smoothly from 0 at the deadzone edge to 1 at full tilt.
    clamped_mag = min(1.0, magnitude)
    scaled_mag = (clamped_mag - dz) / (1.0 - dz)
    scale = scaled_mag / magnitude
    out_x = max(-32768, min(32767, round(nx * scale * 32767.0)))
    out_y = max(-32768, min(32767, round(ny * scale * 32767.0)))
    return out_x, out_y


def apply_trigger_deadzone(value: int, deadzone: float) -> int:
    """Apply linear deadzone to an 8-bit trigger (0..255)."""
    threshold = int(round(max(0.0, min(0.5, deadzone)) * 255.0))
    if value <= threshold:
        return 0
    if threshold >= 255:
        return 0
    return max(0, min(255, round((value - threshold) * 255.0 / (255 - threshold))))


class GamepadSink(Protocol):
    """Interface for applying decoded gamepad packets to a virtual device or dry-run sink."""

    def apply(self, packet: GamepadPacket) -> None: ...
    def reset(self) -> None: ...
    def close(self) -> None: ...


class DryRunGamepadSink:
    """No-op logging sink used with --test-dry-run or when testing off Windows."""

    def __init__(self, deadzone: float = 0.08, log_changes: bool = True) -> None:
        self.deadzone = max(0.0, min(0.5, deadzone))
        self.log_changes = log_changes
        self.last_state: tuple[int, int, int, int, int, int, int] | None = None
        self.applied_count = 0
        self.reset_count = 0

    def apply(self, packet: GamepadPacket) -> None:
        lx, ly = apply_radial_deadzone(packet.left_stick_x, packet.left_stick_y, self.deadzone)
        rx, ry = apply_radial_deadzone(packet.right_stick_x, packet.right_stick_y, self.deadzone)
        lt = apply_trigger_deadzone(packet.left_trigger, self.deadzone * 0.5)
        rt = apply_trigger_deadzone(packet.right_trigger, self.deadzone * 0.5)
        state = (packet.buttons, lt, rt, lx, ly, rx, ry)
        self.applied_count += 1
        if self.log_changes and state != self.last_state:
            logger.info(
                "[DRY-RUN] seq=%d btns=0x%04X LT=%3d RT=%3d L=(%6d,%6d) R=(%6d,%6d)",
                packet.sequence,
                packet.buttons,
                lt,
                rt,
                lx,
                ly,
                rx,
                ry,
            )
        self.last_state = state

    def reset(self) -> None:
        self.reset_count += 1
        if self.last_state != (0, 0, 0, 0, 0, 0, 0):
            logger.info("[DRY-RUN] Reset virtual controller to neutral")
        self.last_state = (0, 0, 0, 0, 0, 0, 0)

    def close(self) -> None:
        self.reset()


class VX360GamepadSink:
    """Real Windows virtual Xbox 360 controller via vgamepad + ViGEmBus."""

    def __init__(self, deadzone: float = 0.08) -> None:
        self.deadzone = max(0.0, min(0.5, deadzone))
        try:
            import vgamepad as vg  # type: ignore[import-not-found]
        except ImportError as exc:
            raise ViGEmUnavailableError(
                "Python package 'vgamepad' is not installed. "
                "Install it on Windows with: pip install vgamepad"
            ) from exc

        try:
            self._vg = vg
            self._pad = vg.VX360Gamepad()
        except Exception as exc:
            raise ViGEmUnavailableError(
                "Could not initialize ViGEmBus virtual Xbox 360 controller. "
                "Ensure the ViGEmBus driver is installed from "
                "https://github.com/nefarius/ViGEmBus/releases and reboot if needed. "
                f"Underlying error: {exc}"
            ) from exc

        self._button_map = [
            (ButtonFlag.DPAD_UP, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP),
            (ButtonFlag.DPAD_DOWN, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN),
            (ButtonFlag.DPAD_LEFT, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT),
            (ButtonFlag.DPAD_RIGHT, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT),
            (ButtonFlag.START, vg.XUSB_BUTTON.XUSB_GAMEPAD_START),
            (ButtonFlag.BACK, vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK),
            (ButtonFlag.LEFT_THUMB, vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB),
            (ButtonFlag.RIGHT_THUMB, vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB),
            (ButtonFlag.LEFT_SHOULDER, vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER),
            (ButtonFlag.RIGHT_SHOULDER, vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER),
            (ButtonFlag.GUIDE, vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE),
            (ButtonFlag.A, vg.XUSB_BUTTON.XUSB_GAMEPAD_A),
            (ButtonFlag.B, vg.XUSB_BUTTON.XUSB_GAMEPAD_B),
            (ButtonFlag.X, vg.XUSB_BUTTON.XUSB_GAMEPAD_X),
            (ButtonFlag.Y, vg.XUSB_BUTTON.XUSB_GAMEPAD_Y),
        ]
        self._last_buttons = 0
        logger.info("Initialized virtual Xbox 360 controller (ViGEmBus).")

    def apply(self, packet: GamepadPacket) -> None:
        buttons = packet.buttons
        changed = buttons ^ self._last_buttons
        if changed:
            for flag, xusb_btn in self._button_map:
                if changed & int(flag):
                    if buttons & int(flag):
                        self._pad.press_button(button=xusb_btn)
                    else:
                        self._pad.release_button(button=xusb_btn)
            self._last_buttons = buttons

        lt = apply_trigger_deadzone(packet.left_trigger, self.deadzone * 0.5)
        rt = apply_trigger_deadzone(packet.right_trigger, self.deadzone * 0.5)
        lx, ly = apply_radial_deadzone(packet.left_stick_x, packet.left_stick_y, self.deadzone)
        rx, ry = apply_radial_deadzone(packet.right_stick_x, packet.right_stick_y, self.deadzone)

        self._pad.left_trigger(value=lt)
        self._pad.right_trigger(value=rt)
        self._pad.left_joystick(x_value=lx, y_value=ly)
        self._pad.right_joystick(x_value=rx, y_value=ry)
        self._pad.update()

    def reset(self) -> None:
        self._pad.reset()
        self._pad.update()
        self._last_buttons = 0

    def close(self) -> None:
        try:
            self.reset()
        except Exception:
            logger.exception("Error while resetting virtual Xbox 360 gamepad on close")


def create_gamepad_sink(deadzone: float, dry_run: bool) -> GamepadSink:
    """Create either a DryRunGamepadSink or VX360GamepadSink."""
    if dry_run:
        logger.info("Starting in dry-run mode (no ViGEmBus device created).")
        return DryRunGamepadSink(deadzone=deadzone)
    return VX360GamepadSink(deadzone=deadzone)
