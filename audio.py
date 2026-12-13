"""Which sound devices Windows has, read without opening any of them (Windows Core Audio, through ctypes).

default_output(): the device games play through unless they pick one, with a warning when it is wireless.
inputs(): the recording devices (microphones, guitar cables, audio interfaces) for the controller check.
Nothing here plays, records or changes a setting.
"""
from __future__ import annotations

import ctypes
import re
import uuid
from ctypes import POINTER, byref, c_uint, c_void_p, c_wchar_p
from dataclasses import dataclass

# Words in a device's name that mean the sound travels over the air (Bluetooth, or a wireless headset's dongle).
# Wireless adds delay, often 30 to 200 ms, which rhythm games then need calibrating for.
WIRELESS_WORDS = (
    "bluetooth", "wireless", "hands-free", "handsfree", "airpods", "buds", "arctis 7", "arctis 9", "arctis pro wireless", "nova pro wireless",
    "nova 7", "nova 5", "lightspeed", "g533", "g535", "g733", "g935", "g pro x wireless", "corsair void", "virtuoso",
    "hs70", "hs80", "stealth 600", "stealth 700", "barracuda", "blackshark v2 pro", "wh-1000", "wf-1000", "jbl",
    "bose", "beats", "xbox wireless", "dualsense wireless",
)
# More words from launcher settings ("wireless_words"), for a wireless headset whose name doesn't say so.
EXTRA_WIRELESS: list = []
STREAM_WORDS = ("steam streaming", "remote audio", "sonar", "voicemeeter", "virtual")


@dataclass
class Device:
    name: str
    wireless: bool = False
    virtual: bool = False


def classify(name: str) -> Device:
    low = name.lower()
    return Device(name, any(w in low for w in (*WIRELESS_WORDS, *EXTRA_WIRELESS)), any(w in low for w in STREAM_WORDS))


def _guid(s: str):
    return (ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(s).bytes_le)


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_byte * 16), ("pid", ctypes.c_ulong)]


_CLSID_ENUM = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_ENUM = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_PKEY_NAME = ("A45C254E-DF1C-4EFD-8020-67D146A850E0", 14)  # PKEY_Device_FriendlyName
E_RENDER, E_CAPTURE, E_CONSOLE, ACTIVE = 0, 1, 0, 1


def _call(obj, index: int, *args, argtypes=()):
    """Calls method number index of a COM object; returns its HRESULT."""
    vtbl = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def _release(obj):
    if obj:
        _call(obj, 2)


def _name_of(device) -> str:
    store = c_void_p()
    if _call(device, 4, 0, byref(store), argtypes=(ctypes.c_ulong, POINTER(c_void_p))) != 0:  # OpenPropertyStore
        return ""
    try:
        key = _PROPERTYKEY(_guid(_PKEY_NAME[0]), _PKEY_NAME[1])
        pv = (ctypes.c_byte * 24)()
        if _call(store, 5, byref(key), byref(pv), argtypes=(POINTER(_PROPERTYKEY), c_void_p)) != 0:  # GetValue
            return ""
        vt = ctypes.c_ushort.from_buffer(pv).value
        name = ""
        if vt == 31:  # VT_LPWSTR
            name = c_wchar_p(c_void_p.from_buffer(pv, 8).value).value or ""
        ctypes.windll.ole32.PropVariantClear(byref(pv))
        return name
    finally:
        _release(store)


def _enumerator():
    ole = ctypes.windll.ole32
    ole.CoInitializeEx(None, 0)  # S_FALSE / RPC_E_CHANGED_MODE are fine: COM is usable either way
    obj = c_void_p()
    hr = ole.CoCreateInstance(byref(_guid(_CLSID_ENUM)), None, 23, byref(_guid(_IID_ENUM)), byref(obj))  # CLSCTX_ALL
    return obj if hr == 0 else None


def default_output() -> Device | None:
    """The default playback device, or None when Windows has none (or this isn't Windows)."""
    try:
        enum = _enumerator()
    except (AttributeError, OSError):
        return None
    if not enum:
        return None
    try:
        dev = c_void_p()
        if _call(enum, 4, E_RENDER, E_CONSOLE, byref(dev), argtypes=(c_uint, c_uint, POINTER(c_void_p))) != 0:
            return None
        try:
            name = _name_of(dev)
        finally:
            _release(dev)
        return classify(name) if name else None
    finally:
        _release(enum)


def _endpoints(flow: int) -> list:
    try:
        enum = _enumerator()
    except (AttributeError, OSError):
        return []
    if not enum:
        return []
    out = []
    try:
        coll = c_void_p()
        if _call(enum, 3, flow, ACTIVE, byref(coll), argtypes=(c_uint, c_uint, POINTER(c_void_p))) != 0:
            return []
        try:
            n = c_uint()
            _call(coll, 3, byref(n), argtypes=(POINTER(c_uint),))
            for i in range(n.value):
                dev = c_void_p()
                if _call(coll, 4, i, byref(dev), argtypes=(c_uint, POINTER(c_void_p))) == 0:
                    try:
                        name = _name_of(dev)
                    finally:
                        _release(dev)
                    if name:
                        out.append(classify(name))
        finally:
            _release(coll)
    finally:
        _release(enum)
    return out


def inputs() -> list:
    """Every active recording device."""
    return _endpoints(E_CAPTURE)


_IID_AUDIO_CLIENT = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"


def output_period_ms() -> float | None:
    """The default playback device's own buffer period in ms (Windows' shared-mode period, usually 10), or None.
    Asks the device's audio client for it without starting a stream, so nothing is opened or played."""
    try:
        enum = _enumerator()
    except (AttributeError, OSError):
        return None
    if not enum:
        return None
    try:
        dev = c_void_p()
        if _call(enum, 4, E_RENDER, E_CONSOLE, byref(dev), argtypes=(c_uint, c_uint, POINTER(c_void_p))) != 0:
            return None
        try:
            client = c_void_p()
            if _call(dev, 3, byref(_guid(_IID_AUDIO_CLIENT)), 23, None, byref(client),  # IMMDevice::Activate
                     argtypes=(c_void_p, ctypes.c_ulong, c_void_p, POINTER(c_void_p))) != 0:
                return None
            try:
                default, minimum = ctypes.c_longlong(), ctypes.c_longlong()
                if _call(client, 9, byref(default), byref(minimum),  # IAudioClient::GetDevicePeriod (100 ns units)
                         argtypes=(POINTER(ctypes.c_longlong), POINTER(ctypes.c_longlong))) != 0:
                    return None
                return default.value / 10000 if default.value > 0 else None
            finally:
                _release(client)
        finally:
            _release(dev)
    finally:
        _release(enum)


def outputs() -> list:
    return _endpoints(E_RENDER)


def describe(dev: Device | None) -> tuple:
    """(line for the menu's header, warning or ""): what games will play through."""
    if dev is None:
        return "Sound: no output device found", "Windows has no sound output: games will be silent"
    short = re.sub(r"\s+", " ", dev.name)
    if dev.wireless:
        return (f"Sound: {short}",
                "Wireless sound adds delay: calibrate each game, or plug in wired headphones or speakers")
    if dev.virtual:
        return f"Sound: {short}", "A virtual or streaming device: its delay is unknown"
    return f"Sound: {short}", ""
