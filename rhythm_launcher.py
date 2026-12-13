"""ArcadeRhythm: one fullscreen menu for rhythm games, sorted by the controller each one wants.

Made from the ArcadeFlight launcher. Games, emulators and settings live in launcher.json; games and paths only this
PC has go in local-games.json. Browse by controller (gamepad, guitar, drums, real guitar, microphone, dance pad,
Taiko drum, turntable, button controller, MIDI, keyboard, touch), by kind of game or by title (A-Z); "Ready now" (Y, or P) shows
what can be played with what is plugged in at this moment.

The menu is used with an Xbox-style controller or the keyboard (xpad.py says why instruments and dance pads never
move it). Controllers are found without being opened (devices.py), Steam games are followed by their install folder
(steam.py), and the sound output is checked for wireless delay (audio.py).
"""
from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from dataclasses import dataclass, field, fields
from pathlib import Path

os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")

import pygame  # noqa: E402

import artwork  # noqa: E402
import audio  # noqa: E402
import crt  # noqa: E402
import devices  # noqa: E402
import ralatency  # noqa: E402
import rsasio  # noqa: E402
import screen  # noqa: E402
import steam  # noqa: E402
import xpad  # noqa: E402

# ARCADERHYTHM_DIR: run the source against another folder (tests, and trying it on the real games folder)
APP_DIR = Path(os.environ.get("ARCADERHYTHM_DIR") or
               Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent)
CONFIG_PATH = APP_DIR / "launcher.json"
LOCAL_PATH = APP_DIR / "local-games.json"
CONTROLLERS_PATH = APP_DIR / "controllers.json"
ART_DIR = APP_DIR / "art"
LOG_PATH = APP_DIR / "launcher.log"
STATE_PATH = APP_DIR / "state.json"
RES_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ICON_PATH = RES_DIR / "icon" / "ArcadeRhythm-icon.png"
crt.PRESET = "ArcadeRhythmCRT.ini"

W, H = 1280, 720
SETUP_LEFT = 640
COLS, ROWS_VISIBLE = 5, 3
TILE_W, TILE_H = 220, 124
GAP_X, GAP_Y = 18, 18
GRID_LEFT = (W - (COLS * TILE_W + (COLS - 1) * GAP_X)) // 2
GRID_TOP = 100
ROW_STEP = TILE_H + GAP_Y
CARD_W, CARD_H = 460, 270
VIEWS = ("grid", "carousel")
MODES = ("controller", "game", "title")  # browse by controller, by kind of game, or by title (A-Z)
MODE_NAMES = {"controller": "by controller", "game": "by kind of game", "title": "by title (A-Z)"}


def title_letter(title: str) -> str:
    """The letter a game is filed under when browsing by title: its first letter or digit; '#' for a digit."""
    for ch in title.upper():
        if ch.isalpha():
            return ch
        if ch.isdigit():
            return "#"
    return "#"


def title_key(title: str) -> str:
    return "".join(ch for ch in title.lower() if ch.isalnum() or ch == " ").strip()

BG = (11, 13, 19)
TEXT = (236, 238, 244)
DIM = (150, 156, 172)
FAINT = (92, 98, 114)
GREEN = (80, 205, 125)
AMBER = (236, 172, 64)
RED = (236, 92, 84)
BLUE = (96, 170, 236)
PANEL = (24, 27, 36)

KIND_COLORS = {"pad": "#5a8ae0", "guitar": "#e0503c", "drums": "#e08a3c", "realguitar": "#c0603c",
               "mic": "#c050c0", "dancepad": "#3cc0a0", "taiko": "#e04070", "turntable": "#7d6bd6",
               "buttons": "#e0c03c", "midi": "#50a0c0", "keyboard": "#8a96aa", "touch": "#60c060", "motion": "#40b0b0"}
GAME_TABS = [("all", "All games"), ("installed", "On this PC"), ("pc", "PC & Steam"), ("console", "Consoles"),
             ("arcade", "Arcade"), ("wish", "To get"), ("tools", "Song tools")]
CONSOLES = {"psx", "ps2", "psp", "ps3", "dreamcast", "nds", "gba", "wonderswan", "switch"}


def log(msg: str) -> None:
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Games and launching


@dataclass
class Game:
    id: str
    title: str
    system: str
    year: int | None = None
    emulator: str | None = None
    rom: str | None = None
    romdir: str | None = None
    romset: str | None = None
    file: str | None = None  # a file in the emulator's folder that is the game (RPCS3's EBOOT.BIN)
    chd: list | None = None  # MAME disc images the game needs, in ROMs/mame/<set>/
    exe: str | None = None
    exe_hint: str | None = None  # what to put in local-games.json when exe isn't set
    link: str | None = None  # steam://rungameid/<id>
    owned: bool | None = None  # a Steam game that seems to be in the library (seen in Steam's library cache)
    args: list | None = None
    extra_args: list | None = None
    cwd: str | None = None
    note: str = ""
    url: str | None = None
    crt: dict | bool | None = None
    libretro: list | None = None
    rs_asio: bool = False  # Rocksmith 2014: ask "Real Tone Cable or audio interface (RS_ASIO)" when it starts
    get: dict | None = None  # a game to get: {"where", "how", "free", "group"}
    play: dict = field(default_factory=dict)  # see Docs/CONTROLLER-SETUP.md: best, ok, players, needs, calib, ...

    @classmethod
    def from_dict(cls, d: dict) -> "Game":
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})

    @property
    def best(self) -> list:
        return list(self.play.get("best", []))

    @property
    def ok(self) -> list:
        return list(self.play.get("ok", []))

    @property
    def appid(self) -> str | None:
        return steam.appid_of(self.link) if self.link else None

    @property
    def group(self) -> str:
        if self.system == "wish":
            return "wish"
        if self.system in CONSOLES:
            return "console"
        return self.system


@dataclass
class Config:
    settings: dict
    systems: list
    emulators: dict
    games: list
    kinds_order: list


def load_config(path: Path = CONFIG_PATH) -> Config:
    data = json.loads(path.read_text(encoding="utf-8"))
    raw = list(data.get("games", []))
    settings = dict(data.get("settings", {}))
    local = path.parent / LOCAL_PATH.name
    if local.is_file():
        try:
            loc = json.loads(local.read_text(encoding="utf-8"))
            by_id = {g["id"]: g for g in raw}
            for g in loc.get("games", []):
                if g.get("id") in by_id:
                    by_id[g["id"]].update(g)  # this PC's paths for a game launcher.json has
                else:
                    raw.append(g)
            settings.update(loc.get("settings", {}))
        except (OSError, ValueError, TypeError, KeyError) as e:
            log(f"{local.name}: {e}")
    games = [Game.from_dict(g) for g in raw]
    systems = list(data.get("systems", []))
    known = {s["id"] for s in systems}
    for g in games:
        if g.system not in known:
            systems.append({"id": g.system, "name": g.system, "color": "#777777"})
            known.add(g.system)
    audio.EXTRA_WIRELESS = [str(w).lower() for w in settings.get("wireless_words", [])]
    devices.EXTRA_INSTRUMENT = [str(w).lower() for w in settings.get("instrument_inputs", [])]
    order = [k for k in data.get("kinds_order", list(devices.KINDS)) if k in devices.KINDS]
    return Config(settings, systems, data.get("emulators", {}), games, order)


def resolve_path(p, base: Path) -> Path:
    q = Path(os.path.expandvars(os.path.expanduser(str(p))))
    return Path(os.path.normpath(q if q.is_absolute() else base / q))


def show_path(p: Path) -> str:
    try:
        return str(p.relative_to(APP_DIR)).replace("\\", "/")
    except ValueError:
        return str(p)


@dataclass
class LaunchPlan:
    cmd: list | None = None
    cwd: Path | None = None
    problem: str | None = None  # why it can't start, in a few words
    action: str = "start"  # "start", "steam", "install" (owned, not installed), "store", "info" (nothing to start)
    folder: Path | None = None  # a Steam game's install folder
    url: str | None = None
    crt: dict | None = None

    @property
    def ready(self) -> bool:
        return self.problem is None and self.action in ("start", "steam")


def crt_of(g: Game, emulators: dict) -> dict | None:
    emu = emulators.get(g.emulator, {}).get("crt") if g.emulator else None
    if g.crt is False or not (g.crt or emu):
        return None
    return {**(emu if isinstance(emu, dict) else {}), **(g.crt if isinstance(g.crt, dict) else {})}


def find_rom(romdirs: list, romset: str, exts: list) -> Path | None:
    for d in romdirs:
        for e in exts:
            for f in (d / (romset + e), d / romset / (romset + e)):
                if f.is_file():
                    return f
    return None


def plan_launch(game: Game, emulators: dict, library: steam.Library | None = None) -> LaunchPlan:
    if game.link:
        appid = game.appid
        app = (library or steam.Library()).app(appid) if appid else None
        if app and app.installed:
            return LaunchPlan([game.link], APP_DIR, None, "steam", app.folder, game.url)
        if game.owned:
            return LaunchPlan(None, None, "In your Steam library, not installed", "install", url=game.url)
        return LaunchPlan(None, None, "Not owned or not installed", "store", url=game.url)
    if game.system == "wish" or game.get:
        return LaunchPlan(None, None, (game.get or {}).get("how", "Not on this PC"), "info", url=game.url)
    emu = {}
    if game.emulator:
        emu = emulators.get(game.emulator)
        if emu is None:
            return LaunchPlan(None, None, f"Unknown emulator '{game.emulator}' in launcher.json", "info")
    exe = game.exe or emu.get("exe")
    if not exe:
        return LaunchPlan(None, None, "Not set up: " + (game.exe_hint or "set its exe in local-games.json"), "info",
                          url=game.url)
    exe_path = resolve_path(exe, APP_DIR)
    if not exe_path.is_file():
        what = emu.get("name", game.title)
        get = f". Get it from {game.url}" if game.url and not emu else ""
        return LaunchPlan(None, None, f"{what} not found: expected {show_path(exe_path)}{get}", "info", url=game.url)
    exe_dir = exe_path.parent
    dirs = game.romdir or emu.get("romdir", [])
    romdirs = [resolve_path(d, exe_dir) for d in (dirs if isinstance(dirs, list) else [dirs])] or [exe_dir]
    exts = emu.get("rom_ext", [".zip"])
    exts = exts if isinstance(exts, list) else [exts]
    rom, romset = game.rom or "", game.romset or game.rom or ""
    rom_file = find_rom(romdirs, romset, exts) if rom else None
    if emu.get("check_rom") and rom and not rom_file:
        return LaunchPlan(None, None, f"Missing {romset}{exts[0]}: put it in {show_path(romdirs[0])}", "info")
    values = dict(rom=rom, rom_file=str(rom_file or ""), romdir=str(rom_file.parent if rom_file else romdirs[0]),
                  romdirs=";".join(map(str, romdirs)), exe_dir=str(exe_dir), launcher_dir=str(APP_DIR), file="")
    if game.file:
        f = resolve_path(game.file, exe_dir)
        if not f.is_file():
            return LaunchPlan(None, None, f"Missing {show_path(f)}", "info")
        values["file"] = str(f)
    for chd in game.chd or []:
        folder = (rom_file.parent if rom_file else romdirs[0]) / romset
        if not (folder / f"{chd}.chd").is_file():
            missing = [c + ".chd" for c in game.chd if not (folder / f"{c}.chd").is_file()]
            many = len(missing) > 1
            return LaunchPlan(None, None, f"Missing disc image{'s' if many else ''} {', '.join(missing)}: put "
                                          f"{'them' if many else 'it'} in {show_path(folder)}", "info")
    try:
        template = game.args if game.args is not None else emu.get("args", [])
        args = [str(a).format(**values) for a in [*template, *(game.extra_args or [])]]
    except (KeyError, IndexError, ValueError) as e:
        return LaunchPlan(None, None, f"Bad 'args' in launcher.json: {e}", "info")
    cwd = resolve_path(game.cwd or emu.get("cwd") or exe_dir, APP_DIR)
    return LaunchPlan([str(exe_path), *args], cwd, None, "start", folder=exe_dir, url=game.url, crt=crt_of(game, emulators))


# ---------------------------------------------------------------------------
# Controllers: what a game wants against what is plugged in


def controller_fit(g: Game, connected: set) -> str:
    """"best": its best controller is connected; "ok": one that also works is; "none"; "any": it names none."""
    if not g.best and not g.ok:
        return "any"
    if set(g.best) & connected:
        return "best"
    if set(g.ok) & connected:
        return "ok"
    return "none"


def kind_names(kinds: list) -> str:
    return ", ".join(devices.KINDS.get(k, k) for k in kinds)


def ready_now(g: Game, plan: LaunchPlan | None, connected: set) -> bool:
    if g.system == "tools":  # a song downloader isn't something to play
        return False
    return bool(plan and plan.ready and controller_fit(g, connected) in ("best", "ok", "any"))


# ---------------------------------------------------------------------------
# Drawing helpers

_fonts: dict = {}
_text_cache: dict = {}


def font(size: int, bold: bool = False) -> pygame.font.Font:
    key = (size, bold)
    if key not in _fonts:
        _fonts[key] = pygame.font.SysFont("segoeui,arial,helvetica,dejavusans", size, bold=bold)
    return _fonts[key]


def text(s: str, size: int, color=TEXT, bold: bool = False) -> pygame.Surface:
    key = (s, size, color, bold)
    surf = _text_cache.get(key)
    if surf is None:
        if len(_text_cache) > 800:
            _text_cache.clear()
        surf = font(size, bold).render(s, True, color)
        _text_cache[key] = surf
    return surf


def wrap(s: str, size: int, width: int, bold: bool = False) -> list:
    f = font(size, bold)
    lines, line = [], ""
    for word in s.split():
        trial = f"{line} {word}".strip()
        if f.size(trial)[0] <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def hex_color(h: str):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def rounded(surf: pygame.Surface, radius: int) -> pygame.Surface:
    out = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
    out.blit(surf, (0, 0))
    mask = pygame.Surface(surf.get_size(), pygame.SRCALPHA)
    pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=radius)
    out.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    return out


def blit_center(dst, surf, cx, y):
    dst.blit(surf, (cx - surf.get_width() // 2, y))


def pill(dst, label: str, color, x: int, y: int, size: int, solid: bool) -> pygame.Rect:
    """A rounded tag with its left edge at x; returns where it went."""
    surf = text(label, size, TEXT if solid else mix(TEXT, color, 0.4), True)
    r = pygame.Rect(x, y, surf.get_width() + size, surf.get_height() + 2)
    if solid:
        pygame.draw.rect(dst, color, r, border_radius=r.height // 2)
    else:
        pygame.draw.rect(dst, (12, 14, 20), r, border_radius=r.height // 2)
        pygame.draw.rect(dst, color, r, 2, border_radius=r.height // 2)
    dst.blit(surf, surf.get_rect(center=r.center))
    return r


# ---------------------------------------------------------------------------
# Background checks: controllers and sound, every few seconds on a thread (they take a few milliseconds each,
# but never in the drawing loop)


class Watcher:
    def __init__(self, overrides: devices.Overrides, scan=None, output=None, interval: float = 3.0):
        self.overrides, self.interval = overrides, interval
        self.scan = scan or (lambda: devices.scan(self.overrides))
        self.output = output or audio.default_output
        self.lock = threading.Lock()
        self.found: list = []
        self.sound: audio.Device | None = None
        self.stamp = 0
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.work, name="devices", daemon=True)

    def check_now(self):
        try:
            found, sound = self.scan(), self.output()
        except Exception as e:  # never take the launcher down
            log(f"devices: {e!r}")
            return
        with self.lock:
            self.found, self.sound = found, sound
            self.stamp += 1

    def start(self):
        self.check_now()
        self.thread.start()

    def work(self):
        while not self.stop.wait(self.interval):
            self.check_now()

    def snapshot(self) -> tuple:
        with self.lock:
            return list(self.found), self.sound, self.stamp


class Closer:
    """Closes a program this launcher started: asks its windows first, then ends its process tree."""

    def __init__(self, proc: subprocess.Popen, wait: float = 4.0):
        self.proc, self.deadline = proc, time.monotonic() + wait
        try:
            steam.ask_to_close(artwork.process_tree(proc.pid))
        except (OSError, AttributeError):
            pass
        self.killed = False

    def update(self) -> bool:
        """True when it has gone."""
        if self.proc.poll() is not None:
            return True
        if not self.killed and time.monotonic() > self.deadline:
            artwork.kill_tree_async(self.proc.pid)
            self.killed = True
        return False


# ---------------------------------------------------------------------------
# The launcher


class App:
    KEYMAP = {
        pygame.K_LEFT: "left", pygame.K_a: "left", pygame.K_RIGHT: "right", pygame.K_d: "right",
        pygame.K_UP: "up", pygame.K_w: "up", pygame.K_DOWN: "down", pygame.K_s: "down",
        pygame.K_PAGEUP: "prev_tab", pygame.K_q: "prev_tab", pygame.K_PAGEDOWN: "next_tab", pygame.K_e: "next_tab",
        pygame.K_RETURN: "select", pygame.K_KP_ENTER: "select", pygame.K_SPACE: "select",
        pygame.K_ESCAPE: "back", pygame.K_BACKSPACE: "back",
        pygame.K_TAB: "switch", pygame.K_p: "ready", pygame.K_i: "info", pygame.K_m: "menu",
    }
    REPEATING = {"left", "right", "up", "down", "prev_tab", "next_tab"}

    def __init__(self, windowed: bool = False, headless: bool = False, watcher: Watcher | None = None,
                 pads: xpad.Pads | None = None, library: steam.Library | None = None):
        self.headless = headless
        self.config = load_config()
        self.fullscreen = bool(self.config.settings.get("start_fullscreen", True)) and not windowed and not headless
        flags = 0 if headless else pygame.SCALED
        if self.fullscreen:
            flags |= pygame.FULLSCREEN
        if not headless:
            try:
                pygame.display.set_icon(pygame.transform.smoothscale(pygame.image.load(str(ICON_PATH)), (64, 64)))
            except (pygame.error, FileNotFoundError):
                pass
        self.screen = pygame.display.set_mode((W, H), flags)
        pygame.display.set_caption("ArcadeRhythm")
        pygame.key.set_repeat(400, 110)
        pygame.mouse.set_visible(False)
        self.clock = pygame.time.Clock()

        self.overrides = devices.Overrides(CONTROLLERS_PATH)
        self.watcher = watcher or Watcher(self.overrides)
        self.pads = pads or xpad.Pads()
        self.library = library or steam.Library()
        self.found, self.sound, self.dev_stamp = [], None, -1
        self.connected: set = set(devices.ALWAYS)

        self.state = "browse"  # browse, menu, info, warn, controllers, sound, running
        self.alive = True
        self.mode = "controller"  # the tabs: by controller or by game
        self.tab = 0
        self.sel: dict = {}
        self.first_row: dict = {}
        self.row_scroll = 0.0
        self.scroll = 0.0
        self.view = "grid"
        self.crt_on = bool(self.config.settings.get("crt", False))
        self.menu_index = 0
        self.menu_top = 0
        self.info_scroll = 0
        self.warn_choice = 1
        self.warn_game: Game | None = None
        self.choices: dict = {}  # remembered answers, e.g. {"rs_input": "interface"}
        self.choose_game: Game | None = None
        self.choose_choice = 0
        self._asio: str | None = None
        self.dev_index = 0
        self.proc: subprocess.Popen | None = None
        self.watch: steam.Watch | None = None
        self.closer: Closer | None = None
        self.running_game: Game | None = None
        self.quit_held_for = 0.0
        self.run_time = 0.0
        self.toast_msg, self.toast_time = "", 0.0
        self.key_actions: list = []
        self.held_keys: set = set()
        self.esc_guard = False
        self.cards: dict = {}
        self.bg_cache: dict = {}
        self.plans: dict = {}
        self.plans_age = 0.0
        self.notice: tuple | None = None
        self.watcher.start()
        self.take_devices()
        self.refresh_plans()
        self.build_tabs()
        self.load_state()

    # -- data

    def take_devices(self):
        found, sound, stamp = self.watcher.snapshot()
        if stamp == self.dev_stamp:
            return False
        self.found, self.sound, self.dev_stamp = found, sound, stamp
        self.connected = devices.kinds_of(found)
        return True

    def refresh_plans(self):
        self.library.refresh(force=True)
        for g in self.config.games:  # a game to get that has since been installed on Steam joins the Steam games
            if g.system == "wish" and g.appid and self.library.installed(g.appid):
                g.system, g.get = "pc", None
        self.plans = {g.id: plan_launch(g, self.config.emulators, self.library) for g in self.config.games}
        self.plans_age = 0.0

    def build_tabs(self):
        cur = self.tabs[self.tab]["id"] if getattr(self, "tabs", None) else None
        tabs = [{"id": "ready", "name": "Ready now", "color": "#50cd7d"}]
        if self.mode == "controller":
            for k in self.config.kinds_order:
                if any(k in g.best or k in g.ok for g in self.config.games):
                    tabs.append({"id": "kind:" + k, "name": devices.KINDS[k], "color": KIND_COLORS.get(k, "#777777"),
                                 "kind": k})
        elif self.mode == "title":
            tabs.append({"id": "az", "name": "All A-Z", "color": "#5a6478"})
            for letter in sorted({title_letter(g.title) for g in self.config.games}):
                tabs.append({"id": "letter:" + letter, "name": letter, "color": "#5a6478"})
        else:
            for tid, name in GAME_TABS:
                tabs.append({"id": tid, "name": name, "color": "#5a6478"})
        self.tabs = tabs
        ids = [t["id"] for t in tabs]
        self.tab = ids.index(cur) if cur in ids else min(self.tab, len(tabs) - 1)

    def tab_games(self, tab: int | None = None) -> list:
        t = self.tabs[self.tab if tab is None else tab]
        tid, games = t["id"], self.config.games
        if tid == "ready":
            return sorted((g for g in games if ready_now(g, self.plans.get(g.id), self.connected)),
                          key=lambda g: (controller_fit(g, self.connected) != "best", g.title.lower()))
        if tid.startswith("kind:"):
            k = t["kind"]
            inside = [g for g in games if k in g.best or k in g.ok]
            # best first, then the ones it also works with; what can start comes before what's missing
            return sorted(inside, key=lambda g: (k not in g.best, not self.plans[g.id].ready, g.system == "wish"))
        if tid == "az":
            return sorted(games, key=lambda g: title_key(g.title))
        if tid.startswith("letter:"):
            return sorted((g for g in games if title_letter(g.title) == tid[7:]), key=lambda g: title_key(g.title))
        if tid == "all":
            return list(games)
        if tid == "installed":
            return [g for g in games if self.plans[g.id].ready]
        return [g for g in games if g.group == tid]

    def current_game(self) -> Game | None:
        games = self.tab_games()
        if not games:
            return None
        return games[self.sel.get(self.tab, 0) % len(games)]

    def load_state(self):
        try:
            st = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        if isinstance(st.get("choices"), dict):
            self.choices = dict(st["choices"])
        if isinstance(st.get("crt"), bool):
            self.crt_on = st["crt"]
        self.view = st.get("view") if st.get("view") in VIEWS else self.config.settings.get("view", "grid")
        if self.view not in VIEWS:
            self.view = "grid"
        if st.get("mode") in MODES and st.get("mode") != self.mode:
            self.mode = st["mode"]
            self.build_tabs()
        ids = [t["id"] for t in self.tabs]
        if st.get("tab") in ids:
            self.tab = ids.index(st["tab"])
            gids = [g.id for g in self.tab_games()]
            if st.get("game") in gids:
                self.sel[self.tab] = gids.index(st["game"])
        self.keep_selection_visible()
        self.row_scroll = float(self.first_row.get(self.tab, 0))
        self.scroll = float(self.sel.get(self.tab, 0))

    def save_state(self):
        if self.headless:
            return
        g = self.current_game()
        st = {"view": self.view, "mode": self.mode, "tab": self.tabs[self.tab]["id"], "game": g.id if g else None,
              "crt": self.crt_on, "choices": self.choices}
        try:
            STATE_PATH.write_text(json.dumps(st, indent=2), encoding="utf-8")
        except OSError:
            pass

    def toast(self, msg: str):
        self.toast_msg, self.toast_time = msg, 4.5

    def color_of(self, g: Game | None):
        if g is None:
            return (90, 100, 120)
        t = self.tabs[self.tab]
        if "kind" in t:
            return hex_color(t["color"])
        for s in self.config.systems:
            if s["id"] == g.system:
                return hex_color(s.get("color", "#777777"))
        return (90, 100, 120)

    def system_name(self, g: Game) -> str:
        for s in self.config.systems:
            if s["id"] == g.system:
                return s.get("name", g.system)
        return g.system

    # -- starting games

    def select(self, g: Game, confirmed: bool = False):
        """Enter on a game: start it, or say what's missing and offer what can be done."""
        plan = plan_launch(g, self.config.emulators, self.library)
        self.plans[g.id] = plan
        if plan.action in ("install", "store"):
            uri = f"steam://{'install' if plan.action == 'install' else 'store'}/{g.appid}"
            self.open_uri(uri, f"Opening Steam's {'install window' if plan.action == 'install' else 'store page'} "
                               f"for {g.title}")
            return
        if not plan.ready:
            self.state, self.info_scroll = "info", 0
            return
        if g.rs_asio and not confirmed:
            self.choose_game, self.state = g, "choose"
            self.choose_choice = 1 if self.choices.get("rs_input") == "interface" else 0
            return
        fit = controller_fit(g, self.connected)
        if fit == "none" and not confirmed:
            self.warn_game, self.warn_choice, self.state = g, 1, "warn"
            return
        self.launch(g, plan)

    def open_uri(self, uri: str, msg: str):
        try:
            if not self.headless:
                os.startfile(uri)
            self.toast(msg)
        except OSError as e:
            self.toast(f"Couldn't open {uri}: {e}")

    def sound_warning(self) -> str:
        return audio.describe(self.sound)[1] if self.sound is not None else ""

    def launch(self, g: Game, plan: LaunchPlan):
        self.save_state()
        warn = self.sound_warning()
        if plan.action == "steam":
            self.open_uri(g.link, f"Starting {g.title} in Steam" + (f". {warn}" if warn else ""))
            self.watch = steam.Watch(plan.folder)
            self.proc = None
        else:
            cmd = list(plan.cmd)
            if plan.crt is not None or self.config.emulators.get(g.emulator or "", {}).get("crt"):
                cmd += self.set_crt(g, plan)
            cmd += self.config.settings.get("extra_args_" + (g.emulator or ""), [])
            cmd[1:1] = self.retroarch_args(g, cmd)
            if os.environ.get("ARCADERHYTHM_MUTE"):  # tests: start the game silent where the emulator can
                cmd += self.config.emulators.get(g.emulator or "", {}).get("mute_args", [])
            try:
                self.proc = subprocess.Popen(cmd, cwd=str(plan.cwd))
            except OSError as e:
                self.toast(f"Couldn't start {g.title}: {e}")
                return
            log(f"{g.id}: started {subprocess.list2cmdline(cmd)}")
            self.watch = None
            if warn:
                self.toast(warn)
        self.running_game, self.state = g, "running"
        self.quit_held_for, self.run_time, self.closer = 0.0, 0.0, None
        self.set_window_visible(False)

    def retroarch_args(self, g: Game, cmd: list, period_ms=None, threads=None) -> list:
        """For a RetroArch game: picks its audio latency from this PC's sound setup (ralatency.py), writes it next
        to retroarch.exe and returns the arguments that make RetroArch read it. [] for anything else."""
        if not ralatency.is_retroarch(cmd):
            return []
        how = ralatency.setting(self.config.settings)
        if how == "off":
            return []
        if how == "auto":
            dev = self.sound if self.sound is not None else audio.default_output()  # not looked at yet
            ms, why = ralatency.choose(dev, audio.output_period_ms() if period_ms is None else period_ms,
                                       os.cpu_count() if threads is None else threads)
        else:
            ms, why = how, "set in the launcher settings"
        try:
            path = ralatency.write(Path(cmd[0]).parent, ms)
        except OSError as e:
            log(f"{g.id}: RetroArch audio latency not written: {e!r}")
            return []
        log(f"{g.id}: RetroArch audio latency {ms} ms ({why})")
        return ["--appendconfig", str(path)]

    def set_crt(self, g: Game, plan: LaunchPlan) -> list:
        """Puts the CRT filter in place (only when it is on, and only for games from the tube-TV era) or takes it
        away again. Returns the arguments the emulator needs for it."""
        own = self.config.emulators.get(g.emulator or "", {}).get("crt")
        c = plan.crt or {}
        dll = c.get("dll") or (own.get("dll") if isinstance(own, dict) else None)
        on = self.crt_on and plan.crt is not None
        if dll:
            try:
                on = crt.apply(Path(plan.cmd[0]).parent, APP_DIR / "Emulators" / "ReShade", {**c, "dll": dll}, on,
                               screen.size()[1])
            except OSError as e:
                log(f"{g.id}: CRT filter: {e!r}")
                on = False
        return list(c.get("args") or []) if on else []

    def game_ended(self, closed: bool):
        title = self.running_game.title if self.running_game else "The game"
        self.proc = self.watch = self.closer = None
        self.running_game = None
        self.set_window_visible(True)
        self.state = "browse"
        self.esc_guard, self.held_keys, self.key_actions = True, set(), []
        self.refresh_plans()
        if closed:
            self.toast(f"Closed {title}")

    def set_window_visible(self, visible: bool):
        if self.headless:
            return
        try:
            win = pygame.Window.from_display_module()
            if visible:
                win.show()
                win.restore()
                win.focus()
            else:
                win.hide()
        except (AttributeError, pygame.error):
            if not visible:
                pygame.display.iconify()

    def quit_held(self) -> tuple:
        """(held, seconds needed): Esc held, or Back + Start on an XInput device."""
        s = self.config.settings
        if artwork.key_down(0x1B):
            return True, float(s.get("exit_hold_seconds", 2.0))
        if self.pads.quit_held():
            return True, float(s.get("pad_exit_hold_seconds", 3.0))
        return False, 0.0

    def update_running(self, dt: float):
        self.run_time += dt
        self.pads.poll(dt, menu=False)
        if self.closer:
            if self.closer.update():
                self.game_ended(closed=True)
            return
        if self.watch:
            phase = self.watch.update()
            if phase == "timeout":
                g = self.running_game
                self.game_ended(closed=False)
                self.toast(f"Steam didn't start {g.title if g else 'the game'} (still updating, or a Steam window "
                           "is waiting for you?)")
                return
            if phase == "ended":
                self.game_ended(closed=self.quit_held_for > 0)
                return
        elif self.proc is None or self.proc.poll() is not None:
            self.game_ended(closed=False)
            return
        held, need = self.quit_held()
        if held:
            self.quit_held_for += dt
            if self.quit_held_for >= need:
                self.close_game()
        else:
            self.quit_held_for = 0.0

    def close_game(self):
        if self.watch:
            self.watch.close()
            if self.watch.phase == "ended":
                self.game_ended(closed=True)
        elif self.proc:
            self.closer = Closer(self.proc)
        self.quit_held_for = 0.0

    # -- events

    def handle_event(self, ev):
        if ev.type == pygame.QUIT:
            self.quit()
        elif ev.type == pygame.KEYDOWN:
            if ev.key == pygame.K_F11:
                pygame.display.toggle_fullscreen()
                self.fullscreen = not self.fullscreen
            elif ev.key in self.KEYMAP and self.state != "running":
                a = self.KEYMAP[ev.key]
                if (a in self.REPEATING or ev.key not in self.held_keys) and not (ev.key == pygame.K_ESCAPE and self.esc_guard):
                    self.key_actions.append(a)
            self.held_keys.add(ev.key)
        elif ev.type == pygame.KEYUP:
            self.held_keys.discard(ev.key)

    def update(self, dt: float):
        if self.toast_time > 0:
            self.toast_time -= dt
        if self.esc_guard and not artwork.key_down(0x1B):
            self.esc_guard = False
        if self.take_devices():
            self.cards.clear()
        if self.state == "running":
            self.update_running(dt)
            return
        actions = self.key_actions + self.pads.poll(dt, menu=True)
        self.key_actions = []
        for a in actions:
            self.act(a)
        self.plans_age += dt
        if self.plans_age > 5.0:
            self.refresh_plans()

    def act(self, a: str):
        if self.notice:
            if a in ("select", "back"):
                self.notice = None
            return
        if self.state == "browse":
            self.browse_action(a)
        elif self.state == "menu":
            self.menu_action(a)
        elif self.state == "info":
            self.info_action(a)
        elif self.state == "warn":
            self.warn_action(a)
        elif self.state == "choose":
            self.choose_action(a)
        elif self.state == "controllers":
            self.controllers_action(a)
        elif self.state == "sound":
            if a in ("back", "select", "menu"):
                self.state = "menu"

    def browse_action(self, a: str):
        games = self.tab_games()
        n = len(games)
        i = self.sel.get(self.tab, 0)
        if self.view == "carousel" and a in ("up", "down"):
            a = "prev_tab" if a == "up" else "next_tab"
        if a in ("left", "right") and n:
            j = (i + (1 if a == "right" else -1)) % n
            if abs(j - i) > 1:
                self.scroll = float(j)
            self.sel[self.tab] = j
        elif a == "up" and n and i >= COLS:
            self.sel[self.tab] = i - COLS
        elif a == "down" and n:
            if i + COLS < n:
                self.sel[self.tab] = i + COLS
            elif i // COLS < (n - 1) // COLS:
                self.sel[self.tab] = n - 1
        elif a in ("prev_tab", "next_tab"):
            self.goto_tab((self.tab + (1 if a == "next_tab" else -1)) % len(self.tabs))
        elif a == "ready":
            self.goto_tab(0)
        elif a == "switch":
            self.mode = MODES[(MODES.index(self.mode) + 1) % len(MODES)]
            self.build_tabs()
            self.goto_tab(self.tab)
            self.save_state()
        elif a == "select":
            g = self.current_game()
            if g:
                self.select(g)
        elif a == "info":
            if self.current_game():
                self.state, self.info_scroll = "info", 0
        elif a in ("back", "menu"):
            self.state, self.menu_index = "menu", 0
        self.keep_selection_visible()

    def goto_tab(self, t: int):
        self.tab = t
        n = len(self.tab_games())
        self.sel[self.tab] = min(self.sel.get(self.tab, 0), max(0, n - 1))
        self.keep_selection_visible()
        self.row_scroll = float(self.first_row.get(self.tab, 0))
        self.scroll = float(self.sel.get(self.tab, 0))

    def keep_selection_visible(self):
        n = len(self.tab_games())
        rows = max(1, math.ceil(n / COLS))
        sel_row = self.sel.get(self.tab, 0) // COLS
        first = self.first_row.get(self.tab, 0)
        if sel_row < first:
            first = sel_row
        elif sel_row >= first + ROWS_VISIBLE:
            first = sel_row - ROWS_VISIBLE + 1
        self.first_row[self.tab] = max(0, min(first, max(0, rows - ROWS_VISIBLE)))

    def info_action(self, a: str):
        g = self.current_game()
        if a in ("back", "info", "menu"):
            self.state = "browse"
        elif a == "down":
            self.info_scroll += 1
        elif a == "up":
            self.info_scroll = max(0, self.info_scroll - 1)
        elif a == "select" and g:
            plan = self.plans.get(g.id)
            if plan and (plan.ready or plan.action in ("install", "store")):
                self.state = "browse"
                self.select(g)
            elif g.url:
                if not self.headless:
                    webbrowser.open(g.url)
                self.toast(f"Opened {g.url} in your browser")

    def warn_action(self, a: str):
        if a in ("left", "right", "up", "down"):
            self.warn_choice = 1 - self.warn_choice
        elif a == "back":
            self.state, self.warn_game = "browse", None
        elif a == "select":
            g, self.warn_game = self.warn_game, None
            self.state = "browse"
            if self.warn_choice == 0 and g:
                self.select(g, confirmed=True)

    RS_OPTIONS = ("cable", "interface")

    def choose_action(self, a: str):
        if a in ("left", "right", "up", "down"):
            self.choose_choice = 1 - self.choose_choice
        elif a == "back":
            self.state, self.choose_game = "browse", None
        elif a == "select":
            g, self.choose_game = self.choose_game, None
            self.state = "browse"
            if g:
                self.start_with_input(g, self.RS_OPTIONS[self.choose_choice])

    def start_with_input(self, g: Game, choice: str):
        """Rocksmith: put RS_ASIO in place or take it away, then start the game."""
        plan = plan_launch(g, self.config.emulators, self.library)
        if not plan.ready or not plan.folder:
            self.state = "info"
            return
        tools = APP_DIR / "Tools" / "RS_ASIO"
        folder = Path(plan.folder)
        if choice == "interface":
            problem, msg = rsasio.use_interface(folder, tools)
            extra = rsasio.rocksmith_ini_problems(folder)
        else:
            problem, msg = rsasio.use_cable(folder, tools)
            extra = []
        log(f"{g.id}: guitar input {choice}: {problem or msg}")
        if problem:
            self.notice = ("Guitar input", [problem])
            return
        self.choices["rs_input"] = choice
        if extra:  # RS_ASIO won't work like this: say so rather than start a silent game
            self.notice = ("Guitar input", [msg + "."] + extra + [
                "The launcher doesn't change Rocksmith.ini: change it in the game's folder, then start again."])
            return
        self.launch(g, plan)
        self.toast(msg)

    def menu_items(self) -> list:
        return [
            ("Back to the games", "resume"),
            (f"Browse: {MODE_NAMES[self.mode]} (Tab / X switches)",
             "switch"),
            (f"View: {self.view}", "view"),
            (f"CRT filter for old console and arcade games: {'on' if self.crt_on else 'off'}", "crt"),
            ("Controllers connected", "controllers"),
            ("Sound output", "sound"),
            ("Look again for games and controllers", "refresh"),
            ("Full screen / window (F11)", "fullscreen"),
            ("Quit ArcadeRhythm", "quit"),
        ]

    def menu_action(self, a: str):
        items = self.menu_items()
        if a == "up":
            self.menu_index = (self.menu_index - 1) % len(items)
        elif a == "down":
            self.menu_index = (self.menu_index + 1) % len(items)
        elif a in ("back", "menu"):
            self.state = "browse"
        elif a == "select":
            what = items[self.menu_index][1]
            if what == "resume":
                self.state = "browse"
            elif what == "switch":
                self.browse_action("switch")
                self.state = "menu"
            elif what == "view":
                self.view = VIEWS[(VIEWS.index(self.view) + 1) % len(VIEWS)]
                self.scroll = float(self.sel.get(self.tab, 0))
                self.save_state()
            elif what == "crt":
                self.crt_on = not self.crt_on
                self.save_state()
                if self.crt_on:
                    self.notice = ("CRT filter", [
                        "ReShade's CRT-Royale is put in front of games from the tube-TV era (PlayStation, PS2, "
                        "Dreamcast and arcade games) when they start. PC, handheld and later console games never get "
                        "it.",
                        "It costs GPU time and may add a frame of delay; its effect on timing was not measured. "
                        "For timing-critical play, leave it off."])
            elif what == "controllers":
                self.state, self.dev_index = "controllers", 0
            elif what == "sound":
                self.state = "sound"
            elif what == "refresh":
                self.watcher.check_now()
                self.take_devices()
                self.refresh_plans()
                self.cards.clear()
                self.toast("Looked again")
            elif what == "fullscreen":
                pygame.display.toggle_fullscreen()
                self.fullscreen = not self.fullscreen
            elif what == "quit":
                self.quit()

    def controllers_action(self, a: str):
        n = len(self.found)
        if a in ("back", "menu"):
            self.state = "menu"
        elif a == "up" and n:
            self.dev_index = (self.dev_index - 1) % n
        elif a == "down" and n:
            self.dev_index = (self.dev_index + 1) % n
        elif a in ("left", "right") and n:
            f = self.found[self.dev_index % n]
            order = list(devices.KINDS) + ["ignore"]
            cur = f.kind if f.kind in order else "pad"
            new = order[(order.index(cur) + (1 if a == "right" else -1)) % len(order)]
            self.overrides.kinds[f.key] = new
            self.overrides.save()
            self.watcher.check_now()
            self.take_devices()

    def quit(self):
        self.save_state()
        self.watcher.stop.set()
        self.alive = False

    # -- drawing

    def background(self, color) -> pygame.Surface:
        surf = self.bg_cache.get(color)
        if surf is None:
            surf = pygame.Surface((W, H))
            surf.fill(BG)
            glow = pygame.Surface((W, H), pygame.SRCALPHA)
            for r in range(520, 0, -20):
                a = int(34 * (1 - r / 520) ** 1.5)
                pygame.draw.circle(glow, (*color, a), (W // 2, 300), r)
            surf.blit(glow, (0, 0))
            for y in range(H - 200, H):
                t = (y - (H - 200)) / 200
                pygame.draw.line(surf, mix(surf.get_at((0, y))[:3], (4, 5, 8), t), (0, y), (W, y))
            self.bg_cache[color] = surf
        return surf

    def art_for(self, g: Game) -> Path | None:
        p = artwork.find_art(ART_DIR, g.id)
        if p or not g.appid:
            return p
        root = steam.steam_root()
        if root:  # Steam's own picture of the game, if Steam has shown it in the library
            d = root / "appcache" / "librarycache" / g.appid
            for name in ("header.jpg", "library_header.jpg", "library_hero.jpg"):
                if (d / name).is_file():
                    return d / name
        return None

    def card(self, g: Game, w: int = TILE_W, h: int = TILE_H) -> pygame.Surface:
        key = (g.id, w, h)
        surf = self.cards.get(key)
        if surf is not None:
            return surf
        base = pygame.Surface((w, h))
        art = None
        p = self.art_for(g)
        if p:
            try:
                art = pygame.image.load(str(p)).convert()
            except pygame.error:
                art = None
        color = hex_color(next((s.get("color", "#777777") for s in self.config.systems if s["id"] == g.system),
                               "#777777"))
        if art:
            k = max(w / art.get_width(), h / art.get_height())
            art = pygame.transform.smoothscale(art, (math.ceil(art.get_width() * k), math.ceil(art.get_height() * k)))
            base.blit(art, ((w - art.get_width()) // 2, (h - art.get_height()) // 2))
            if g.system == "wish":
                shade = pygame.Surface((w, h), pygame.SRCALPHA)
                shade.fill((0, 0, 0, 110))
                base.blit(shade, (0, 0))
        else:
            top, bottom = mix(color, (255, 255, 255), 0.08), mix(color, (0, 0, 0), 0.62)
            for y in range(h):
                pygame.draw.line(base, mix(top, bottom, y / h), (0, y), (w, y))
            bars = pygame.Surface((w, h), pygame.SRCALPHA)  # a little equaliser in the corner
            sx = w / 460
            for k in range(7):
                bh = (0.25 + 0.6 * abs(math.sin(k * 1.7 + len(g.title)))) * h * 0.55
                x0 = w - 200 * sx + k * 26 * sx
                pygame.draw.rect(bars, (255, 255, 255, 22), (x0, h - bh - 10 * sx, 16 * sx, bh), border_radius=3)
            base.blit(bars, (0, 0))
            pad = max(10, int(w * 0.06))
            size = max(15, int(h * 0.15))
            y = pad - 2
            for line in wrap(g.title.upper(), size, w - 2 * pad, bold=True)[:3]:
                base.blit(text(line, size, (0, 0, 0), True), (pad + 1, y + 2))
                base.blit(text(line, size, TEXT if g.system != "wish" else DIM, True), (pad, y))
                y += int(size * 1.2)
        surf = rounded(base, max(8, int(h * 0.09)))
        self.cards[key] = surf
        return surf

    def status_color(self, g: Game):
        plan = self.plans.get(g.id)
        if not plan:
            return FAINT
        if plan.ready:
            return GREEN if controller_fit(g, self.connected) in ("best", "ok", "any") else AMBER
        if plan.action in ("install", "store"):
            return BLUE
        return FAINT if g.system == "wish" else RED

    def draw_marks(self, g: Game, rect: pygame.Rect, r: int):
        """The status dot (top right) and the controllers it is best with (bottom left; filled when connected)."""
        c = (rect.right - 13, rect.top + 13)
        pygame.draw.circle(self.screen, (0, 0, 0), c, r + 2)
        pygame.draw.circle(self.screen, self.status_color(g), c, r)
        size = max(10, int(r * 2.1))
        x = rect.left + 8
        for k in g.best[:2]:
            label = devices.SHORT.get(k, k).upper()
            r2 = pill(self.screen, label, hex_color(KIND_COLORS.get(k, "#777777")), x, rect.bottom - size - 12, size,
                      k in self.connected)
            x = r2.right + 4

    def draw_tabs(self):
        names = [t["name"] for t in self.tabs]
        widths = [text(n, 22, TEXT, True).get_width() for n in names]
        gap = 34
        total = sum(widths) + gap * (len(names) - 1)
        x = W // 2 - total // 2
        if total > W - 80:
            left = sum(widths[: self.tab]) + gap * self.tab
            x = W // 2 - left - widths[self.tab] // 2
        for i, n in enumerate(names):
            cur = i == self.tab
            t = self.tabs[i]
            col = TEXT if cur else FAINT
            if "kind" in t and not cur:
                col = DIM if t["kind"] in self.connected else FAINT
            surf = text(n, 22, col, cur)
            self.screen.blit(surf, (x, 36))
            if "kind" in t and t["kind"] in self.connected:  # plugged in now
                pygame.draw.circle(self.screen, GREEN, (x - 9, 50), 4)
            if cur:
                pygame.draw.rect(self.screen, hex_color(t["color"]), (x, 70, surf.get_width(), 4), border_radius=2)
            x += widths[i] + gap

    def draw_header(self):
        line, warn = audio.describe(self.sound) if self.sound is not None or self.dev_stamp >= 0 else ("", "")
        mode = MODE_NAMES[self.mode][0].upper() + MODE_NAMES[self.mode][1:]
        self.screen.blit(text(f"{mode}  ·  Tab / X: switch  ·  P / Y: ready now", 15, FAINT), (16, 8))
        if line:
            surf = text(line + (f"  ·  {warn}" if warn else ""), 15, AMBER if warn else FAINT)
            if surf.get_width() > W - 560:
                surf = text(line + ("  ·  wireless: adds delay" if self.sound and self.sound.wireless else
                                    "  ·  delay unknown" if warn else ""), 15, AMBER if warn else FAINT)
            self.screen.blit(surf, (W - surf.get_width() - 16, 8))

    def draw_browse(self, dt: float):
        games = self.tab_games()
        g = self.current_game()
        self.screen.blit(self.background(self.color_of(g)), (0, 0))
        self.draw_header()
        self.draw_tabs()
        if not g:
            t = self.tabs[self.tab]
            if t["id"] == "ready":
                msg = ["Nothing ready with what is plugged in now.",
                       "Plug in a controller, or install a game: the other tabs say what each game needs."]
            else:
                msg = ["No games in this tab"]
            for i, m in enumerate(msg):
                blit_center(self.screen, text(m, 28 if i == 0 else 20, DIM if i == 0 else FAINT), W // 2, 250 + 44 * i)
            self.draw_connected(GRID_TOP + ROWS_VISIBLE * ROW_STEP + 20)
            return
        sel = self.sel.get(self.tab, 0) % len(games)
        if self.view == "carousel":
            self.draw_carousel(games, sel, dt)
        else:
            self.draw_grid(games, sel, dt)
        self.draw_details(g, sel, len(games))

    def draw_connected(self, y: int):
        names = sorted({devices.KINDS[f.effective] for f in self.found})
        blit_center(self.screen, text("Connected: " + (", ".join(names) if names else "no game controllers") +
                                      ", keyboard and mouse", 19, DIM), W // 2, y)

    def draw_carousel(self, games: list, sel: int, dt: float):
        self.scroll += (sel - self.scroll) * min(1.0, dt * 12)
        if abs(sel - self.scroll) < 0.001:
            self.scroll = float(sel)
        order = sorted(((abs(i - self.scroll), i) for i in range(len(games)) if abs(i - self.scroll) < 3.6),
                       reverse=True)
        for dist, i in order:
            d = i - self.scroll
            scale = max(0.42, 1 - 0.24 * dist)
            cx = W // 2 + int(math.copysign(min(dist, 1) * 405 + max(0, dist - 1) * 215, d))
            if dist < 0.5:
                surf = self.card(games[i], CARD_W, CARD_H)
            else:
                surf = pygame.transform.smoothscale(self.card(games[i], CARD_W, CARD_H),
                                                    (int(CARD_W * scale), int(CARD_H * scale)))
                surf.set_alpha(int(255 - min(1, (dist - 0.5) / 2.5) * 175))
            rect = surf.get_rect(center=(cx, 300))
            if dist < 0.5:
                pygame.draw.rect(self.screen, TEXT, rect.inflate(10, 10), 3, border_radius=22)
            self.screen.blit(surf, rect)
            self.draw_marks(games[i], rect, max(4, int(8 * scale)))

    def draw_grid(self, games: list, sel: int, dt: float):
        target = float(self.first_row.get(self.tab, 0))
        self.row_scroll += (target - self.row_scroll) * min(1.0, dt * 14)
        if abs(target - self.row_scroll) < 0.002:
            self.row_scroll = target
        clip = pygame.Rect(0, GRID_TOP - 14, W, ROWS_VISIBLE * ROW_STEP + 10)
        self.screen.set_clip(clip)
        selected = None
        for i, game in enumerate(games):
            row, col = divmod(i, COLS)
            y = GRID_TOP + (row - self.row_scroll) * ROW_STEP
            if y < GRID_TOP - ROW_STEP or y > GRID_TOP + ROWS_VISIBLE * ROW_STEP:
                continue
            rect = pygame.Rect(GRID_LEFT + col * (TILE_W + GAP_X), int(y), TILE_W, TILE_H)
            if i == sel:
                selected = rect
                continue
            self.screen.blit(self.card(game), rect)
            self.draw_marks(game, rect, 5)
        if selected:
            big = selected.inflate(int(TILE_W * 0.08), int(TILE_H * 0.08))
            pygame.draw.rect(self.screen, TEXT, big.inflate(8, 8), 3, border_radius=14)
            self.screen.blit(self.card(games[sel], big.width, big.height), big)
            self.draw_marks(games[sel], big, 6)
        self.screen.set_clip(None)
        rows = math.ceil(len(games) / COLS)
        if rows > ROWS_VISIBLE:
            track = pygame.Rect(W - 24, GRID_TOP, 4, ROWS_VISIBLE * ROW_STEP - GAP_Y)
            pygame.draw.rect(self.screen, (40, 44, 56), track, border_radius=2)
            thumb_h = track.height * ROWS_VISIBLE / rows
            thumb_y = track.top + (track.height - thumb_h) * self.row_scroll / (rows - ROWS_VISIBLE)
            pygame.draw.rect(self.screen, DIM, (track.left, int(thumb_y), 4, int(thumb_h)), border_radius=2)

    def status_line(self, g: Game) -> tuple:
        plan = self.plans.get(g.id)
        if not plan:
            return "?", RED
        if plan.ready:
            fit = controller_fit(g, self.connected)
            where = " in Steam" if plan.action == "steam" else ""
            if fit == "best":
                return f"Ready: press Enter (A) to start{where}", GREEN
            if fit in ("ok", "any"):
                return f"Ready{where}: its best controller ({kind_names(g.best)}) isn't connected; it works with " \
                       f"what is", GREEN
            return f"Installed, but no controller it uses is connected ({kind_names(g.best + g.ok)}). Enter warns " \
                   f"first", AMBER
        if plan.action == "install":
            return "In your Steam library (probably), not installed: Enter opens Steam's install window", BLUE
        if plan.action == "store":
            return "Not installed: Enter opens its Steam store page", BLUE
        if g.system == "wish":
            return "To get: " + plan.problem, DIM
        return plan.problem, RED

    def setup_rows(self, g: Game) -> list:
        """(label, value) for the right half of the details; a value is text, or [(kind name, connected)]."""
        p = g.play
        rows = []
        if g.best:
            rows.append(("Best with", [(devices.KINDS.get(k, k), k in self.connected) for k in g.best]))
        if g.ok:
            rows.append(("Also works", [(devices.KINDS.get(k, k), k in self.connected) for k in g.ok]))
        if p.get("players"):
            rows.append(("Players", p["players"]))
        if p.get("needs"):
            rows.append(("Needs", p["needs"]))
        if p.get("calib"):
            rows.append(("Timing", p["calib"]))
        return rows

    def draw_kinds(self, items: list, x: int, y: int, right: int, size: int = 16) -> int:
        """Controller names, green for the ones plugged in now. Returns the y under them."""
        cx = x
        for i, (name, on) in enumerate(items):
            surf = text(name + ("," if i < len(items) - 1 else ""), size, GREEN if on else TEXT, on)
            if cx + surf.get_width() > right and cx > x:
                cx, y = x, y + int(size * 1.3)
            self.screen.blit(surf, (cx, y))
            cx += surf.get_width() + 7
        return y + int(size * 1.3)

    def draw_details(self, g: Game, sel: int, n: int):
        x0 = GRID_LEFT
        y = GRID_TOP + ROWS_VISIBLE * ROW_STEP + 14
        pygame.draw.line(self.screen, (44, 48, 62), (x0, y - 8), (W - x0, y - 8))
        title = g.title
        while text(title, 30, TEXT, True).get_width() > SETUP_LEFT - 30 - x0 and len(title) > 10:
            title = title[:-2]
        if title != g.title:
            title = title.rstrip() + "…"
        self.screen.blit(text(title, 30, TEXT, True), (x0, y))
        count = text(f"{sel + 1} / {n}", 17, FAINT)
        self.screen.blit(count, (W - x0 - count.get_width(), y - 2))
        y += 42
        emu = self.config.emulators.get(g.emulator, {}).get("name") if g.emulator else (
            "Steam" if g.link else (g.get or {}).get("where") if g.get else None)
        line = " · ".join(str(p) for p in (g.year, self.system_name(g), emu) if p)
        self.screen.blit(text(line, 19, DIM), (x0, y))
        y += 28
        status, c = self.status_line(g)
        for part in wrap(status, 18, SETUP_LEFT - 30 - x0)[:3]:
            self.screen.blit(text(part, 18, c), (x0, y))
            y += 24
        how = g.play.get("how") or g.note
        if how and y < H - 70:
            for part in wrap(how, 16, SETUP_LEFT - 30 - x0)[: max(0, (H - 50 - y) // 21)]:
                self.screen.blit(text(part, 16, FAINT), (x0, y))
                y += 21
        y = GRID_TOP + ROWS_VISIBLE * ROW_STEP + 16
        for label, value in self.setup_rows(g):
            self.screen.blit(text(label, 16, DIM), (SETUP_LEFT, y))
            left = SETUP_LEFT + 100
            if isinstance(value, list):
                y = self.draw_kinds(value, left, y, W - GRID_LEFT) + 2
                continue
            for part in wrap(value, 16, W - GRID_LEFT - left)[:2]:
                if y > H - 56:
                    return
                self.screen.blit(text(part, 16, TEXT), (left, y))
                y += 21
            y += 2

    def hint_bar(self) -> str:
        return ("Arrows / d-pad: browse  ·  Q E / LB RB: tab  ·  Enter / A: start  ·  I / Back: info  ·  "
                "Esc / B: menu  ·  hold Esc (2 s) or Back + Start (3 s): quit a game")

    def overlay_panel(self, w: int, h: int) -> pygame.Rect:
        shade = pygame.Surface((W, H), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 175))
        self.screen.blit(shade, (0, 0))
        rect = pygame.Rect(0, 0, w, h)
        rect.center = (W // 2, H // 2 - 6)
        pygame.draw.rect(self.screen, PANEL, rect, border_radius=20)
        pygame.draw.rect(self.screen, (60, 66, 82), rect, 2, border_radius=20)
        return rect

    MENU_ROWS = 9

    def draw_menu(self):
        items = self.menu_items()
        self.menu_index = min(self.menu_index, len(items) - 1)
        rows = min(len(items), self.MENU_ROWS)
        if self.menu_index < self.menu_top:
            self.menu_top = self.menu_index
        elif self.menu_index >= self.menu_top + rows:
            self.menu_top = self.menu_index - rows + 1
        rect = self.overlay_panel(860, 110 + 50 * rows)
        blit_center(self.screen, text("Menu", 30, TEXT, True), W // 2, rect.top + 26)
        y = rect.top + 82
        for i in range(self.menu_top, self.menu_top + rows):
            cur = i == self.menu_index
            if cur:
                pygame.draw.rect(self.screen, (52, 58, 76), (rect.left + 30, y - 5, rect.width - 60, 42),
                                 border_radius=12)
            blit_center(self.screen, text(items[i][0], 22, TEXT if cur else DIM, cur), W // 2, y + 1)
            y += 50

    def info_lines(self, g: Game) -> list:
        """(text, colour, size) lines for a game's full page."""
        p, out = g.play, []
        plan = self.plans.get(g.id)
        status, c = self.status_line(g)
        out.append((status, c, 20))
        if g.get:
            out.append((f"Where: {g.get.get('where', '?')}" + (" (free)" if g.get.get("free") else ""), TEXT, 19))
        out.append(("", TEXT, 10))
        for label, key in (("Best with", "best"), ("Also works with", "ok")):
            if p.get(key):
                names = [devices.KINDS.get(k, k) + (" (connected)" if k in self.connected else "") for k in p[key]]
                out.append((f"{label}: " + ", ".join(names), TEXT, 19))
        for label, key in (("Players", "players"), ("Needs", "needs"), ("Timing / calibration", "calib"),
                           ("Sound", "sound"), ("Set-up", "how")):
            if p.get(key):
                out.append((f"{label}: {p[key]}", TEXT, 19))
        if plan and plan.crt is not None:
            out.append((f"CRT filter: {'on' if self.crt_on else 'off'} (Menu). Its effect on timing was not measured",
                        DIM, 17))
        if g.note:
            out.append((g.note, DIM, 17))
        if p.get("sources"):
            out.append(("", TEXT, 10))
            out.append(("Sources: " + "; ".join(p["sources"]), FAINT, 16))
        if p.get("unverified"):
            out.append(("Not checked: " + "; ".join(p["unverified"]), AMBER, 16))
        if self.sound and (self.sound.wireless or self.sound.virtual):
            out.append(("", TEXT, 10))
            out.append((audio.describe(self.sound)[1] + f" ({self.sound.name})", AMBER, 17))
        return out

    def draw_info(self):
        g = self.current_game()
        if not g:
            self.state = "browse"
            return
        rect = self.overlay_panel(1060, 600)
        self.screen.blit(text(g.title, 28, TEXT, True), (rect.left + 40, rect.top + 26))
        meta = " · ".join(str(x) for x in (g.year, self.system_name(g)) if x)
        self.screen.blit(text(meta, 18, DIM), (rect.left + 40, rect.top + 66))
        lines = []
        for s, c, size in self.info_lines(g):
            for part in (wrap(s, size, rect.width - 80) if s else [""]):
                lines.append((part, c, size))
        room = rect.height - 170
        y0 = rect.top + 104
        heights = [int(size * 1.35) for _, _, size in lines]
        self.info_scroll = min(self.info_scroll, max(0, len(lines) - 1))
        while self.info_scroll > 0 and sum(heights[self.info_scroll - 1:]) <= room:
            self.info_scroll -= 1
        y = y0
        for part, c, size in lines[self.info_scroll:]:
            h = int(size * 1.35)
            if y + h > y0 + room:
                blit_center(self.screen, text("▼ more (down)", 15, FAINT), W // 2, rect.bottom - 62)
                break
            self.screen.blit(text(part, size, c), (rect.left + 40, y))
            y += h
        plan = self.plans.get(g.id)
        if plan and plan.ready:
            act = "Enter / A: start"
        elif plan and plan.action in ("install", "store"):
            act = "Enter / A: open Steam"
        elif g.url:
            act = "Enter / A: open its web page"
        else:
            act = ""
        blit_center(self.screen, text("   ·   ".join(x for x in (act, "Esc / B: back", "Up / down: scroll") if x),
                                      17, DIM), W // 2, rect.bottom - 36)

    def draw_warn(self):
        g = self.warn_game
        rect = self.overlay_panel(880, 340)
        blit_center(self.screen, text("Controller not connected", 28, AMBER, True), W // 2, rect.top + 26)
        lines = [f"{g.title} is best with: {kind_names(g.best)}."]
        if g.ok:
            lines.append(f"It also works with: {kind_names(g.ok)}.")
        lines.append("None of these is plugged in. Start anyway?")
        warn = self.sound_warning()
        if warn:
            lines.append(warn + ".")
        y = rect.top + 82
        for line in lines:
            for part in wrap(line, 20, rect.width - 80):
                blit_center(self.screen, text(part, 20, TEXT), W // 2, y)
                y += 27
        for i, label in enumerate(("Start anyway", "Cancel")):
            cx = W // 2 + (-150 if i == 0 else 150)
            r = pygame.Rect(0, 0, 240, 48)
            r.center = (cx, rect.bottom - 56)
            cur = i == self.warn_choice
            pygame.draw.rect(self.screen, (52, 58, 76) if cur else (34, 38, 50), r, border_radius=12)
            if cur:
                pygame.draw.rect(self.screen, TEXT, r, 2, border_radius=12)
            blit_center(self.screen, text(label, 22, TEXT if cur else DIM, cur), cx, r.top + 10)

    def draw_choose(self):
        g = self.choose_game
        rect = self.overlay_panel(940, 400)
        blit_center(self.screen, text(f"{g.title if g else ''}: guitar input", 28, TEXT, True), W // 2, rect.top + 26)
        cable = "realguitar" in self.connected
        lines = ["Real Tone Cable: the game as it comes." + (" A real-guitar input is plugged in." if cable else ""),
                 "Audio interface: uses RS_ASIO, a third-party mod (github.com/mdias/rs_asio), usually with less "
                 "delay. Its files are copied into the game's folder; choosing the cable again takes them away.",
                 self.asio_line(), "Your choice is remembered."]
        y = rect.top + 80
        for line in lines:
            for part in wrap(line, 19, rect.width - 80):
                blit_center(self.screen, text(part, 19, TEXT), W // 2, y)
                y += 26
            y += 8
        for i, label in enumerate(("Real Tone Cable", "Audio interface (RS_ASIO)")):
            cx = W // 2 + (-200 if i == 0 else 200)
            r = pygame.Rect(0, 0, 340, 50)
            r.center = (cx, rect.bottom - 60)
            cur = i == self.choose_choice
            pygame.draw.rect(self.screen, (52, 58, 76) if cur else (34, 38, 50), r, border_radius=12)
            if cur:
                pygame.draw.rect(self.screen, TEXT, r, 2, border_radius=12)
            blit_center(self.screen, text(label, 21, TEXT if cur else DIM, cur), cx, r.top + 12)

    def asio_line(self) -> str:
        if self._asio is None:
            try:
                found = rsasio.drivers()
            except OSError:
                found = []
            self._asio = (f"ASIO driver it would use: {found[0]}" if found else
                          "No 32-bit ASIO driver found: install your audio interface's driver first")
        return self._asio

    def draw_controllers(self):
        rect = self.overlay_panel(1000, 560)
        blit_center(self.screen, text("Controllers connected", 28, TEXT, True), W // 2, rect.top + 24)
        y = rect.top + 76
        if not self.found:
            blit_center(self.screen, text("No game controllers found (keyboard and mouse always count).", 20, DIM),
                        W // 2, y + 40)
        for i, f in enumerate(self.found[:9]):
            cur = i == self.dev_index % max(1, len(self.found))
            if cur:
                pygame.draw.rect(self.screen, (52, 58, 76), (rect.left + 24, y - 4, rect.width - 48, 40),
                                 border_radius=10)
            name = f.name if len(f.name) < 52 else f.name[:50] + "…"
            self.screen.blit(text(name, 19, TEXT if cur else DIM, cur), (rect.left + 40, y + 4))
            kind = devices.KINDS.get(f.effective, f.effective) + (" (guessed)" if f.guessed else "")
            surf = text(kind, 19, hex_color(KIND_COLORS.get(f.effective, "#888888")), True)
            self.screen.blit(surf, (rect.right - 40 - surf.get_width(), y + 4))
            y += 44
        notes = ["Left / right: say what the selected device is (kept in controllers.json). Esc: back.",
                 "Devices are only listed, never opened: games always get them to themselves.",
                 "The menu itself is used with an Xbox-style gamepad or the keyboard; dance pads, guitars and drums "
                 "never move it."]
        y = rect.bottom - 110
        for n in notes:
            blit_center(self.screen, text(n, 16, FAINT), W // 2, y)
            y += 26

    def draw_sound(self):
        rect = self.overlay_panel(1000, 460)
        blit_center(self.screen, text("Sound output", 28, TEXT, True), W // 2, rect.top + 24)
        line, warn = audio.describe(self.sound)
        y = rect.top + 84
        for part in wrap(line, 22, rect.width - 80):
            blit_center(self.screen, text(part, 22, TEXT, True), W // 2, y)
            y += 30
        if warn:
            for part in wrap(warn, 20, rect.width - 80):
                blit_center(self.screen, text(part, 20, AMBER), W // 2, y)
                y += 28
        y += 16
        for n in ["This is Windows' default output: games play through it unless their own settings pick another.",
                  "Wired headphones or speakers have the least delay. Bluetooth and wireless headsets often add "
                  "30-200 ms: calibrate each game (its card says where), or plug in a wired one.",
                  "Change it in Windows: Settings > System > Sound > Output."]:
            for part in wrap(n, 18, rect.width - 80):
                blit_center(self.screen, text(part, 18, DIM), W // 2, y)
                y += 25
            y += 6
        blit_center(self.screen, text("Esc / B: back", 17, FAINT), W // 2, rect.bottom - 38)

    def draw_notice(self):
        title, paras = self.notice
        width = 900
        lines = []
        for p in paras:
            lines += wrap(p, 20, width - 80) + [""]
        rect = self.overlay_panel(width, 150 + 26 * len(lines))
        blit_center(self.screen, text(title, 26, AMBER, True), W // 2, rect.top + 28)
        y = rect.top + 76
        for line in lines:
            self.screen.blit(text(line, 20, TEXT), (rect.left + 40, y))
            y += 26
        blit_center(self.screen, text("Enter / A: OK", 18, DIM), W // 2, rect.bottom - 38)

    def draw_running(self):
        self.screen.fill(BG)
        g = self.running_game
        blit_center(self.screen, text(f"Playing {g.title if g else ''}", 40, TEXT, True), W // 2, 260)
        if self.watch and self.watch.phase == "starting":
            sub = "Steam is starting it…"
        elif self.closer or (self.watch and self.watch.phase == "closing"):
            sub = "Closing it…"
        else:
            sub = "Hold Esc (2 s) or Back + Start (3 s) to close it, or quit it as usual"
        blit_center(self.screen, text(sub, 24, DIM), W // 2, 322)
        _, need = self.quit_held()
        if self.quit_held_for > 0 and need:
            t = min(1.0, self.quit_held_for / need)
            pygame.draw.rect(self.screen, AMBER, (W // 2 - 200, 380, int(400 * t), 8), border_radius=4)

    def draw(self, dt: float):
        if self.state == "running":
            self.draw_running()
        else:
            self.draw_browse(dt)
            blit_center(self.screen, text(self.hint_bar(), 15, FAINT), W // 2, H - 26)
            {"menu": self.draw_menu, "info": self.draw_info, "warn": self.draw_warn, "choose": self.draw_choose,
             "controllers": self.draw_controllers, "sound": self.draw_sound}.get(self.state, lambda: None)()
            if self.notice:
                self.draw_notice()
        if self.toast_time > 0 and self.toast_msg and self.state != "running":
            surf = text(self.toast_msg, 19, TEXT)
            if surf.get_width() > W - 80:
                surf = text(self.toast_msg[:110] + "…", 19, TEXT)
            box = surf.get_rect(center=(W // 2, H - 84)).inflate(36, 18)
            pygame.draw.rect(self.screen, (40, 44, 58), box, border_radius=12)
            self.screen.blit(surf, surf.get_rect(center=box.center))

    def run(self):
        while self.alive:
            dt = self.clock.tick(15 if self.state == "running" else 60) / 1000.0
            for ev in pygame.event.get():
                self.handle_event(ev)
            self.update(dt)
            if self.state != "running" or self.run_time < 1.0 or int(self.run_time * 4) % 2 == 0:
                self.draw(dt)
                pygame.display.flip()


# ---------------------------------------------------------------------------


def print_list():
    cfg = load_config()
    lib = steam.Library()
    found = devices.scan(devices.Overrides(CONTROLLERS_PATH))
    connected = devices.kinds_of(found)
    print("Connected:", ", ".join(sorted(devices.KINDS[k] for k in connected)))
    out = audio.default_output()
    print(" / ".join(x for x in audio.describe(out) if x))
    for g in cfg.games:
        p = plan_launch(g, cfg.emulators, lib)
        state = "READY" if p.ready else {"install": "INSTALL", "store": "STEAM", "info": "TO GET" if g.system == "wish"
                                         else "MISSING"}.get(p.action, "?")
        fit = controller_fit(g, connected)
        detail = subprocess.list2cmdline(p.cmd) if p.ready else p.problem
        print(f"{state:8} {fit:5} {g.system:10} {g.title[:38]:38} {detail}")


def screenshots(out_dir: Path, fake: bool = True):
    """Each screen to PNG without a window. With fake, some controllers are made up so the views have something in
    them; the real Steam library and game files are used."""
    os.environ["SDL_VIDEODRIVER"] = "dummy"
    pygame.init()
    if fake:
        found = [devices.Found("XInput gamepad (player 1)", "pad", "xinput:1", "xinput"),
                 devices.Found("Guitar Hero Les Paul (made up for this picture)", "guitar", "12BA:0100", "usb"),
                 devices.Found("Microphone (USB, made up)", "mic", "audio:x", "audio", True)]
        watcher = Watcher(devices.Overrides(Path(os.devnull)), scan=lambda: found,
                          output=lambda: audio.classify("Headphones (Arctis 7 Wireless)"))
    else:
        watcher = None
    app = App(headless=True, watcher=watcher, pads=xpad.Pads(read=lambda s: None, subtypes=lambda: {}))
    out_dir.mkdir(parents=True, exist_ok=True)

    def shot(name, frames=30):
        for _ in range(frames):
            app.update(1 / 60)
            app.draw(1 / 60)
        pygame.image.save(app.screen, str(out_dir / f"{name}.png"))

    app.goto_tab(0)
    shot("ready_now")
    ids = [t["id"] for t in app.tabs]
    app.goto_tab(ids.index("kind:guitar"))
    shot("by_controller_guitar")
    app.goto_tab(ids.index("kind:dancepad"))
    app.browse_action("right")
    shot("by_controller_dancepad")
    app.browse_action("switch")
    app.goto_tab([t["id"] for t in app.tabs].index("wish"))
    for _ in range(6):
        app.browse_action("right")
    shot("by_game_wish")
    app.goto_tab([t["id"] for t in app.tabs].index("all"))
    shot("by_game_all")
    app.view = "carousel"
    shot("carousel")
    app.view = "grid"
    rs = next(i for i, g in enumerate(app.tab_games()) if g.id == "rocksmith2014")
    app.sel[app.tab] = rs
    app.keep_selection_visible()
    app.state = "info"
    shot("info_rocksmith", 2)
    app.state = "browse"
    pc = next(i for i, g in enumerate(app.tab_games()) if g.id == "gtrfrks")
    app.sel[app.tab] = pc
    app.keep_selection_visible()
    shot("missing_disc")
    app.state, app.choose_game, app.choose_choice = "choose", next(g for g in app.config.games if g.rs_asio), 0
    shot("choose_rocksmith_input", 2)
    app.state, app.warn_game, app.warn_choice = "warn", next(g for g in app.config.games if g.id == "spinrhythm"), 1
    shot("warn", 2)
    app.state, app.warn_game = "menu", None
    shot("menu", 2)
    app.state = "controllers"
    shot("controllers", 2)
    app.state = "sound"
    shot("sound", 2)
    app.state = "browse"
    app.mode = "game"
    app.browse_action("switch")
    app.goto_tab([t["id"] for t in app.tabs].index("letter:S"))
    shot("by_title_s")
    app.mode = "controller"
    app.browse_action("switch")
    app.goto_tab([t["id"] for t in app.tabs].index("tools"))
    shot("song_tools")
    app.state = "running"
    app.running_game = app.config.games[0]
    app.quit_held_for = 0.0
    app.draw(1 / 60)
    pygame.image.save(app.screen, str(out_dir / "running.png"))
    app.watcher.stop.set()
    pygame.quit()
    print(f"Saved screenshots to {out_dir}")


def report_crash():
    msg = traceback.format_exc()
    try:
        LOG_PATH.write_text(msg, encoding="utf-8")
    except OSError:
        pass
    if os.name == "nt" and (sys.stderr is None or "pythonw" in Path(sys.executable).name.lower()):
        ctypes.windll.user32.MessageBoxW(0, msg[-1500:], "ArcadeRhythm stopped", 0x10)
    else:
        print(msg, file=sys.stderr)


def main(argv=None):
    ap = argparse.ArgumentParser(description="A fullscreen launcher for rhythm games, sorted by controller.")
    ap.add_argument("--windowed", action="store_true", help="start in a window")
    ap.add_argument("--list", action="store_true", help="print each game's status, controllers and command, then exit")
    ap.add_argument("--screenshots", metavar="DIR", help="render each screen to PNG files without a window, then exit")
    ap.add_argument("--real-devices", action="store_true", help="with --screenshots: use the controllers plugged in")
    args = ap.parse_args(argv)
    if args.list and sys.stdout is None:
        sys.stdout = open(APP_DIR / "launcher-output.txt", "w", encoding="utf-8")
    if args.list:
        print_list()
        return
    if args.screenshots:
        screenshots(Path(args.screenshots), fake=not args.real_devices)
        return
    pygame.init()
    app = None
    try:
        app = App(windowed=args.windowed)
        app.run()
    finally:
        if app:
            app.watcher.stop.set()
        pygame.quit()


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception:
        report_crash()
        sys.exit(1)
