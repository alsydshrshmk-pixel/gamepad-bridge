"""Optional Windows WASAPI loopback audio stream on a dedicated UDP port."""

from __future__ import annotations

import logging
import socket
import struct
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)

AUDIO_PORT = 5008
AUDIO_SAMPLE_RATE = 24_000
AUDIO_FRAME_SAMPLES = 240
AUDIO_MAGIC = b"GPA1"
AUDIO_START = b"GPA1ON"
AUDIO_STOP = b"GPA1OFF"
AUDIO_ACK = b"GPA1OK"
AUDIO_ERROR = b"GPA1ER"
_AUDIO_HEADER = struct.Struct("!4sI")


def encode_audio_datagram(sequence: int, pcm: bytes) -> bytes:
    """Frame mono signed 16-bit little-endian PCM for UDP."""
    return _AUDIO_HEADER.pack(AUDIO_MAGIC, sequence & 0xFFFFFFFF) + pcm


class AudioUDPServer:
    """Listen for audio start/stop requests and stream loopback PCM to that client."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = AUDIO_PORT,
        on_status: Callable[[str], None] | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._on_status = on_status
        self._sock: socket.socket | None = None
        self._running = threading.Event()
        self._capture_stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._capture_thread: threading.Thread | None = None
        self._client: tuple[str, int] | None = None
        self._client_lock = threading.Lock()
        self._sequence = 0

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.settimeout(0.2)
        sock.bind((self.host, self.port))
        self._sock = sock
        self._running.set()
        self._set_status("Idle")
        self._thread = threading.Thread(target=self._serve, name="audio-udp", daemon=True)
        self._thread.start()
        logger.info("Optional audio stream control listening on UDP %s:%d.", self.host, self.port)

    def _serve(self) -> None:
        sock = self._sock
        if sock is None:
            return
        while self._running.is_set():
            try:
                data, address = sock.recvfrom(256)
            except TimeoutError:
                continue
            except OSError:
                if self._running.is_set():
                    logger.exception("Audio UDP receive failed.")
                    self._set_status("Error: Audio UDP receive failed")
                break

            if data == AUDIO_START:
                with self._client_lock:
                    self._client = address
                self._send_control(AUDIO_ACK, address)
                self._set_status("Starting")
                if self._capture_thread is None or not self._capture_thread.is_alive():
                    self._capture_stop.clear()
                    self._capture_thread = threading.Thread(
                        target=self._capture_loop, name="wasapi-loopback", daemon=True
                    )
                    self._capture_thread.start()
                logger.info("Audio stream requested by %s:%d.", address[0], address[1])
            elif data == AUDIO_STOP:
                with self._client_lock:
                    if self._client == address:
                        self._client = None
                        self._capture_stop.set()
                        self._set_status("Idle")
                logger.info("Audio stream stopped by %s:%d.", address[0], address[1])

    def _send_control(self, payload: bytes, address: tuple[str, int]) -> None:
        sock = self._sock
        if sock is None:
            return
        try:
            sock.sendto(payload, address)
        except OSError:
            logger.exception("Failed to send audio stream control response.")
            self._set_status("Error: Failed to send audio stream response")

    def _capture_loop(self) -> None:
        try:
            import numpy as np
            import soundcard as sc

            speaker = sc.default_speaker()
            loopback = sc.get_microphone(id=str(speaker.name), include_loopback=True)
            logger.info(
                "Capturing Windows loopback audio at %d Hz mono.",
                AUDIO_SAMPLE_RATE,
            )
            self._set_status("Streaming")
            while self._running.is_set() and not self._capture_stop.is_set():
                samples = loopback.record(
                    numframes=AUDIO_FRAME_SAMPLES,
                    samplerate=AUDIO_SAMPLE_RATE,
                    channels=1,
                )
                if samples.ndim > 1:
                    samples = samples.mean(axis=1)
                if len(samples) != AUDIO_FRAME_SAMPLES:
                    logger.warning(
                        "Skipping audio frame with unexpected sample count: %d.", len(samples)
                    )
                    continue

                pcm = np.clip(np.rint(samples * 32767.0), -32768, 32767).astype("<i2").tobytes()
                with self._client_lock:
                    client = self._client
                sock = self._sock
                if client is not None and sock is not None:
                    try:
                        sock.sendto(encode_audio_datagram(self._sequence, pcm), client)
                        self._sequence = (self._sequence + 1) & 0xFFFFFFFF
                    except OSError:
                        if self._running.is_set():
                            logger.exception("Failed to send loopback audio datagram.")
                            self._capture_stop.set()
                            self._set_status("Error: Failed to send loopback audio")
        except Exception as exc:
            logger.exception("WASAPI loopback capture failed: %s", exc)
            self._capture_stop.set()
            self._set_status(f"Error: {exc}")
            with self._client_lock:
                client = self._client
            if client is not None:
                error_message = str(exc).encode("utf-8", errors="replace")[:200]
                self._send_control(AUDIO_ERROR + error_message, client)

    def stop(self) -> None:
        self._running.clear()
        self._capture_stop.set()
        with self._client_lock:
            self._client = None
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                logger.exception("Failed to close audio UDP socket.")
            self._sock = None
        for thread in (self._thread, self._capture_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1.0)
        self._thread = None
        self._capture_thread = None
        self._set_status("Idle")

    def _set_status(self, status: str) -> None:
        if self._on_status is not None:
            self._on_status(status)
