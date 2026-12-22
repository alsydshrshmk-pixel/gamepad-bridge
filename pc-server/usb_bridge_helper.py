#!/usr/bin/env python3
"""USB Tethering gateway detector, smart LAN IP classifier, and TCP->UDP bridge helper.

When an iPhone connects to Windows via USB with Personal Hotspot enabled,
Windows creates an Apple Mobile Device Ethernet (RNDIS) adapter whose IPv4
range is typically 172.20.10.x (iPhone gateway is 172.20.10.1 and Windows
receives an address in 172.20.10.2..14).
"""

from __future__ import annotations

import argparse
import ipaddress
import logging
import socket
import struct
from dataclasses import dataclass

logger = logging.getLogger("usb_bridge_helper")


@dataclass(frozen=True)
class NetworkSummary:
    """Categorized local IPv4 addresses for unambiguous display in the GUI."""

    lan_ips: list[str]
    usb_ips: list[str]
    other_ips: list[str]

    @property
    def primary_lan_ip(self) -> str | None:
        return self.lan_ips[0] if self.lan_ips else (self.other_ips[0] if self.other_ips else None)

    @property
    def primary_usb_ip(self) -> str | None:
        return self.usb_ips[0] if self.usb_ips else None

    @property
    def all_ips(self) -> list[str]:
        return [*self.lan_ips, *self.usb_ips, *self.other_ips]


def _is_likely_virtual_ip(ip_str: str) -> bool:
    """Heuristically detect VirtualBox/Hyper-V/WSL/Docker/APIPA ranges."""
    if ip_str.startswith("169.254."):
        return True
    if ip_str.startswith("192.168.56.") or ip_str.startswith("192.168.137."):
        return True
    try:
        addr = ipaddress.IPv4Address(ip_str)
        # Docker / WSL / Hyper-V default bridge subnets in 172.16.0.0/12 (excluding 172.20.10.x)
        if addr in ipaddress.IPv4Network("172.16.0.0/12") and not ip_str.startswith("172.20.10."):
            return True
    except ValueError:
        return True
    return False


def _route_ip_towards(target: str) -> str | None:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((target, 80))
            ip = sock.getsockname()[0]
            if ip and not ip.startswith("127.") and ip != "0.0.0.0":
                return ip
    except OSError:
        return None
    return None


def detect_network_summary() -> NetworkSummary:
    """Return categorized Wi-Fi/LAN, USB Tethering, and other local IPv4 addresses."""
    all_found: set[str] = set()
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
            ip = str(info[4][0])
            if not ip.startswith("127.") and ip != "0.0.0.0":
                all_found.add(ip)
    except OSError:
        pass

    default_route_ip = _route_ip_towards("8.8.8.8") or _route_ip_towards("1.1.1.1")
    if default_route_ip:
        all_found.add(default_route_ip)

    usb_route_ip = _route_ip_towards("172.20.10.1")
    if usb_route_ip and usb_route_ip.startswith("172.20.10."):
        all_found.add(usb_route_ip)

    lan_ips: list[str] = []
    usb_ips: list[str] = []
    other_ips: list[str] = []

    for ip in sorted(all_found):
        if ip.startswith("172.20.10."):
            usb_ips.append(ip)
        elif ip == default_route_ip and not _is_likely_virtual_ip(ip):
            lan_ips.insert(0, ip)
        elif (ip.startswith("192.168.") or ip.startswith("10.")) and not _is_likely_virtual_ip(ip):
            lan_ips.append(ip)
        else:
            other_ips.append(ip)

    return NetworkSummary(lan_ips=lan_ips, usb_ips=usb_ips, other_ips=other_ips)


def detect_local_ipv4_addresses() -> list[str]:
    """Return prioritized non-loopback IPv4 addresses (LAN first, then USB, then other)."""
    summary = detect_network_summary()
    return summary.all_ips


def run_tcp_to_udp_bridge(listen_host: str, listen_port: int, udp_host: str, udp_port: int) -> None:
    """Bridge length-prefixed (uint16 LE) TCP frames into UDP datagrams."""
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

    summary = detect_network_summary()
    print("Wi-Fi / LAN IPv4 addresses:")
    for ip in summary.lan_ips or ["(none)"]:
        print(f"  - {ip}")
    print("iPhone USB Tethering IPv4 addresses (172.20.10.x):")
    for ip in summary.usb_ips or ["(not detected — connect USB & enable Personal Hotspot)"]:
        print(f"  - {ip}")
    if summary.other_ips:
        print("Other / Virtual adapters:")
        for ip in summary.other_ips:
            print(f"  - {ip}")

    if args.bridge:
        try:
            run_tcp_to_udp_bridge(args.listen_host, args.listen_port, args.udp_host, args.udp_port)
        except KeyboardInterrupt:
            print("\nBridge stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
