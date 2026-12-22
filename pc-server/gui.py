#!/usr/bin/env python3
"""Tkinter desktop GUI for Gamepad Bridge PC Server (Windows ViGEmBus)."""

from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
from tkinter import scrolledtext, ttk

from ble_transport import BLEUnavailableError, run_ble_blocking
from gamepad_bridge import ViGEmUnavailableError, create_gamepad_sink
from server import PacketProcessor, UDPGamepadServer
from usb_bridge_helper import detect_local_ipv4_addresses

from protocol import DEFAULT_UDP_PORT, TransportMode

# Dark theme palette matching the iOS HUD aesthetic
BG_ROOT = "#0B0F17"
BG_CARD = "#131A26"
BG_INPUT = "#0E141E"
FG_TEXT = "#E8EEF7"
FG_MUTED = "#8FA0B8"
ACCENT_CYAN = "#33D6FA"
ACCENT_GREEN = "#33DB8F"
ACCENT_AMBER = "#FFBD38"
ACCENT_RED = "#FF5C6B"


def _check_vigembus_status() -> tuple[bool, str]:
    """Quickly check whether vgamepad and ViGEmBus are available."""
    try:
        import vgamepad as vg  # type: ignore[import-not-found]
    except ImportError:
        return False, "vgamepad not installed"
    try:
        pad = vg.VX360Gamepad()
        pad.reset()
        del pad
        return True, "ViGEmBus Ready"
    except Exception as exc:
        return False, f"ViGEmBus missing ({exc})"


class _QueueLogHandler(logging.Handler):
    """Thread-safe logging handler that pushes formatted records to a queue."""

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
    """Simple, self-contained Tkinter GUI wrapping UDPGamepadServer & BLE client."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Gamepad Bridge — PC Server")
        self.root.geometry("560x560")
        self.root.minsize(500, 500)
        self.root.configure(bg=BG_ROOT)

        self._log_queue: queue.Queue[str] = queue.Queue()
        self._log_handler = _QueueLogHandler(self._log_queue)
        root_logger = logging.getLogger()
        root_logger.setLevel(logging.INFO)
        root_logger.addHandler(self._log_handler)

        self._running = False
        self._worker: threading.Thread | None = None
        self._udp_server: UDPGamepadServer | None = None
        self._stop_event = threading.Event()

        self._transport_var = tk.StringVar(value="wifi")
        self._port_var = tk.StringVar(value=str(DEFAULT_UDP_PORT))
        self._deadzone_var = tk.DoubleVar(value=0.08)
        self._dry_run_var = tk.BooleanVar(value=False)

        self._vigem_ok = False
        self._detected_ips: list[str] = detect_local_ipv4_addresses()

        self._configure_styles()
        self._build_ui()
        self._refresh_vigem_status()
        self._poll_log_queue()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG_ROOT)
        style.configure("Card.TFrame", background=BG_CARD)
        style.configure(
            "Title.TLabel", background=BG_ROOT, foreground=FG_TEXT, font=("Segoe UI", 16, "bold")
        )
        style.configure("Sub.TLabel", background=BG_ROOT, foreground=FG_MUTED, font=("Segoe UI", 9))
        style.configure(
            "CardTitle.TLabel",
            background=BG_CARD,
            foreground=ACCENT_CYAN,
            font=("Segoe UI", 10, "bold"),
        )
        style.configure(
            "Card.TLabel", background=BG_CARD, foreground=FG_TEXT, font=("Segoe UI", 10)
        )
        style.configure(
            "Muted.TLabel", background=BG_CARD, foreground=FG_MUTED, font=("Segoe UI", 9)
        )
        style.configure(
            "Card.TRadiobutton",
            background=BG_CARD,
            foreground=FG_TEXT,
            font=("Segoe UI", 10),
        )
        style.map(
            "Card.TRadiobutton",
            background=[("active", BG_CARD)],
            foreground=[("active", ACCENT_CYAN)],
        )
        style.configure(
            "Card.TCheckbutton",
            background=BG_CARD,
            foreground=FG_MUTED,
            font=("Segoe UI", 9),
        )
        style.map("Card.TCheckbutton", background=[("active", BG_CARD)])

    def _build_ui(self) -> None:
        container = tk.Frame(self.root, bg=BG_ROOT, padx=18, pady=14)
        container.pack(fill=tk.BOTH, expand=True)

        # Header
        header = tk.Frame(container, bg=BG_ROOT)
        header.pack(fill=tk.X, pady=(0, 12))
        ttk.Label(header, text="Gamepad Bridge", style="Title.TLabel").pack(side=tk.LEFT)
        self._status_pill = tk.Label(
            header,
            text="● Stopped",
            bg="#1E2532",
            fg=FG_MUTED,
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        self._status_pill.pack(side=tk.RIGHT)

        # Network info card (IP + Port)
        net_card = tk.Frame(
            container,
            bg=BG_CARD,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground="#223047",
        )
        net_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(
            net_card, text="PC CONNECTION INFO (ENTER IN IPHONE)", style="CardTitle.TLabel"
        ).pack(anchor=tk.W, pady=(0, 6))

        ip_row = tk.Frame(net_card, bg=BG_CARD)
        ip_row.pack(fill=tk.X)
        primary_ip = self._detected_ips[0] if self._detected_ips else "127.0.0.1"
        self._ip_label = tk.Label(
            ip_row,
            text=f"{primary_ip} : {DEFAULT_UDP_PORT}",
            bg=BG_INPUT,
            fg=ACCENT_CYAN,
            font=("Consolas", 13, "bold"),
            padx=10,
            pady=6,
            anchor=tk.W,
        )
        self._ip_label.pack(side=tk.LEFT, fill=tk.X, expand=True)

        copy_btn = tk.Button(
            ip_row,
            text="Copy IP",
            command=self._copy_ip,
            bg="#1F2C40",
            fg=FG_TEXT,
            activebackground="#2B3D58",
            activeforeground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Segoe UI", 9, "bold"),
            padx=12,
            pady=6,
            cursor="hand2",
        )
        copy_btn.pack(side=tk.LEFT, padx=(8, 0))

        if len(self._detected_ips) > 1:
            others = ", ".join(self._detected_ips[1:4])
            ttk.Label(net_card, text=f"Other IPs: {others}", style="Muted.TLabel").pack(
                anchor=tk.W, pady=(4, 0)
            )

        # ViGEmBus driver status card
        driver_card = tk.Frame(
            container,
            bg=BG_CARD,
            padx=14,
            pady=8,
            highlightthickness=1,
            highlightbackground="#223047",
        )
        driver_card.pack(fill=tk.X, pady=(0, 10))
        self._vigem_label = tk.Label(
            driver_card,
            text="ViGEmBus: Checking...",
            bg=BG_CARD,
            fg=ACCENT_AMBER,
            font=("Segoe UI", 9, "bold"),
            anchor=tk.W,
        )
        self._vigem_label.pack(side=tk.LEFT, fill=tk.X, expand=True)
        tk.Button(
            driver_card,
            text="Recheck",
            command=self._refresh_vigem_status,
            bg="#1F2C40",
            fg=FG_TEXT,
            relief=tk.FLAT,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
            cursor="hand2",
        ).pack(side=tk.RIGHT)

        # Transport & options card
        cfg_card = tk.Frame(
            container,
            bg=BG_CARD,
            padx=14,
            pady=10,
            highlightthickness=1,
            highlightbackground="#223047",
        )
        cfg_card.pack(fill=tk.X, pady=(0, 10))
        ttk.Label(cfg_card, text="TRANSPORT MODE", style="CardTitle.TLabel").pack(
            anchor=tk.W, pady=(0, 6)
        )
        radio_row = tk.Frame(cfg_card, bg=BG_CARD)
        radio_row.pack(fill=tk.X, pady=(0, 8))
        for text, val in (("Wi-Fi UDP", "wifi"), ("USB Wired", "usb"), ("Bluetooth (BLE)", "ble")):
            ttk.Radiobutton(
                radio_row,
                text=text,
                value=val,
                variable=self._transport_var,
                style="Card.TRadiobutton",
            ).pack(side=tk.LEFT, padx=(0, 16))

        opts_row = tk.Frame(cfg_card, bg=BG_CARD)
        opts_row.pack(fill=tk.X)
        ttk.Label(opts_row, text="Port:", style="Card.TLabel").pack(side=tk.LEFT)
        port_entry = tk.Entry(
            opts_row,
            textvariable=self._port_var,
            width=7,
            bg=BG_INPUT,
            fg=FG_TEXT,
            insertbackground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Consolas", 10),
        )
        port_entry.pack(side=tk.LEFT, padx=(6, 16))
        ttk.Checkbutton(
            opts_row,
            text="Dry-Run (test without ViGEmBus)",
            variable=self._dry_run_var,
            style="Card.TCheckbutton",
        ).pack(side=tk.LEFT)

        # Start / Stop button
        self._toggle_btn = tk.Button(
            container,
            text="Start Server",
            command=self._toggle_server,
            bg=ACCENT_GREEN,
            fg="#07120C",
            activebackground="#29BE7A",
            activeforeground="#07120C",
            relief=tk.FLAT,
            font=("Segoe UI", 12, "bold"),
            pady=10,
            cursor="hand2",
        )
        self._toggle_btn.pack(fill=tk.X, pady=(0, 10))

        # Log panel
        log_card = tk.Frame(
            container,
            bg=BG_CARD,
            padx=10,
            pady=8,
            highlightthickness=1,
            highlightbackground="#223047",
        )
        log_card.pack(fill=tk.BOTH, expand=True)
        ttk.Label(log_card, text="SERVER LOG", style="CardTitle.TLabel").pack(
            anchor=tk.W, pady=(0, 4)
        )
        self._log_box = scrolledtext.ScrolledText(
            log_card,
            height=9,
            bg=BG_INPUT,
            fg="#CBD6E6",
            insertbackground=ACCENT_CYAN,
            relief=tk.FLAT,
            font=("Consolas", 9),
            state=tk.DISABLED,
        )
        self._log_box.pack(fill=tk.BOTH, expand=True)

        self._append_log("Ready. Click 'Start Server' to begin listening for your iPhone.")

    def _copy_ip(self) -> None:
        primary_ip = self._detected_ips[0] if self._detected_ips else "127.0.0.1"
        self.root.clipboard_clear()
        self.root.clipboard_append(primary_ip)
        self._append_log(f"Copied PC IP to clipboard: {primary_ip}")

    def _refresh_vigem_status(self) -> None:
        ok, msg = _check_vigembus_status()
        self._vigem_ok = ok
        if ok:
            self._vigem_label.config(text=f"● ViGEmBus: {msg}", fg=ACCENT_GREEN)
        else:
            self._vigem_label.config(
                text=f"▲ ViGEmBus: {msg} (install ViGEmBus or enable Dry-Run)",
                fg=ACCENT_AMBER,
            )

    def _set_status(self, text: str, color: str) -> None:
        self._status_pill.config(text=f"● {text}", fg=color)

    def _toggle_server(self) -> None:
        if self._running:
            self._stop_server()
        else:
            self._start_server()

    def _start_server(self) -> None:
        try:
            port = int(self._port_var.get().strip())
            if not (1 <= port <= 65535):
                raise ValueError
        except ValueError:
            self._append_log("[ERROR] Port must be a number between 1 and 65535.")
            return

        primary_ip = self._detected_ips[0] if self._detected_ips else "127.0.0.1"
        self._ip_label.config(text=f"{primary_ip} : {port}")

        dry_run = self._dry_run_var.get()
        transport_cli = self._transport_var.get()
        mode = TransportMode.from_name(transport_cli)

        try:
            sink = create_gamepad_sink(deadzone=self._deadzone_var.get(), dry_run=dry_run)
        except ViGEmUnavailableError as exc:
            self._append_log(f"[ERROR] {exc}")
            self._append_log(
                "[TIP] Install ViGEmBus from https://github.com/nefarius/ViGEmBus/releases "
                "or tick 'Dry-Run' to test networking."
            )
            self._refresh_vigem_status()
            self._set_status("ViGEmBus Missing", ACCENT_RED)
            return

        self._stop_event.clear()
        self._running = True
        self._toggle_btn.config(
            text="Stop Server", bg=ACCENT_RED, fg="#FFFFFF", activebackground="#E04856"
        )
        self._set_status(f"Running ({mode.cli_name.upper()})", ACCENT_GREEN)

        self._worker = threading.Thread(
            target=self._run_worker,
            args=(sink, mode, port),
            daemon=True,
        )
        self._worker.start()

    def _run_worker(self, sink: object, mode: TransportMode, port: int) -> None:
        try:
            if mode == TransportMode.BLUETOOTH:
                processor = PacketProcessor(sink=sink, timeout_seconds=1.5)  # type: ignore[arg-type]
                try:
                    run_ble_blocking(processor=processor)
                    return
                except BLEUnavailableError as exc:
                    logging.getLogger("GUI").warning("%s — falling back to Wi-Fi UDP.", exc)
                    mode = TransportMode.WIFI_UDP

            server = UDPGamepadServer(
                sink=sink,  # type: ignore[arg-type]
                host="0.0.0.0",
                port=port,
                transport_mode=mode,
            )
            self._udp_server = server
            server.start()
            while not self._stop_event.is_set():
                server.poll_once(wait_timeout=0.05)
        except OSError as exc:
            logging.getLogger("GUI").error("Could not bind UDP port %d: %s", port, exc)
            self.root.after(0, lambda: self._set_status("Error", ACCENT_RED))
        except Exception as exc:
            logging.getLogger("GUI").error("Server error: %s", exc)
            self.root.after(0, lambda: self._set_status("Error", ACCENT_RED))
        finally:
            if self._udp_server is not None:
                try:
                    self._udp_server.stop()
                except Exception:
                    pass
                self._udp_server = None
            else:
                try:
                    sink.close()  # type: ignore[attr-defined]
                except Exception:
                    pass
            self.root.after(0, self._on_worker_stopped)

    def _stop_server(self) -> None:
        self._stop_event.set()
        self._set_status("Stopping...", ACCENT_AMBER)

    def _on_worker_stopped(self) -> None:
        self._running = False
        self._toggle_btn.config(
            text="Start Server", bg=ACCENT_GREEN, fg="#07120C", activebackground="#29BE7A"
        )
        self._set_status("Stopped", FG_MUTED)

    def _append_log(self, line: str) -> None:
        self._log_box.configure(state=tk.NORMAL)
        self._log_box.insert(tk.END, line + "\n")
        self._log_box.see(tk.END)
        self._log_box.configure(state=tk.DISABLED)

    def _poll_log_queue(self) -> None:
        while True:
            try:
                line = self._log_queue.get_nowait()
            except queue.Empty:
                break
            self._append_log(line)
        self.root.after(100, self._poll_log_queue)

    def _on_close(self) -> None:
        self._stop_event.set()
        logging.getLogger().removeHandler(self._log_handler)
        self.root.destroy()


def launch_gui() -> int:
    """Create and run the Tkinter GUI main loop."""
    root = tk.Tk()
    GamepadServerGUI(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_gui())
