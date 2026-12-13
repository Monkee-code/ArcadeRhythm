"""Steam games: which are installed, where, and which of their processes are running.

Read from Steam's own files (libraryfolders.vdf and each library's appmanifest_<id>.acf), so it is right even when
Steam isn't running. Games start through steam://rungameid/<id>; the launcher then finds the game's process by its
install folder, to know when it runs, when it ended, and what to close when you hold the quit buttons.
"""
from __future__ import annotations

import ctypes
import os
import re
import time
from ctypes import byref, c_ulong, c_void_p, c_wchar
from dataclasses import dataclass
from pathlib import Path

# Helpers some games start beside themselves, which say nothing about whether the game runs.
IGNORE = {"unitycrashhandler64.exe", "unitycrashhandler32.exe", "crashreportclient.exe", "crashpad_handler.exe",
          "easyanticheat.exe", "easyanticheat_eos.exe", "vc_redist.x64.exe", "vc_redist.x86.exe", "dxsetup.exe",
          "dotnetfx.exe", "uninstall.exe", "unins000.exe", "cefsharp.browsersubprocess.exe", "steamerrorreporter.exe",
          "steamerrorreporter64.exe"}


def parse_vdf(text: str) -> dict:
    """Valve's KeyValues text: "key" "value" pairs and "key" { ... } blocks. Keys are kept as written."""
    tokens = re.findall(r'"((?:[^"\\]|\\.)*)"|([{}])', text)
    root: dict = {}
    stack = [root]
    key = None
    for s, brace in tokens:
        if brace == "{":
            child: dict = {}
            stack[-1][key if key is not None else ""] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = s.replace("\\\\", "\\")
        else:
            stack[-1][key] = s.replace("\\\\", "\\")
            key = None
    return root


def _lower(d: dict) -> dict:
    return {k.lower(): (_lower(v) if isinstance(v, dict) else v) for k, v in d.items()}


def steam_root() -> Path | None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            p = Path(winreg.QueryValueEx(k, "SteamPath")[0])
            if p.is_dir():
                return p
    except (OSError, ImportError):
        pass
    for p in (Path(r"C:\Program Files (x86)\Steam"), Path(r"C:\Program Files\Steam")):
        if p.is_dir():
            return p
    return None


def libraries(root: Path | None = None) -> list:
    """Every Steam library folder (each has a steamapps folder)."""
    root = root or steam_root()
    if not root:
        return []
    out = [root]
    try:
        data = _lower(parse_vdf((root / "steamapps" / "libraryfolders.vdf").read_text(encoding="utf-8", errors="replace")))
        for entry in data.get("libraryfolders", {}).values():
            path = entry.get("path") if isinstance(entry, dict) else entry  # old files: "1" "D:\\SteamLibrary"
            if isinstance(path, str) and path:
                p = Path(path)
                if p.is_dir() and all(p.resolve() != q.resolve() for q in out):
                    out.append(p)
    except OSError:
        pass
    return out


@dataclass
class App:
    appid: str
    name: str
    folder: Path  # steamapps/common/<installdir>
    installed: bool  # fully installed (StateFlags has 4, "fully installed"), and its folder is there
    state: int


class Library:
    """What Steam has installed, read again at most every few seconds."""

    def __init__(self, root: Path | None = None, max_age: float = 5.0):
        self.root, self.max_age = root, max_age
        self.apps: dict = {}
        self.read_at = -1e9

    def refresh(self, force: bool = False) -> dict:
        if not force and time.monotonic() - self.read_at < self.max_age:
            return self.apps
        apps = {}
        for lib in libraries(self.root):
            for acf in (lib / "steamapps").glob("appmanifest_*.acf"):
                try:
                    data = _lower(parse_vdf(acf.read_text(encoding="utf-8", errors="replace"))).get("appstate", {})
                except OSError:
                    continue
                appid = str(data.get("appid") or acf.stem.split("_")[-1])
                folder = lib / "steamapps" / "common" / str(data.get("installdir", ""))
                try:
                    state = int(data.get("stateflags", "0"))
                except ValueError:
                    state = 0
                apps[appid] = App(appid, str(data.get("name", appid)), folder,
                                  bool(state & 4) and bool(data.get("installdir")) and folder.is_dir(), state)
        self.apps, self.read_at = apps, time.monotonic()
        return apps

    def app(self, appid) -> App | None:
        return self.refresh().get(str(appid))

    def installed(self, appid) -> bool:
        a = self.app(appid)
        return bool(a and a.installed)


def appid_of(link: str) -> str | None:
    m = re.match(r"steam://(?:rungameid|run|install|store)/(\d+)", link or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# Processes (Windows)


class _PE32(ctypes.Structure):
    _fields_ = [("dwSize", c_ulong), ("cntUsage", c_ulong), ("th32ProcessID", c_ulong),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", c_ulong), ("cntThreads", c_ulong),
                ("th32ParentProcessID", c_ulong), ("pcPriClassBase", ctypes.c_long), ("dwFlags", c_ulong),
                ("szExeFile", c_wchar * 260)]


def processes() -> list:
    """[(pid, full exe path or "", start time as a FILETIME number)] for every process we may look at."""
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = c_void_p
    k32.OpenProcess.restype = c_void_p
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    pids = []
    try:
        e = _PE32()
        e.dwSize = ctypes.sizeof(e)
        ok = k32.Process32FirstW(c_void_p(snap), byref(e))
        while ok:
            pids.append(e.th32ProcessID)
            ok = k32.Process32NextW(c_void_p(snap), byref(e))
    finally:
        k32.CloseHandle(c_void_p(snap))
    out = []
    for pid in pids:
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = (c_wchar * 1024)()
            n = c_ulong(1024)
            path = buf.value if k32.QueryFullProcessImageNameW(c_void_p(h), 0, buf, byref(n)) else ""
            times = (ctypes.c_ulonglong * 4)()
            started = times[0] if k32.GetProcessTimes(c_void_p(h), byref(times, 0), byref(times, 8),
                                                      byref(times, 16), byref(times, 24)) else 0
            out.append((pid, path, started))
        finally:
            k32.CloseHandle(c_void_p(h))
    return out


def filetime_now() -> int:
    ft = ctypes.c_ulonglong()
    ctypes.windll.kernel32.GetSystemTimeAsFileTime(byref(ft))
    return ft.value


def in_folder(path: str, folder: Path) -> bool:
    if not path:
        return False
    p, f = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(str(folder)))
    return p.startswith(f.rstrip("\\/") + os.sep)


def game_processes(folder: Path, since: int = 0, procs=None) -> list:
    """[(pid, path)] of the processes running from inside folder, started at or after since (a FILETIME)."""
    out = []
    for pid, path, started in (processes() if procs is None else procs):
        if in_folder(path, folder) and Path(path).name.lower() not in IGNORE and started >= since:
            out.append((pid, path))
    return out


def windows_of(pids: set) -> list:
    u32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, c_void_p, c_void_p)
    def each(hwnd, _):
        pid = c_ulong()
        u32.GetWindowThreadProcessId(c_void_p(hwnd), byref(pid))
        if pid.value in pids and u32.IsWindowVisible(c_void_p(hwnd)):
            found.append(hwnd)
        return True

    u32.EnumWindows(each, None)
    return found


def ask_to_close(pids: set) -> int:
    """Asks the game's windows to close (as their own close button would). Returns how many were asked."""
    wins = windows_of(pids)
    for hwnd in wins:
        ctypes.windll.user32.PostMessageW(c_void_p(hwnd), 0x0010, 0, 0)  # WM_CLOSE
    return len(wins)


def terminate(pids: set) -> None:
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = c_void_p
    for pid in pids:
        h = k32.OpenProcess(0x0001, False, pid)  # PROCESS_TERMINATE
        if h:
            k32.TerminateProcess(c_void_p(h), 1)
            k32.CloseHandle(c_void_p(h))


class Watch:
    """A Steam game started by this launcher: waits for its process, follows it, and closes only it.

    phase: "starting" (Steam is starting it, up to start_timeout), "running", "closing", "ended" or "timeout".
    """

    def __init__(self, folder: Path, start_timeout: float = 120.0, gone_after: float = 4.0, close_wait: float = 6.0,
                 procs=processes, clock=time.monotonic, now_ft=filetime_now):
        self.folder, self.start_timeout, self.gone_after, self.close_wait = folder, start_timeout, gone_after, close_wait
        self.procs, self.clock = procs, clock
        self.since = now_ft() - 20_000_000  # 2 s of slack for clocks
        self.started = clock()
        self.phase = "starting"
        self.pids: set = set()
        self.last_seen = None
        self.close_at = None

    def update(self) -> str:
        if self.phase in ("ended", "timeout"):
            return self.phase
        now = self.clock()
        found = {pid for pid, _ in game_processes(self.folder, self.since, self.procs())}
        if found:
            self.pids |= found
            self.last_seen = now
            if self.phase == "starting":
                self.phase = "running"
        if self.phase == "starting" and now - self.started > self.start_timeout:
            self.phase = "timeout"
        elif self.phase in ("running", "closing") and not found and self.last_seen is not None \
                and now - self.last_seen >= self.gone_after:
            self.phase = "ended"
        elif self.phase == "closing" and found and now >= self.close_at:
            terminate(found)  # it didn't close when asked: only its own processes, started by this launch
            self.close_at = now + self.close_wait
        return self.phase

    def close(self, ask=ask_to_close) -> None:
        """Asks politely first; update() ends what is still there after close_wait seconds."""
        if self.phase == "starting":
            self.phase = "ended"
            return
        if self.phase != "running":
            return
        ask(self.pids)
        self.phase = "closing"
        self.close_at = self.clock() + self.close_wait
