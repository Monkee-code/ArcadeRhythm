"""RetroArch's audio latency, picked from this computer's sound setup each time a RetroArch game starts.

RetroArch keeps a sound buffer of audio_latency ms. Too small and the sound crackles; too big and every note is
heard late, which is what a rhythm game can't have. The right size depends on the PC:
- the sound output's own buffer period (Windows' shared-mode period, usually 10 ms): the buffer must hold about
  three of them;
- wireless or virtual outputs, which deliver in bigger, less even chunks: at least 64 ms, or they crackle;
- a PC with few CPU threads has less room to keep the buffer topped up: 16 ms more.

The value goes in a small file of its own that RetroArch reads after retroarch.cfg (--appendconfig), so
retroarch.cfg itself is never rewritten. Setting "retroarch_latency" in launcher.json or local-games.json: "auto"
(the default), a number of ms to always use, or "off" to leave RetroArch's own setting alone.
"""
from __future__ import annotations

import math
from pathlib import Path

FILE_NAME = "arcaderhythm-audio.cfg"
MIN_MS, MAX_MS = 24, 128


def choose(dev, period_ms: float | None, threads: int | None) -> tuple:
    """(ms, why) for a sound device (audio.Device or None), its buffer period and the PC's CPU thread count."""
    if dev is None:
        return 64, "no sound output found"
    period = period_ms if period_ms and period_ms > 0 else 10.0
    ms = max(MIN_MS, 8 * math.ceil(3 * period / 8))  # three periods, rounded up to a multiple of 8
    why = [f"{period:g} ms device period"]
    if dev.wireless:
        ms, why = max(ms, 64), why + ["wireless output"]
    elif dev.virtual:
        ms, why = max(ms, 64), why + ["virtual output"]
    else:
        why.append("wired output")
    if threads is not None and threads < 4:
        ms += 16
        why.append(f"{threads} CPU threads")
    return min(ms, MAX_MS), ", ".join(why)


def setting(settings: dict):
    """'auto', 'off' or a fixed number of ms, from the launcher settings."""
    v = settings.get("retroarch_latency", "auto")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return max(MIN_MS, min(int(v), MAX_MS))
    return "off" if str(v).lower() == "off" else "auto"


def write(retroarch_dir: Path, ms: int) -> Path:
    """Writes the add-on config next to retroarch.exe; returns its path."""
    path = Path(retroarch_dir) / FILE_NAME
    path.write_text(f'# Written by ArcadeRhythm each time a RetroArch game starts; see ralatency.py.\n'
                    f'audio_latency = "{int(ms)}"\n', encoding="utf-8")
    return path


def is_retroarch(cmd: list) -> bool:
    return bool(cmd) and Path(cmd[0]).name.lower() == "retroarch.exe"
