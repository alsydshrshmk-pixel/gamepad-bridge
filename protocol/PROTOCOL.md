# Gamepad Bridge Wire Protocol (v1)

This document defines the shared wire protocol used across the iOS SwiftUI controller and the Windows Python ViGEmBus server.

## Transport Modes (`TransportMode`)

| Enum Value | Wire Name   | CLI Flag | Description                                |
|------------|-------------|----------|--------------------------------------------|
| `0`        | `wifiUDP`   | `wifi`   | Direct UDP datagrams over local Wi-Fi LAN  |
| `1`        | `usbWired`  | `usb`    | UDP over iPhone USB Tethering (or bridge)  |
| `2`        | `bluetooth` | `ble`    | BLE GATT notifications/writes (throttled)  |

## Binary Packet Format (32 bytes, Little-Endian)

Default UDP port: **`5005`** (`0.0.0.0:5005`).
mDNS / Bonjour service type: **`_gamepadbridge._udp`**.

| Offset | Size | Type      | Field           | Range / Notes                                  |
|--------|------|-----------|-----------------|------------------------------------------------|
| 0      | 2    | `char[2]` | `magic`         | ASCII `"GP"` (`0x47`, `0x50`)                  |
| 2      | 1    | `uint8`   | `version`       | `1`                                            |
| 3      | 1    | `uint8`   | `packet_type`   | `1=STATE, 2=PING, 3=PONG, 4=RESET, 5=HELLO, 6=RUMBLE, 7=MOUSE, 8=SYSTEM_CMD, 9=SYSTEM_STATUS` |
| 4      | 1    | `uint8`   | `transport`     | `0=wifiUDP, 1=usbWired, 2=bluetooth`           |
| 5      | 1    | `uint8`   | `flags`         | `0x01`=neutral reset (or `MouseAction` / `SystemCommand` code) |
| 6      | 2    | `uint16`  | `buttons`       | XInput-compatible 16-bit bitmask               |
| 8      | 4    | `uint32`  | `sequence`      | Monotonic counter (RFC 1982 wrap comparison)   |
| 12     | 8    | `uint64`  | `timestamp_us`  | Sender monotonic timestamp in microseconds     |
| 20     | 1    | `uint8`   | `left_trigger`  | `0..255` (also rumble large motor / status on) |
| 21     | 1    | `uint8`   | `right_trigger` | `0..255` (also rumble small motor / status ok) |
| 22     | 2    | `int16`   | `left_stick_x`  | `-32768..32767` (right = positive; mouse `dx`) |
| 24     | 2    | `int16`   | `left_stick_y`  | `-32768..32767` (up = positive; mouse `dy`)    |
| 26     | 2    | `int16`   | `right_stick_x` | `-32768..32767` (right = positive)             |
| 28     | 2    | `int16`   | `right_stick_y` | `-32768..32767` (up = positive; wheel `delta`) |
| 30     | 2    | `uint16`  | `crc16_ccitt`   | CRC-16-CCITT (`poly=0x1021, init=0xFFFF`)      |

Python struct format: `<2sBBBBHIQBBhhhhH`.

## Extended Packet Types

### `RUMBLE` (`0x06`, `"rumble"`, PC → Client)
- `left_trigger`: large (low-frequency) motor intensity `0..255`.
- `right_trigger`: small (high-frequency) motor intensity `0..255`.

### `MOUSE` (`0x07`, `"mouse"`, Client → PC)
Bypasses `SequenceValidator` so cursor gestures never interfere with gamepad state tracking.
Executed on Windows via Win32 `SendInput`.

| `flags` (`MouseAction`) | Payload Fields                     | Gesture                      |
|-------------------------|------------------------------------|------------------------------|
| `0` (`MOVE`)            | `left_stick_x=dx`, `left_stick_y=dy` | Single-finger drag         |
| `1` (`LEFT_CLICK`)      | —                                  | Single-finger tap            |
| `2` (`RIGHT_CLICK`)     | —                                  | Two-finger tap               |
| `3` (`SCROLL`)          | `right_stick_y=wheel_delta`        | Two-finger vertical drag     |

### `SYSTEM_CMD` (`0x08`, `"system_cmd"`, Client → PC) & `SYSTEM_STATUS` (`0x09`, `"system_status"`, PC → Client)
Bypasses `SequenceValidator`. Server executes the requested PC action and replies immediately with `SYSTEM_STATUS`:

| `flags` (`SystemCommand`) | Action                                                            |
|---------------------------|-------------------------------------------------------------------|
| `1` (`GAME_BAR`)          | Short tap: sends `Win + G` to open/toggle Windows Xbox Game Bar   |
| `2` (`TOGGLE_GAME_MODE`)  | Long press: toggles `AutoGameModeEnabled` in `HKCU\Software\Microsoft\GameBar` |

`SYSTEM_STATUS` echoes `sequence`, `timestamp_us`, and `flags`, with:
- `left_trigger`: `1` = Game Mode ON, `0` = Game Mode OFF.
- `right_trigger`: `1` = command succeeded, `0` = unsupported or failed.

## Button Bitmask (`ButtonFlag` / XInput `wButtons`)

| Bitmask  | Xbox Label | PlayStation Label |
|----------|------------|-------------------|
| `0x0001` | DPAD_UP    | D-Pad Up          |
| `0x0002` | DPAD_DOWN  | D-Pad Down        |
| `0x0004` | DPAD_LEFT  | D-Pad Left        |
| `0x0008` | DPAD_RIGHT | D-Pad Right       |
| `0x0010` | START      | Options           |
| `0x0020` | BACK       | Share / Select    |
| `0x0040` | LEFT_THUMB | L3                |
| `0x0080` | RIGHT_THUMB| R3                |
| `0x0100` | LB (L1)    | L1                |
| `0x0200` | RB (R1)    | R1                |
| `0x0400` | GUIDE      | PS                |
| `0x1000` | A          | Cross (×)         |
| `0x2000` | B          | Circle (○)        |
| `0x4000` | X          | Square (□)        |
| `0x8000` | Y          | Triangle (△)      |

## JSON Debug Mode

Any datagram whose first non-whitespace byte is `{` is parsed as UTF-8 JSON:

```json
{
  "magic": "GP",
  "version": 1,
  "type": "state",
  "transport": "wifiUDP",
  "flags": 0,
  "seq": 42,
  "ts_us": 1734884668123456,
  "buttons": 4096,
  "lt": 0,
  "rt": 255,
  "lx": -12000,
  "ly": 32767,
  "rx": 0,
  "ry": 0
}
```

## BLE GATT Profile

- **Service UUID:** `7E400001-B5A3-F393-E0A9-E50E24DCCA9E`
- **Input Characteristic (WriteWithoutResponse / Notify):** `7E400002-B5A3-F393-E0A9-E50E24DCCA9E`
- **Ping/Status Characteristic (Read / Write / Notify):** `7E400003-B5A3-F393-E0A9-E50E24DCCA9E`

iOS acts as the GATT peripheral (`CBPeripheralManager`) and notifies the PC (`bleak` client) with 32-byte binary frames throttled to avoid saturating BLE connection intervals.

## Optional PC Audio Stream (UDP)

When enabled in the Windows GUI (or with the optional `GamepadServer --audio-stream` CLI flag),
PC loopback audio uses UDP port `5008`, separate from gamepad/rumble ports. The iOS client sends
`GPA1ON` to start and `GPA1OFF` to stop.
The server replies with `GPA1OK` or `GPA1ER` followed by a UTF-8 error message.

Audio data is stereo 48 kHz signed 16-bit little-endian interleaved PCM. Each datagram contains
5 ms (240-frame, 960-byte) audio chunks and is prefixed with the four-byte ASCII magic `GPA1`
and a big-endian `uint32` sequence number. The complete UDP payload is 968 bytes, below the
1200-byte maximum. The audio path is opt-in and does not use the gamepad packet format.

When **Mute PC speakers during stream** is enabled (default ON), `pc-server/audio_router.py`
never mutes the physical default playback endpoint directly (which would cause WASAPI loopback
to capture silence). Instead, if a virtual playback sink (e.g., `CABLE Input (VB-Audio Virtual Cable)`)
is installed, it temporarily switches Windows' default playback device to that sink, captures
loopback audio from it, and unconditionally restores the original physical device when streaming
stops, the client disconnects, or the server exits.
