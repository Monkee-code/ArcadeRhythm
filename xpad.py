"""The menu from an Xbox-style (XInput) controller, read so that no controller can move the menu by itself.

Only ordinary controllers drive the menu: gamepads, arcade sticks and fight pads. Dance pads, guitars and drum kits
(XInput tells what each device is) are left out of the menu, so standing on a pad arrow, a whammy bar resting
off-centre or a stray drum hit never scrolls or starts anything. Rules for the controllers that do count:
  - a button or direction only counts after it has been seen released (held when the launcher started or the
    controller connected: let go first);
  - opposite directions at once (a broken stick, a stuck d-pad) count as neither;
  - the left stick counts only past 60%, so a stick resting a little off-centre does nothing.
Reading XInput never holds a controller, and the launcher reads it only a few times a second while a game runs.

Quitting a game is held: Back + Start together for QUIT_HOLD seconds on any XInput device (instruments too,
where those two buttons are the select and start buttons) or Esc on the keyboard; see the launcher.
"""
from __future__ import annotations

import ctypes
from ctypes import byref

import devices

UP, DOWN, LEFT, RIGHT = 0x0001, 0x0002, 0x0004, 0x0008
START, BACK, LS, RS = 0x0010, 0x0020, 0x0040, 0x0080
LB, RB, A, B, X, Y = 0x0100, 0x0200, 0x1000, 0x2000, 0x4000, 0x8000
MENU_SUBTYPES = {1, 3, 0x13, 0}  # gamepad, arcade stick, arcade pad; 0: unknown (some third-party pads)
STICK = 0.6
REPEAT_DELAY, REPEAT_RATE = 0.40, 0.11

# What each button does in the menu.
ACTIONS = {UP: "up", DOWN: "down", LEFT: "left", RIGHT: "right", A: "select", B: "back", X: "switch",
           Y: "ready", LB: "prev_tab", RB: "next_tab", START: "menu", BACK: "info"}
REPEATING = {"up", "down", "left", "right", "prev_tab", "next_tab"}


class _GAMEPAD(ctypes.Structure):
    _fields_ = [("wButtons", ctypes.c_ushort), ("bLeftTrigger", ctypes.c_ubyte), ("bRightTrigger", ctypes.c_ubyte),
                ("sThumbLX", ctypes.c_short), ("sThumbLY", ctypes.c_short), ("sThumbRX", ctypes.c_short),
                ("sThumbRY", ctypes.c_short)]


class _STATE(ctypes.Structure):
    _fields_ = [("dwPacketNumber", ctypes.c_ulong), ("Gamepad", _GAMEPAD)]


def read_slot(slot: int):
    """(buttons, lx, ly) of a connected XInput device, or None."""
    x = devices.xinput()
    if not x:
        return None
    st = _STATE()
    if x.XInputGetState(slot, byref(st)) != 0:
        return None
    g = st.Gamepad
    return g.wButtons, g.sThumbLX / 32767.0, g.sThumbLY / 32767.0


def directions(buttons: int, lx: float, ly: float, use_stick: bool) -> int:
    """The d-pad bits, with the left stick's direction added; opposite pairs cancel."""
    d = buttons & (UP | DOWN | LEFT | RIGHT)
    if use_stick:
        d |= (LEFT if lx < -STICK else 0) | (RIGHT if lx > STICK else 0)
        d |= (DOWN if ly < -STICK else 0) | (UP if ly > STICK else 0)
    if d & UP and d & DOWN:
        d &= ~(UP | DOWN)
    if d & LEFT and d & RIGHT:
        d &= ~(LEFT | RIGHT)
    return d


class Pads:
    """Turns XInput states into menu actions. read and subtypes stand in for Windows in tests."""

    def __init__(self, read=read_slot, subtypes=devices.xinput_subtypes):
        self.read, self.subtypes = read, subtypes
        self.kind: dict = {}  # slot -> subtype
        self.armed: dict = {}  # slot -> the bits seen released since it connected
        self.prev: dict = {}  # slot -> bits down last time
        self.repeat: dict = {}  # (slot, bit) -> seconds to the next repeat
        self.caps_age = 1e9
        self.down_any: dict = {}  # slot -> raw buttons, for the quit hold (every XInput device)

    def refresh_kinds(self):
        now = self.subtypes()
        for slot in list(self.kind):
            if slot not in now:  # disconnected
                for d in (self.kind, self.armed, self.prev, self.down_any):
                    d.pop(slot, None)
        for slot, sub in now.items():
            if self.kind.get(slot) != sub:
                self.kind[slot] = sub
                self.armed[slot] = 0
                self.prev[slot] = 0

    def poll(self, dt: float, menu: bool = True) -> list:
        """The menu actions since the last poll. menu=False only follows the buttons (while a game runs)."""
        self.caps_age += dt
        if self.caps_age > 2.0:
            self.caps_age = 0.0
            self.refresh_kinds()
        out = []
        for slot, sub in list(self.kind.items()):
            st = self.read(slot)
            if st is None:
                self.down_any.pop(slot, None)
                continue
            buttons, lx, ly = st
            self.down_any[slot] = buttons
            if sub not in MENU_SUBTYPES:
                continue  # an instrument or a dance pad: never moves the menu
            bits = (buttons & ~(UP | DOWN | LEFT | RIGHT)) | directions(buttons, lx, ly, use_stick=sub in (1, 0))
            released = ~bits & 0xFFFF
            self.armed[slot] = self.armed.get(slot, 0) | released
            usable = bits & self.armed[slot]
            pressed = usable & ~self.prev.get(slot, 0)
            if menu and not (bits & BACK and bits & START):  # the quit hold is not a menu press
                for bit, action in ACTIONS.items():
                    if pressed & bit:
                        out.append(action)
                        self.repeat[(slot, bit)] = REPEAT_DELAY
                    elif usable & bit and action in REPEATING:
                        t = self.repeat.get((slot, bit), REPEAT_DELAY) - dt
                        if t <= 0:
                            out.append(action)
                            t = REPEAT_RATE
                        self.repeat[(slot, bit)] = t
            self.prev[slot] = usable
        return out

    def quit_held(self) -> bool:
        """Back and Start both down on some XInput device."""
        return any(b & BACK and b & START for b in self.down_any.values())

    def connected(self) -> dict:
        return dict(self.kind)
