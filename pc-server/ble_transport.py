"""Bleak-based BLE GATT client transport for receiving iOS GamepadController packets.

Architecture note:
    On iOS, CoreBluetooth exposes a custom GATT peripheral service
    (BLE_SERVICE_UUID) and notifies 32-byte binary packets on BLE_INPUT_CHAR_UUID.
    On Windows 10/11, `bleak` uses the WinRT Bluetooth LE backend to scan,
    connect, and subscribe to those notifications.

Dependencies:
    pip install bleak
    Windows requires a Bluetooth 4.0+ LE adapter with the Bluetooth Support Service running.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from server import PacketProcessor

from protocol import BLE_INPUT_CHAR_UUID, BLE_SERVICE_UUID

logger = logging.getLogger(__name__)


class BLEUnavailableError(RuntimeError):
    """Raised when bleak or a compatible Bluetooth LE / WinRT adapter is unavailable."""


def _import_bleak() -> tuple[Any, Any]:
    try:
        from bleak import BleakClient, BleakScanner  # type: ignore[import-not-found]
    except ImportError as exc:
        raise BLEUnavailableError(
            "Optional dependency 'bleak' is not installed. "
            "Install it with: pip install bleak\n"
            "Falling back to Wi-Fi/USB UDP transport."
        ) from exc
    return BleakClient, BleakScanner


async def run_ble_client(
    processor: PacketProcessor,
    device_name: str = "GamepadController",
    device_address: str | None = None,
    scan_timeout: float = 10.0,
) -> None:
    """Scan for the iOS BLE peripheral and stream GATT input notifications into processor."""
    BleakClient, BleakScanner = _import_bleak()

    stop_event = asyncio.Event()
    disconnected_event = asyncio.Event()

    def _on_disconnect(_client: Any) -> None:
        logger.warning("BLE peripheral disconnected — resetting virtual controller to neutral.")
        processor.sink.reset()
        processor.validator.reset()
        disconnected_event.set()

    def _on_notification(_sender: Any, data: bytearray) -> None:
        processor.handle_raw(bytes(data))

    logger.info(
        "Scanning for BLE gamepad (service=%s, name~=%r, timeout=%.1fs)...",
        BLE_SERVICE_UUID,
        device_name,
        scan_timeout,
    )

    try:
        while not stop_event.is_set():
            target = None
            if device_address:
                target = await BleakScanner.find_device_by_address(
                    device_address, timeout=scan_timeout
                )
            else:
                discovered = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
                for dev, adv_data in discovered.values():
                    adv_name = (adv_data.local_name or dev.name or "").strip()
                    service_uuids = [u.upper() for u in (adv_data.service_uuids or [])]
                    if (
                        BLE_SERVICE_UUID.upper() in service_uuids
                        or device_name.lower() in adv_name.lower()
                    ):
                        target = dev
                        break

            if target is None:
                logger.warning(
                    "No matching BLE gamepad found. Make sure the iOS app is open in "
                    "Bluetooth mode (advertising stops when backgrounded). Retrying..."
                )
                await asyncio.sleep(2.0)
                continue

            disconnected_event.clear()
            logger.info("Connecting to BLE device: %s (%s)", target.name, target.address)
            try:
                async with BleakClient(
                    target, disconnected_callback=_on_disconnect
                ) as client:
                    await client.start_notify(BLE_INPUT_CHAR_UUID, _on_notification)
                    logger.info(
                        "Subscribed to BLE input characteristic %s. Streaming...",
                        BLE_INPUT_CHAR_UUID,
                    )
                    while not disconnected_event.is_set() and not stop_event.is_set():
                        processor.check_watchdog()
                        await asyncio.sleep(0.1)
                    try:
                        await client.stop_notify(BLE_INPUT_CHAR_UUID)
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("BLE connection error: %s — retrying in 2s.", exc)
                processor.sink.reset()
                await asyncio.sleep(2.0)
    except OSError as exc:
        raise BLEUnavailableError(
            "Bluetooth LE / WinRT adapter is unavailable or Bluetooth is disabled. "
            f"Enable Bluetooth in Windows Settings and retry. Underlying error: {exc}"
        ) from exc
    except asyncio.CancelledError:
        logger.info("BLE transport cancelled.")
    finally:
        processor.sink.reset()


def run_ble_blocking(
    processor: PacketProcessor,
    device_name: str = "GamepadController",
    device_address: str | None = None,
    scan_timeout: float = 10.0,
) -> None:
    """Synchronous entry point for the BLE transport loop."""
    try:
        asyncio.run(
            run_ble_client(
                processor=processor,
                device_name=device_name,
                device_address=device_address,
                scan_timeout=scan_timeout,
            )
        )
    except KeyboardInterrupt:
        logger.info("BLE shutdown requested (Ctrl+C).")
