#!/usr/bin/env python3
"""Loopback verification tests for binary/JSON packets, CRC, sequence validation, and UDP."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from protocol import (  # noqa: E402
    PACKET_SIZE,
    ButtonFlag,
    GamepadPacket,
    PacketError,
    PacketType,
    SequenceValidator,
    TransportMode,
    decode_packet,
    encode_binary_packet,
    encode_json_packet,
    monotonic_us,
)


def test_binary_roundtrip_all_fields() -> None:
    pkt = GamepadPacket(
        sequence=42,
        timestamp_us=monotonic_us(),
        buttons=int(ButtonFlag.A | ButtonFlag.DPAD_UP | ButtonFlag.LEFT_SHOULDER),
        left_trigger=128,
        right_trigger=255,
        left_stick_x=-32768,
        left_stick_y=32767,
        right_stick_x=12345,
        right_stick_y=-12345,
        packet_type=PacketType.STATE,
        transport=TransportMode.USB_WIRED,
    )
    raw = encode_binary_packet(pkt)
    assert len(raw) == PACKET_SIZE == 32
    decoded, is_json = decode_packet(raw)
    assert not is_json
    assert decoded == pkt


def test_json_roundtrip_all_transports() -> None:
    for mode in TransportMode:
        pkt = GamepadPacket(
            sequence=101 + int(mode),
            timestamp_us=1_234_567_890,
            buttons=int(ButtonFlag.X | ButtonFlag.START),
            left_trigger=12,
            right_trigger=240,
            left_stick_x=100,
            left_stick_y=-200,
            right_stick_x=-300,
            right_stick_y=400,
            packet_type=PacketType.STATE,
            transport=mode,
        )
        raw = encode_json_packet(pkt)
        decoded, is_json = decode_packet(raw)
        assert is_json
        assert decoded == pkt


def test_corrupted_crc_rejected() -> None:
    pkt = GamepadPacket(sequence=1, timestamp_us=100, buttons=int(ButtonFlag.B))
    raw = bytearray(encode_binary_packet(pkt))
    raw[10] ^= 0x01
    try:
        decode_packet(bytes(raw))
    except PacketError as exc:
        assert "CRC mismatch" in str(exc)
    else:
        raise AssertionError("Expected CRC mismatch PacketError")


def test_sequence_validator_wrap_and_stale() -> None:
    val = SequenceValidator()
    assert val.accept(10)
    assert not val.accept(10)  # duplicate
    assert not val.accept(9)  # stale
    assert val.accept(11)
    assert val.dropped_duplicate == 1
    assert val.dropped_stale == 1

    # Wrap around uint32 boundary
    val.reset()
    assert val.accept(0xFFFFFFFE)
    assert val.accept(0xFFFFFFFF)
    assert val.accept(0)
    assert val.accept(1)
    assert not val.accept(0xFFFFFFFF)


def test_sequence_validator_resync_on_restart() -> None:
    val = SequenceValidator(max_resync_gap=50, stale_reset_after=5)
    assert val.accept(500)
    assert val.accept(1)  # far behind max_resync_gap -> immediate resync
    assert val.resyncs == 1


def test_udp_loopback() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as recv_sock:
        recv_sock.bind(("127.0.0.1", 0))
        recv_sock.settimeout(1.0)
        port = recv_sock.getsockname()[1]

        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as send_sock:
            for seq in range(1, 11):
                pkt = GamepadPacket(
                    sequence=seq,
                    timestamp_us=monotonic_us(),
                    buttons=int(ButtonFlag.A) if seq % 2 == 0 else int(ButtonFlag.Y),
                    left_trigger=seq * 10,
                    right_trigger=255 - seq * 10,
                    left_stick_x=seq * 1000,
                    left_stick_y=-seq * 1000,
                    transport=TransportMode.WIFI_UDP,
                )
                wire = pkt.to_json() if seq % 3 == 0 else pkt.to_binary()
                send_sock.sendto(wire, ("127.0.0.1", port))
                data, _ = recv_sock.recvfrom(2048)
                decoded, is_json = decode_packet(data)
                assert is_json == (seq % 3 == 0)
                assert decoded == pkt


def main() -> int:
    tests = [
        test_binary_roundtrip_all_fields,
        test_json_roundtrip_all_transports,
        test_corrupted_crc_rejected,
        test_sequence_validator_wrap_and_stale,
        test_sequence_validator_resync_on_restart,
        test_udp_loopback,
    ]
    for fn in tests:
        fn()
        print(f"[PASS] {fn.__name__}")
    print(f"All {len(tests)} protocol loopback tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
