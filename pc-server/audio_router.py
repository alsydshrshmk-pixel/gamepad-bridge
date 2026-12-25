"""Smart Windows default playback device router for speaker-free WASAPI loopback streaming.

Muting the physical default playback endpoint directly causes WASAPI loopback to capture
silence. Instead, when a virtual playback cable (e.g., VB-Audio Virtual Cable / "CABLE Input")
is installed, we switch the Windows default render endpoint to that virtual sink while
streaming, capture loopback audio from it, and unconditionally restore the original physical
speakers when streaming stops, the client disconnects, or the server exits.
"""

from __future__ import annotations

import atexit
import logging
import signal
import sys
import threading
import weakref
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)

VB_CABLE_HINT = (
    "Install VB-Cable (vb-audio.com/Cable) to auto-mute PC speakers while streaming."
)

_VIRTUAL_SINK_KEYWORDS = (
    "cable input",
    "vb-audio",
    "virtual cable",
    "voicemeeter input",
    "voicemeeter vaio",
    "voicemeeter aux",
)


@dataclass(frozen=True, slots=True)
class RenderDevice:
    device_id: str
    name: str


def is_virtual_audio_sink(name: str) -> bool:
    """Return True if a playback device name matches a known virtual loopback sink."""
    lowered = name.strip().lower()
    if not lowered:
        return False
    # Exclude capture/output-only names if mislabeled; focus on playback sinks.
    if "cable output" in lowered:
        return False
    return any(keyword in lowered for keyword in _VIRTUAL_SINK_KEYWORDS)


class AudioRoutingBackend(Protocol):
    """OS-level audio render endpoint enumeration and default switching."""

    def get_default_render_device(self) -> RenderDevice | None: ...

    def list_render_devices(self) -> list[RenderDevice]: ...

    def set_default_render_device(self, device_id: str) -> bool: ...


class NullAudioRoutingBackend:
    """No-op backend for non-Windows platforms."""

    def get_default_render_device(self) -> RenderDevice | None:
        return None

    def list_render_devices(self) -> list[RenderDevice]:
        return []

    def set_default_render_device(self, device_id: str) -> bool:
        return False


class WindowsAudioRoutingBackend:
    """Windows Core Audio backend using IMMDeviceEnumerator and IPolicyConfig COM interfaces."""

    _CLSID_MMDEVICE_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
    _IID_IMMDEVICE_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
    _CLSID_POLICY_CONFIG = "{870AF99C-171D-4F9E-AF0D-E63DF40C2BC9}"
    _IID_IPOLICY_CONFIG = "{F8679F50-850A-41CF-9C72-430F290290C8}"
    _E_RENDER = 0
    _E_CONSOLE = 0
    _E_MULTIMEDIA = 1
    _E_COMMUNICATIONS = 2
    _DEVICE_STATE_ACTIVE = 1
    _CLSCTX_ALL = 0x17
    _STGM_READ = 0
    _COINIT_APARTMENTTHREADED = 0x2

    def __init__(self) -> None:
        import ctypes

        self._ctypes = ctypes
        self._ole32 = ctypes.windll.ole32  # type: ignore[attr-defined]
        self._ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        self._ole32.CoInitializeEx.restype = ctypes.c_long
        self._ole32.CoUninitialize.argtypes = []
        self._ole32.CoUninitialize.restype = None
        self._ole32.CLSIDFromString.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p]
        self._ole32.CLSIDFromString.restype = ctypes.c_long
        self._ole32.CoCreateInstance.argtypes = [
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self._ole32.CoCreateInstance.restype = ctypes.c_long
        self._ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self._ole32.CoTaskMemFree.restype = None
        self._ole32.PropVariantClear.argtypes = [ctypes.c_void_p]
        self._ole32.PropVariantClear.restype = ctypes.c_long

    def _guid_from_string(self, value: str) -> object:
        ctypes = self._ctypes

        class _GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", ctypes.c_uint32),
                ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16),
                ("Data4", ctypes.c_uint8 * 8),
            ]

        guid = _GUID()
        hr = self._ole32.CLSIDFromString(ctypes.c_wchar_p(value), ctypes.byref(guid))
        if hr != 0:
            raise OSError(f"CLSIDFromString failed for {value}: 0x{hr & 0xFFFFFFFF:08X}")
        return guid

    def _com_vmethod(self, ptr: object, index: int, restype: object, *argtypes: object) -> object:
        ctypes = self._ctypes
        vtable_ptr = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
        func_ptr = vtable_ptr.contents[index]
        proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return proto(func_ptr)

    def _release(self, ptr: object) -> None:
        if ptr:
            try:
                release_fn = self._com_vmethod(ptr, 2, self._ctypes.c_ulong)
                release_fn(ptr)  # type: ignore[operator]
            except Exception:
                pass

    def _with_com(self, fn):  # type: ignore[no-untyped-def]
        hr_init = self._ole32.CoInitializeEx(None, self._COINIT_APARTMENTTHREADED)
        should_uninit = hr_init in (0, 1)  # S_OK or S_FALSE
        try:
            return fn()
        finally:
            if should_uninit:
                try:
                    self._ole32.CoUninitialize()
                except Exception:
                    pass

    def _read_device_info(self, device_ptr: object) -> RenderDevice | None:
        ctypes = self._ctypes
        # IMMDevice::GetId (vtable slot 5)
        get_id = self._com_vmethod(
            device_ptr, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_wchar_p)
        )
        raw_id = ctypes.c_wchar_p()
        if get_id(device_ptr, ctypes.byref(raw_id)) != 0 or not raw_id.value:  # type: ignore[operator]
            return None
        dev_id = str(raw_id.value)
        try:
            self._ole32.CoTaskMemFree(raw_id)
        except Exception:
            pass

        name = dev_id
        # IMMDevice::OpenPropertyStore (vtable slot 4)
        store_ptr = ctypes.c_void_p()
        open_store = self._com_vmethod(
            device_ptr, 4, ctypes.c_long, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)
        )
        hr_store = open_store(device_ptr, self._STGM_READ, ctypes.byref(store_ptr))  # type: ignore[operator]
        if hr_store == 0 and store_ptr.value:
            try:
                name = self._read_friendly_name(store_ptr) or dev_id
            finally:
                self._release(store_ptr)
        return RenderDevice(device_id=dev_id, name=name)

    def _read_friendly_name(self, store_ptr: object) -> str | None:
        ctypes = self._ctypes

        class _PROPERTYKEY(ctypes.Structure):
            _fields_ = [("fmtid", ctypes.c_byte * 16), ("pid", ctypes.c_uint32)]

        class _PROPVARIANT(ctypes.Structure):
            _fields_ = [
                ("vt", ctypes.c_uint16),
                ("wReserved1", ctypes.c_uint16),
                ("wReserved2", ctypes.c_uint16),
                ("wReserved3", ctypes.c_uint16),
                ("pwszVal", ctypes.c_wchar_p),
                ("pad", ctypes.c_void_p),
            ]

        fmtid_guid = self._guid_from_string("{A45C254E-DF1C-4EFD-8020-67D146A850E0}")
        pkey = _PROPERTYKEY()
        ctypes.memmove(ctypes.byref(pkey.fmtid), ctypes.byref(fmtid_guid), 16)
        pkey.pid = 14  # PKEY_Device_FriendlyName

        prop = _PROPVARIANT()
        # IPropertyStore::GetValue (vtable slot 5)
        get_value = self._com_vmethod(
            store_ptr,
            5,
            ctypes.c_long,
            ctypes.POINTER(_PROPERTYKEY),
            ctypes.POINTER(_PROPVARIANT),
        )
        hr = get_value(store_ptr, ctypes.byref(pkey), ctypes.byref(prop))  # type: ignore[operator]
        if hr != 0:
            return None
        try:
            if prop.vt == 31 and prop.pwszVal:  # VT_LPWSTR
                return str(prop.pwszVal)
            return None
        finally:
            try:
                self._ole32.PropVariantClear(ctypes.byref(prop))
            except Exception:
                pass

    def _create_enumerator(self) -> object:
        ctypes = self._ctypes
        clsid = self._guid_from_string(self._CLSID_MMDEVICE_ENUMERATOR)
        iid = self._guid_from_string(self._IID_IMMDEVICE_ENUMERATOR)
        enum_ptr = ctypes.c_void_p()
        hr = self._ole32.CoCreateInstance(
            ctypes.byref(clsid),
            None,
            self._CLSCTX_ALL,
            ctypes.byref(iid),
            ctypes.byref(enum_ptr),
        )
        if hr != 0 or not enum_ptr.value:
            raise OSError(f"CoCreateInstance(MMDeviceEnumerator) failed: 0x{hr & 0xFFFFFFFF:08X}")
        return enum_ptr

    def get_default_render_device(self) -> RenderDevice | None:
        def _run() -> RenderDevice | None:
            ctypes = self._ctypes
            enum_ptr = self._create_enumerator()
            try:
                dev_ptr = ctypes.c_void_p()
                # GetDefaultAudioEndpoint (vtable slot 4)
                get_default = self._com_vmethod(
                    enum_ptr,
                    4,
                    ctypes.c_long,
                    ctypes.c_int,
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_void_p),
                )
                hr = get_default(  # type: ignore[operator]
                    enum_ptr, self._E_RENDER, self._E_MULTIMEDIA, ctypes.byref(dev_ptr)
                )
                if hr != 0 or not dev_ptr.value:
                    return None
                try:
                    return self._read_device_info(dev_ptr)
                finally:
                    self._release(dev_ptr)
            finally:
                self._release(enum_ptr)

        try:
            return self._with_com(_run)
        except Exception as exc:
            logger.debug("get_default_render_device failed: %s", exc)
            return None

    def list_render_devices(self) -> list[RenderDevice]:
        def _run() -> list[RenderDevice]:
            ctypes = self._ctypes
            enum_ptr = self._create_enumerator()
            devices: list[RenderDevice] = []
            try:
                coll_ptr = ctypes.c_void_p()
                # EnumAudioEndpoints (vtable slot 3)
                enum_eps = self._com_vmethod(
                    enum_ptr,
                    3,
                    ctypes.c_long,
                    ctypes.c_int,
                    ctypes.c_uint32,
                    ctypes.POINTER(ctypes.c_void_p),
                )
                hr = enum_eps(
                    enum_ptr,
                    self._E_RENDER,
                    self._DEVICE_STATE_ACTIVE,
                    ctypes.byref(coll_ptr),
                )  # type: ignore[operator]
                if hr != 0 or not coll_ptr.value:
                    return devices
                try:
                    count = ctypes.c_uint32(0)
                    get_count = self._com_vmethod(
                        coll_ptr, 3, ctypes.c_long, ctypes.POINTER(ctypes.c_uint32)
                    )
                    if get_count(coll_ptr, ctypes.byref(count)) != 0:  # type: ignore[operator]
                        return devices
                    get_item = self._com_vmethod(
                        coll_ptr,
                        4,
                        ctypes.c_long,
                        ctypes.c_uint32,
                        ctypes.POINTER(ctypes.c_void_p),
                    )
                    for idx in range(count.value):
                        dev_ptr = ctypes.c_void_p()
                        if get_item(coll_ptr, idx, ctypes.byref(dev_ptr)) == 0 and dev_ptr.value:  # type: ignore[operator]
                            try:
                                info = self._read_device_info(dev_ptr)
                                if info is not None:
                                    devices.append(info)
                            finally:
                                self._release(dev_ptr)
                finally:
                    self._release(coll_ptr)
            finally:
                self._release(enum_ptr)
            return devices

        try:
            return self._with_com(_run)
        except Exception as exc:
            logger.debug("list_render_devices failed: %s", exc)
            return []

    def set_default_render_device(self, device_id: str) -> bool:
        def _run() -> bool:
            ctypes = self._ctypes
            clsid = self._guid_from_string(self._CLSID_POLICY_CONFIG)
            iid = self._guid_from_string(self._IID_IPOLICY_CONFIG)
            cfg_ptr = ctypes.c_void_p()
            hr = self._ole32.CoCreateInstance(
                ctypes.byref(clsid),
                None,
                self._CLSCTX_ALL,
                ctypes.byref(iid),
                ctypes.byref(cfg_ptr),
            )
            if hr != 0 or not cfg_ptr.value:
                logger.warning("IPolicyConfig unavailable: 0x%08X", hr & 0xFFFFFFFF)
                return False
            try:
                # IPolicyConfig::SetDefaultEndpoint (vtable slot 13)
                set_default = self._com_vmethod(
                    cfg_ptr, 13, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_int
                )
                ok = True
                for role in (self._E_CONSOLE, self._E_MULTIMEDIA, self._E_COMMUNICATIONS):
                    res = set_default(cfg_ptr, ctypes.c_wchar_p(device_id), role)  # type: ignore[operator]
                    if res != 0:
                        ok = False
                return ok
            finally:
                self._release(cfg_ptr)

        try:
            return bool(self._with_com(_run))
        except Exception as exc:
            logger.warning("set_default_render_device failed: %s", exc)
            return False


_ACTIVE_MANAGERS: weakref.WeakSet[AudioRouteManager] = weakref.WeakSet()
_HOOKS_INSTALLED = False


def _restore_all_active_managers() -> None:
    for manager in list(_ACTIVE_MANAGERS):
        try:
            manager.restore()
        except Exception:
            pass


def _install_safety_hooks() -> None:
    global _HOOKS_INSTALLED
    if _HOOKS_INSTALLED:
        return
    _HOOKS_INSTALLED = True
    atexit.register(_restore_all_active_managers)
    if threading.current_thread() is threading.main_thread():
        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            prev = signal.getsignal(sig)

            def _handler(signum: int, frame: object, prev_handler: object = prev) -> None:
                _restore_all_active_managers()
                if callable(prev_handler):
                    prev_handler(signum, frame)
                elif prev_handler == signal.SIG_DFL:
                    raise SystemExit(128 + signum)

            try:
                signal.signal(sig, _handler)
            except (OSError, ValueError):
                pass


class AudioRouteManager:
    """Switches default Windows playback to a virtual sink and guarantees restoration."""

    def __init__(self, backend: AudioRoutingBackend | None = None) -> None:
        if backend is None:
            backend = (
                WindowsAudioRoutingBackend()
                if sys.platform == "win32"
                else NullAudioRoutingBackend()
            )
        self._backend = backend
        self._lock = threading.Lock()
        self._original_device: RenderDevice | None = None
        self._virtual_device: RenderDevice | None = None
        _ACTIVE_MANAGERS.add(self)
        _install_safety_hooks()

    @property
    def is_switched(self) -> bool:
        with self._lock:
            return self._original_device is not None

    def find_virtual_sink(self, exclude_device_id: str | None = None) -> RenderDevice | None:
        for dev in self._backend.list_render_devices():
            if exclude_device_id and dev.device_id == exclude_device_id:
                continue
            if is_virtual_audio_sink(dev.name):
                return dev
        return None

    def activate_virtual_route(self) -> tuple[bool, str | None, str | None]:
        """Switch Windows default playback to a virtual cable if installed.

        Returns (switched, capture_device_name, optional_user_hint).
        """
        with self._lock:
            if self._original_device is not None and self._virtual_device is not None:
                return True, self._virtual_device.name, None

            current = self._backend.get_default_render_device()
            if current is None:
                if sys.platform == "win32":
                    return False, None, VB_CABLE_HINT
                return False, None, None

            if is_virtual_audio_sink(current.name):
                # User already routes audio through a virtual cable; capture from it directly.
                return False, current.name, None

            virtual = self.find_virtual_sink(exclude_device_id=current.device_id)
            if virtual is None:
                logger.info(
                    "No virtual audio cable detected; streaming from '%s'. %s",
                    current.name,
                    VB_CABLE_HINT,
                )
                return False, current.name, VB_CABLE_HINT

            if not self._backend.set_default_render_device(virtual.device_id):
                logger.warning("Could not switch default playback device to '%s'.", virtual.name)
                return False, current.name, VB_CABLE_HINT

            self._original_device = current
            self._virtual_device = virtual
            logger.info(
                "Auto-muted PC speakers: routed playback '%s' -> '%s'.",
                current.name,
                virtual.name,
            )
            return True, virtual.name, None

    def restore(self) -> bool:
        """Idempotently restore the original physical default playback device."""
        with self._lock:
            original = self._original_device
            if original is None:
                return False
            self._original_device = None
            self._virtual_device = None

        ok = self._backend.set_default_render_device(original.device_id)
        if ok:
            logger.info("Restored original PC playback device: '%s'.", original.name)
        else:
            logger.warning("Failed to restore PC playback device: '%s'.", original.name)
        return ok
