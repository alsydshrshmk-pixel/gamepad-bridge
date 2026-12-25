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


class _FakePCInput:
    def __init__(self) -> None:
        self.events: list[tuple[object, ...]] = []
        self.game_mode_enabled = True

    def move_mouse(self, dx: int, dy: int) -> None:
        self.events.append(("move", dx, dy))

    def left_click(self) -> None:
        self.events.append(("left_click",))

    def right_click(self) -> None:
        self.events.append(("right_click",))

    def scroll_wheel(self, delta: int) -> None:
        self.events.append(("scroll", delta))

    def send_game_bar(self) -> tuple[bool, str]:
        self.events.append(("game_bar",))
        return True, "Opened Game Bar"

    def toggle_game_mode(self) -> tuple[bool, bool, str]:
        self.game_mode_enabled = not self.game_mode_enabled
        self.events.append(("toggle_game_mode", self.game_mode_enabled))
        return True, self.game_mode_enabled, f"Game Mode: {self.game_mode_enabled}"


def test_mouse_and_system_cmd_packets_bypass_sequence() -> None:
    from server import PacketProcessor

    from protocol import MouseAction, SystemCommand

    sink = DryRunGamepadSink(deadzone=0.08, log_changes=False)
    fake_input = _FakePCInput()
    proc = PacketProcessor(sink=sink, timeout_seconds=1.5, pc_input=fake_input)

    # Establish gamepad sequence at 50
    state_pkt = GamepadPacket(sequence=50, timestamp_us=100, buttons=int(ButtonFlag.A))
    accepted, _, _ = proc.handle_raw(state_pkt.to_binary())
    assert accepted is not None and proc.stats.accepted == 1

    # MOUSE packets with lower sequence numbers must still execute immediately.
    move_pkt = GamepadPacket(
        sequence=1,
        timestamp_us=101,
        packet_type=PacketType.MOUSE,
        flags=int(MouseAction.MOVE),
        left_stick_x=15,
        left_stick_y=-12,
    )
    left_pkt = GamepadPacket(
        sequence=1,
        timestamp_us=102,
        packet_type=PacketType.MOUSE,
        flags=int(MouseAction.LEFT_CLICK),
    )
    right_pkt = GamepadPacket(
        sequence=2,
        timestamp_us=103,
        packet_type=PacketType.MOUSE,
        flags=int(MouseAction.RIGHT_CLICK),
    )
    scroll_pkt = GamepadPacket(
        sequence=3,
        timestamp_us=104,
        packet_type=PacketType.MOUSE,
        flags=int(MouseAction.SCROLL),
        right_stick_y=120,
    )
    for pkt in (move_pkt, left_pkt, right_pkt, scroll_pkt):
        res, _, reply = proc.handle_raw(pkt.to_binary())
        assert res is not None and reply is None
    assert proc.stats.mouse_events == 4

    # Game Bar (short tap -> Win+G)
    gb_pkt = GamepadPacket(
        sequence=10,
        timestamp_us=200,
        packet_type=PacketType.SYSTEM_CMD,
        flags=int(SystemCommand.GAME_BAR),
    )
    _, is_json, reply = proc.handle_raw(gb_pkt.to_json())
    assert is_json and reply is not None
    status_gb, _ = decode_packet(reply)
    assert status_gb.packet_type == PacketType.SYSTEM_STATUS
    assert status_gb.flags == int(SystemCommand.GAME_BAR)
    assert status_gb.right_trigger == 1

    # Game Mode toggle (long press -> flips registry state ON -> OFF -> ON)
    gm_pkt = GamepadPacket(
        sequence=11,
        timestamp_us=300,
        packet_type=PacketType.SYSTEM_CMD,
        flags=int(SystemCommand.TOGGLE_GAME_MODE),
    )
    _, _, reply_off = proc.handle_raw(gm_pkt.to_binary())
    assert reply_off is not None
    st_off, _ = decode_packet(reply_off)
    assert st_off.packet_type == PacketType.SYSTEM_STATUS
    assert st_off.left_trigger == 0  # OFF
    assert st_off.right_trigger == 1

    _, _, reply_on = proc.handle_raw(gm_pkt.to_binary())
    assert reply_on is not None
    st_on, _ = decode_packet(reply_on)
    assert st_on.left_trigger == 1  # ON
    assert st_on.right_trigger == 1

    assert fake_input.events == [
        ("move", 15, -12),
        ("left_click",),
        ("right_click",),
        ("scroll", 120),
        ("game_bar",),
        ("toggle_game_mode", False),
        ("toggle_game_mode", True),
    ]
    assert proc.stats.system_cmds == 3
    # Confirm gamepad sequence validator was unaffected.
    assert proc.validator.last_sequence == 50


class _FakeAudioBackend:
    def __init__(self, default_id: str, devices: list[tuple[str, str]]) -> None:
        from audio_router import RenderDevice

        self.devices = [RenderDevice(device_id=d_id, name=name) for d_id, name in devices]
        self.default_id = default_id
        self.switches: list[str] = []

    def get_default_render_device(self):
        return next((d for d in self.devices if d.device_id == self.default_id), None)

    def list_render_devices(self):
        return list(self.devices)

    def set_default_render_device(self, device_id: str) -> bool:
        if not any(d.device_id == device_id for d in self.devices):
            return False
        self.default_id = device_id
        self.switches.append(device_id)
        return True


def test_audio_router_virtual_sink_switch_and_restore() -> None:
    from audio_router import VB_CABLE_HINT, AudioRouteManager, is_virtual_audio_sink

    assert is_virtual_audio_sink("CABLE Input (VB-Audio Virtual Cable)") is True
    assert is_virtual_audio_sink("VoiceMeeter Input (VB-Audio VoiceMeeter VAIO)") is True
    assert is_virtual_audio_sink("CABLE Output (VB-Audio Virtual Cable)") is False
    assert is_virtual_audio_sink("Realtek High Definition Audio Speakers") is False

    # Case 1: virtual cable installed -> switches & idempotently restores
    backend = _FakeAudioBackend(
        default_id="speakers-1",
        devices=[
            ("speakers-1", "Speakers (Realtek Audio)"),
            ("vb-in-1", "CABLE Input (VB-Audio Virtual Cable)"),
        ],
    )
    mgr = AudioRouteManager(backend=backend)
    switched, target_name, hint = mgr.activate_virtual_route()
    assert switched is True
    assert target_name == "CABLE Input (VB-Audio Virtual Cable)"
    assert hint is None
    assert backend.default_id == "vb-in-1"
    assert mgr.is_switched is True

    assert mgr.restore() is True
    assert backend.default_id == "speakers-1"
    assert mgr.is_switched is False
    # Second restore is a safe no-op
    assert mgr.restore() is False
    assert backend.switches == ["vb-in-1", "speakers-1"]

    # Case 2: no virtual cable -> stays on speakers and returns non-blocking hint
    no_vb_backend = _FakeAudioBackend(
        default_id="speakers-1",
        devices=[("speakers-1", "Speakers (Realtek Audio)")],
    )
    mgr_no_vb = AudioRouteManager(backend=no_vb_backend)
    switched, target_name, hint = mgr_no_vb.activate_virtual_route()
    assert switched is False
    assert target_name == "Speakers (Realtek Audio)"
    assert hint == VB_CABLE_HINT
    assert no_vb_backend.switches == []
