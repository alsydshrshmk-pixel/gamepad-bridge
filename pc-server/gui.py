#!/usr/bin/env python3
"""Polished Tkinter desktop GUI for Gamepad Bridge PC Server (Windows ViGEmBus)."""

from __future__ import annotations

import atexit
import json
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import scrolledtext, ttk

from audio_stream import AUDIO_PORT, AudioUDPServer
from ble_transport import BLEUnavailableError, run_ble_blocking
from gamepad_bridge import ViGEmUnavailableError, create_gamepad_sink
from server import PacketProcessor, UDPGamepadServer
from usb_bridge_helper import NetworkSummary, detect_network_summary
from web_gamepad import DEFAULT_WEB_PORT, WebGamepadServer, resource_path

from protocol import DEFAULT_UDP_PORT, ButtonFlag, TransportMode

# Dark HUD palette matching the iOS app
BG_ROOT = "#0A0E16"
BG_CARD = "#121A27"
BG_INPUT = "#0C121B"
BORDER = "#223047"
FG_TEXT = "#EAF0F9"
FG_MUTED = "#8FA1BA"
ACCENT_CYAN = "#33D6FA"
ACCENT_GREEN = "#2EE090"
ACCENT_AMBER = "#FFBE3B"
ACCENT_RED = "#FF5C6C"

VIGEMBUS_URL = "https://github.com/nefarius/ViGEmBus/releases/latest"
FIREWALL_RULE_NAME = "GamepadBridge UDP"
LEGACY_GAMEPAD_PORT = 5007
STARTUP_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
STARTUP_APP_NAME = "GamepadBridge"


def _get_startup_command() -> str:
    """Return the command line to launch GamepadBridge minimized on Windows login."""
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    script = Path(__file__).resolve().parent / "main.py"
    return f'"{sys.executable}" "{script}" --minimized'


def _is_startup_enabled() -> bool:
    """Return True if GamepadBridge is registered in HKCU Run."""
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, STARTUP_APP_NAME)
            return True
    except OSError:
        return False


def _set_startup_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable or disable automatic launch at Windows login (no admin required)."""
    if sys.platform != "win32":
        return False, "Start with Windows is only available on Windows."
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, STARTUP_REG_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(key, STARTUP_APP_NAME, 0, winreg.REG_SZ, _get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, STARTUP_APP_NAME)
                except FileNotFoundError:
                    pass
        msg = "Enabled Start with Windows." if enabled else "Disabled Start with Windows."
        return True, msg
    except OSError as exc:
        return False, f"Could not update startup setting: {exc}"


def _config_path() -> Path:
    appdata = os.environ.get("APPDATA")
    base = Path(appdata) / "GamepadBridge" if appdata else Path.home() / ".gamepad_bridge"
    return base / "config.json"


def _load_config() -> dict[str, object]:
    path = _config_path()
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def _save_config(cfg: dict[str, object]) -> None:
    path = _config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception:
        pass


def _check_vigembus_status() -> tuple[bool, str]:
    """Check whether vgamepad and the ViGEmBus driver are available."""
    try:
        import vgamepad as vg  # type: ignore[import-not-found]
    except ImportError:
        return False, "vgamepad library not installed"
    try:
        pad = vg.VX360Gamepad()
        pad.reset()
        del pad
        return True, "Ready"
    except Exception as exc:
        return False, f"Driver missing ({exc})"


def _check_firewall_rule(port: int) -> bool | None:
    """Return True if rule exists, False if missing, None if non-Windows/unknown."""
    if sys.platform != "win32":
        return None
    rule_name = f"{FIREWALL_RULE_NAME} {port}"
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
            capture_output=True,
            text=True,
            timeout=4,
            creationflags=flags,
        )
        return res.returncode == 0 and rule_name.lower() in res.stdout.lower()
    except Exception:
        return None


def _add_firewall_rule_elevated(port: int, web_port: int = DEFAULT_WEB_PORT) -> tuple[bool, str]:
    """Request UAC elevation to allow the gamepad, legacy, audio, and web ports."""
    if sys.platform != "win32":
        return False, "Firewall helper is only available on Windows."
    udp_ports = list(dict.fromkeys((port, LEGACY_GAMEPAD_PORT, AUDIO_PORT)))
    web_rule_name = f"GamepadBridge Web {web_port}"
    udp_commands = [
        f'Start-Process netsh -ArgumentList \'advfirewall firewall add rule name="'
        f'{FIREWALL_RULE_NAME} {udp_port}" dir=in action=allow protocol=UDP '
        f"localport={udp_port} profile=any' -Verb RunAs -Wait"
        for udp_port in udp_ports
    ]
    web_command = (
        f'Start-Process netsh -ArgumentList \'advfirewall firewall add rule '
        f'name="{web_rule_name}" dir=in action=allow protocol=TCP '
        f"localport={web_port} profile=any' -Verb RunAs -Wait"
    )
    ps_cmd = "; ".join(
        udp_commands + [web_command]
    )
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            timeout=45,
            creationflags=flags,
        )
        if res.returncode == 0:
            return (
                True,
                f"Opened UDP {', '.join(map(str, udp_ports))} and Web TCP {web_port} "
                "in Windows Firewall.",
            )
        return False, res.stderr.strip() or "Firewall rule cancelled or failed."
    except Exception as exc:
        return False, f"Could not add firewall rule: {exc}"


class _QueueLogHandler(logging.Handler):
    """Thread-safe logging handler pushing formatted records into a Queue."""

    def __init__(self, out_queue: queue.Queue[str]) -> None:
        super().__init__()
        self._queue = out_queue
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._queue.put_nowait(self.format(record))
        except Exception:
            pass


class GamepadServerGUI:
    """Self-contained Tkinter GUI with smart IP detection, firewall fix, BLE stop, and live HUD."""

    def __init__(self, root: tk.Tk, start_minimized: bool = False) -> None:
        self.root = root
        self.root.title("Gamepad Bridge — PC Server")
        self.root.geometry("640x770")
        self.root.minsize(580, 680)
        self.root.configure(bg=BG_ROOT)
        self._header_logo: tk.PhotoImage | None = None
        self._apply_window_icon()

        self._log_queue: queue.Queue[str] = queue.Queue()
        self._log_handler = _QueueLogHandler(self._log_queue)
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(self._log_handler)

        cfg = _load_config()
        self._transport_var = tk.StringVar(value=str(cfg.get("transport", "wifi")))
        self._port_var = tk.StringVar(value=str(cfg.get("port", DEFAULT_UDP_PORT)))
        self._web_port_var = tk.StringVar(value=str(cfg.get("web_port", DEFAULT_WEB_PORT)))
        self._deadzone_var = tk.DoubleVar(value=float(cfg.get("deadzone", 0.08)))
        self._dry_run_var = tk.BooleanVar(value=bool(cfg.get("dry_run", False)))
        self._stream_audio_var = tk.BooleanVar(value=bool(cfg.get("stream_pc_audio", False)))
        self._mute_pc_speakers_var = tk.BooleanVar(value=bool(cfg.get("mute_pc_speakers", True)))
        self._run_in_bg_var = tk.BooleanVar(value=bool(cfg.get("run_in_background", True)))
        startup_default = (
            _is_startup_enabled()
            if sys.platform == "win32"
            else bool(cfg.get("start_with_windows", False))
        )
        self._start_with_win_var = tk.BooleanVar(value=startup_default)

        self._running = False
        self._worker: threading.Thread | None = None
        self._active_processor: PacketProcessor | None = None
        self._stop_event = threading.Event()
        self._net_summary: NetworkSummary = detect_network_summary()
        self._btn_badges: dict[str, tk.Label] = {}
        self._tray_icon: object | None = None
        self._is_quitting = False
        self._active_audio_server: AudioUDPServer | None = None
        self._audio_server_lock = threading.Lock()

        self._configure_styles()
        self._build_ui()
        self._refresh_network_info()
        self._refresh_vigem_async()
        self._refresh_firewall_async()
        self._init_tray_icon()
        self._poll_ui()

        atexit.register(self._stop_audio_server)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        # Auto-start gamepad (+ audio if enabled) server immediately on launch.
        self.root.after(150, self._start_server)

        if start_minimized and self._run_in_bg_var.get() and self._tray_icon is not None:
            self.root.after(200, self._hide_to_tray)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG_ROOT)
        style.configure(
            "Title.TLabel", background=BG_ROOT, foreground=FG_TEXT, font=("Segoe UI", 16, "bold")
        )
        style.configure(
            "CardTitle.TLabel",
            background=BG_CARD,
            foreground=ACCENT_CYAN,
            font=("Segoe UI", 9, "bold"),
        )
        style.configure("Card.TLabel", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 9))
        style.configure(
            "Muted.TLabel", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 8)
        )
        style.configure(
            "Card.TRadiobutton", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 10)
        )
        style.map(
            "Card.TRadiobutton",
            background=[("active", BG_CARD)],
            foreground=[("active", ACCENT_CYAN)],
        )
        style.configure(
            "Card.TCheckbutton", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 9)
        )
        style.map("Card.TCheckbutton", background=[("active", BG_CARD)])

    def _card(self, parent: tk.Widget, pady: tuple[int, int] = (0, 9)) -> tk.Frame:
        frame = tk.Frame(
            parent,
            bg=BG_CARD,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        frame.pack(fill=tk.X, pady=pady)
        return frame

    def _small_btn(
        self,
        parent: tk.Widget,
        text: str,
        command: object,
        bg: str = "#1E2B40",
        fg: str = FG_TEXT,
    ) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,  # type: ignore[arg-type]
            bg=bg,
            fg=fg,
            activebackground="#2A3C58",
            activeforeground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            pady=4,
            cursor="hand2",
        )

    def _build_ui(self) -> None:
        container = tk.Frame(self.root, bg=BG_ROOT, padx=16, pady=12)
        container.pack(fill=tk.BOTH, expand=True)

        # Header with glowing gamepad logo
        header = tk.Frame(container, bg=BG_ROOT)
        header.pack(fill=tk.X, pady=(0, 10))
        if self._header_logo is not None:
            tk.Label(header, image=self._header_logo, bg=BG_ROOT).pack(side=tk.LEFT, padx=(0, 10))
        title_box = tk.Frame(header, bg=BG_ROOT)
        title_box.pack(side=tk.LEFT)
        ttk.Label(title_box, text="Gamepad Bridge", style="Title.TLabel").pack(anchor=tk.W)
        tk.Label(
            title_box,
            text="Virtual Xbox 360 • Wi-Fi / USB / Bluetooth / iPad Web",
            bg=BG_ROOT,
            fg=FG_MUTED,
            font=("Segoe UI", 8),
        ).pack(anchor=tk.W)

        self._status_pill = tk.Label(
            header,
            text="● Stopped",
            bg="#1C2433",
            fg=FG_MUTED,
            font=("Segoe UI", 9, "bold"),
            padx=11,
            pady=5,
        )
        self._status_pill.pack(side=tk.RIGHT)

        # 1. Network info card
        net_card = self._card(container)
        top_net = tk.Frame(net_card, bg=BG_CARD)
        top_net.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(
            top_net, text="CONNECTION INFO (FOR IPHONE & IPAD)", style="CardTitle.TLabel"
        ).pack(side=tk.LEFT)
        self._small_btn(top_net, "Refresh IPs", self._refresh_network_info).pack(side=tk.RIGHT)

        # Wi-Fi row
        wifi_row = tk.Frame(net_card, bg=BG_CARD)
        wifi_row.pack(fill=tk.X, pady=(0, 5))
        tk.Label(
            wifi_row,
            text="Wi-Fi / LAN:",
            bg=BG_CARD,
            fg=FG_MUTED,
            width=12,
            anchor=tk.W,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        self._wifi_ip_label = tk.Label(
            wifi_row,
            text="...",
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            font=("Consolas", 11, "bold"),
            padx=9,
            pady=4,
            anchor=tk.W,
        )
        self._wifi_ip_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._small_btn(wifi_row, "Copy", lambda: self._copy_ip("lan")).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        # iPad Web URL row
        web_row = tk.Frame(net_card, bg=BG_CARD)
        web_row.pack(fill=tk.X, pady=(0, 5))
        tk.Label(
            web_row,
            text="iPad Web URL:",
            bg=BG_CARD,
            fg=FG_MUTED,
            width=12,
            anchor=tk.W,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        self._web_url_label = tk.Label(
            web_row,
            text="...",
            bg=BG_INPUT,
            fg=ACCENT_GREEN,
            font=("Consolas", 10, "bold"),
            padx=9,
            pady=4,
            anchor=tk.W,
        )
        self._web_url_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._small_btn(web_row, "Copy", lambda: self._copy_ip("web")).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        # USB row
        usb_row = tk.Frame(net_card, bg=BG_CARD)
        usb_row.pack(fill=tk.X, pady=(0, 4))
        tk.Label(
            usb_row,
            text="USB Hotspot:",
            bg=BG_CARD,
            fg=FG_MUTED,
            width=12,
            anchor=tk.W,
            font=("Segoe UI", 9, "bold"),
        ).pack(side=tk.LEFT)
        self._usb_ip_label = tk.Label(
            usb_row,
            text="Not detected",
            bg=BG_INPUT,
            fg=FG_MUTED,
            font=("Consolas", 10),
            padx=9,
            pady=4,
            anchor=tk.W,
        )
        self._usb_ip_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._small_btn(usb_row, "Copy", lambda: self._copy_ip("usb")).pack(
            side=tk.LEFT, padx=(6, 0)
        )

        self._other_ips_label = tk.Label(
            net_card, text="", bg=BG_CARD, fg="#687B94", font=("Segoe UI", 8), anchor=tk.W
        )
        self._other_ips_label.pack(fill=tk.X)

        # 2. System Readiness card (ViGEmBus + Firewall)
        sys_card = self._card(container)
        vigem_row = tk.Frame(sys_card, bg=BG_CARD)
        vigem_row.pack(fill=tk.X, pady=(0, 5))
        self._vigem_label = tk.Label(
            vigem_row,
            text="● ViGEmBus: Checking...",
            bg=BG_CARD,
            fg=ACCENT_AMBER,
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
        )
        self._vigem_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._vigem_dl_btn = self._small_btn(
            vigem_row,
            "Download ViGEmBus",
            lambda: webbrowser.open(VIGEMBUS_URL),
            bg="#3B2D14",
            fg=ACCENT_AMBER,
        )
        self._vigem_dl_btn.pack(side=tk.RIGHT, padx=(6, 0))
        self._small_btn(vigem_row, "Recheck", self._refresh_vigem_async).pack(side=tk.RIGHT)

        fw_row = tk.Frame(sys_card, bg=BG_CARD)
        fw_row.pack(fill=tk.X)
        self._fw_label = tk.Label(
            fw_row,
            text="● Firewall (UDP 5005, 5007, 5008): Checking...",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
        )
        self._fw_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self._fw_btn = self._small_btn(
            fw_row,
            "Open Firewall Port",
            self._fix_firewall_clicked,
            bg="#153242",
            fg=ACCENT_CYAN,
        )
        self._fw_btn.pack(side=tk.RIGHT)

        # 3. Transport & Controls card
        cfg_card = self._card(container)
        ttk.Label(cfg_card, text="SERVER MODE & OPTIONS", style="CardTitle.TLabel").pack(
            anchor=tk.W, pady=(0, 6)
        )
        radio_row = tk.Frame(cfg_card, bg=BG_CARD)
        radio_row.pack(fill=tk.X, pady=(0, 7))
        for text, val in (
            ("Wi-Fi / USB", "wifi"),
            ("USB Focused", "usb"),
            ("Bluetooth (BLE)", "ble"),
            ("Web Gamepad (iPad)", "web"),
        ):
            ttk.Radiobutton(
                radio_row,
                text=text,
                value=val,
                variable=self._transport_var,
                style="Card.TRadiobutton",
            ).pack(side=tk.LEFT, padx=(0, 12))

        opts_row = tk.Frame(cfg_card, bg=BG_CARD)
        opts_row.pack(fill=tk.X)
        ttk.Label(opts_row, text="Port:", style="Card.TLabel").pack(side=tk.LEFT)
        tk.Entry(
            opts_row,
            textvariable=self._port_var,
            width=6,
            bg=BG_INPUT,
            fg=FG_TEXT,
            insertbackground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Consolas", 10),
        ).pack(side=tk.LEFT, padx=(5, 14))

        ttk.Label(opts_row, text="Deadzone:", style="Card.TLabel").pack(side=tk.LEFT)
        self._dz_label = ttk.Label(
            opts_row, text=f"{self._deadzone_var.get() * 100:.0f}%", style="Muted.TLabel", width=4
        )
        self._dz_label.pack(side=tk.LEFT, padx=(3, 2))
        tk.Scale(
            opts_row,
            variable=self._deadzone_var,
            from_=0.0,
            to=0.25,
            resolution=0.01,
            orient=tk.HORIZONTAL,
            showvalue=False,
            length=88,
            bg=BG_CARD,
            fg=ACCENT_CYAN,
            troughcolor=BG_INPUT,
            highlightthickness=0,
            command=lambda v: self._dz_label.config(text=f"{float(v) * 100:.0f}%"),
        ).pack(side=tk.LEFT, padx=(0, 12))

        ttk.Checkbutton(
            opts_row, text="Dry-Run", variable=self._dry_run_var, style="Card.TCheckbutton"
        ).pack(side=tk.LEFT)

        audio_row = tk.Frame(cfg_card, bg=BG_CARD)
        audio_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Checkbutton(
            audio_row,
            text="Stream PC Audio to iPhone",
            variable=self._stream_audio_var,
            command=self._on_toggle_audio_stream,
            style="Card.TCheckbutton",
        ).pack(side=tk.LEFT)
        self._audio_status_label = tk.Label(
            audio_row,
            text="Audio: Idle",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Segoe UI", 9),
            anchor=tk.W,
        )
        self._audio_status_label.pack(side=tk.LEFT, padx=(12, 0))

        mute_row = tk.Frame(cfg_card, bg=BG_CARD)
        mute_row.pack(fill=tk.X, pady=(4, 0))
        ttk.Checkbutton(
            mute_row,
            text="Mute PC speakers during stream (VB-Cable)",
            variable=self._mute_pc_speakers_var,
            command=self._on_toggle_mute_pc_speakers,
            style="Card.TCheckbutton",
        ).pack(side=tk.LEFT)

        self._audio_route_hint_label = tk.Label(
            cfg_card,
            text="",
            bg=BG_CARD,
            fg=ACCENT_AMBER,
            font=("Segoe UI", 8),
            anchor=tk.W,
            justify=tk.LEFT,
        )
        self._audio_route_hint_label.pack(fill=tk.X, pady=(2, 0))

        # Background / System Tray & Windows Startup options
        bg_row = tk.Frame(cfg_card, bg=BG_CARD)
        bg_row.pack(fill=tk.X, pady=(6, 0))
        ttk.Checkbutton(
            bg_row,
            text="Run in background (System Tray)",
            variable=self._run_in_bg_var,
            command=self._persist_settings,
            style="Card.TCheckbutton",
        ).pack(side=tk.LEFT, padx=(0, 18))
        ttk.Checkbutton(
            bg_row,
            text="Start with Windows",
            variable=self._start_with_win_var,
            command=self._on_toggle_startup,
            style="Card.TCheckbutton",
        ).pack(side=tk.LEFT)

        # Big Start / Stop Button
        self._toggle_btn = tk.Button(
            container,
            text="▶  Start Server",
            command=self._toggle_server,
            bg=ACCENT_GREEN,
            fg="#06140D",
            activebackground="#24C27B",
            activeforeground="#06140D",
            relief=tk.FLAT,
            font=("Segoe UI", 12, "bold"),
            pady=10,
            cursor="hand2",
        )
        self._toggle_btn.pack(fill=tk.X, pady=(0, 9))

        # 4. Live Controller Monitor card
        mon_card = self._card(container)
        mon_top = tk.Frame(mon_card, bg=BG_CARD)
        mon_top.pack(fill=tk.X, pady=(0, 6))
        ttk.Label(mon_top, text="LIVE CONNECTION MONITOR", style="CardTitle.TLabel").pack(
            side=tk.LEFT
        )
        self._stats_label = tk.Label(
            mon_top,
            text="RX: 0  |  Dropped: 0",
            bg=BG_CARD,
            fg=FG_MUTED,
            font=("Consolas", 8),
        )
        self._stats_label.pack(side=tk.RIGHT)

        self._client_label = tk.Label(
            mon_card,
            text="Client: Not connected yet",
            bg=BG_INPUT,
            fg=FG_MUTED,
            font=("Consolas", 9, "bold"),
            padx=8,
            pady=4,
            anchor=tk.W,
        )
        self._client_label.pack(fill=tk.X, pady=(0, 6))

        btn_row = tk.Frame(mon_card, bg=BG_CARD)
        btn_row.pack(fill=tk.X)
        for name in ("UP", "DN", "LT", "RT", "LB", "RB", "A", "B", "X", "Y", "BK", "ST"):
            lbl = tk.Label(
                btn_row,
                text=name,
                bg="#192231",
                fg="#5D6F88",
                font=("Consolas", 8, "bold"),
                width=3,
                pady=3,
            )
            lbl.pack(side=tk.LEFT, padx=2, expand=True, fill=tk.X)
            self._btn_badges[name] = lbl

        # 5. Log panel
        log_card = tk.Frame(
            container, bg=BG_CARD, padx=10, pady=8, highlightthickness=1, highlightbackground=BORDER
        )
        log_card.pack(fill=tk.BOTH, expand=True)
        log_top = tk.Frame(log_card, bg=BG_CARD)
        log_top.pack(fill=tk.X, pady=(0, 4))
        ttk.Label(log_top, text="SERVER LOG", style="CardTitle.TLabel").pack(side=tk.LEFT)
        self._small_btn(log_top, "Clear", self._clear_log).pack(side=tk.RIGHT)

        self._log_box = scrolledtext.ScrolledText(
            log_card,
            height=7,
            bg=BG_INPUT,
            fg="#CBD6E6",
            insertbackground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Consolas", 8),
            state=tk.DISABLED,
        )
        self._log_box.pack(fill=tk.BOTH, expand=True)

        self._append_log("Auto-starting server... Tap 'Auto-Find PC' on your iPhone to connect.")

    def _apply_window_icon(self) -> None:
        ico_path = resource_path("gamepad.ico")
        if ico_path.exists() and sys.platform == "win32":
            try:
                self.root.iconbitmap(default=str(ico_path))
            except Exception:
                pass
        png_path = resource_path("web_icon.png")
        if png_path.exists():
            try:
                full = tk.PhotoImage(file=str(png_path))
                self.root.iconphoto(True, full)
                self._header_logo = full.subsample(4, 4)
            except Exception:
                pass

    def _current_port(self) -> int | None:
        try:
            port = int(self._port_var.get().strip())
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
        return None

    def _current_web_port(self) -> int:
        try:
            port = int(self._web_port_var.get().strip())
            if 1 <= port <= 65535:
                return port
        except ValueError:
            pass
        return DEFAULT_WEB_PORT

    def _refresh_network_info(self) -> None:
        self._net_summary = detect_network_summary()
        port = self._current_port() or DEFAULT_UDP_PORT
        web_port = self._current_web_port()
        lan = self._net_summary.primary_lan_ip
        usb = self._net_summary.primary_usb_ip

        if lan:
            self._wifi_ip_label.config(text=f"{lan} : {port}", fg=ACCENT_CYAN)
            self._web_url_label.config(text=f"http://{lan}:{web_port}", fg=ACCENT_GREEN)
        else:
            self._wifi_ip_label.config(text="No LAN IP detected", fg=ACCENT_AMBER)
            self._web_url_label.config(text=f"http://127.0.0.1:{web_port}", fg=ACCENT_AMBER)

        if usb:
            self._usb_ip_label.config(text=f"{usb} : {port}  (Detected!)", fg=ACCENT_GREEN)
        else:
            self._usb_ip_label.config(
                text="Not detected — enable Personal Hotspot over USB", fg=FG_MUTED
            )

        extras = self._net_summary.other_ips[:3]
        self._other_ips_label.config(
            text=f"Virtual/Other adapters (usually ignore): {', '.join(extras)}" if extras else ""
        )

    def _copy_ip(self, kind: str) -> None:
        if kind == "web":
            lan = self._net_summary.primary_lan_ip or "127.0.0.1"
            value = f"http://{lan}:{self._current_web_port()}"
        elif kind == "usb":
            value = self._net_summary.primary_usb_ip or ""
        else:
            value = self._net_summary.primary_lan_ip or ""
        if not value:
            self._append_log(f"[WARN] No {kind.upper()} address detected to copy.")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(value)
        self._append_log(f"Copied {kind.upper()}: {value}")

    def _refresh_vigem_async(self) -> None:
        self._vigem_label.config(text="● ViGEmBus: Checking...", fg=ACCENT_AMBER)

        def _work() -> None:
            ok, msg = _check_vigembus_status()
            self.root.after(0, lambda: self._apply_vigem_result(ok, msg))

        threading.Thread(target=_work, daemon=True).start()

    def _apply_vigem_result(self, ok: bool, msg: str) -> None:
        if ok:
            self._vigem_label.config(text="● ViGEmBus: Ready ✓", fg=ACCENT_GREEN)
            self._vigem_dl_btn.pack_forget()
        else:
            self._vigem_label.config(text=f"▲ ViGEmBus: {msg}", fg=ACCENT_AMBER)
            self._vigem_dl_btn.pack(side=tk.RIGHT, padx=(6, 0))

    def _refresh_firewall_async(self) -> None:
        configured_port = self._current_port() or DEFAULT_UDP_PORT
        ports = list(
            dict.fromkeys((configured_port, LEGACY_GAMEPAD_PORT, AUDIO_PORT))
        )

        def _work() -> None:
            states = {port: _check_firewall_rule(port) for port in ports}
            self.root.after(0, lambda: self._apply_fw_result(states))

        threading.Thread(target=_work, daemon=True).start()

    def _apply_fw_result(self, states: dict[int, bool | None]) -> None:
        missing = [port for port, state in states.items() if state is False]
        unknown = any(state is None for state in states.values())
        ports = ", ".join(map(str, states))
        if not missing and not unknown:
            self._fw_label.config(text=f"● Firewall (UDP {ports}): Allowed ✓", fg=ACCENT_GREEN)
        elif missing:
            missing_ports = ", ".join(map(str, missing))
            self._fw_label.config(
                text=f"▲ Firewall (UDP {missing_ports}): Not configured (Open →)",
                fg=ACCENT_AMBER,
            )
        else:
            self._fw_label.config(text=f"● Firewall (UDP {ports}): Unable to verify", fg=FG_MUTED)

    def _fix_firewall_clicked(self) -> None:
        port = self._current_port()
        if port is None:
            self._append_log("[ERROR] Enter a valid port (1..65535) first.")
            return
        web_port = self._current_web_port()
        udp_ports = list(dict.fromkeys((port, LEGACY_GAMEPAD_PORT, AUDIO_PORT)))
        self._append_log(
            f"Requesting Windows permission to open UDP {', '.join(map(str, udp_ports))} "
            f"& Web TCP {web_port}..."
        )

        def _work() -> None:
            ok, msg = _add_firewall_rule_elevated(port, web_port=web_port)
            self.root.after(0, lambda: self._append_log(f"[{'OK' if ok else 'WARN'}] {msg}"))
            self.root.after(0, self._refresh_firewall_async)

        threading.Thread(target=_work, daemon=True).start()

    def _set_status(self, text: str, color: str) -> None:
        self._status_pill.config(text=f"● {text}", fg=color)

    def _persist_settings(self) -> None:
        _save_config(
            {
                "transport": self._transport_var.get(),
                "port": self._port_var.get().strip(),
                "web_port": self._web_port_var.get().strip(),
                "deadzone": round(float(self._deadzone_var.get()), 2),
                "dry_run": bool(self._dry_run_var.get()),
                "stream_pc_audio": bool(self._stream_audio_var.get()),
                "mute_pc_speakers": bool(self._mute_pc_speakers_var.get()),
                "run_in_background": bool(self._run_in_bg_var.get()),
                "start_with_windows": bool(self._start_with_win_var.get()),
            }
        )

    def _on_toggle_startup(self) -> None:
        desired = bool(self._start_with_win_var.get())
        ok, msg = _set_startup_enabled(desired)
        if not ok and sys.platform == "win32":
            self._start_with_win_var.set(not desired)
        self._append_log(f"[{'OK' if ok else 'WARN'}] {msg}")
        self._persist_settings()

    def _toggle_server(self) -> None:
        if self._running:
            self._stop_server()
        else:
            self._start_server()

    def _start_server(self) -> None:
        if self._running:
            return
        raw_mode = self._transport_var.get()
        is_web = raw_mode == "web"
        port = self._current_web_port() if is_web else self._current_port()
        if port is None:
            self._append_log("[ERROR] Port must be a number between 1 and 65535.")
            return

        self._persist_settings()
        self._refresh_network_info()

        dry_run = self._dry_run_var.get()
        self._active_udp_server: UDPGamepadServer | None = None

        def _on_rumble(large_motor: int, small_motor: int) -> None:
            srv = getattr(self, "_active_udp_server", None)
            if srv is not None:
                srv.send_rumble(large_motor, small_motor)

        try:
            sink = create_gamepad_sink(
                deadzone=float(self._deadzone_var.get()),
                dry_run=dry_run,
                on_rumble=_on_rumble,
            )
        except ViGEmUnavailableError as exc:
            self._append_log(f"[ERROR] {exc}")
            self._append_log(
                "[FIX] Click 'Download ViGEmBus' above, install it, then click 'Recheck'. "
                "Or tick 'Dry-Run' to test the connection first."
            )
            self._refresh_vigem_async()
            self._set_status("ViGEmBus Missing", ACCENT_RED)
            return

        self._stop_event.clear()
        self._running = True
        self._toggle_btn.config(
            text="■  Stop Server", bg=ACCENT_RED, fg="#FFFFFF", activebackground="#DF4756"
        )
        badge = "WEB" if is_web else raw_mode.upper()
        self._set_status(f"Listening ({badge})", ACCENT_AMBER)
        if self._stream_audio_var.get():
            self._start_audio_server()

        self._worker = threading.Thread(
            target=self._run_worker,
            args=(sink, raw_mode, port),
            daemon=True,
        )
        self._worker.start()

    def _run_worker(self, sink: object, raw_mode: str, port: int) -> None:
        udp_server: UDPGamepadServer | None = None
        error_msg: str | None = None
        try:
            if raw_mode == "web":
                processor = PacketProcessor(sink=sink, timeout_seconds=2.5)  # type: ignore[arg-type]
                self._active_processor = processor
                lan = self._net_summary.primary_lan_ip or "127.0.0.1"
                logging.getLogger("GUI").info(
                    "Open Safari on your iPad 4 at: http://%s:%d (then Add to Home Screen!)",
                    lan,
                    port,
                )
                web_srv = WebGamepadServer(processor=processor, host="0.0.0.0", port=port)
                web_srv.serve_until_stopped(self._stop_event)
                return

            mode = TransportMode.from_name(raw_mode)
            if mode == TransportMode.BLUETOOTH:
                processor = PacketProcessor(sink=sink, timeout_seconds=1.5)  # type: ignore[arg-type]
                self._active_processor = processor
                try:
                    run_ble_blocking(processor=processor, stop_event=self._stop_event)
                    return
                except BLEUnavailableError as exc:
                    if self._stop_event.is_set():
                        return
                    logging.getLogger("GUI").warning(
                        "%s — automatically switching to Wi-Fi/USB UDP on port %d.", exc, port
                    )
                    mode = TransportMode.WIFI_UDP

            if self._stop_event.is_set():
                return

            udp_server = UDPGamepadServer(
                sink=sink,  # type: ignore[arg-type]
                host="0.0.0.0",
                port=port,
                transport_mode=mode,
            )
            self._active_udp_server = udp_server
            self._active_processor = udp_server.processor
            udp_server.start()
            while not self._stop_event.is_set():
                udp_server.poll_once(wait_timeout=0.05)
        except OSError as exc:
            error_msg = f"Port {port} error: {exc}"
            if "10013" in str(exc):
                error_msg += " (Try changing Port to 45678!)"
            logging.getLogger("GUI").error("Could not bind port %d: %s", port, exc)
        except Exception as exc:
            import traceback

            error_msg = f"Server error: {exc}"
            logging.getLogger("GUI").error("Server error: %s\n%s", exc, traceback.format_exc())
        finally:
            self._stop_audio_server()
            self._active_udp_server = None
            if udp_server is not None:
                try:
                    udp_server.stop()
                except Exception:
                    pass
            else:
                try:
                    sink.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
            self._active_processor = None
            self.root.after(0, lambda err=error_msg: self._on_worker_stopped(err))

    def _on_toggle_audio_stream(self) -> None:
        self._persist_settings()
        if self._stream_audio_var.get():
            if self._running:
                self._start_audio_server()
            else:
                self._set_audio_status("Enabled — starts with server")
        else:
            self._stop_audio_server()
            self._set_audio_status("Idle")
            self._set_audio_route_hint(None)

    def _on_toggle_mute_pc_speakers(self) -> None:
        self._persist_settings()
        enabled = bool(self._mute_pc_speakers_var.get())
        with self._audio_server_lock:
            server = self._active_audio_server
        if server is not None:
            server.set_mute_pc_speakers(enabled)
        if not enabled:
            self._set_audio_route_hint(None)

    def _start_audio_server(self) -> None:
        if (
            self._transport_var.get() not in ("ble", "web")
            and self._current_port() == AUDIO_PORT
        ):
            logging.getLogger("GUI").error(
                "PC audio stream cannot use UDP %d because it is the gamepad port.",
                AUDIO_PORT,
            )
            self._set_audio_status("Error: UDP 5008 is the gamepad port")
            return
        with self._audio_server_lock:
            if self._active_audio_server is not None:
                return
            server = AudioUDPServer(
                on_status=self._queue_audio_status,
                mute_pc_speakers=bool(self._mute_pc_speakers_var.get()),
                on_route_hint=self._queue_audio_route_hint,
            )
            try:
                server.start()
            except OSError:
                logging.getLogger("GUI").exception(
                    "Could not bind PC audio UDP port %d.", AUDIO_PORT
                )
                self._set_audio_status("Error: could not bind UDP 5008")
                return
            self._active_audio_server = server
            self._append_log(f"PC audio stream listener enabled on UDP {AUDIO_PORT}.")

    def _stop_audio_server(self) -> None:
        with self._audio_server_lock:
            server = self._active_audio_server
            self._active_audio_server = None
        if server is not None:
            server.stop()
            logging.getLogger("GUI").info("PC audio stream listener stopped.")

    def _queue_audio_status(self, status: str) -> None:
        if self._is_quitting:
            return
        self.root.after(0, lambda: self._set_audio_status(status))

    def _queue_audio_route_hint(self, hint: str | None) -> None:
        if self._is_quitting:
            return
        self.root.after(0, lambda: self._set_audio_route_hint(hint))

    def _set_audio_route_hint(self, hint: str | None) -> None:
        self._audio_route_hint_label.config(text=hint or "")

    def _set_audio_status(self, status: str) -> None:
        if status.startswith("Error"):
            color = ACCENT_RED
        elif status.startswith("Streaming"):
            color = ACCENT_GREEN
        elif status.startswith("Enabled") or status == "Starting":
            color = ACCENT_AMBER
        else:
            color = FG_MUTED
        self._audio_status_label.config(text=f"Audio: {status}", fg=color)

    def _stop_server(self) -> None:
        self._stop_event.set()
        self._set_status("Stopping...", ACCENT_AMBER)

    def _on_worker_stopped(self, error_msg: str | None = None) -> None:
        self._running = False
        self._toggle_btn.config(
            text="▶  Start Server", bg=ACCENT_GREEN, fg="#06140D", activebackground="#24C27B"
        )
        if error_msg:
            self._set_status("Error", ACCENT_RED)
            self._client_label.config(text=f"ERROR: {error_msg}", fg=ACCENT_RED)
        else:
            self._set_status("Stopped", FG_MUTED)
            self._client_label.config(text="Client: Not connected yet", fg=FG_MUTED)
        self._reset_badges()

    def _reset_badges(self) -> None:
        for lbl in self._btn_badges.values():
            lbl.config(bg="#192231", fg="#5D6F88")

    def _update_monitor(self) -> None:
        proc = self._active_processor
        if proc is None:
            return
        stats = proc.stats
        dropped = stats.dropped_stale + stats.dropped_duplicate + stats.dropped_invalid
        self._stats_label.config(text=f"RX: {stats.received}  |  Dropped: {dropped}")

        if proc.is_client_active(stale_after=3.0) and proc.last_client_label:
            self._client_label.config(text=f"Connected: {proc.last_client_label}", fg=ACCENT_GREEN)
            self._set_status("Connected ✓", ACCENT_GREEN)
        elif self._running:
            self._client_label.config(text="Waiting for iPhone...", fg=ACCENT_AMBER)

        pkt = proc.last_packet
        if pkt is None or not proc.is_client_active(stale_after=1.8):
            self._reset_badges()
            return

        active_map = {
            "UP": bool(pkt.buttons & int(ButtonFlag.DPAD_UP)),
            "DN": bool(pkt.buttons & int(ButtonFlag.DPAD_DOWN)),
            "LT": pkt.left_trigger > 20,
            "RT": pkt.right_trigger > 20,
            "LB": bool(pkt.buttons & int(ButtonFlag.LEFT_SHOULDER)),
            "RB": bool(pkt.buttons & int(ButtonFlag.RIGHT_SHOULDER)),
            "A": bool(pkt.buttons & int(ButtonFlag.A)),
            "B": bool(pkt.buttons & int(ButtonFlag.B)),
            "X": bool(pkt.buttons & int(ButtonFlag.X)),
            "Y": bool(pkt.buttons & int(ButtonFlag.Y)),
            "BK": bool(pkt.buttons & int(ButtonFlag.BACK)),
            "ST": bool(pkt.buttons & int(ButtonFlag.START)),
        }
        for name, is_on in active_map.items():
            lbl = self._btn_badges.get(name)
            if lbl is not None:
                lbl.config(
                    bg=ACCENT_CYAN if is_on else "#192231",
                    fg="#041016" if is_on else "#5D6F88",
                )

    def _clear_log(self) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.delete("1.0", tk.END)
        self._log_box.configure(state=tk.DISABLED)

    def _append_log(self, line: str) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.insert(tk.END, line + "\n")
        self._log_box.see(tk.END)
        self._log_box.configure(state=tk.DISABLED)

    def _poll_ui(self) -> None:
        while True:
            try:
                line = self._log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(line)
        if self._running:
            self._update_monitor()
        self.root.after(100, self._poll_ui)

    def _init_tray_icon(self) -> None:
        try:
            import pystray  # type: ignore[import-not-found]
            from PIL import Image  # type: ignore[import-not-found]
        except ImportError:
            self._tray_icon = None
            return

        icon_path = resource_path("gamepad.ico")
        if not icon_path.exists():
            icon_path = resource_path("web_icon.png")
        try:
            if icon_path.exists():
                image = Image.open(icon_path)
            else:
                image = Image.new("RGBA", (64, 64), (51, 214, 250, 255))
        except Exception:
            image = Image.new("RGBA", (64, 64), (51, 214, 250, 255))

        def _show(_icon: object, _item: object) -> None:
            self.root.after(0, self._show_from_tray)

        def _toggle(_icon: object, _item: object) -> None:
            self.root.after(0, self._toggle_server)

        def _quit(_icon: object, _item: object) -> None:
            self.root.after(0, self._quit_app)

        menu = pystray.Menu(
            pystray.MenuItem("Show Gamepad Bridge", _show, default=True),
            pystray.MenuItem("Start / Stop Server", _toggle),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Exit", _quit),
        )
        tray = pystray.Icon("GamepadBridge", image, "Gamepad Bridge", menu)
        self._tray_icon = tray
        threading.Thread(target=tray.run, daemon=True).start()

    def _hide_to_tray(self) -> None:
        self.root.withdraw()
        self._append_log("Minimized to system tray (Show hidden icons).")

    def _show_from_tray(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _quit_app(self) -> None:
        if self._is_quitting:
            return
        self._is_quitting = True
        self._persist_settings()
        self._stop_event.set()
        self._stop_audio_server()
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=1.0)
        if self._tray_icon is not None:
            try:
                self._tray_icon.stop()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._tray_icon = None
        logging.getLogger().removeHandler(self._log_handler)
        self.root.destroy()

    def _on_close(self) -> None:
        if self._run_in_bg_var.get() and self._tray_icon is not None:
            self._hide_to_tray()
            return
        self._quit_app()


def launch_gui(start_minimized: bool = False) -> int:
    """Create and run the Tkinter GUI main loop."""
    root = tk.Tk()
    GamepadServerGUI(root, start_minimized=start_minimized)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
