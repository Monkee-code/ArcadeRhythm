"""Rocksmith 2014's two ways to plug in a guitar: the Real Tone Cable (the game as it comes) or an audio interface
through RS_ASIO (github.com/mdias/rs_asio, MIT licence, a third-party mod).

The launcher keeps RS_ASIO's release files in Tools/RS_ASIO (avrt.dll, RS_ASIO.dll, RS_ASIO-template.ini). Choosing
"audio interface" copies the two DLLs into the game's folder and writes RS_ASIO.ini for the ASIO driver found;
choosing "Real Tone Cable" takes away only what the launcher put there. Files it didn't put there are never touched.
Rocksmith.ini is only read.
"""
import shutil
import winreg
from pathlib import Path

DLLS = ("avrt.dll", "RS_ASIO.dll")
INI = "RS_ASIO.ini"
TEMPLATE = "RS_ASIO-template.ini"
MARK = "; Written by ArcadeRhythm for the driver below. Edit Channel= for the input your guitar is plugged into."
# ASIO drivers that are not an audio interface: never picked on their own
GENERIC = ("asio4all", "flexasio", "asio2wasapi", "realtek", "generic low latency", "voicemeeter", "fl studio")


def drivers(reg=winreg) -> list:
    """32-bit ASIO drivers (Rocksmith 2014 is a 32-bit game), interfaces first."""
    names = []
    for path in (r"SOFTWARE\WOW6432Node\ASIO", r"SOFTWARE\ASIO"):
        try:
            with reg.OpenKey(reg.HKEY_LOCAL_MACHINE, path) as k:
                i = 0
                while True:
                    try:
                        names.append(reg.EnumKey(k, i))
                    except OSError:
                        break
                    i += 1
            break  # the WOW6432Node list is the 32-bit one; the plain one only on 32-bit Windows
        except OSError:
            continue
    return sorted(set(names), key=lambda n: (is_generic(n), n.lower()))


def is_generic(name: str) -> bool:
    return any(w in name.lower() for w in GENERIC)


def tools_ready(tools: Path) -> bool:
    return all((tools / n).is_file() for n in DLLS) and (tools / TEMPLATE).is_file()


def same(a: Path, b: Path) -> bool:
    try:
        return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def state(game: Path, tools: Path) -> str:
    """'off' (the game as it comes), 'ours' (put there by the launcher) or 'other' (someone else's RS_ASIO)."""
    present = [n for n in DLLS + (INI,) if (game / n).exists()]
    if not present:
        return "off"
    if all(same(game / n, tools / n) for n in DLLS) and ours_ini(game / INI):
        return "ours"
    return "other"


def ours_ini(p: Path) -> bool:
    try:
        return p.read_text(encoding="utf-8", errors="replace").startswith(MARK)
    except OSError:
        return False


def ini_text(template: str, driver: str) -> str:
    out = []
    for line in template.splitlines():
        if line.strip().startswith("Driver="):
            line = f"Driver={driver}"
        out.append(line)
    return MARK + "\n" + "\n".join(out) + "\n"


def rocksmith_ini_problems(game: Path) -> list:
    """What RS_ASIO needs in Rocksmith.ini that isn't so. Only read: the launcher never changes it."""
    try:
        text = (game / "Rocksmith.ini").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    vals = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip().lower()] = v.strip()
    out = []
    for key in ("ExclusiveMode", "Win32UltraLowLatencyMode"):
        if vals.get(key.lower()) not in (None, "1"):
            out.append(f"Rocksmith.ini has {key}={vals[key.lower()]}; RS_ASIO needs {key}=1")
    return out


def use_interface(game: Path, tools: Path, reg=winreg) -> tuple:
    """Puts RS_ASIO in place. Returns (problem or None, message)."""
    st = state(game, tools)
    if st == "other":
        return None, "RS_ASIO already set up in the game's folder (not by the launcher): left as it is"
    if st == "ours":
        return None, "Guitar input: audio interface (RS_ASIO)"
    if not tools_ready(tools):
        return (f"RS_ASIO isn't in {tools}: unzip RS_ASIO's release (github.com/mdias/rs_asio) there, and rename "
                f"its RS_ASIO.ini to {TEMPLATE}"), ""
    found = drivers(reg)
    if not found:
        return ("No 32-bit ASIO driver found. Install your audio interface's own driver (Rocksmith is a 32-bit game, "
                "so the driver must have a 32-bit part)"), ""
    driver = found[0]
    try:
        template = (tools / TEMPLATE).read_text(encoding="utf-8", errors="replace")
        for n in DLLS:
            shutil.copy2(tools / n, game / n)
        (game / INI).write_text(ini_text(template, driver), encoding="utf-8")
    except OSError as e:
        use_cable(game, tools)
        return f"Couldn't copy RS_ASIO into the game's folder: {e}", ""
    msg = f"Guitar input: audio interface (RS_ASIO, driver \"{driver}\")"
    if is_generic(driver):
        msg += ". That is not an audio interface's own driver"
    return None, msg


def use_cable(game: Path, tools: Path) -> tuple:
    """Takes away the RS_ASIO files the launcher put there. Returns (problem or None, message)."""
    st = state(game, tools)
    if st == "other":
        return ("RS_ASIO is in the game's folder but wasn't put there by the launcher, so it was left. To use the "
                f"Real Tone Cable, take {', '.join(DLLS)} and {INI} out of {game} yourself"), ""
    if st == "ours":
        try:
            for n in DLLS + (INI,):
                (game / n).unlink(missing_ok=True)
        except OSError as e:
            return f"Couldn't take RS_ASIO out of the game's folder: {e}", ""
    return None, "Guitar input: Real Tone Cable"
