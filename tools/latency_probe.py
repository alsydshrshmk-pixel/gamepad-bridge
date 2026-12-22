#!/usr/bin/env python3
"""UDP latency and jitter probe for Gamepad Bridge.

Sends PING packets using the shared binary (or JSON) wire protocol to a running
GamepadServer instance (or a built-in loopback echo server with --self-test) and
reports min, avg, p50, p95, p99 RTT, RFC 3550 jitter, and packet loss.
"""

from __future__ import annotations

import argparse
import math
import socket
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from protocol import (  # noqa: E402
    DEFAULT_UDP_PORT,
    GamepadPacket,
    PacketType,
    TransportMode,
    decode_packet,
    monotonic_us,
)


def percentile(sorted_values: list[float], pct: float) -> float:
    """Compute linear-interpolated percentile (pct in 0..100)."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return sorted_values[low]
    weight = rank - low
    return sorted_values[low] * (1.0 - weight) + sorted_values[high] * weight


def compute_stats(rtts_ms: list[float], sent: int) -> dict[str, float]:
    """Return summary latency, RFC 3550 jitter, and packet-loss metrics."""
    if not rtts_ms:
        return {
            "sent": float(sent),
            "received": 0.0,
            "loss_pct": 100.0 if sent > 0 else 0.0,
            "min_ms": 0.0,
            "avg_ms": 0.0,
            "p50_ms": 0.0,
            "p95_ms": 0.0,
            "p99_ms": 0.0,
            "max_ms": 0.0,
            "jitter_ms": 0.0,
        }

    # RFC 3550 smoothed inter-packet delay variation (jitter)
    jitter = 0.0
    prev_rtt = rtts_ms[0]
    for rtt in rtts_ms[1:]:
        diff = abs(rtt - prev_rtt)
        jitter += (diff - jitter) / 16.0
        prev_rtt = rtt

    s = sorted(rtts_ms)
    loss_pct = ((sent - len(rtts_ms)) / sent * 100.0) if sent > 0 else 0.0
    return {
        "sent": float(sent),
        "received": float(len(rtts_ms)),
        "loss_pct": loss_pct,
        "min_ms": s[0],
        "avg_ms": sum(s) / len(s),
        "p50_ms": percentile(s, 50.0),
        "p95_ms": percentile(s, 95.0),
        "p99_ms": percentile(s, 99.0),
        "max_ms": s[-1],
        "jitter_ms": jitter,
    }


def _run_echo_server(sock: socket.socket, stop_event: threading.Event) -> None:
    sock.settimeout(0.1)
    while not stop_event.is_set():
        try:
            data, addr = sock.recvfrom(2048)
        except TimeoutError:
            continue
        except OSError:
            break
        try:
            pkt, is_json = decode_packet(data)
        except Exception:
            continue
        if pkt.packet_type == PacketType.PING:
            pong = GamepadPacket(
                sequence=pkt.sequence,
                timestamp_us=pkt.timestamp_us,
                packet_type=PacketType.PONG,
                transport=pkt.transport,
            )
            sock.sendto(pong.to_json() if is_json else pong.to_binary(), addr)


def run_probe(
    host: str,
    port: int,
    count: int = 100,
    interval_ms: float = 10.0,
    timeout_s: float = 0.25,
    use_json: bool = False,
    transport: TransportMode = TransportMode.WIFI_UDP,
) -> dict[str, float]:
    """Send `count` PING packets and return computed RTT/jitter stats."""
    rtts_ms: list[float] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(timeout_s)
        for seq in range(1, count + 1):
            t_send = monotonic_us()
            ping = GamepadPacket(
                sequence=seq,
                timestamp_us=t_send,
                packet_type=PacketType.PING,
                transport=transport,
            )
            wire = ping.to_json() if use_json else ping.to_binary()
            sock.sendto(wire, (host, port))

            deadline = time.monotonic() + timeout_s
            while time.monotonic() < deadline:
                remaining = max(0.001, deadline - time.monotonic())
                sock.settimeout(remaining)
                try:
                    data, _ = sock.recvfrom(2048)
                    decoded, _ = decode_packet(data)
                except (TimeoutError, OSError):
                    break
                except Exception:
                    continue
                if decoded.packet_type == PacketType.PONG and decoded.sequence == seq:
                    rtt_ms = (monotonic_us() - decoded.timestamp_us) / 1000.0
                    rtts_ms.append(max(0.0, rtt_ms))
                    break

            if seq < count and interval_ms > 0:
                time.sleep(interval_ms / 1000.0)

    return compute_stats(rtts_ms, sent=count)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure UDP RTT, p50/p95 latency, and jitter.")
    parser.add_argument("--host", default="127.0.0.1", help="Target server IP (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_UDP_PORT, help="Target UDP port")
    parser.add_argument(
        "--count", type=int, default=100, help="Number of ping probes (default: 100)"
    )
    parser.add_argument(
        "--interval-ms",
        type=float,
        default=10.0,
        help="Delay between probes in milliseconds (default: 10.0)",
    )
    parser.add_argument("--timeout", type=float, default=0.25, help="Per-packet timeout (seconds)")
    parser.add_argument("--json", action="store_true", help="Use JSON debug packet encoding")
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Spawn an in-process UDP echo server on localhost and verify the probe.",
    )
    args = parser.parse_args(argv)

    if args.self_test:
        stop_event = threading.Event()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as echo_sock:
            echo_sock.bind(("127.0.0.1", 0))
            port = echo_sock.getsockname()[1]
            thread = threading.Thread(
                target=_run_echo_server, args=(echo_sock, stop_event), daemon=True
            )
            thread.start()
            try:
                stats = run_probe(
                    host="127.0.0.1",
                    port=port,
                    count=min(args.count, 50),
                    interval_ms=2.0,
                    timeout_s=args.timeout,
                    use_json=args.json,
                )
            finally:
                stop_event.set()
                thread.join(timeout=1.0)
    else:
        stats = run_probe(
            host=args.host,
            port=args.port,
            count=args.count,
            interval_ms=args.interval_ms,
            timeout_s=args.timeout,
            use_json=args.json,
        )

    fmt = "JSON" if args.json else "binary"
    print(f"Gamepad Bridge UDP Latency Probe ({fmt}, target={args.host}:{args.port})")
    print(
        f"  Packets : sent={int(stats['sent'])} received={int(stats['received'])} "
        f"loss={stats['loss_pct']:.1f}%"
    )
    print(
        f"  RTT (ms): min={stats['min_ms']:.3f} avg={stats['avg_ms']:.3f} "
        f"p50={stats['p50_ms']:.3f} p95={stats['p95_ms']:.3f} "
        f"p99={stats['p99_ms']:.3f} max={stats['max_ms']:.3f}"
    )
    print(f"  Jitter  : {stats['jitter_ms']:.3f} ms (RFC 3550)")
    return 0 if stats["received"] > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
