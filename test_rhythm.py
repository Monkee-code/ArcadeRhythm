"""Tests with simulated controllers, Steam libraries, processes and sound devices. Run: python -m unittest -v"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="arcaderhythm-test-"))
os.environ["ARCADERHYTHM_DIR"] = str(TMP)
os.environ["SDL_VIDEODRIVER"] = "dummy"
os.environ["SDL_AUDIODRIVER"] = "dummy"

import audio  # noqa: E402
import devices  # noqa: E402
import ralatency  # noqa: E402
import rsasio  # noqa: E402

HERE = Path(__file__).resolve().parent
import steam  # noqa: E402
import xpad  # noqa: E402

GAMES = {
    "settings": {"crt": False},
    "systems": [{"id": "pc", "name": "PC", "color": "#3c8ce0"}, {"id": "arcade", "name": "Arcade", "color": "#e0503c"},
                {"id": "wish", "name": "To get", "color": "#5a6478"}],
    "emulators": {"mame": {"name": "MAME", "exe": "Emulators/MAME/mame.exe", "romdir": ["../../ROMs/mame"],
                           "rom_ext": [".7z"], "check_rom": True, "args": ["{rom}", "-rompath", "{romdirs}"]}},
    "games": [
        {"id": "keys", "title": "Keyboard game", "system": "pc", "link": "steam://rungameid/100",
         "play": {"best": ["keyboard"], "ok": ["pad"]}},
        {"id": "rs", "title": "Guitar cable game", "system": "pc", "link": "steam://rungameid/200",
         "play": {"best": ["realguitar"]}},
        {"id": "dance", "title": "Dance game", "system": "arcade", "emulator": "mame", "rom": "dance",
         "play": {"best": ["dancepad"], "ok": ["pad"]}},
        {"id": "disc", "title": "Disc game", "system": "arcade", "emulator": "mame", "rom": "dance", "romset": "dance",
         "chd": ["disc01"], "play": {"best": ["drums"]}},
        {"id": "owned", "title": "Owned game", "system": "pc", "link": "steam://rungameid/300", "owned": True,
         "play": {"best": ["pad"]}},
        {"id": "shop", "title": "Store game", "system": "wish", "link": "steam://rungameid/400",
         "play": {"best": ["guitar"]}},
        {"id": "arcadeonly", "title": "Arcade only", "system": "wish", "get": {"how": "Arcade only"},
         "play": {"best": ["buttons"]}},
    ],
}
(TMP / "launcher.json").write_text(json.dumps(GAMES), encoding="utf-8")
(TMP / "Emulators" / "MAME").mkdir(parents=True)
(TMP / "Emulators" / "MAME" / "mame.exe").write_bytes(b"MZ")
(TMP / "ROMs" / "mame").mkdir(parents=True)
(TMP / "ROMs" / "mame" / "dance.7z").write_bytes(b"7z")

import pygame  # noqa: E402

import rhythm_launcher as rl  # noqa: E402


class FakeLibrary(steam.Library):
    def __init__(self, installed: dict):
        super().__init__()
        self.fake = installed

    def refresh(self, force=False):
        self.apps = {k: steam.App(k, k, Path(v), True, 4) for k, v in self.fake.items()}
        return self.apps


class FakePads:
    """XInput as a test wants it: slots with a subtype and a state."""

    def __init__(self):
        self.subs, self.states = {}, {}

    def plug(self, slot, sub, buttons=0, lx=0.0, ly=0.0):
        self.subs[slot] = sub
        self.states[slot] = (buttons, lx, ly)

    def set(self, slot, buttons=0, lx=0.0, ly=0.0):
        self.states[slot] = (buttons, lx, ly)

    def make(self) -> xpad.Pads:
        return xpad.Pads(read=lambda s: self.states.get(s), subtypes=lambda: dict(self.subs))


def poll(p: xpad.Pads, dt=0.016, menu=True):
    p.caps_age = 1e9  # look at the connected devices on every poll in tests
    return p.poll(dt, menu)


# ---------------------------------------------------------------------------


class MenuInputTests(unittest.TestCase):
    def test_gamepad_dpad_moves_once_per_press(self):
        f = FakePads()
        f.plug(0, 1)
        p = f.make()
        self.assertEqual(poll(p), [])
        f.set(0, xpad.RIGHT)
        self.assertEqual(poll(p), ["right"])
        self.assertEqual(poll(p), [])  # held, before the repeat delay
        f.set(0, 0)
        poll(p)
        f.set(0, xpad.A)
        self.assertEqual(poll(p), ["select"])

    def test_held_when_connected_must_be_released_first(self):
        f = FakePads()
        f.plug(0, 1, buttons=xpad.A | xpad.DOWN)
        p = f.make()
        for _ in range(60):
            self.assertEqual(poll(p, 0.05), [])
        f.set(0, 0)
        poll(p)
        f.set(0, xpad.A)
        self.assertEqual(poll(p), ["select"])

    def test_dance_pad_guitar_and_drums_never_move_the_menu(self):
        for sub in (5, 6, 7, 8, 0x0B):
            f = FakePads()
            f.plug(0, sub)
            p = f.make()
            poll(p)
            for bits in (xpad.UP, xpad.DOWN, xpad.LEFT, xpad.RIGHT, xpad.A, xpad.B, xpad.START, xpad.LB):
                f.set(0, bits, lx=1.0, ly=-1.0)
                self.assertEqual(poll(p, 0.5), [], f"subtype {sub} button {bits:#x}")
                f.set(0, 0)
                self.assertEqual(poll(p), [])

    def test_opposite_directions_cancel(self):
        f = FakePads()
        f.plug(0, 1)
        p = f.make()
        poll(p)
        f.set(0, xpad.LEFT | xpad.RIGHT)
        self.assertEqual(poll(p), [])
        f.set(0, xpad.UP | xpad.DOWN | xpad.RIGHT)
        self.assertEqual(poll(p), ["right"])

    def test_stick_needs_a_big_push_and_only_on_gamepads(self):
        f = FakePads()
        f.plug(0, 1)
        f.plug(1, 3)  # arcade stick: d-pad only
        p = f.make()
        poll(p)
        f.set(0, lx=0.4)
        self.assertEqual(poll(p), [])
        f.set(0, lx=0.9)
        self.assertEqual(poll(p), ["right"])
        f.set(1, lx=0.9)
        f.set(0, lx=0.9)
        self.assertEqual(poll(p), [])

    def test_repeat_while_held(self):
        f = FakePads()
        f.plug(0, 1)
        p = f.make()
        poll(p)
        f.set(0, xpad.DOWN)
        out = poll(p, 0.01)
        for _ in range(100):
            out += poll(p, 0.01)  # one second held
        self.assertGreaterEqual(out.count("down"), 5)
        f.set(0, xpad.A)
        out = poll(p, 0.01) + [a for _ in range(100) for a in poll(p, 0.01)]
        self.assertEqual(out.count("select"), 1)  # buttons don't repeat

    def test_quit_hold_from_any_device_and_not_a_menu_press(self):
        f = FakePads()
        f.plug(0, 6)  # a guitar: Back + Start closes a game
        p = f.make()
        poll(p, menu=False)
        f.set(0, xpad.BACK | xpad.START)
        poll(p, menu=False)
        self.assertTrue(p.quit_held())
        f2 = FakePads()
        f2.plug(0, 1)
        p2 = f2.make()
        poll(p2)
        f2.set(0, xpad.BACK | xpad.START)
        self.assertEqual(poll(p2), [])
        self.assertTrue(p2.quit_held())

    def test_unplugged_device_forgotten(self):
        f = FakePads()
        f.plug(0, 1)
        p = f.make()
        poll(p)
        f.set(0, xpad.BACK | xpad.START)
        poll(p)
        del f.subs[0]
        del f.states[0]
        poll(p)
        self.assertFalse(p.quit_held())


class DeviceTests(unittest.TestCase):
    PNP = [
        ("USB\\VID_12BA&PID_00FF\\1", ["USB\\VID_12BA&PID_00FF"], [], "Rocksmith Guitar Adapter"),
        ("HID\\VID_1234&PID_5678\\7&1", ["HID\\VID_1234&PID_5678"], ["HID_DEVICE_SYSTEM_GAME"], "HID-compliant game controller"),
        ("USB\\VID_1234&PID_5678\\5", ["USB\\VID_1234&PID_5678"], [], "SDVX controller"),
        ("HID\\VID_045E&PID_028E&IG_00\\1", ["HID\\VID_045E&PID_028E&IG_00"], ["HID_DEVICE_SYSTEM_GAME"], "XInput"),
        ("HID\\VID_046D&PID_C52B\\1", ["HID\\VID_046D&PID_C52B"], ["HID_DEVICE_SYSTEM_KEYBOARD"], "HID Keyboard Device"),
        ("HID\\VID_0F0D&PID_01B1\\1", [], ["HID_DEVICE_SYSTEM_GAME"], "Taiko Drum Controller"),
        ("HID\\VID_9999&PID_0001\\1", [], ["HID_DEVICE_SYSTEM_GAME"], "L-TEK Dance Pad PRO"),
    ]

    def scan(self, overrides=None, xin=None, midi=(), inputs=()):
        return devices.scan(overrides, pnp=self.PNP, xin=xin or {}, midi=list(midi), inputs=list(inputs))

    def test_kinds_from_ids_names_xinput_midi_and_audio(self):
        found = self.scan(xin={0: 1, 1: 5, 2: 6, 3: 8},
                          midi=["DDJ-400", "TD-17", "Arturia KeyStep"],
                          inputs=[audio.classify("Line (Focusrite Scarlett 2i2)"), audio.classify("Microphone (Blue Yeti)"),
                                  audio.classify("Microphone (Steam Streaming Microphone)")])
        kinds = {f.name: f.effective for f in found}
        self.assertEqual(kinds["Rocksmith Guitar Adapter"], "realguitar")
        self.assertEqual(kinds["SDVX controller"], "buttons")  # name beats "generic controller"
        self.assertEqual(kinds["Taiko Drum Controller"], "taiko")
        self.assertEqual(kinds["L-TEK Dance Pad PRO"], "dancepad")
        self.assertEqual(kinds["XInput dance pad (player 2)"], "dancepad")
        self.assertEqual(kinds["XInput guitar (player 3)"], "guitar")
        self.assertEqual(kinds["XInput drum kit (player 4)"], "drums")
        self.assertEqual(kinds["DDJ-400"], "turntable")
        self.assertEqual(kinds["TD-17"], "drums")
        self.assertEqual(kinds["Arturia KeyStep"], "midi")
        self.assertEqual(kinds["Line (Focusrite Scarlett 2i2)"], "realguitar")
        self.assertEqual(kinds["Microphone (Blue Yeti)"], "mic")
        self.assertNotIn("Microphone (Steam Streaming Microphone)", kinds)  # virtual
        self.assertNotIn("HID Keyboard Device", kinds)
        self.assertFalse(any("045E:028E" == f.key for f in found))  # XInput ones come from XInput only

    def test_generic_controller_is_a_gamepad_until_told(self):
        path = TMP / "controllers-test.json"
        o = devices.Overrides(path)
        f = next(x for x in self.scan(o) if x.key == "1234:5678")
        self.assertEqual(f.effective, "buttons")
        o.kinds["1234:5678"] = "turntable"
        o.kinds["12BA:00FF"] = "ignore"
        o.save()
        o2 = devices.Overrides(path)
        found = self.scan(o2)
        self.assertEqual(next(x for x in found if x.key == "1234:5678").effective, "turntable")
        self.assertFalse(any(x.key == "12BA:00FF" for x in found))

    def test_kinds_of_always_has_keyboard_and_stylus_never_vr(self):
        k = devices.kinds_of([])
        self.assertIn("keyboard", k)
        self.assertIn("touch", k)
        self.assertNotIn("motion", k)
        self.assertNotIn("pad", k)


class AudioTests(unittest.TestCase):
    def test_wireless_and_virtual(self):
        self.assertTrue(audio.classify("Headphones (Arctis 7 Wireless)").wireless)
        self.assertTrue(audio.classify("Headphones (WH-1000XM4 Stereo)").wireless)
        self.assertTrue(audio.classify("Headset (Bluetooth Hands-Free Audio)").wireless)
        self.assertFalse(audio.classify("Speakers (Realtek(R) Audio)").wireless)
        self.assertTrue(audio.classify("Speakers (Steam Streaming Speakers)").virtual)
        line, warn = audio.describe(audio.classify("Headphones (Arctis 7 Wireless)"))
        self.assertIn("Arctis", line)
        self.assertIn("delay", warn)
        self.assertEqual(audio.describe(audio.classify("Speakers (Realtek(R) Audio)"))[1], "")
        self.assertTrue(audio.describe(None)[1])


class SteamTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="steam-", dir=TMP))
        lib2 = self.root / "Lib2"
        (self.root / "steamapps").mkdir()
        (lib2 / "steamapps" / "common" / "Game A").mkdir(parents=True)
        (self.root / "steamapps" / "libraryfolders.vdf").write_text(
            '"libraryfolders"\n{\n\t"0"\n\t{\n\t\t"path"\t\t"%s"\n\t}\n\t"1"\n\t{\n\t\t"path"\t\t"%s"\n\t\t"apps"\n'
            '\t\t{\n\t\t\t"100"\t\t"123"\n\t\t}\n\t}\n}\n' % (str(self.root).replace("\\", "\\\\"),
                                                            str(lib2).replace("\\", "\\\\")), encoding="utf-8")
        (lib2 / "steamapps" / "appmanifest_100.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"100"\n\t"name"\t\t"Game A"\n\t"StateFlags"\t\t"4"\n\t"installdir"\t\t"Game A"\n}\n',
            encoding="utf-8")
        (lib2 / "steamapps" / "appmanifest_200.acf").write_text(
            '"AppState"\n{\n\t"appid"\t\t"200"\n\t"name"\t\t"Game B"\n\t"StateFlags"\t\t"1026"\n\t"installdir"\t\t"Game B"\n}\n',
            encoding="utf-8")
        self.lib2 = lib2

    def test_libraries_and_installed(self):
        libs = steam.libraries(self.root)
        self.assertEqual(len(libs), 2)
        L = steam.Library(self.root)
        self.assertTrue(L.installed("100"))
        self.assertFalse(L.installed("200"))  # updating / not fully installed
        self.assertFalse(L.installed("999"))
        self.assertEqual(L.app("100").folder, self.lib2 / "steamapps" / "common" / "Game A")

    def test_appid(self):
        self.assertEqual(steam.appid_of("steam://rungameid/960170"), "960170")
        self.assertIsNone(steam.appid_of("https://example.com"))

    def test_watch_follows_only_the_games_own_new_processes(self):
        folder = Path(r"D:\SteamLibrary\steamapps\common\Game A")
        t = [0.0]
        procs = []
        terminated = []
        old = steam.terminate
        steam.terminate = lambda pids: terminated.append(set(pids))
        try:
            w = steam.Watch(folder, start_timeout=30, gone_after=2, close_wait=5, procs=lambda: list(procs),
                            clock=lambda: t[0], now_ft=lambda: 10_000_000_000)
            self.assertEqual(w.update(), "starting")
            procs[:] = [(1, r"D:\SteamLibrary\steamapps\common\Game A\GameA.exe", 1),  # running before the launch
                        (2, r"C:\Windows\explorer.exe", 10_000_000_000),
                        (3, r"D:\SteamLibrary\steamapps\common\Game A\UnityCrashHandler64.exe", 10_000_000_001)]
            t[0] = 5
            self.assertEqual(w.update(), "starting")
            procs.append((4, r"D:\SteamLibrary\steamapps\common\Game A\bin\GameA.exe", 10_000_000_002))
            t[0] = 6
            self.assertEqual(w.update(), "running")
            self.assertEqual(w.pids, {4})
            asked = []
            w.close(ask=lambda pids: asked.append(set(pids)))
            self.assertEqual(asked, [{4}])
            t[0] = 8
            self.assertEqual(w.update(), "closing")
            self.assertEqual(terminated, [])
            t[0] = 12  # didn't close in 5 s: only its own process is ended
            w.update()
            self.assertEqual(terminated, [{4}])
            procs[:] = [p for p in procs if p[0] != 4]
            t[0] = 13
            w.update()
            t[0] = 16
            self.assertEqual(w.update(), "ended")
        finally:
            steam.terminate = old

    def test_watch_times_out_when_steam_never_starts_it(self):
        t = [0.0]
        w = steam.Watch(Path(r"D:\x"), start_timeout=10, procs=lambda: [], clock=lambda: t[0], now_ft=lambda: 0)
        t[0] = 11
        self.assertEqual(w.update(), "timeout")

    def test_game_ends_by_itself(self):
        t = [0.0]
        procs = [(9, r"D:\g\game.exe", 5)]
        w = steam.Watch(Path(r"D:\g"), gone_after=3, procs=lambda: list(procs), clock=lambda: t[0], now_ft=lambda: 0)
        self.assertEqual(w.update(), "running")
        procs.clear()
        t[0] = 1
        self.assertEqual(w.update(), "running")
        t[0] = 4
        self.assertEqual(w.update(), "ended")


class LauncherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()

    def make(self, found, installed=None, sound="Speakers (Realtek(R) Audio)"):
        self.found = list(found)
        watcher = rl.Watcher(devices.Overrides(Path(os.devnull)), scan=lambda: list(self.found),
                             output=lambda: audio.classify(sound))
        self.fp = FakePads()
        lib = FakeLibrary(installed if installed is not None else {"100": r"D:\g\keys", "200": r"D:\g\rs"})
        app = rl.App(headless=True, watcher=watcher, pads=self.fp.make(), library=lib)
        app.launched = []
        app.launch = lambda g, plan: app.launched.append(g.id)
        app.opened = []
        app.open_uri = lambda uri, msg: app.opened.append(uri)
        return app

    def ids(self, app, tab_id):
        tab = [t["id"] for t in app.tabs].index(tab_id)
        return [g.id for g in app.tab_games(tab)]

    def replug(self, app, found):
        self.found[:] = found
        app.watcher.check_now()
        app.update(0.016)

    def test_ready_now_follows_what_is_plugged_in(self):
        app = self.make([])
        self.assertEqual(app.tabs[0]["id"], "ready")
        self.assertEqual(self.ids(app, "ready"), ["keys"])  # keyboard always there; the cable game needs its cable
        self.replug(app, [devices.Found("Real Tone Cable", "realguitar", "12BA:00FF", "usb")])
        self.assertIn("rs", self.ids(app, "ready"))
        self.replug(app, [devices.Found("XInput dance pad", "dancepad", "xinput:5", "xinput")])
        ready = self.ids(app, "ready")
        self.assertIn("dance", ready)
        self.assertNotIn("rs", ready)
        self.assertNotIn("disc", ready)  # its disc image is missing
        self.assertNotIn("owned", ready)  # not installed

    def test_one_press_to_ready_now(self):
        app = self.make([])
        app.goto_tab(3)
        app.browse_action("switch")
        app.goto_tab(2)
        self.fp.plug(0, 1)
        app.update(0.016)
        self.fp.set(0, xpad.Y)
        app.pads.caps_age = 1e9
        app.update(0.016)
        self.assertEqual(app.tabs[app.tab]["id"], "ready")
        app.goto_tab(2)
        app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_p))
        app.update(0.016)
        self.assertEqual(app.tabs[app.tab]["id"], "ready")

    def test_controller_tabs_and_game_tabs(self):
        app = self.make([])
        ctrl = [t["id"] for t in app.tabs]
        self.assertIn("kind:realguitar", ctrl)
        self.assertIn("kind:dancepad", ctrl)
        self.assertNotIn("kind:taiko", ctrl)  # no game uses it
        self.assertEqual(self.ids(app, "kind:dancepad"), ["dance"])
        pad = self.ids(app, "kind:pad")
        self.assertEqual(pad[0], "owned")  # best-with first
        app.browse_action("switch")
        self.assertEqual([t["id"] for t in app.tabs][1:], [t for t, _ in rl.GAME_TABS])
        self.assertEqual(set(self.ids(app, "wish")), {"shop", "arcadeonly"})
        self.assertEqual(set(self.ids(app, "installed")), {"keys", "rs", "dance"})

    def test_retroarch_latency_follows_the_sound_setup(self):
        wired, bt, virt = (audio.classify(n) for n in ("Speakers (Realtek(R) Audio)", "Headphones (Bluetooth)",
                                                       "Speakers (Steam Streaming Speakers)"))
        self.assertEqual(ralatency.choose(wired, 10.0, 16)[0], 32)
        self.assertEqual(ralatency.choose(wired, 3.0, 16)[0], 24)  # never below 24
        self.assertEqual(ralatency.choose(wired, 10.0, 2)[0], 48)  # few CPU threads: more room
        self.assertEqual(ralatency.choose(bt, 10.0, 16)[0], 64)
        self.assertEqual(ralatency.choose(virt, None, 16)[0], 64)
        self.assertEqual(ralatency.choose(None, None, None)[0], 64)
        self.assertEqual(ralatency.choose(wired, 100.0, 16)[0], 128)  # never above 128
        self.assertEqual(ralatency.setting({}), "auto")
        self.assertEqual(ralatency.setting({"retroarch_latency": "off"}), "off")
        self.assertEqual(ralatency.setting({"retroarch_latency": 40}), 40)
        self.assertEqual(ralatency.setting({"retroarch_latency": 5}), 24)

    def test_retroarch_start_gets_its_latency_file(self):
        app = self.make([])
        g = app.config.games[0]
        with tempfile.TemporaryDirectory() as d:
            exe = str(Path(d) / "retroarch.exe")
            args = app.retroarch_args(g, [exe, "-L", "core.dll", "game.nds"], period_ms=10.0, threads=8)
            self.assertEqual(args, ["--appendconfig", str(Path(d) / ralatency.FILE_NAME)])
            self.assertIn('audio_latency = "32"', (Path(d) / ralatency.FILE_NAME).read_text(encoding="utf-8"))
            self.assertEqual(app.retroarch_args(g, [str(Path(d) / "mame.exe")]), [])
            app.config.settings["retroarch_latency"] = "off"
            self.assertEqual(app.retroarch_args(g, [exe]), [])
            app.config.settings["retroarch_latency"] = 56
            app.retroarch_args(g, [exe])
            self.assertIn('audio_latency = "56"', (Path(d) / ralatency.FILE_NAME).read_text(encoding="utf-8"))

    def test_browse_by_title(self):
        app = self.make([])
        app.browse_action("switch")
        app.browse_action("switch")
        self.assertEqual(app.mode, "title")
        tabs = [t["id"] for t in app.tabs]
        self.assertEqual(tabs[:2], ["ready", "az"])
        everything = self.ids(app, "az")
        self.assertEqual(len(everything), len(app.config.games))
        titles = [next(g.title for g in app.config.games if g.id == i) for i in everything]
        self.assertEqual(titles, sorted(titles, key=rl.title_key))
        for t in tabs[2:]:
            for gid in self.ids(app, t):
                g = next(g for g in app.config.games if g.id == gid)
                self.assertEqual(rl.title_letter(g.title), t[7:])
        app.browse_action("switch")
        self.assertEqual(app.mode, "controller")
        self.assertEqual(rl.title_letter("'Splosion Man"), "S")
        self.assertEqual(rl.title_letter("2 Lines"), "#")

    def test_gamepad_navigates_dance_pad_does_not(self):
        app = self.make([])
        app.goto_tab([t["id"] for t in app.tabs].index("kind:pad"))
        self.fp.plug(0, 5)  # dance pad in slot 1
        self.fp.plug(1, 1)  # gamepad in slot 2
        app.pads.caps_age = 1e9
        app.update(0.016)
        start = app.sel.get(app.tab, 0)
        self.fp.set(0, xpad.RIGHT | xpad.A)
        app.pads.caps_age = 1e9
        app.update(0.016)
        self.assertEqual(app.sel.get(app.tab, 0), start)
        self.assertEqual(app.state, "browse")
        self.fp.set(0, 0)
        self.fp.set(1, xpad.RIGHT)
        app.update(0.016)
        self.assertEqual(app.sel.get(app.tab, 0), start + 1)

    def test_keyboard_navigates(self):
        app = self.make([])
        app.goto_tab([t["id"] for t in app.tabs].index("kind:pad"))
        app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RIGHT))
        app.update(0.016)
        self.assertEqual(app.sel[app.tab], 1)
        app.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
        app.update(0.016)
        self.assertEqual(app.state, "menu")

    def test_warns_before_starting_without_its_controller(self):
        app = self.make([])
        rs = next(g for g in app.config.games if g.id == "rs")
        app.select(rs)
        self.assertEqual(app.state, "warn")
        self.assertEqual(app.warn_choice, 1)  # Cancel is chosen at first
        app.warn_action("select")
        self.assertEqual(app.launched, [])
        app.select(rs)
        app.warn_action("left")
        app.warn_action("select")
        self.assertEqual(app.launched, ["rs"])  # Start anyway
        keys = next(g for g in app.config.games if g.id == "keys")
        app.select(keys)
        self.assertEqual(app.launched, ["rs", "keys"])  # no warning: the keyboard is there

    def test_steam_install_and_store(self):
        app = self.make([])
        app.select(next(g for g in app.config.games if g.id == "owned"))
        app.select(next(g for g in app.config.games if g.id == "shop"))
        self.assertEqual(app.opened, ["steam://install/300", "steam://store/400"])

    def test_a_game_to_get_joins_the_steam_games_once_installed(self):
        app = self.make([], installed={"100": r"D:\g\keys", "200": r"D:\g\rs", "400": r"D:\g\shop"})
        app.browse_action("switch")
        self.assertIn("shop", self.ids(app, "pc"))
        self.assertNotIn("shop", self.ids(app, "wish"))
        self.assertTrue(app.plans["shop"].ready)

    def test_missing_things_say_what_and_where(self):
        app = self.make([])
        self.assertIn("disc01.chd", app.plans["disc"].problem)
        self.assertIn("ROMs/mame/dance", app.plans["disc"].problem)
        self.assertEqual(app.plans["arcadeonly"].problem, "Arcade only")
        app.select(next(g for g in app.config.games if g.id == "disc"))
        self.assertEqual(app.state, "info")

    def test_wireless_sound_is_shown(self):
        app = self.make([], sound="Headphones (Arctis 7 Wireless)")
        self.assertIn("delay", app.sound_warning())
        app2 = self.make([])
        self.assertEqual(app2.sound_warning(), "")

    def test_quit_hold_needs_seconds(self):
        app = self.make([])
        app.state, app.running_game = "running", app.config.games[0]
        closed = []

        def close():
            closed.append(1)
            app.quit_held_for = 0.0
        app.close_game = close

        class P:
            def poll(self):
                return None
        app.proc, app.watch = P(), None
        self.fp.plug(0, 6)
        app.update(0.016)
        self.fp.set(0, xpad.BACK | xpad.START)
        for _ in range(int(2.5 / 0.1)):
            app.update(0.1)
        self.assertEqual(closed, [])  # 2.5 s is not enough on a controller
        for _ in range(8):
            app.update(0.1)
        self.assertEqual(closed, [1])


class FakeReg:
    """winreg as rsasio uses it, with the ASIO drivers a test wants."""
    HKEY_LOCAL_MACHINE = 0

    def __init__(self, names):
        self.names = list(names)

    def OpenKey(self, root, path):
        if "WOW6432Node" not in path:
            raise OSError("only the 32-bit list in tests")
        reg = self

        class Key:
            def __enter__(self):
                return reg

            def __exit__(self, *a):
                return False
        return Key()

    def EnumKey(self, k, i):
        if i >= len(self.names):
            raise OSError
        return self.names[i]


class RocksmithInputTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.tools, self.game = self.d / "tools", self.d / "game"
        self.tools.mkdir()
        self.game.mkdir()
        (self.tools / "avrt.dll").write_bytes(b"avrt")
        (self.tools / "RS_ASIO.dll").write_bytes(b"rsasio")
        (self.tools / rsasio.TEMPLATE).write_text("[Asio.Output]\nDriver=\n[Asio.Input.0]\nDriver=\nChannel=0\n")
        (self.game / "Rocksmith.ini").write_text("[Audio]\nExclusiveMode=1\nWin32UltraLowLatencyMode=1\n")

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_interface_then_cable_leaves_the_game_as_it_was(self):
        before = sorted(p.name for p in self.game.iterdir())
        problem, msg = rsasio.use_interface(self.game, self.tools, FakeReg(["ASIO4ALL v2", "My Interface USB ASIO"]))
        self.assertIsNone(problem)
        self.assertIn("My Interface USB ASIO", msg)  # an interface's own driver before a generic one
        ini = (self.game / "RS_ASIO.ini").read_text()
        self.assertEqual(ini.count("Driver=My Interface USB ASIO"), 2)
        self.assertEqual(rsasio.state(self.game, self.tools), "ours")
        self.assertEqual(rsasio.use_cable(self.game, self.tools)[0], None)
        self.assertEqual(sorted(p.name for p in self.game.iterdir()), before)

    def test_someone_elses_rs_asio_is_never_touched(self):
        (self.game / "avrt.dll").write_bytes(b"their own")
        problem, _ = rsasio.use_cable(self.game, self.tools)
        self.assertIn("wasn't put there by the launcher", problem)
        self.assertTrue((self.game / "avrt.dll").exists())
        self.assertIsNone(rsasio.use_interface(self.game, self.tools, FakeReg(["X ASIO"]))[0])
        self.assertEqual((self.game / "avrt.dll").read_bytes(), b"their own")

    def test_what_is_missing_is_said(self):
        self.assertIn("No 32-bit ASIO driver", rsasio.use_interface(self.game, self.tools, FakeReg([]))[0])
        (self.tools / "avrt.dll").unlink()
        self.assertIn("unzip RS_ASIO", rsasio.use_interface(self.game, self.tools, FakeReg(["X ASIO"]))[0])
        self.assertEqual(list(self.game.glob("*.dll")), [])

    def test_rocksmith_ini_is_only_read(self):
        (self.game / "Rocksmith.ini").write_text("ExclusiveMode=0\nWin32UltraLowLatencyMode=1\n")
        self.assertEqual(len(rsasio.rocksmith_ini_problems(self.game)), 1)
        self.assertEqual((self.game / "Rocksmith.ini").read_text(), "ExclusiveMode=0\nWin32UltraLowLatencyMode=1\n")

    def test_launcher_asks_and_remembers(self):
        t = LauncherTests()
        t.found = []
        app = LauncherTests.make(t, [], installed={"100": r"D:\g\keys", "200": str(self.game)})
        rs = next(g for g in app.config.games if g.id == "rs")
        rs.rs_asio = True
        app.select(rs)
        self.assertEqual(app.state, "choose")
        self.assertEqual(app.launched, [])
        old = rl.APP_DIR
        rl.APP_DIR = self.d / "app"  # Tools/RS_ASIO under it
        shutil.copytree(self.tools, self.d / "app" / "Tools" / "RS_ASIO")
        orig = rsasio.drivers
        rsasio.drivers = lambda reg=None: ["My Interface USB ASIO"]
        try:
            app.choose_action("right")
            app.choose_action("select")
        finally:
            rl.APP_DIR, rsasio.drivers = old, orig
        self.assertEqual(app.launched, ["rs"])
        self.assertEqual(app.choices["rs_input"], "interface")
        self.assertTrue((self.game / "RS_ASIO.dll").exists())
        app.select(rs)
        self.assertEqual(app.choose_choice, 1)  # remembered


class ConfigTests(unittest.TestCase):
    def test_real_launcher_json_is_complete(self):
        data = json.loads((Path(__file__).parent / "launcher.json").read_text(encoding="utf-8"))
        ids = [g["id"] for g in data["games"]]
        self.assertEqual(len(ids), len(set(ids)))
        for g in data["games"]:
            p = g.get("play", {})
            self.assertTrue(p.get("best") or g.get("system") == "tools", g["id"])  # a tool has no best controller
            for k in p.get("best", []) + p.get("ok", []):
                self.assertIn(k, devices.KINDS, g["id"])
            self.assertTrue(g.get("link") or g.get("emulator") or g.get("get") or g.get("exe_hint") or g.get("exe"), g["id"])
            for word in ("D:/", "E:/", "C:/Users", "this PC", "owned"):
                self.assertNotIn(word, json.dumps(g), g["id"])  # private paths go in local-games.json

    def test_no_file_names_this_pcs_own_devices(self):
        """The words in local-games.json's settings name one PC's own devices: none may be in the shared files."""
        local = HERE / "local-games.json"
        if not local.is_file():
            self.skipTest("no local-games.json here")
        st = json.loads(local.read_text(encoding="utf-8")).get("settings", {})
        words = [w.lower() for w in st.get("wireless_words", []) + st.get("instrument_inputs", [])]
        words.append(Path.home().name.lower())
        import subprocess
        files = subprocess.run(["git", "ls-files"], cwd=HERE, capture_output=True, text=True).stdout.split()
        for f in files:
            if f.startswith("licenses/") or f.endswith((".png", ".ico")):
                continue
            low = (HERE / f).read_text(encoding="utf-8", errors="replace").lower()
            for w in words:
                self.assertNotIn(w, low, f)

    def test_local_copy_uses_its_own_folder(self):
        game = rl.Game.from_dict(dict(id='local', title='Local', system='pc', exe='local-test.exe',
                                      rs_asio=True, args=['{launcher_dir}/songs']))
        exe = rl.APP_DIR / game.exe
        exe.touch()
        plan = rl.plan_launch(game, {})
        self.assertEqual(plan.action, 'start')
        self.assertEqual(plan.folder, exe.parent)
        self.assertEqual(plan.cwd, exe.parent)
        self.assertEqual(Path(plan.cmd[1]), rl.APP_DIR / 'songs')

    def test_local_games_change_a_game(self):
        d = Path(tempfile.mkdtemp(dir=TMP))
        (d / "launcher.json").write_text(json.dumps({"games": [{"id": "a", "title": "A", "system": "pc"}]}))
        (d / "local-games.json").write_text(json.dumps({"games": [{"id": "a", "exe": "X:/a.exe"},
                                                                  {"id": "b", "title": "B", "system": "pc"}]}))
        cfg = rl.load_config(d / "launcher.json")
        self.assertEqual([g.id for g in cfg.games], ["a", "b"])
        self.assertEqual(cfg.games[0].exe, "X:/a.exe")


def tearDownModule():
    pygame.quit()
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
