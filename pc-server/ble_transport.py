"""Bleak-based BLE GATT client transport for receiving iOS GamepadController packets.

Architecture note:
    On iOS, CoreBluetooth exposes a custom GATT peripheral service
    (BLE_SERVICE_UUID) and notifies 32-byte binary packets on BLE_INPUT_CHAR_UUID.
    On Windows 10/11, `bleak` uses the WinRT Bluetooth LE backend to scan,
    connect, and subscribe to those notifications.
"""

from __future__ import annotations

import asyncio
import logging
import threading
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
            f"BLE module 'bleak' (or its WinRT backend) is unavailable. Error: {exc}"
        ) from exc
    return BleakClient, BleakScanner


async def run_ble_client(
    processor: PacketProcessor,
    device_name: str = "GamepadController",
    device_address: str | None = None,
    scan_timeout: float = 6.0,
    stop_event: threading.Event | None = None,
) -> None:
    """Scan for the iOS BLE peripheral and stream GATT input notifications into processor."""
    BleakClient, BleakScanner = _import_bleak()

    def _should_stop() -> bool:
        return stop_event is not None and stop_event.is_set()

    disconnected_event = asyncio.Event()

    def _on_disconnect(_client: Any) -> None:
        logger.warning("BLE peripheral disconnected — resetting virtual controller to neutral.")
        processor.sink.reset()
        processor.validator.reset()
        processor.last_client_label = None
        disconnected_event.set()

    def _on_notification(_sender: Any, data: bytearray) -> None:
        processor.handle_raw(bytes(data))

    logger.info(
        "Scanning for iPhone BLE gamepad (name=%r, service=%s)...",
        device_name,
        BLE_SERVICE_UUID,
    )

    try:
        while not _should_stop():
            target = None
            try:
                if device_address:
                    target = await BleakScanner.find_device_by_address(
                        device_address, timeout=scan_timeout
                    )
                else:
                    discovered = await BleakScanner.discover(timeout=scan_timeout, return_adv=True)
                    if _should_stop():
                        break
                    nearby_names: list[str] = []
                    for dev, adv_data in discovered.values():
                        adv_name = (adv_data.local_name or dev.name or "").strip()
                        service_uuids = [u.upper() for u in (adv_data.service_uuids or [])]
                        if adv_name:
                            nearby_names.append(adv_name)
                        if (
                            BLE_SERVICE_UUID.upper() in service_uuids
                            or device_name.lower() in adv_name.lower()
                            or "gamepad" in adv_name.lower()
                        ):
                            target = dev
                            break
                    if target is None and nearby_names:
                        sample = ", ".join(sorted(set(nearby_names))[:6])
                        logger.info("BLE scan saw devices (no match yet): %s", sample)
            except OSError as exc:
                raise BLEUnavailableError(
                    "Bluetooth adapter is turned off or unavailable on this PC. "
                    f"Turn on Bluetooth in Windows Settings. ({exc})"
                ) from exc
            except Exception as exc:
                # WinRT throws BleakError / COMError when Bluetooth radio is disabled.
                raise BLEUnavailableError(f"BLE scan failed: {exc}") from exc

            if target is None:
                logger.warning(
                    "iPhone BLE gamepad not found yet. Open the iPhone app, pick Bluetooth, "
                    "keep screen on. Retrying..."
                )
                for _ in range(15):
                    if _should_stop():
                        break
                    await asyncio.sleep(0.1)
                continue

            disconnected_event.clear()
            logger.info("Connecting to BLE device: %s (%s)", target.name, target.address)
            try:
                async with BleakClient(
                    target, disconnected_callback=_on_disconnect, timeout=12.0
                ) as client:
                    if _should_stop():
                        break
                    await client.start_notify(BLE_INPUT_CHAR_UUID, _on_notification)
                    processor.last_client_label = f"BLE: {target.name or target.address}"
                    logger.info(
                        "BLE connected to %s! Streaming inputs...",
                        target.name or target.address,
                    )
                    while not disconnected_event.is_set() and not _should_stop():
                        processor.check_watchdog()
                        await asyncio.sleep(0.1)
                    try:
                        await client.stop_notify(BLE_INPUT_CHAR_UUID)
                    except Exception:
                        pass
            except Exception as exc:
                logger.warning("BLE connection error: %s — retrying...", exc)
                processor.sink.reset()
                processor.last_client_label = None
                for _ in range(15):
                    if _should_stop():
                        break
                    await asyncio.sleep(0.1)
    except asyncio.CancelledError:
        logger.info("BLE transport cancelled.")
    finally:
        processor.last_client_label = None
        processor.sink.reset()


def run_ble_blocking(
    processor: PacketProcessor,
    device_name: str = "GamepadController",
    device_address: str | None = None,
    scan_timeout: float = 6.0,
    stop_event: threading.Event | None = None,
) -> None:
    """Synchronous entry point for the BLE transport loop."""
    try:
        asyncio.run(
            run_ble_client(
                processor=processor,
                device_name=device_name,
                device_address=device_address,
                scan_timeout=scan_timeout,
                stop_event=stop_event,
            )
        )
    except KeyboardInterrupt:
        logger.info("BLE shutdown requested (Ctrl+C).")
