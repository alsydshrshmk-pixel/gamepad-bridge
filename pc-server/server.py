"""Non-blocking UDP server with auto-discovery, sequence validation, RTT ping/pong, and watchdog."""

from __future__ import annotations

import json
import logging
import selectors
import socket
import time
from dataclasses import dataclass

from gamepad_bridge import GamepadSink
from pc_input import (
    PCInputBackend,
    create_pc_input_backend,
    dispatch_mouse_action,
    dispatch_system_command,
)

from protocol import (
    DEFAULT_UDP_PORT,
    FLAG_NEUTRAL_RESET,
    GamepadPacket,
    PacketError,
    PacketType,
    SequenceValidator,
    SystemCommand,
    TransportMode,
    decode_packet,
)

logger = logging.getLogger(__name__)

DISCOVERY_MAGIC = b"GP_DISCOVER"


@dataclass
class ServerStats:
    received: int = 0
    accepted: int = 0
    dropped_invalid: int = 0
    dropped_stale: int = 0
    dropped_duplicate: int = 0
    resyncs: int = 0
    pings: int = 0
    resets: int = 0
    watchdog_resets: int = 0
    discoveries: int = 0
    mouse_events: int = 0
    system_cmds: int = 0


class PacketProcessor:
    """Transport-agnostic packet validator and virtual controller dispatcher."""

    def __init__(
        self,
        sink: GamepadSink,
        timeout_seconds: float = 1.5,
        json_debug: bool = False,
        pc_input: PCInputBackend | None = None,
    ) -> None:
        self.sink = sink
        self.pc_input: PCInputBackend = pc_input or create_pc_input_backend()
        self.timeout_seconds = max(0.25, timeout_seconds)
        self.json_debug = json_debug
        self.validator = SequenceValidator()
        self.stats = ServerStats()
        self.last_packet_time: float | None = None
        self.last_packet: GamepadPacket | None = None
        self.last_client_label: str | None = None
        self._active_neutral = True

    def is_client_active(self, stale_after: float = 3.0) -> bool:
        if self.last_packet_time is None:
            return False
        return (time.monotonic() - self.last_packet_time) <= stale_after

    def handle_raw(self, raw: bytes) -> tuple[GamepadPacket | None, bool, bytes | None]:
        """Process raw binary/JSON bytes.

        Returns (accepted_packet_or_none, is_json, optional_reply_bytes).
        """
        self.stats.received += 1
        try:
            packet, is_json = decode_packet(raw)
        except PacketError as exc:
            self.stats.dropped_invalid += 1
            logger.debug("Dropped malformed packet (%d bytes): %s", len(raw), exc)
            return None, False, None

        if self.json_debug:
            fmt = "JSON" if is_json else "BIN"
            logger.info("[%s] %s", fmt, packet.to_dict())

        # PING bypasses sequence rejection so RTT measurements always respond immediately.
        if packet.packet_type == PacketType.PING:
            self.stats.pings += 1
            self.last_packet_time = time.monotonic()
            pong = GamepadPacket(
                sequence=packet.sequence,
                timestamp_us=packet.timestamp_us,
                packet_type=PacketType.PONG,
                transport=packet.transport,
            )
            return packet, is_json, pong.to_json() if is_json else pong.to_binary()

        # HELLO resets sequence tracking for a fresh client session and sends ACK via PONG.
        if packet.packet_type == PacketType.HELLO:
            self.validator.reset()
            self.sink.reset()
            self._active_neutral = True
            self.last_packet_time = time.monotonic()
            self.last_packet = GamepadPacket.neutral(
                sequence=packet.sequence,
                transport=packet.transport,
                packet_type=PacketType.RESET,
            )
            ack = GamepadPacket(
                sequence=packet.sequence,
                timestamp_us=packet.timestamp_us,
                packet_type=PacketType.PONG,
                transport=packet.transport,
            )
            return packet, is_json, ack.to_json() if is_json else ack.to_binary()

        # Touchpad mouse commands execute immediately without disrupting gamepad sequence tracking.
        if packet.packet_type == PacketType.MOUSE:
            self.stats.mouse_events += 1
            self.last_packet_time = time.monotonic()
            dispatch_mouse_action(
                self.pc_input,
                action_code=packet.flags,
                dx=packet.left_stick_x,
                dy=packet.left_stick_y,
                scroll_delta=packet.right_stick_y,
            )
            return packet, is_json, None

        # Windows Game Bar (Win+G) / Game Mode toggle commands reply with SYSTEM_STATUS.
        if packet.packet_type == PacketType.SYSTEM_CMD:
            self.stats.system_cmds += 1
            self.last_packet_time = time.monotonic()
            ok, game_mode_on, msg = dispatch_system_command(self.pc_input, packet.flags)
            if packet.flags == int(SystemCommand.TOGGLE_GAME_MODE):
                logger.info("System command TOGGLE_GAME_MODE -> %s (ok=%s)", msg, ok)
            else:
                logger.info("System command %d -> %s (ok=%s)", packet.flags, msg, ok)
            status = GamepadPacket(
                sequence=packet.sequence,
                timestamp_us=packet.timestamp_us,
                packet_type=PacketType.SYSTEM_STATUS,
                transport=packet.transport,
                flags=packet.flags,
                left_trigger=1 if game_mode_on else 0,
                right_trigger=1 if ok else 0,
            )
            return packet, is_json, status.to_json() if is_json else status.to_binary()

        # Explicit RESET always neutralizes the controller immediately.
        if packet.packet_type == PacketType.RESET or (packet.flags & FLAG_NEUTRAL_RESET):
            self.stats.resets += 1
            self.validator.reset()
            self.sink.reset()
            self._active_neutral = True
            self.last_packet_time = time.monotonic()
            self.last_packet = packet
            return packet, is_json, None

        # Reject stale or duplicate STATE packets.
        if not self.validator.accept(packet.sequence):
            self.stats.dropped_stale = self.validator.dropped_stale
            self.stats.dropped_duplicate = self.validator.dropped_duplicate
            return None, is_json, None

        self.stats.resyncs = self.validator.resyncs
        self.stats.accepted += 1
        self.sink.apply(packet)
        self.last_packet_time = time.monotonic()
        self.last_packet = packet
        self._active_neutral = (
            packet.buttons == 0
            and packet.left_trigger == 0
            and packet.right_trigger == 0
            and packet.left_stick_x == 0
            and packet.left_stick_y == 0
            and packet.right_stick_x == 0
            and packet.right_stick_y == 0
        )
        return packet, is_json, None

    def check_watchdog(self) -> bool:
        """Reset gamepad to neutral if no packets arrived within timeout_seconds."""
        if self._active_neutral or self.last_packet_time is None:
            return False
        if (time.monotonic() - self.last_packet_time) >= self.timeout_seconds:
            logger.warning(
                "No packets received for %.2fs — resetting virtual controller to neutral.",
                self.timeout_seconds,
            )
            self.sink.reset()
            self.validator.reset()
            self.last_packet = None
            self._active_neutral = True
            self.stats.watchdog_resets += 1
            return True
        return False


class UDPGamepadServer:
    """Non-blocking UDP listener bound to 0.0.0.0:<port> with auto-discovery beacon."""

    def __init__(
        self,
        sink: GamepadSink,
        host: str = "0.0.0.0",
        port: int = DEFAULT_UDP_PORT,
        transport_mode: TransportMode = TransportMode.WIFI_UDP,
        timeout_seconds: float = 1.5,
        json_debug: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.transport_mode = transport_mode
        self.processor = PacketProcessor(
            sink=sink,
            timeout_seconds=timeout_seconds,
            json_debug=json_debug,
        )
        self._sock: socket.socket | None = None
        self._selector = selectors.DefaultSelector()
        self._running = False
        self._last_client: tuple[str, int] | None = None
        self._hostname = socket.gethostname()

    @property
    def bound_port(self) -> int:
        if self._sock is None:
            return self.port
        return int(self._sock.getsockname()[1])

    def _discovery_reply(self) -> bytes:
        payload = {
            "magic": "GP_SERVER",
            "version": 1,
            "name": self._hostname,
            "port": self.bound_port,
        }
        return json.dumps(payload, separators=(",", ":")).encode("utf-8")

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        except OSError:
            pass
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 262_144)
        except OSError:
            pass
        sock.bind((self.host, self.port))
        # On Windows, disable ICMP Port Unreachable -> WSAECONNRESET (10054) errors on UDP sockets.
        if hasattr(socket, "SIO_UDP_CONNRESET"):
            try:
                sock.ioctl(socket.SIO_UDP_CONNRESET, False)  # type: ignore[attr-defined]
            except OSError:
                pass
        sock.setblocking(False)
        self._sock = sock
        self._selector.register(sock, selectors.EVENT_READ)
        self._running = True
        logger.info(
            "Listening on UDP %s:%d (mode=%s, auto-discovery=ON).",
            self.host,
            self.bound_port,
            self.transport_mode.wire_name,
        )

    def poll_once(self, wait_timeout: float = 0.05) -> int:
        """Process all currently queued datagrams without blocking gameplay."""
        if self._sock is None:
            return 0
        processed = 0
        events = self._selector.select(timeout=wait_timeout)
        for _key, _mask in events:
            while True:
                try:
                    data, addr = self._sock.recvfrom(4096)
                except BlockingIOError:
                    break
                except OSError as exc:
                    logger.debug("UDP recvfrom error: %s", exc)
                    break

                # Fast path: respond to iPhone Auto-Find broadcast/subnet discovery probes.
                if data.startswith(DISCOVERY_MAGIC):
                    self.processor.stats.discoveries += 1
                    try:
                        self._sock.sendto(self._discovery_reply(), addr)
                        logger.info("Replied to auto-discovery probe from %s:%d", addr[0], addr[1])
                    except OSError as exc:
                        logger.debug("Failed to send discovery reply to %s: %s", addr, exc)
                    processed += 1
                    continue

                if self._last_client != addr:
                    if self._last_client is not None:
                        logger.info("Active client switched: %s -> %s", self._last_client, addr)
                        self.processor.validator.reset()
                    else:
                        logger.info("iPhone connected from %s:%d", addr[0], addr[1])
                    self._last_client = addr
                    self.processor.last_client_label = f"{addr[0]}:{addr[1]}"

                _pkt, _is_json, reply = self.processor.handle_raw(data)
                if reply is not None:
                    try:
                        self._sock.sendto(reply, addr)
                    except OSError as exc:
                        logger.debug("Failed to send UDP reply to %s: %s", addr, exc)
                processed += 1

        self.processor.check_watchdog()
        return processed

    def send_rumble(self, large_motor: int, small_motor: int) -> bool:
        """Immediately send a dual-motor RUMBLE packet to the active UDP client."""
        sock = self._sock
        addr = self._last_client
        if sock is None or addr is None:
            return False
        lm = max(0, min(255, int(large_motor)))
        sm = max(0, min(255, int(small_motor)))
        pkt = GamepadPacket(
            sequence=0,
            timestamp_us=0,
            left_trigger=lm,
            right_trigger=sm,
            packet_type=PacketType.RUMBLE,
            transport=self.transport_mode,
        )
        try:
            sock.sendto(pkt.to_binary(), addr)
            return True
        except OSError as exc:
            logger.debug("Failed to send rumble packet to %s: %s", addr, exc)
            return False

    def run_forever(self) -> None:
        self.start()
        try:
            while self._running:
                self.poll_once(wait_timeout=0.05)
        except KeyboardInterrupt:
            logger.info("Shutdown requested (Ctrl+C).")
        finally:
            self.stop()

    def stop(self) -> None:
        self._running = False
        if self._sock is not None:
            try:
                self._selector.unregister(self._sock)
            except Exception:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        self._selector.close()
        self.processor.sink.close()
        stats = self.processor.stats
        logger.info(
            "Server stopped. rx=%d accepted=%d stale=%d dup=%d invalid=%d watchdog=%d",
            stats.received,
            stats.accepted,
            stats.dropped_stale,
            stats.dropped_duplicate,
            stats.dropped_invalid,
            stats.watchdog_resets,
        )
