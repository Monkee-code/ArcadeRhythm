# ArcadeRhythm

A fullscreen launcher for rhythm games on Windows, sorted by the controller each game wants: gamepad, guitar,
drums, real guitar, microphone, dance pad, Taiko drum, turntable & keys, button controller, MIDI, keyboard,
touch/stylus, motion & VR. Made from the ArcadeFlight launcher (pygame-ce).

- Browse by controller, by kind of game, or by title (A-Z); Tab or X switches.
- **Ready now**: one press shows the games that are installed and have a controller they use plugged in.
- Each game says what it is best with, what else works, how many players, what it needs, where its timing
  calibration is and whether it has exclusive/ASIO sound, with sources and what wasn't checked.
- Controllers are found without being opened (`devices.py`: Windows' device list, XInput types, MIDI inputs,
  recording devices), so games always get them to themselves and nothing adds input delay.
- The menu reads XInput itself (`xpad.py`): only gamepads move it; guitars, drum kits and dance pads never do.
  Closing a game is a hold: Esc for 2 s or Back + Start for 3 s.
- Steam games start with `steam://rungameid/<id>`; `steam.py` reads Steam's library files to know what is
  installed and follows the game's own processes by its install folder.
- `audio.py` shows the default sound output and warns about wireless or virtual devices.
- **Rocksmith 2014, two guitar inputs**: when it starts, choose the Real Tone Cable (the game as it comes) or an
  audio interface through [RS_ASIO](https://github.com/mdias/rs_asio) (third-party, MIT). For the interface, the
  launcher copies RS_ASIO from `Tools/RS_ASIO` into the game's folder with an `RS_ASIO.ini` for the first 32-bit
  ASIO driver it finds, and takes it away again when you choose the cable (`rsasio.py`). An RS_ASIO it didn't put
  there is never touched, and `Rocksmith.ini` is only read. To set it up, unzip RS_ASIO's release into
  `Tools/RS_ASIO` and rename its `RS_ASIO.ini` to `RS_ASIO-template.ini`.
- Free PC rhythm games are expected unzipped in `PC/` (osu!lazer, Clone Hero, ITGmania, UltraStar Deluxe,
  Friday Night Funkin'); each card says the folder and where to download it. Free songs for ITGmania:
  [Club Fantastic](https://wiki.clubfantastic.dance/) (its 9 ms packs, into `PC/ITGmania/Songs`).
- **Song tools** tab: [Bridge](https://github.com/Geomitron/Bridge) (GPL-3.0) in `PC/Bridge` downloads Clone Hero
  charts; set its library folder to `PC/CloneHero/Songs` and add that folder to YARG's song folders too. It is a
  tool, so it never shows in Ready now.
- **RetroArch audio latency** is picked each time a RetroArch game starts (`ralatency.py`): about three of the
  sound output's own buffer periods (asked from Windows without opening the device), at least 64 ms for wireless
  or virtual outputs, 16 ms more on a PC with fewer than 4 CPU threads, between 24 and 128 ms. It goes in
  `arcaderhythm-audio.cfg` next to `retroarch.exe`, read through `--appendconfig`, so `retroarch.cfg` is never
  rewritten. Setting `"retroarch_latency"`: `"auto"` (default), a fixed number of ms, or `"off"`.
- Optional CRT filter (ReShade CRT-Royale) for tube-era console and arcade games; off by default.

It is only the launcher: no games, ROMs, BIOS files, emulators or pictures. Games and emulators are listed in
`launcher.json`; games and paths only one PC has go in `local-games.json` (same format, not part of this repo).
Its `settings` can add words that identify your own devices: `"wireless_words"` for a wireless headset whose name doesn't say so, `"instrument_inputs"` for an audio
interface the launcher doesn't recognise.

## Running from source

    run.cmd                     (sets up .venv with pygame-ce on first start)
    .venv\Scripts\python rhythm_launcher.py --list           every game's status
    .venv\Scripts\python rhythm_launcher.py --screenshots screens
    .venv\Scripts\python -m unittest -v test_rhythm          tests with simulated controllers, Steam and sound

`build.cmd` builds `dist\ArcadeRhythm\ArcadeRhythm.exe` with PyInstaller.

MIT licence (LICENSE); the licences of what the exe contains are in `licenses/`.

## Using a local game copy

To start a copied executable, override its card in local-games.json with the same id, "link" set to null, "system" set to "pc", "get" set to null and "exe" set to its relative path. Arguments can use {launcher_dir}. The Rocksmith chooser uses the executable's folder. Games may still require Steam or redirect to a registered installation. Keep game data and local settings out of Git.
