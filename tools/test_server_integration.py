#!/usr/bin/env python3
"""Integration tests for UDPGamepadServer (dry-run mode), watchdog reset, and latency_probe."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_DIR = ROOT / "pc-server"
for p in (str(ROOT), str(SERVER_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from audio_stream import (  # noqa: E402
    AUDIO_CHANNELS,
    AUDIO_MAGIC,
    AUDIO_PACKET_FRAMES,
    AUDIO_PORT,
    AUDIO_SAMPLE_RATE,
    encode_audio_datagram,
)
from gamepad_bridge import DryRunGamepadSink, apply_radial_deadzone, apply_trigger_deadzone  # noqa: E402
from latency_probe import compute_stats  # noqa: E402
from server import UDPGamepadServer  # noqa: E402

from protocol import ButtonFlag, GamepadPacket, PacketType, TransportMode, decode_packet  # noqa: E402


def test_radial_and_trigger_deadzone() -> None:
    assert apply_radial_deadzone(1000, 1000, deadzone=0.10) == (0, 0)
    x, y = apply_radial_deadzone(32767, 0, deadzone=0.10)
    assert x == 32767 and y == 0
    assert apply_trigger_deadzone(10, deadzone=0.10) == 0
    assert apply_trigger_deadzone(255, deadzone=0.10) == 255


def test_audio_datagram_uses_separate_framing_and_wraps_sequence() -> None:
    assert AUDIO_PORT == 5008
    assert AUDIO_SAMPLE_RATE == 48_000
    assert AUDIO_CHANNELS == 2
    assert AUDIO_PACKET_FRAMES == 240
    pcm = b"\x01\x02" * (AUDIO_PACKET_FRAMES * AUDIO_CHANNELS)
    datagram = encode_audio_datagram(0x1_0000_0001, pcm)
    assert datagram[:4] == AUDIO_MAGIC
    assert datagram[4:8] == b"\x00\x00\x00\x01"
    assert datagram[8:] == pcm
    assert len(datagram) == 968
    assert len(datagram) <= 1200

    try:
        encode_audio_datagram(0, b"\x00" * 1193)
    except ValueError:
        pass
    else:
        raise AssertionError("Oversized audio UDP datagram was accepted.")


def test_udp_server_sequence_ping_reset() -> None:
    sink = DryRunGamepadSink(deadzone=0.08, log_changes=False)
    server = UDPGamepadServer(sink=sink, host="127.0.0.1", port=0, timeout_seconds=0.5)
    server.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(1.0)
            addr = ("127.0.0.1", server.bound_port)

            # Send valid state packet (seq=1)
            pkt1 = GamepadPacket(
                sequence=1,
                timestamp_us=1000,
                buttons=int(ButtonFlag.A | ButtonFlag.RIGHT_SHOULDER),
                right_trigger=255,
                left_stick_x=20000,
                transport=TransportMode.WIFI_UDP,
            )
            client.sendto(pkt1.to_binary(), addr)
            server.poll_once(wait_timeout=0.1)
            assert sink.applied_count == 1
            assert sink.last_state is not None and sink.last_state[0] == int(
                ButtonFlag.A | ButtonFlag.RIGHT_SHOULDER
            )

            # Send duplicate (seq=1) -> dropped
            client.sendto(pkt1.to_binary(), addr)
            server.poll_once(wait_timeout=0.05)
            assert sink.applied_count == 1
            assert server.processor.stats.dropped_duplicate == 1

            # Send newer (seq=3) then stale (seq=2) -> seq=2 dropped
            pkt3 = GamepadPacket(sequence=3, timestamp_us=3000, buttons=int(ButtonFlag.X))
            pkt2 = GamepadPacket(sequence=2, timestamp_us=2000, buttons=int(ButtonFlag.Y))
            client.sendto(pkt3.to_binary(), addr)
            client.sendto(pkt2.to_binary(), addr)
            server.poll_once(wait_timeout=0.05)
            assert sink.applied_count == 2
            assert server.processor.stats.dropped_stale == 1

            # Send PING -> expect PONG with matching sequence and timestamp
            ping = GamepadPacket(sequence=99, timestamp_us=987654, packet_type=PacketType.PING)
            client.sendto(ping.to_binary(), addr)
            server.poll_once(wait_timeout=0.05)
            reply, _ = client.recvfrom(2048)
            pong, is_json = decode_packet(reply)
            assert not is_json
            assert pong.packet_type == PacketType.PONG
            assert pong.sequence == 99
            assert pong.timestamp_us == 987654

            # Send explicit RESET -> neutral state
            rst = GamepadPacket.neutral(sequence=4, packet_type=PacketType.RESET)
            client.sendto(rst.to_binary(), addr)
            server.poll_once(wait_timeout=0.05)
            assert sink.last_state == (0, 0, 0, 0, 0, 0, 0)
    finally:
        server.stop()


def test_latency_stats_calculation() -> None:
    stats = compute_stats([1.0, 2.0, 3.0, 4.0, 5.0], sent=5)
    assert stats["loss_pct"] == 0.0
    assert stats["min_ms"] == 1.0
    assert stats["p50_ms"] == 3.0
    assert stats["p95_ms"] > 4.5
    assert stats["jitter_ms"] >= 0.0


def test_udp_auto_discovery_reply() -> None:
    import json

    sink = DryRunGamepadSink(deadzone=0.08, log_changes=False)
    server = UDPGamepadServer(sink=sink, host="127.0.0.1", port=0, timeout_seconds=0.5)
    server.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(1.0)
            client.sendto(b"GP_DISCOVER", ("127.0.0.1", server.bound_port))
            server.poll_once(wait_timeout=0.1)
            raw, _ = client.recvfrom(1024)
            data = json.loads(raw.decode("utf-8"))
            assert data["magic"] == "GP_SERVER"
            assert data["port"] == server.bound_port
            assert server.processor.stats.discoveries == 1
    finally:
        server.stop()


def test_web_gamepad_http_and_state() -> None:
    import threading
    import urllib.request

    from server import PacketProcessor
    from web_gamepad import WebGamepadServer

    sink = DryRunGamepadSink(deadzone=0.08, log_changes=False)
    proc = PacketProcessor(sink=sink, timeout_seconds=1.5)
    srv = WebGamepadServer(processor=proc, host="127.0.0.1", port=0)
    srv.start()
    assert srv._sock is not None
    port = int(srv._sock.getsockname()[1])
    stop_evt = threading.Event()
    srv.stop()

    srv = WebGamepadServer(processor=proc, host="127.0.0.1", port=port)
    thread = threading.Thread(target=srv.serve_until_stopped, args=(stop_evt,), daemon=True)
    thread.start()
    try:
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2).read().decode("utf-8")
        assert "Gamepad Bridge" in html and "apple-touch-icon" in html
        icon = urllib.request.urlopen(f"http://127.0.0.1:{port}/icon.png", timeout=2).read()
        assert icon[:8] == b"\x89PNG\r\n\x1a\n"
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/state",
            data=b'{"type":"state","seq":5,"buttons":4096,"lt":0,"rt":255,"lx":0,"ly":0,"rx":0,"ry":0}',
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        resp = urllib.request.urlopen(req, timeout=2).read()
        assert b'"ok":true' in resp
        assert proc.stats.accepted >= 1
    finally:
        stop_evt.set()
        thread.join(timeout=2.0)


def test_udp_rumble_packet_forward() -> None:
    sink = DryRunGamepadSink(deadzone=0.08, log_changes=False)
    server = UDPGamepadServer(sink=sink, host="127.0.0.1", port=0, timeout_seconds=0.5)
    server.start()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(1.0)
            addr = ("127.0.0.1", server.bound_port)
            hello = GamepadPacket.neutral(sequence=0, packet_type=PacketType.HELLO)
            client.sendto(hello.to_binary(), addr)
            server.poll_once(wait_timeout=0.1)
            # Drain HELLO ack
            client.recvfrom(2048)

            # Forward a dual-motor rumble command (large=220, small=140)
            assert server.send_rumble(220, 140) is True
            raw, _ = client.recvfrom(2048)
            pkt, is_json = decode_packet(raw)
            assert not is_json
            assert pkt.packet_type == PacketType.RUMBLE
            assert pkt.left_trigger == 220
            assert pkt.right_trigger == 140
    finally:
        server.stop()
