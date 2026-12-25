"""Compact binary and JSON debug wire protocol for Gamepad Bridge.

Binary format (little-endian, 32 bytes fixed):
    Offset  Size  Type    Field
    0       2     char[2] magic ("GP")
    2       1     uint8   version (1)
    3       1     uint8   packet_type (PacketType)
    4       1     uint8   transport (TransportMode)
    5       1     uint8   flags (bit 0 = neutral reset)
    6       2     uint16  buttons (ButtonFlag / XInput wButtons bitmask)
    8       4     uint32  sequence (wrapping RFC 1982 counter)
    12      8     uint64  timestamp_us (sender monotonic microseconds)
    20      1     uint8   left_trigger (0..255)
    21      1     uint8   right_trigger (0..255)
    22      2     int16   left_stick_x (-32768..32767)
    24      2     int16   left_stick_y (-32768..32767)
    26      2     int16   right_stick_x (-32768..32767)
    28      2     int16   right_stick_y (-32768..32767)
    30      2     uint16  crc16_ccitt (over bytes 0..29)
"""

from __future__ import annotations

import json
import struct
import time
from dataclasses import dataclass
from enum import IntEnum, IntFlag

PACKET_MAGIC = b"GP"
PROTOCOL_VERSION = 1
DEFAULT_UDP_PORT = 5005
MDNS_SERVICE_TYPE = "_gamepadbridge._udp"

# Shared BLE GATT UUIDs (mirrored in iOS GamepadProtocol.swift)
BLE_SERVICE_UUID = "7E400001-B5A3-F393-E0A9-E50E24DCCA9E"
BLE_INPUT_CHAR_UUID = "7E400002-B5A3-F393-E0A9-E50E24DCCA9E"
BLE_PING_CHAR_UUID = "7E400003-B5A3-F393-E0A9-E50E24DCCA9E"

PACKET_STRUCT_FORMAT = "<2sBBBBHIQBBhhhhH"
PACKET_STRUCT = struct.Struct(PACKET_STRUCT_FORMAT)
PACKET_SIZE = PACKET_STRUCT.size  # 32 bytes

FLAG_NONE = 0x00
FLAG_NEUTRAL_RESET = 0x01


class PacketError(ValueError):
    """Raised when a packet cannot be parsed or fails validation."""


class TransportMode(IntEnum):
    """Shared transport mode enum across Python server and Swift iOS client."""

    WIFI_UDP = 0
    USB_WIRED = 1
    BLUETOOTH = 2

    @property
    def wire_name(self) -> str:
        """Canonical cross-platform name matching Swift enum cases."""
        return _TRANSPORT_WIRE_NAMES[self]

    @property
    def cli_name(self) -> str:
        """Short CLI flag value."""
        return _TRANSPORT_CLI_NAMES[self]

    @classmethod
    def from_name(cls, value: str) -> TransportMode:
        normalized = value.strip().lower()
        mapping = {
            "wifi": cls.WIFI_UDP,
            "wifiudp": cls.WIFI_UDP,
            "wifi_udp": cls.WIFI_UDP,
            "udp": cls.WIFI_UDP,
            "usb": cls.USB_WIRED,
            "usbwired": cls.USB_WIRED,
            "usb_wired": cls.USB_WIRED,
            "wired": cls.USB_WIRED,
            "ble": cls.BLUETOOTH,
            "bt": cls.BLUETOOTH,
            "bluetooth": cls.BLUETOOTH,
        }
        if normalized not in mapping:
            raise ValueError(f"Unknown transport mode: {value!r}")
        return mapping[normalized]


_TRANSPORT_WIRE_NAMES = {
    TransportMode.WIFI_UDP: "wifiUDP",
    TransportMode.USB_WIRED: "usbWired",
    TransportMode.BLUETOOTH: "bluetooth",
}

_TRANSPORT_CLI_NAMES = {
    TransportMode.WIFI_UDP: "wifi",
    TransportMode.USB_WIRED: "usb",
    TransportMode.BLUETOOTH: "ble",
}


class PacketType(IntEnum):
    """Packet message types."""

    STATE = 0x01
    PING = 0x02
    PONG = 0x03
    RESET = 0x04
    HELLO = 0x05
    RUMBLE = 0x06  # left_trigger=large_motor (0..255), right_trigger=small_motor (0..255)
    MOUSE = 0x07  # flags=MouseAction, lx=dx, ly=dy, ry=wheel_delta
    SYSTEM_CMD = 0x08  # flags=SystemCommand (1=Win+G Game Bar, 2=toggle Game Mode)
    SYSTEM_STATUS = 0x09  # flags=SystemCommand, lt=enabled(0/1), rt=ok(0/1)

    @property
    def wire_name(self) -> str:
        return self.name.lower()

    @classmethod
    def from_name(cls, value: str) -> PacketType:
        normalized = value.strip().lower()
        for member in cls:
            if member.wire_name == normalized:
                return member
        raise ValueError(f"Unknown packet type: {value!r}")


class MouseAction(IntEnum):
    """Relative mouse / touchpad actions carried in PacketType.MOUSE `flags`."""

    MOVE = 0
    LEFT_CLICK = 1
    RIGHT_CLICK = 2
    SCROLL = 3


class SystemCommand(IntEnum):
    """PC system actions carried in PacketType.SYSTEM_CMD `flags`."""

    GAME_BAR = 1  # Short press: Win + G
    TOGGLE_GAME_MODE = 2  # Long press: toggle AutoGameModeEnabled in HKCU


class ButtonFlag(IntFlag):
    """Xbox 360 / XInput compatible 16-bit button bitmask."""

    NONE = 0x0000
    DPAD_UP = 0x0001
    DPAD_DOWN = 0x0002
    DPAD_LEFT = 0x0004
    DPAD_RIGHT = 0x0008
    START = 0x0010
    BACK = 0x0020
    LEFT_THUMB = 0x0040
    RIGHT_THUMB = 0x0080
    LEFT_SHOULDER = 0x0100
    RIGHT_SHOULDER = 0x0200
    GUIDE = 0x0400
    A = 0x1000
    B = 0x2000
    X = 0x4000
    Y = 0x8000


def monotonic_us() -> int:
    """Return monotonic clock timestamp in microseconds (fits in uint64)."""
    return time.monotonic_ns() // 1_000


def crc16_ccitt(data: bytes) -> int:
    """Compute CRC-16-CCITT (poly 0x1021, init 0xFFFF) over bytes."""
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _clamp_u8(value: int) -> int:
    return max(0, min(255, int(value)))


def _clamp_i16(value: int) -> int:
    return max(-32768, min(32767, int(value)))


def _clamp_u16(value: int) -> int:
    return max(0, min(0xFFFF, int(value)))


def _clamp_u32(value: int) -> int:
    return int(value) & 0xFFFFFFFF


@dataclass(frozen=True, slots=True)
class GamepadPacket:
    """Normalized representation of a single gamepad wire packet."""

    sequence: int
    timestamp_us: int
    buttons: int = 0
    left_trigger: int = 0
    right_trigger: int = 0
    left_stick_x: int = 0
    left_stick_y: int = 0
    right_stick_x: int = 0
    right_stick_y: int = 0
    packet_type: PacketType = PacketType.STATE
    transport: TransportMode = TransportMode.WIFI_UDP
    flags: int = FLAG_NONE
    version: int = PROTOCOL_VERSION

    @classmethod
    def neutral(
        cls,
        sequence: int = 0,
        timestamp_us: int | None = None,
        transport: TransportMode = TransportMode.WIFI_UDP,
        packet_type: PacketType = PacketType.RESET,
    ) -> GamepadPacket:
        """Create a neutral packet with all buttons/triggers/sticks released."""
        return cls(
            sequence=_clamp_u32(sequence),
            timestamp_us=monotonic_us() if timestamp_us is None else int(timestamp_us),
            buttons=0,
            left_trigger=0,
            right_trigger=0,
            left_stick_x=0,
            left_stick_y=0,
            right_stick_x=0,
            right_stick_y=0,
            packet_type=packet_type,
            transport=transport,
            flags=FLAG_NEUTRAL_RESET if packet_type == PacketType.RESET else FLAG_NONE,
        )

    def normalized(self) -> GamepadPacket:
        """Return a copy with all numeric fields clamped to wire ranges."""
        return GamepadPacket(
            sequence=_clamp_u32(self.sequence),
            timestamp_us=int(self.timestamp_us) & 0xFFFFFFFFFFFFFFFF,
            buttons=_clamp_u16(self.buttons),
            left_trigger=_clamp_u8(self.left_trigger),
            right_trigger=_clamp_u8(self.right_trigger),
            left_stick_x=_clamp_i16(self.left_stick_x),
            left_stick_y=_clamp_i16(self.left_stick_y),
            right_stick_x=_clamp_i16(self.right_stick_x),
            right_stick_y=_clamp_i16(self.right_stick_y),
            packet_type=PacketType(self.packet_type),
            transport=TransportMode(self.transport),
            flags=_clamp_u8(self.flags),
            version=_clamp_u8(self.version),
        )

    def to_binary(self) -> bytes:
        return encode_binary_packet(self)

    def to_json(self) -> bytes:
        return encode_json_packet(self)

    def to_dict(self) -> dict[str, int | str]:
        pkt = self.normalized()
        return {
            "magic": PACKET_MAGIC.decode("ascii"),
            "version": pkt.version,
            "type": pkt.packet_type.wire_name,
            "transport": pkt.transport.wire_name,
            "flags": pkt.flags,
            "seq": pkt.sequence,
            "ts_us": pkt.timestamp_us,
            "buttons": pkt.buttons,
            "lt": pkt.left_trigger,
            "rt": pkt.right_trigger,
            "lx": pkt.left_stick_x,
            "ly": pkt.left_stick_y,
            "rx": pkt.right_stick_x,
            "ry": pkt.right_stick_y,
        }


def encode_binary_packet(packet: GamepadPacket) -> bytes:
    """Encode a GamepadPacket into a 32-byte little-endian binary frame with CRC-16."""
    p = packet.normalized()
    body = struct.pack(
        "<2sBBBBHIQBBhhhh",
        PACKET_MAGIC,
        p.version,
        int(p.packet_type),
        int(p.transport),
        p.flags,
        p.buttons,
        p.sequence,
        p.timestamp_us,
        p.left_trigger,
        p.right_trigger,
        p.left_stick_x,
        p.left_stick_y,
        p.right_stick_x,
        p.right_stick_y,
    )
    checksum = crc16_ccitt(body)
    return body + struct.pack("<H", checksum)


def decode_binary_packet(raw: bytes) -> GamepadPacket:
    """Decode and validate a 32-byte binary GamepadPacket."""
    if len(raw) != PACKET_SIZE:
        raise PacketError(f"Expected {PACKET_SIZE} bytes, got {len(raw)}")

    expected_crc = crc16_ccitt(raw[:-2])
    (
        magic,
        version,
        packet_type_raw,
        transport_raw,
        flags,
        buttons,
        sequence,
        timestamp_us,
        lt,
        rt,
        lx,
        ly,
        rx,
        ry,
        wire_crc,
    ) = PACKET_STRUCT.unpack(raw)

    if magic != PACKET_MAGIC:
        raise PacketError(f"Invalid magic header: {magic!r}")
    if version != PROTOCOL_VERSION:
        raise PacketError(f"Unsupported protocol version: {version}")
    if wire_crc != expected_crc:
        raise PacketError(f"CRC mismatch: wire=0x{wire_crc:04X}, expected=0x{expected_crc:04X}")

    try:
        packet_type = PacketType(packet_type_raw)
    except ValueError as exc:
        raise PacketError(f"Unknown packet type byte: {packet_type_raw}") from exc

    try:
        transport = TransportMode(transport_raw)
    except ValueError as exc:
        raise PacketError(f"Unknown transport mode byte: {transport_raw}") from exc

    return GamepadPacket(
        sequence=sequence,
        timestamp_us=timestamp_us,
        buttons=buttons,
        left_trigger=lt,
        right_trigger=rt,
        left_stick_x=lx,
        left_stick_y=ly,
        right_stick_x=rx,
        right_stick_y=ry,
        packet_type=packet_type,
        transport=transport,
        flags=flags,
        version=version,
    )


def encode_json_packet(packet: GamepadPacket) -> bytes:
    """Encode a GamepadPacket into compact UTF-8 JSON for debug mode."""
    return json.dumps(packet.to_dict(), separators=(",", ":")).encode("utf-8")


def decode_json_packet(raw: bytes) -> GamepadPacket:
    """Decode and validate a UTF-8 JSON debug GamepadPacket."""
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PacketError(f"Invalid JSON packet: {exc}") from exc

    if not isinstance(payload, dict):
        raise PacketError("JSON packet must be an object")

    if payload.get("magic") not in (None, "GP"):
        raise PacketError(f"Invalid JSON magic: {payload.get('magic')!r}")

    version = int(payload.get("version", PROTOCOL_VERSION))
    if version != PROTOCOL_VERSION:
        raise PacketError(f"Unsupported protocol version: {version}")

    try:
        packet_type = PacketType.from_name(str(payload.get("type", "state")))
        transport_raw = payload.get("transport", "wifiUDP")
        if isinstance(transport_raw, int):
            transport = TransportMode(transport_raw)
        else:
            transport = TransportMode.from_name(str(transport_raw))
    except (KeyError, ValueError) as exc:
        raise PacketError(f"Invalid JSON enum field: {exc}") from exc

    try:
        return GamepadPacket(
            sequence=_clamp_u32(int(payload["seq"])),
            timestamp_us=int(payload["ts_us"]) & 0xFFFFFFFFFFFFFFFF,
            buttons=_clamp_u16(int(payload.get("buttons", 0))),
            left_trigger=_clamp_u8(int(payload.get("lt", 0))),
            right_trigger=_clamp_u8(int(payload.get("rt", 0))),
            left_stick_x=_clamp_i16(int(payload.get("lx", 0))),
            left_stick_y=_clamp_i16(int(payload.get("ly", 0))),
            right_stick_x=_clamp_i16(int(payload.get("rx", 0))),
            right_stick_y=_clamp_i16(int(payload.get("ry", 0))),
            packet_type=packet_type,
            transport=transport,
            flags=_clamp_u8(int(payload.get("flags", 0))),
            version=version,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PacketError(f"Invalid JSON packet fields: {exc}") from exc


def decode_packet(raw: bytes) -> tuple[GamepadPacket, bool]:
    """Decode either binary or JSON packet. Returns (packet, is_json)."""
    if not raw:
        raise PacketError("Empty packet payload")
    stripped = raw.lstrip()
    if stripped.startswith(b"{"):
        return decode_json_packet(stripped), True
    return decode_binary_packet(raw), False


class SequenceValidator:
    """RFC 1982 wrap-safe sequence number validator for stale/duplicate rejection.

    Also supports automatic stream re-synchronization when a client restarts
    and begins sending sequence numbers near 0 again after a short gap.
    """

    def __init__(self, max_resync_gap: int = 10_000, stale_reset_after: int = 20) -> None:
        self._last_seq: int | None = None
        self._consecutive_stale = 0
        self._max_resync_gap = max_resync_gap
        self._stale_reset_after = stale_reset_after
        self.dropped_stale = 0
        self.dropped_duplicate = 0
        self.resyncs = 0

    @property
    def last_sequence(self) -> int | None:
        return self._last_seq

    def reset(self) -> None:
        self._last_seq = None
        self._consecutive_stale = 0

    @staticmethod
    def _signed_diff_u32(new: int, old: int) -> int:
        diff = (new - old) & 0xFFFFFFFF
        if diff >= 0x80000000:
            diff -= 0x100000000
        return diff

    def accept(self, seq: int) -> bool:
        """Return True if seq is strictly newer (or stream restarted), else False."""
        seq_u32 = seq & 0xFFFFFFFF
        if self._last_seq is None:
            self._last_seq = seq_u32
            self._consecutive_stale = 0
            return True

        diff = self._signed_diff_u32(seq_u32, self._last_seq)
        if diff == 0:
            self.dropped_duplicate += 1
            return False
        if diff > 0:
            self._last_seq = seq_u32
            self._consecutive_stale = 0
            return True

        # Packet appears older than last accepted sequence.
        self._consecutive_stale += 1
        # If the sender restarted (e.g., sequence jumped far back near 0) and keeps
        # sending increasing packets, allow resync after a short confirmation window.
        if abs(diff) > self._max_resync_gap or self._consecutive_stale >= self._stale_reset_after:
            self._last_seq = seq_u32
            self._consecutive_stale = 0
            self.resyncs += 1
            return True

        self.dropped_stale += 1
        return False
