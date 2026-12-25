"""Optional Windows WASAPI loopback audio stream on a dedicated UDP port."""

from __future__ import annotations

import logging
import queue
import socket
import struct
import threading
import time
from collections.abc import Callable

from audio_router import AudioRouteManager

logger = logging.getLogger(__name__)

AUDIO_PORT = 5008
AUDIO_SAMPLE_RATE = 48_000
AUDIO_CHANNELS = 2
AUDIO_PACKET_FRAMES = 240
AUDIO_CAPTURE_FRAMES = 480
AUDIO_MAGIC = b"GPA1"
AUDIO_START = b"GPA1ON"
AUDIO_STOP = b"GPA1OFF"
AUDIO_ACK = b"GPA1OK"
AUDIO_ERROR = b"GPA1ER"
_AUDIO_SAMPLE_BYTES = 2
_AUDIO_PACKET_BYTES = AUDIO_PACKET_FRAMES * AUDIO_CHANNELS * _AUDIO_SAMPLE_BYTES
_AUDIO_CAPTURE_BYTES = AUDIO_CAPTURE_FRAMES * AUDIO_CHANNELS * _AUDIO_SAMPLE_BYTES
_AUDIO_CAPTURE_BLOCKSIZE = AUDIO_CAPTURE_FRAMES * 4
_AUDIO_PACKET_INTERVAL_S = AUDIO_PACKET_FRAMES / AUDIO_SAMPLE_RATE
_AUDIO_MAX_DATAGRAM_BYTES = 1200
_AUDIO_QUEUE_BLOCKS = 16
_AUDIO_HEADER = struct.Struct("!4sI")


def encode_audio_datagram(sequence: int, pcm: bytes) -> bytes:
    """Frame stereo signed 16-bit little-endian PCM in an MTU-safe UDP datagram."""
    if len(pcm) != _AUDIO_PACKET_BYTES:
        raise ValueError(f"Audio packets must contain exactly {_AUDIO_PACKET_BYTES} PCM bytes.")
    datagram = _AUDIO_HEADER.pack(AUDIO_MAGIC, sequence & 0xFFFFFFFF) + pcm
    if len(datagram) > _AUDIO_MAX_DATAGRAM_BYTES:
        raise ValueError(f"Audio UDP datagram exceeds {_AUDIO_MAX_DATAGRAM_BYTES} bytes.")
    return datagram


class AudioUDPServer:
    """Listen for audio start/stop requests and stream loopback PCM to that client."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = AUDIO_PORT,
        on_status: Callable[[str], None] | None = None,
        mute_pc_speakers: bool = True,
        on_route_hint: Callable[[str | None], None] | None = None,
        route_manager: AudioRouteManager | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self._on_status = on_status
        self._on_route_hint = on_route_hint
        self._mute_pc_speakers = bool(mute_pc_speakers)
        self._route_manager = route_manager or AudioRouteManager()
        self._sock: socket.socket | None = None
        self._running = threading.Event()
        self._capture_stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._capture_thread: threading.Thread | None = None
        self._send_thread: threading.Thread | None = None
        self._capture_queue: queue.Queue[bytes] = queue.Queue(maxsize=_AUDIO_QUEUE_BLOCKS)
        self._client: tuple[str, int] | None = None
        self._client_lock = threading.Lock()
        self._sequence = 0

    def set_mute_pc_speakers(self, enabled: bool) -> None:
        """Toggle automatic PC speaker muting via virtual audio routing."""
        self._mute_pc_speakers = bool(enabled)
        if not self._mute_pc_speakers:
            self._route_manager.restore()
            self._set_route_hint(None)
        elif self._capture_thread is not None and self._capture_thread.is_alive():
            # Restart capture worker so routing takes effect immediately.
            self._start_audio_workers()

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 131_072)
        except OSError:
            pass
        if hasattr(socket, "SIO_UDP_CONNRESET"):
            try:
                sock.ioctl(socket.SIO_UDP_CONNRESET, False)  # type: ignore[attr-defined]
            except OSError:
                pass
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
                if (
                    self._capture_thread is None
                    or not self._capture_thread.is_alive()
                    or self._capture_stop.is_set()
                ):
                    self._start_audio_workers()
                logger.info("Audio stream requested by %s:%d.", address[0], address[1])
            elif data == AUDIO_STOP:
                should_stop = False
                with self._client_lock:
                    if self._client == address:
                        self._client = None
                        should_stop = True
                if should_stop:
                    self._stop_audio_workers()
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

    def _start_audio_workers(self) -> None:
        self._stop_audio_workers()
        self._capture_stop.clear()
        self._set_status("Starting")
        self._send_thread = threading.Thread(
            target=self._send_loop, name="audio-udp-send", daemon=True
        )
        self._capture_thread = threading.Thread(
            target=self._capture_loop, name="wasapi-loopback", daemon=True
        )
        self._send_thread.start()
        self._capture_thread.start()

    def _stop_audio_workers(self) -> None:
        self._capture_stop.set()
        current = threading.current_thread()
        for thread in (self._capture_thread, self._send_thread):
            if thread is not None and thread is not current:
                thread.join(timeout=1.0)
        self._capture_thread = None
        self._send_thread = None
        self._route_manager.restore()
        while True:
            try:
                self._capture_queue.get_nowait()
            except queue.Empty:
                break

    def _capture_loop(self) -> None:
        switched_route = False
        try:
            capture_name: str | None = None
            if self._mute_pc_speakers:
                switched_route, capture_name, hint = self._route_manager.activate_virtual_route()
                self._set_route_hint(hint)
                if switched_route:
                    # Give Windows a brief moment to finish switching the default render endpoint.
                    if self._capture_stop.wait(timeout=0.2):
                        return
            else:
                self._set_route_hint(None)

            import numpy as np
            import soundcard as sc

            loopback = None
            if capture_name:
                try:
                    loopback = sc.get_microphone(id=str(capture_name), include_loopback=True)
                except Exception:
                    logger.debug(
                        "Loopback lookup by name '%s' failed; using default.", capture_name
                    )
            if loopback is None:
                speaker = sc.default_speaker()
                loopback = sc.get_microphone(id=str(speaker.name), include_loopback=True)
                capture_name = str(speaker.name)
            logger.info(
                "Capturing continuous Windows loopback audio from '%s' at %d Hz stereo.",
                capture_name,
                AUDIO_SAMPLE_RATE,
            )
            streaming_status_sent = False
            with loopback.recorder(
                samplerate=AUDIO_SAMPLE_RATE,
                channels=AUDIO_CHANNELS,
                blocksize=_AUDIO_CAPTURE_BLOCKSIZE,
            ) as recorder:
                while self._running.is_set() and not self._capture_stop.is_set():
                    samples = np.asarray(
                        recorder.record(numframes=AUDIO_CAPTURE_FRAMES),
                        dtype=np.float32,
                    )
                    if samples.shape != (AUDIO_CAPTURE_FRAMES, AUDIO_CHANNELS):
                        raise RuntimeError(
                            "WASAPI returned audio with shape "
                            f"{samples.shape}; expected "
                            f"({AUDIO_CAPTURE_FRAMES}, {AUDIO_CHANNELS})."
                        )
                    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype("<i2").tobytes()
                    if len(pcm) != _AUDIO_CAPTURE_BYTES:
                        raise RuntimeError(f"Unexpected converted audio block size: {len(pcm)}.")
                    try:
                        self._capture_queue.put_nowait(pcm)
                    except queue.Full:
                        try:
                            self._capture_queue.get_nowait()
                        except queue.Empty:
                            pass
                        try:
                            self._capture_queue.put_nowait(pcm)
                        except queue.Full:
                            pass
                    if not streaming_status_sent:
                        status_label = "Streaming (PC muted)" if switched_route else "Streaming"
                        self._set_status(status_label)
                        streaming_status_sent = True
        except Exception as exc:
            if self._capture_stop.is_set() or not self._running.is_set():
                return
            logger.exception("WASAPI loopback capture failed: %s", exc)
            self._capture_stop.set()
            self._set_status(f"Error: {exc}")
            with self._client_lock:
                client = self._client
            if client is not None:
                error_message = str(exc).encode("utf-8", errors="replace")[:200]
                self._send_control(AUDIO_ERROR + error_message, client)
        finally:
            self._route_manager.restore()

    def _send_loop(self) -> None:
        try:
            while self._running.is_set() and not self._capture_stop.is_set():
                try:
                    pcm = self._capture_queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if len(pcm) != _AUDIO_CAPTURE_BYTES:
                    raise RuntimeError(f"Unexpected captured audio block size: {len(pcm)}.")
                block_start = time.monotonic()
                packet_count = len(pcm) // _AUDIO_PACKET_BYTES
                for index in range(packet_count):
                    if self._capture_stop.is_set() or not self._running.is_set():
                        return
                    if index > 0 and self._capture_queue.empty():
                        target = block_start + index * _AUDIO_PACKET_INTERVAL_S
                        remaining = target - time.monotonic()
                        if remaining > 0.0005:
                            if self._capture_stop.wait(timeout=remaining):
                                return
                    with self._client_lock:
                        client = self._client
                    sock = self._sock
                    if client is None or sock is None:
                        continue
                    offset = index * _AUDIO_PACKET_BYTES
                    packet = pcm[offset : offset + _AUDIO_PACKET_BYTES]
                    sock.sendto(encode_audio_datagram(self._sequence, packet), client)
                    self._sequence = (self._sequence + 1) & 0xFFFFFFFF
        except OSError:
            if self._running.is_set() and not self._capture_stop.is_set():
                logger.exception("Failed to send loopback audio datagram.")
                self._capture_stop.set()
                self._set_status("Error: Failed to send loopback audio")
        except Exception as exc:
            logger.exception("Audio UDP sender failed: %s", exc)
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
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)
        self._stop_audio_workers()
        self._route_manager.restore()
        self._thread = None
        self._set_status("Idle")

    def _set_status(self, status: str) -> None:
        if self._on_status is not None:
            self._on_status(status)

    def _set_route_hint(self, hint: str | None) -> None:
        if self._on_route_hint is not None:
            self._on_route_hint(hint)
