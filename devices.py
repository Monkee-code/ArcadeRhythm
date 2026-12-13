"""Which game controllers are plugged in, sorted into the kinds of controller rhythm games use.

Everything is read from Windows' device list, XInput's capabilities, the MIDI input list and the recording devices.
No device is opened for reading, so nothing is held and a game can always have every controller to itself.

kinds(): the set of controller kinds connected now, for the "Ready now" view and the warning before a game.
scan(): the devices found, each with its kind, for the Menu's controller page.
The user can say what a device is (a generic button box, for example): see Overrides, kept in controllers.json.
"""
from __future__ import annotations

import ctypes
import json
import re
from ctypes import byref, c_ulong, c_void_p, c_wchar
from dataclasses import dataclass
from pathlib import Path

import audio

# The kinds of controller, in the order the tabs show them, with the name people know them by.
KINDS = {
    "pad": "Gamepad",
    "guitar": "Guitar",
    "drums": "Drums",
    "realguitar": "Real guitar",
    "mic": "Microphone",
    "dancepad": "Dance pad",
    "taiko": "Taiko drum",
    "turntable": "Turntable & keys",
    "buttons": "Button controller",
    "midi": "MIDI keys & DJ",
    "keyboard": "Keyboard & mouse",
    "touch": "Touch / stylus",
    "motion": "Motion & VR",
}
SHORT = {"pad": "Gamepad", "guitar": "Guitar", "drums": "Drums", "realguitar": "Real guitar", "mic": "Mic",
         "dancepad": "Dance pad", "taiko": "Taiko", "turntable": "Turntable", "buttons": "Buttons",
         "midi": "MIDI", "keyboard": "Keyboard", "touch": "Touch",
         "motion": "VR"}
ALWAYS = {"keyboard"}  # a PC always has a keyboard and mouse
# "touch" games play with the mouse as a stylus (DS games); "motion" ones need a VR headset or motion controls, which
# are never assumed: say so on the controller page (Menu > Controllers connected) when you have them.

# USB ids from usb.ids, Linux's hid-ids.h and xpad.c (see Docs/CONTROLLER-SETUP.md). Ids that weren't checked are
# not listed: those devices are known by name, or the user says what they are.
KNOWN_IDS = {
    "12BA:00FF": "realguitar",  # Rocksmith Real Tone cable
    "12BA:0100": "guitar", "12BA:0200": "guitar", "12BA:2430": "guitar", "12BA:074B": "guitar",
    "1BAD:0004": "guitar", "1BAD:3010": "guitar", "1BAD:3430": "guitar", "1BAD:0002": "guitar",
    "1430:4748": "guitar", "1430:474C": "guitar", "1430:07BB": "guitar",
    "12BA:0120": "drums", "12BA:0210": "drums", "12BA:0218": "drums", "1BAD:0005": "drums", "1BAD:3110": "drums",
    "1BAD:3138": "drums", "1BAD:0003": "drums", "1BAD:0130": "drums", "0738:9871": "drums",
    "12BA:0140": "turntable",  # DJ Hero turntable
    "1430:474B": "drums",  # Guitar Hero MIDI drum interface
    "0738:4540": "dancepad", "0738:45FF": "dancepad", "0738:4740": "dancepad", "0738:4743": "dancepad",
    "0738:6040": "dancepad", "0C12:8809": "dancepad", "0E6F:0105": "dancepad", "12AB:0004": "dancepad",
    "12AB:8809": "dancepad", "1430:8888": "dancepad",
    "0F0D:01B1": "taiko", "0F0D:01B2": "taiko",
    "1415:0000": "mic", "1415:0020": "mic",  # SingStar microphones
    "0F0D:013C": "buttons", "0F0D:00FB": "buttons",  # Hori Project DIVA controllers (listed in Proton issue 5982)
}

# Words in a device's name, checked in this order (the first that matches decides).
NAME_WORDS = [
    ("realguitar", ("rocksmith", "real tone")),
    ("taiko", ("taiko", "tatacon")),
    ("dancepad", ("dance pad", "dancepad", "dance mat", "ddr", "l-tek", "ltek", "stepmania", "pump it up", "rhythm pad",
                  "impact dance")),
    ("turntable", ("turntable", "dj hero", "iidx", "beatmania", "infinitas", "faucetwand", "phoenixwan", "dao ",
                   "yuancon", "premium model", "entry model")),
    ("buttons", ("sound voltex", "sdvx", "pop'n", "popn", "project diva", "hori diva", "gamo2", "arcin", "djmax",
                 "pocket voltex", "nemsys", "chunithm", "maimai")),
    ("drums", ("drum", "drumkit")),
    ("guitar", ("guitar", "les paul", "stratocaster", "x-plorer", "xplorer", "riffmaster", "jaguar")),
    ("midi", ("keytar", "midi pro", "pro-adapter")),
    ("mic", ("singstar", "usb microphone", "rock band mic", "lips")),
]
# MIDI inputs: a DJ controller, an electronic drum kit, else a keyboard.
MIDI_WORDS = [
    ("turntable", ("ddj", "traktor", "kontrol s", "mixtrack", "numark", "pioneer", "hercules", "djcontrol", "dj ",
                   "rane", "denon dj", "mc7000", "flx")),
    ("drums", ("td-", "alesis", "dtx", "e-drum", "edrum", "drum", "simmons", "nitro", "strike", "surge")),
]
# Recording devices that are probably an instrument input (an audio interface or a guitar cable).
INSTRUMENT_INPUT = ("rocksmith", "real tone", "scarlett", "focusrite", "audient", "umc", "behringer", "irig", "komplete audio", "motu", "presonus", "line 6", "hi-z",
                    "instrument", "guitar", "volt ", "ssl 2", "id4", "id14", "evo 4", "evo 8", "mackie", "zoom",
                    "boss", "katana", "fender", "positive grid", "spark",
                    "audio interface")
# More words from launcher settings ("instrument_inputs"), for an audio interface whose name isn't above.
EXTRA_INSTRUMENT: list = []

XINPUT_SUBTYPES = {1: "pad", 2: "pad", 3: "pad", 4: "pad", 5: "dancepad", 6: "guitar", 7: "guitar", 8: "drums",
                   0x0B: "guitar", 0x13: "pad"}
XINPUT_NAMES = {1: "XInput gamepad", 2: "XInput wheel", 3: "XInput arcade stick", 4: "XInput flight stick",
                5: "XInput dance pad", 6: "XInput guitar", 7: "XInput guitar", 8: "XInput drum kit",
                0x0B: "XInput bass guitar", 0x13: "XInput arcade pad"}


@dataclass
class Found:
    name: str
    kind: str | None  # None: a game controller of unknown kind (counts as a gamepad until you say otherwise)
    key: str  # "VID:PID", "xinput:<slot>", "midi:<name>" or "audio:<name>": what an override is kept under
    source: str  # "usb", "xinput", "midi" or "audio"
    guessed: bool = False  # the kind comes from the name or from being a generic controller, not from a known id

    @property
    def effective(self) -> str:
        return self.kind or "pad"


def kind_from_name(name: str, table=NAME_WORDS) -> str | None:
    low = name.lower()
    for kind, words in table:
        if any(w in low for w in words):
            return kind
    return None


# ---------------------------------------------------------------------------
# XInput


class _XCAPS(ctypes.Structure):
    _fields_ = [("Type", ctypes.c_ubyte), ("SubType", ctypes.c_ubyte), ("Flags", ctypes.c_ushort),
                ("pad", ctypes.c_ubyte * 16)]


_xinput = None


def xinput():
    global _xinput
    if _xinput is None:
        for name in ("xinput1_4", "xinput1_3", "xinput9_1_0"):
            try:
                _xinput = ctypes.windll.LoadLibrary(name)
                break
            except (OSError, AttributeError):
                continue
        else:
            _xinput = False
    return _xinput or None


def xinput_subtypes() -> dict:
    """slot -> XInput subtype, for each connected XInput device."""
    x = xinput()
    out = {}
    if not x:
        return out
    for slot in range(4):
        caps = _XCAPS()
        if x.XInputGetCapabilities(slot, 0, byref(caps)) == 0:
            out[slot] = caps.SubType
    return out


# ---------------------------------------------------------------------------
# Windows' device list (SetupAPI): present USB, HID and Bluetooth devices, without opening them


class _DEVINFO(ctypes.Structure):
    _fields_ = [("cbSize", c_ulong), ("ClassGuid", ctypes.c_byte * 16), ("DevInst", c_ulong), ("Reserved", c_void_p)]


class _DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_byte * 16), ("pid", c_ulong)]


_BUS_DESC = "540B947E-8B40-45BC-A8A2-6A0B894CBDA2"  # DEVPKEY_Device_BusReportedDeviceDesc, 4
VIDPID = re.compile(r"VID[_&](?:0002|0001)?([0-9A-F]{4})[^\\]*?PID[_&]([0-9A-F]{4})", re.I)


def _strings(raw: bytes) -> list:
    return [s for s in raw.decode("utf-16-le", "ignore").split("\0") if s]


def pnp_devices() -> list:
    """[(instance id, hardware ids, compatible ids, name)] for present USB, HID and Bluetooth devices."""
    try:
        sa = ctypes.windll.setupapi
    except AttributeError:
        return []
    import uuid
    sa.SetupDiGetClassDevsW.restype = c_void_p
    out = []
    key = _DEVPROPKEY((ctypes.c_byte * 16).from_buffer_copy(uuid.UUID(_BUS_DESC).bytes_le), 4)
    for enumerator in ("USB", "HID", "BTHENUM", "BTHLEDEVICE"):
        h = sa.SetupDiGetClassDevsW(None, enumerator, None, 0x2 | 0x4)  # DIGCF_PRESENT | DIGCF_ALLCLASSES
        if not h or h == c_void_p(-1).value:
            continue
        try:
            i = 0
            while True:
                info = _DEVINFO()
                info.cbSize = ctypes.sizeof(_DEVINFO)
                if not sa.SetupDiEnumDeviceInfo(c_void_p(h), i, byref(info)):
                    break
                i += 1
                buf = (c_wchar * 512)()
                inst = buf.value if sa.SetupDiGetDeviceInstanceIdW(c_void_p(h), byref(info), buf, 512, None) else ""

                def prop(code):
                    raw = (ctypes.c_byte * 2048)()
                    if sa.SetupDiGetDeviceRegistryPropertyW(c_void_p(h), byref(info), code, None, raw, 2048, None):
                        return _strings(bytes(raw))
                    return []
                name = ""
                raw = (ctypes.c_byte * 1024)()
                ptype = c_ulong()
                if sa.SetupDiGetDevicePropertyW(c_void_p(h), byref(info), byref(key), byref(ptype), raw, 1024, None, 0):
                    name = (_strings(bytes(raw)) or [""])[0]
                name = name or (prop(12) or prop(0) or [""])[0]  # SPDRP_FRIENDLYNAME, SPDRP_DEVICEDESC
                out.append((inst, prop(1), prop(2), name))
        finally:
            sa.SetupDiDestroyDeviceInfoList(c_void_p(h))
    return out


GENERIC_NAMES = ("hid-compliant", "usb input device", "game controller", "usb composite", "bluetooth", "xinput",
                 "xbox", "hid ", "unknown", "generic")


def usb_controllers(devices: list | None = None) -> list:
    """[Found] for each game controller or known rhythm device in the device list (XInput ones excepted: those
    are read through XInput, which knows their kind)."""
    devices = pnp_devices() if devices is None else devices
    by_id: dict = {}
    for inst, hw, compat, name in devices:
        m = VIDPID.search(inst) or next((VIDPID.search(x) for x in hw if VIDPID.search(x)), None)
        if not m:
            continue
        vp = f"{m.group(1).upper()}:{m.group(2).upper()}"
        d = by_id.setdefault(vp, {"names": [], "game": False, "xinput": False})
        if name:
            d["names"].append(name)
        ids = " ".join([inst] + hw + compat).upper()
        if "IG_" in ids or "XINPUT" in ids:
            d["xinput"] = True
        if "HID_DEVICE_SYSTEM_GAME" in ids:
            d["game"] = True
    out = []
    for vp, d in by_id.items():
        names = sorted(set(d["names"]), key=lambda n: any(g in n.lower() for g in GENERIC_NAMES))
        name = names[0] if names else vp
        kind = KNOWN_IDS.get(vp)
        guessed = False
        if not kind:
            kind = kind_from_name(" ".join(names))
            guessed = True
        if d["xinput"] and not KNOWN_IDS.get(vp):
            continue  # XInput reports it, with its kind
        if kind == "realguitar" and vp != "12BA:00FF":
            pass
        if kind or d["game"]:
            out.append(Found(name, kind, vp, "usb", guessed))
    return out


# ---------------------------------------------------------------------------
# MIDI inputs (winmm): listed by name, never opened


class _MIDIINCAPS(ctypes.Structure):
    _fields_ = [("wMid", ctypes.c_ushort), ("wPid", ctypes.c_ushort), ("vDriverVersion", c_ulong),
                ("szPname", c_wchar * 32), ("dwSupport", c_ulong)]


def midi_inputs() -> list:
    try:
        mm = ctypes.windll.winmm
    except AttributeError:
        return []
    out = []
    for i in range(mm.midiInGetNumDevs()):
        caps = _MIDIINCAPS()
        if mm.midiInGetDevCapsW(i, byref(caps), ctypes.sizeof(caps)) == 0 and caps.szPname:
            out.append(caps.szPname)
    return out


def midi_kind(name: str) -> str:
    return kind_from_name(name, MIDI_WORDS) or "midi"


# ---------------------------------------------------------------------------


class Overrides:
    """What the user said a device is: {key: kind}, in controllers.json."""

    def __init__(self, path: Path):
        self.path = path
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.kinds = {k: v for k, v in data.get("kinds", {}).items() if v in KINDS or v == "ignore"}
        except (OSError, ValueError, AttributeError):
            self.kinds = {}

    def save(self):
        try:
            self.path.write_text(json.dumps({"kinds": self.kinds}, indent=2), encoding="utf-8")
        except OSError:
            pass


def scan(overrides: Overrides | None = None, pnp=None, xin=None, midi=None, inputs=None) -> list:
    """[Found]: every controller-like device connected now. The arguments stand in for Windows in tests."""
    found = []
    for slot, sub in sorted((xinput_subtypes() if xin is None else xin).items()):
        found.append(Found(f"{XINPUT_NAMES.get(sub, 'XInput device')} (player {slot + 1})",
                           XINPUT_SUBTYPES.get(sub, "pad"), f"xinput:{sub}", "xinput"))
    found += usb_controllers(pnp)
    for name in (midi_inputs() if midi is None else midi):
        found.append(Found(name, midi_kind(name), f"midi:{name}", "midi", True))
    for dev in (audio.inputs() if inputs is None else inputs):
        if dev.virtual:
            continue
        low = dev.name.lower()
        kind = "realguitar" if any(w in low for w in (*INSTRUMENT_INPUT, *EXTRA_INSTRUMENT)) else "mic"
        found.append(Found(dev.name + (" (wireless)" if dev.wireless else ""), kind, f"audio:{dev.name}", "audio",
                           kind != "realguitar" or "rocksmith" not in low))
    if overrides:
        kept = []
        for f in found:
            k = overrides.kinds.get(f.key)
            if k == "ignore":
                continue
            if k:
                f.kind, f.guessed = k, False
            kept.append(f)
        found = kept
    return found


def kinds_of(found: list) -> set:
    """The controller kinds those devices give, plus keyboard and mouse. A mouse is also a stylus ("touch")."""
    out = set(ALWAYS) | {"touch"}
    out |= {f.effective for f in found}
    return out
