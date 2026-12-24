#!/usr/bin/env python3
"""CLI entry point for Gamepad Bridge PC Server (Windows ViGEmBus / dry-run)."""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path


def _ensure_import_paths() -> None:
    """Allow running from source or as a PyInstaller --onefile bundle."""
    if getattr(sys, "frozen", False):
        bundle_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        if str(bundle_dir) not in sys.path:
            sys.path.insert(0, str(bundle_dir))
    else:
        server_dir = Path(__file__).resolve().parent
        repo_root = server_dir.parent
        for path in (str(repo_root), str(server_dir)):
            if path not in sys.path:
                sys.path.insert(0, path)


_ensure_import_paths()

from audio_stream import AUDIO_PORT, AudioUDPServer  # noqa: E402
from ble_transport import BLEUnavailableError, run_ble_blocking  # noqa: E402
from gamepad_bridge import ViGEmUnavailableError, create_gamepad_sink  # noqa: E402
from server import PacketProcessor, UDPGamepadServer  # noqa: E402

from protocol import DEFAULT_UDP_PORT, TransportMode  # noqa: E402


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="GamepadServer",
        description="Virtual Xbox 360 PC server for the iOS GamepadController app.",
    )
    parser.add_argument(
        "--bind",
        default="0.0.0.0",
        help="UDP bind address (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_UDP_PORT,
        help=f"UDP listen port (default: {DEFAULT_UDP_PORT})",
    )
    parser.add_argument(
        "--audio-stream",
        action="store_true",
        help="Enable the optional PC audio stream control/data socket.",
    )
    parser.add_argument(
        "--audio-port",
        type=int,
        default=AUDIO_PORT,
        help=f"Audio stream UDP port (default: {AUDIO_PORT})",
    )
    parser.add_argument(
        "--deadzone",
        type=float,
        default=0.08,
        help="Radial analog stick deadzone 0.0..0.5 (default: 0.08)",
    )
    parser.add_argument(
        "--transport",
        choices=("wifi", "usb", "ble"),
        default="wifi",
        help="Active transport mode: wifi (UDP), usb (tethered UDP), or ble (GATT)",
    )
    parser.add_argument(
        "--test-dry-run",
        action="store_true",
        help="Run without ViGEmBus and log decoded controller state transitions.",
    )
    parser.add_argument(
        "--json-debug",
        action="store_true",
        help="Log decoded JSON/binary packets verbosely for debugging.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=1.5,
        help="Seconds of silence before resetting virtual controller to neutral (default: 1.5)",
    )
    parser.add_argument(
        "--ble-device-name",
        default="GamepadController",
        help="BLE advertising name filter for --transport ble (default: GamepadController)",
    )
    parser.add_argument(
        "--ble-address",
        default=None,
        help="Optional explicit BLE MAC/UUID address for --transport ble",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable DEBUG logging.",
    )
    args = parser.parse_args(argv)
    if not (0.0 <= args.deadzone <= 0.5):
        parser.error("--deadzone must be between 0.0 and 0.5")
    if not (1 <= args.port <= 65535):
        parser.error("--port must be between 1 and 65535")
    if not (1 <= args.audio_port <= 65535):
        parser.error("--audio-port must be between 1 and 65535")
    if args.audio_stream and args.audio_port == args.port:
        parser.error("--audio-port must be different from the gamepad --port")
    return args


def main(argv: list[str] | None = None) -> int:
    # PyInstaller --noconsole sets stdout/stderr to None on Windows.
    if sys.stdout is None:
        import os

        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        import os

        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    raw_argv = sys.argv[1:] if argv is None else argv
    if not raw_argv or raw_argv == ["--minimized"]:
        try:
            from gui import launch_gui

            return launch_gui(start_minimized="--minimized" in raw_argv)
        except Exception as exc:
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            )
            logging.getLogger("GamepadServer").warning(
                "GUI unavailable (%s); falling back to CLI mode.", exc
            )

    args = parse_args(raw_argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    logger = logging.getLogger("GamepadServer")
    mode = TransportMode.from_name(args.transport)

    active_udp: list[UDPGamepadServer | None] = [None]

    def _on_rumble(large_motor: int, small_motor: int) -> None:
        srv = active_udp[0]
        if srv is not None:
            srv.send_rumble(large_motor, small_motor)

    try:
        sink = create_gamepad_sink(
            deadzone=args.deadzone,
            dry_run=args.test_dry_run,
            on_rumble=_on_rumble,
        )
    except ViGEmUnavailableError as exc:
        logger.error("%s", exc)
        logger.error("Tip: Re-run with --test-dry-run to test networking without ViGEmBus.")
        return 2

    audio_server = (
        AudioUDPServer(host=args.bind, port=args.audio_port) if args.audio_stream else None
    )
    try:
        if audio_server is not None:
            audio_server.start()

        if mode == TransportMode.BLUETOOTH:
            processor = PacketProcessor(
                sink=sink,
                timeout_seconds=args.timeout,
                json_debug=args.json_debug,
            )
            try:
                run_ble_blocking(
                    processor=processor,
                    device_name=args.ble_device_name,
                    device_address=args.ble_address,
                )
                return 0
            except BLEUnavailableError as exc:
                logger.warning("%s", exc)
                logger.warning("Falling back to Wi-Fi UDP listener on %s:%d.", args.bind, args.port)
                mode = TransportMode.WIFI_UDP

        server = UDPGamepadServer(
            sink=sink,
            host=args.bind,
            port=args.port,
            transport_mode=mode,
            timeout_seconds=args.timeout,
            json_debug=args.json_debug,
        )
        active_udp[0] = server
        try:
            server.run_forever()
        except OSError as exc:
            logger.error("Failed to bind UDP %s:%d: %s", args.bind, args.port, exc)
            sink.close()
            return 1
        return 0
    except OSError as exc:
        logger.error("Failed to bind audio UDP %s:%d: %s", args.bind, args.audio_port, exc)
        sink.close()
        return 1
    finally:
        if audio_server is not None:
            audio_server.stop()


if __name__ == "__main__":
    raise SystemExit(main())
