#!/usr/bin/env python3
"""USB Tethering gateway detector and optional local TCP->UDP bridge helper.

When an iPhone connects to Windows via USB with Personal Hotspot enabled,
Windows creates an Apple Mobile Device Ethernet (RNDIS) adapter whose IPv4
range is typically 172.20.10.x (iPhone gateway is commonly 172.20.10.1 and
the Windows PC receives an address such as 172.20.10.2..14).

This helper prints detected candidate PC IPs for entering in the iOS app
(USB Wired mode) and can optionally bridge a local TCP stream (e.g., over
iproxy/usbmuxd port forwarding) to the local UDP GamepadServer port.
"""

from __future__ import annotations

import argparse
import logging
import socket
import struct

logger = logging.getLogger("usb_bridge_helper")


def detect_local_ipv4_addresses() -> list[str]:
    """Return non-loopback IPv4 addresses bound to local interfaces."""
    candidates: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = str(info[4][0])
            if not ip.startswith("127."):
                candidates.add(ip)
    except OSError:
        pass

    # Probe default route IP without sending traffic.
    for target in ("172.20.10.1", "8.8.8.8"):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.connect((target, 80))
                ip = sock.getsockname()[0]
                if not ip.startswith("127."):
                    candidates.add(ip)
        except OSError:
            pass

    return sorted(candidates, key=lambda ip: (not ip.startswith("172.20.10."), ip))


def run_tcp_to_udp_bridge(listen_host: str, listen_port: int, udp_host: str, udp_port: int) -> None:
    """Bridge length-prefixed (uint16 LE) TCP frames into UDP datagrams.

    Useful with usbmuxd / `iproxy 5005 5005` on systems where USB tethering is
    disabled or firewalled.
    """
    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as srv:
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind((listen_host, listen_port))
        srv.listen(1)
        logger.info(
            "USB TCP->UDP bridge listening on %s:%d -> udp://%s:%d",
            listen_host,
            listen_port,
            udp_host,
            udp_port,
        )
        while True:
            conn, addr = srv.accept()
            logger.info("Bridge client connected: %s", addr)
            with conn:
                while True:
                    hdr = _recv_exact(conn, 2)
                    if not hdr:
                        break
                    (length,) = struct.unpack("<H", hdr)
                    if length == 0 or length > 4096:
                        logger.warning("Invalid frame length %d; closing stream", length)
                        break
                    payload = _recv_exact(conn, length)
                    if not payload:
                        break
                    udp_sock.sendto(payload, (udp_host, udp_port))
            logger.info("Bridge client disconnected: %s", addr)


def _recv_exact(conn: socket.socket, n: int) -> bytes | None:
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="USB Tethering IP helper & TCP->UDP bridge")
    parser.add_argument("--bridge", action="store_true", help="Run local TCP->UDP bridge")
    parser.add_argument("--listen-host", default="127.0.0.1")
    parser.add_argument("--listen-port", type=int, default=5006)
    parser.add_argument("--udp-host", default="127.0.0.1")
    parser.add_argument("--udp-port", type=int, default=5005)
    args = parser.parse_args()

    ips = detect_local_ipv4_addresses()
    print("Detected candidate PC IPv4 addresses:")
    if not ips:
        print("  (none detected)")
    for ip in ips:
        tag = "  <-- likely iPhone USB Tethering" if ip.startswith("172.20.10.") else ""
        print(f"  - {ip}{tag}")

    if args.bridge:
        try:
            run_tcp_to_udp_bridge(args.listen_host, args.listen_port, args.udp_host, args.udp_port)
        except KeyboardInterrupt:
            print("\nBridge stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
