# Gamepad Bridge — iPhone Virtual Xbox 360 Controller

Turn your iPhone (landscape) into a low-latency virtual **Xbox 360 controller** on Windows via **ViGEmBus**, supporting three selectable transports:

- **Wi-Fi (UDP)** — lowest setup overhead over your local LAN (port `5005`)
- **USB (Wired)** — ultra-stable UDP over iPhone USB Tethering (plus an optional TCP→UDP bridge helper)
- **Bluetooth (BLE)** — CoreBluetooth GATT peripheral ↔ Windows `bleak` WinRT client
- **Optional PC Audio Stream (UDP)** — WASAPI loopback audio on a separate port (`5008`), disabled by default

---

## Monorepo Layout

| Path | Description |
|------|-------------|
| [`protocol/`](protocol/) | Shared 32-byte little-endian binary wire spec (`CRC-16`), JSON debug mode, `TransportMode` enum, Python & Swift codecs, and loopback tests. |
| [`pc-server/`](pc-server/) | Python Windows server (`vgamepad` / `ViGEmBus`), non-blocking UDP listener, RFC 1982 sequence validation, BLE client (`bleak`), USB helper, PyInstaller build script. |
| [`ios-controller/`](ios-controller/) | SwiftUI + UIKit multi-touch landscape iOS app with dark glassmorphic HUD, Edit Layout inspector & presets, transport switcher, haptics, and persistence. |
| [`tools/`](tools/) | `latency_probe.py` (UDP p50/p95/p99 RTT & RFC 3550 jitter probe) and server integration tests. |
| [`.github/workflows/`](.github/workflows/) | Automated CI producing `GamepadServer.exe` (`windows-latest`) and `GamepadController-unsigned.ipa` (`macos-latest`). |

---

## 1. Windows Setup (ViGEmBus + Firewall)

### Install ViGEmBus Driver
`vgamepad` requires the **ViGEmBus** kernel driver to emulate an Xbox 360 controller:
1. Download the latest installer from: https://github.com/nefarius/ViGEmBus/releases
2. Install `ViGEmBus_Setup_*.exe` and reboot Windows if prompted.
3. Verify it appears under **Device Manager → System devices → Virtual Gamepad Emulation Bus**.

> You can always test networking without ViGEmBus using `--test-dry-run`.

### Allow UDP Port `5005` in Windows Firewall
Run PowerShell **as Administrator**:

```powershell
New-NetFirewallRule `
  -DisplayName "GamepadBridge UDP 5005" `
  -Direction Inbound `
  -Protocol UDP `
  -LocalPort 5005 `
  -Action Allow `
  -Profile Private
```

> Make sure your Wi-Fi network profile in Windows is set to **Private** (not Public).

When using PC audio streaming, also allow inbound UDP port `5008`:

```powershell
New-NetFirewallRule `
  -DisplayName "GamepadBridge Audio UDP 5008" `
  -Direction Inbound `
  -Protocol UDP `
  -LocalPort 5008 `
  -Action Allow `
  -Profile Private
```

### Wi-Fi AP Isolation & Troubleshooting
If your iPhone cannot reach the PC over Wi-Fi:
- Check your router settings and **disable AP/Client Isolation** (or Guest Wi-Fi isolation), which blocks direct LAN device-to-device UDP packets.
- Confirm both devices are on the same subnet (e.g. `192.168.1.x`).
- Test reachability and jitter using:
  ```powershell
  python tools\latency_probe.py --host <PC_IP> --port 5005 --count 100
  ```

---

## 2. Running the PC Server

### Using the Prebuilt `.exe` Artifact
Download `GamepadServer-windows-x64` from the repository's **GitHub Actions** artifacts:

```powershell
# Default Wi-Fi UDP on 0.0.0.0:5005
.\GamepadServer.exe

# Custom port, deadzone, and transport
.\GamepadServer.exe --port 5005 --deadzone 0.08 --transport wifi

# USB Wired mode
.\GamepadServer.exe --transport usb --port 5005

# Bluetooth LE GATT mode (requires bleak & Windows BLE adapter)
.\GamepadServer.exe --transport ble

# Dry-run without ViGEmBus (logs decoded controller state changes)
.\GamepadServer.exe --test-dry-run --json-debug

# Optional CLI audio streaming on UDP 5008; normally use the GUI checkbox instead
.\GamepadServer.exe --audio-stream
```

### Running or Building from Source
```powershell
cd pc-server
pip install -r requirements.txt

# Quick run
.\run_server.bat --test-dry-run

# Optional CLI audio streaming; normally use the GUI checkbox instead
.\run_server.bat --audio-stream

# Build standalone GamepadServer.exe
.\build_exe.bat
```

---

## 3. USB Wired Setup (IP Detection)

1. Connect the iPhone to your Windows PC via Lightning / USB-C cable.
2. Enable **Personal Hotspot → Allow Others to Join** on iPhone (Apple Mobile Device Ethernet / RNDIS driver is installed with iTunes or Apple Devices app).
3. Run the detector helper on Windows to print the exact USB subnet IP:
   ```powershell
   python pc-server\usb_bridge_helper.py
   ```
   Typically the iPhone is `172.20.10.1` and Windows receives `172.20.10.2` (highlighted in the helper output).
4. In the iOS app **Settings → Transport Mode → USB Wired**, verify or override **Target PC IP** and tap **Apply & Reconnect**.

If USB tethering is disabled by policy, you can use `iproxy` / `usbmuxd` port forwarding paired with the built-in TCP→UDP bridge:
```powershell
python pc-server\usb_bridge_helper.py --bridge --listen-port 5006 --udp-port 5005
```

---

## 4. Bluetooth (BLE) Notes & iOS Limitations

- The iOS app acts as a **BLE GATT Peripheral** (`CBPeripheralManager`), advertising service UUID `7E400001-B5A3-F393-E0A9-E50E24DCCA9E` under local name `GamepadController`.
- The Windows PC server uses **`bleak`** (WinRT backend on Windows 10/11) to discover and subscribe to the 32-byte binary input characteristic (`7E400002-B5A3-F393-E0A9-E50E24DCCA9E`).
- **If Bluetooth / WinRT is unavailable**, `GamepadServer` prints a clear warning and automatically falls back to Wi-Fi UDP.
- **iOS BLE limitations to expect:**
  - CoreBluetooth **stops advertising** as soon as the app is backgrounded or the screen locks (the app already keeps the screen awake via `isIdleTimerDisabled`).
  - BLE connection intervals (typically 11.25–15 ms on iOS) yield lower throughput than Wi-Fi/USB UDP, so the iOS app throttles BLE notifications (default **60 Hz**, configurable 15–90 Hz in Settings) while still sending button-edge and neutral-reset packets immediately.
  - Wi-Fi UDP or USB Wired is recommended for competitive shooters/fighters; BLE is convenient when no shared Wi-Fi or cable is available.

---

## 5. Installing the Unsigned iOS `.ipa` Artifact

Download `GamepadController-ios-unsigned-ipa` from **GitHub Actions** artifacts (`GamepadController-unsigned.ipa`). Because it is built with `CODE_SIGNING_ALLOWED=NO`, install it using any standard sideloading tool:
- **AltStore / SideStore** (recommended, refreshes automatically over Wi-Fi)
- **Sideloadly** (Windows/macOS with a free Apple ID)
- **Xcode** (open `ios-controller/GamepadController.xcodeproj`, pick your Personal Team under *Signing & Capabilities*, and run directly on your iPhone)

### iOS App Highlights
- **Dark Glassmorphic HUD:** Ambient radial glow, crisp SF Symbol icons, active-press glow/scale feedback, and safe-area-aware landscape layout.
- **Top Status Bar:** Live connection pill, transport badge (`WI-FI` / `USB` / `BLE`), smoothed RTT readout, one-tap Reconnect, Edit Layout toggle, and Settings.
- **Simultaneous Multi-Touch:** UIKit `UITouch`-identity overlay strictly separated from Edit Mode gestures so analog sticks, triggers, D-pad, and ABXY/PlayStation buttons never conflict or stick.
- **Edit Layout Inspector:** Drag to move, optional pinch (`MagnificationGesture`) to resize, scale slider (`0.6x–1.8x`), opacity slider (`0.3–1.0`), fine nudge arrows, snap-to-grid overlay, visibility toggle, **Reset**, **Save / Done**, and presets (**Default**, **Football / PES**, **Action / Shooter**) persisted via `Codable` in `UserDefaults`.
- **No Stuck Keys:** Resets all inputs to neutral on disconnect, transport switch, backgrounding, app termination, and server watchdog timeout (`1.5s`).

---

## 6. Protocol & Tooling Verification

Enable **Stream PC Audio to iPhone** in the Windows **SERVER MODE & OPTIONS** section, then toggle
**Stream PC Audio** in iOS Settings. Choose **Low (40 ms)**, **Balanced (80 ms)**, or
**Stable (150 ms)** buffering. The feature is off by default and uses its own UDP port `5008`,
separate from gamepad/rumble ports such as `5005` or `5007`. The stream is mono 24 kHz signed
16-bit PCM in 10 ms frames, handled by independent capture and playback queues.

```bash
# Lint Python code
ruff check protocol pc-server tools

# Run protocol loopback tests (binary, JSON, CRC-16, RFC 1982 wrap, UDP)
python3 protocol/loopback_test.py

# Run integration tests (deadzones, sequence rejection, ping/pong, reset)
pytest -v

# Measure loopback UDP RTT & RFC 3550 jitter
python3 tools/latency_probe.py --self-test --count 100
```

See [`protocol/PROTOCOL.md`](protocol/PROTOCOL.md) for byte-level wire offsets and BLE UUIDs.
