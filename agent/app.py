"""Desk Companion desktop app: runs the agent, lives in the tray, controls the
board, and listens for global shortcuts (they work in any app).

  pythonw app.py [--hidden]     (or double-click "Desk Companion.cmd")
"""
import ctypes
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import traceback
import tkinter as tk
from ctypes import wintypes
from tkinter import ttk

import desk_agent as agent

# ---------------------------------------------------------------- look (Ribbon's laptop palette)
PAPER, INK, DIM, LINE, ROSE, WASH = "#FAF8F6", "#2A2627", "#7A7274", "#E8E2DE", "#A06756", "#F3ECE8"
FONT, FONT_B, FONT_S, MONO = ("Segoe UI", 10), ("Segoe UI Semibold", 10), ("Segoe UI", 9), ("Cascadia Mono", 9)

PANELS = [("clock", "Clock"), ("weather", "Weather"), ("calendar", "Calendar"), ("claude", "Claude"),
          ("sys", "System"), ("media", "Media"), ("rib", "Ribbon"), ("art", "Art")]
ROTATIONS = [(1, "Landscape"), (0, "Portrait"), (3, "Landscape ↻"), (2, "Portrait ↻")]
ACTIONS = [("next", "Next panel"), ("prev", "Previous panel"), ("pause", "Stop / start rotating"),
           ("claude", "Show Claude"), ("sys", "Show system"), ("media", "Show media"),
           ("rib", "Show Ribbon"), ("art", "Show art"), ("clock", "Show clock"), ("rotate", "Rotate 90°")]
DEFAULT_KEYS = {"next": "ctrl+s+k", "prev": "ctrl+alt+left", "pause": "ctrl+alt+down",
                "claude": "ctrl+alt+c", "media": "ctrl+alt+m"}
APP_PORT = 47402   # single instance: a second launch asks the first one to show its window
STARTUP_LNK = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup",
                           "Desk Companion.lnk")


# ---------------------------------------------------------------- global shortcuts (low-level keyboard hook)
def _vk_names():
    n = {0x08: "backspace", 0x09: "tab", 0x0D: "enter", 0x1B: "esc", 0x20: "space", 0x21: "pageup",
         0x22: "pagedown", 0x23: "end", 0x24: "home", 0x25: "left", 0x26: "up", 0x27: "right", 0x28: "down",
         0x2D: "insert", 0x2E: "delete", 0xA0: "shift", 0xA1: "shift", 0xA2: "ctrl", 0xA3: "ctrl",
         0xA4: "alt", 0xA5: "alt", 0x5B: "win", 0x5C: "win", 0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-",
         0xBE: ".", 0xBF: "/", 0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'"}
    n.update({c: chr(c).lower() for c in range(0x41, 0x5B)})
    n.update({c: chr(c) for c in range(0x30, 0x3A)})
    n.update({0x70 + i: f"f{i + 1}" for i in range(24)})
    n.update({0x60 + i: f"num{i}" for i in range(10)})
    return n


VK_NAME = _vk_names()
NAME_VKS = {}
for _vk, _n in VK_NAME.items():
    NAME_VKS.setdefault(_n, []).append(_vk)
MODIFIERS = ("ctrl", "alt", "shift", "win")


def parse_combo(text):
    return frozenset(t.strip().lower() for t in text.split("+") if t.strip())


def combo_text(keys):
    order = {m: i for i, m in enumerate(MODIFIERS)}
    return "+".join(sorted(keys, key=lambda k: (order.get(k, 9), k)))


class Hotkeys:
    """Fires on_action(name) when every key of a bound combo is down. Swallows the
    key that completes it, so the last key of e.g. ctrl+s+k doesn't get typed."""

    def __init__(self, on_action, on_recorded):
        self.on_action, self.on_recorded = on_action, on_recorded
        self.bindings = {}            # frozenset(keys) -> action
        self.down = set()
        self.recording = None         # set of keys seen while recording, or None
        threading.Thread(target=self._thread, daemon=True).start()

    def set_bindings(self, keys_by_action):
        self.bindings = {parse_combo(c): a for a, c in keys_by_action.items() if c}

    def record(self):
        self.recording = set()

    def _still_down(self, name):
        return any(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000 for vk in NAME_VKS.get(name, []))

    def _handle(self, vk, is_down):
        name = VK_NAME.get(vk, f"vk{vk}")
        if is_down:
            if name in self.down:
                return False                          # auto-repeat
            self.down = {k for k in self.down if self._still_down(k)}   # drop keys whose release we missed
            self.down.add(name)
            if self.recording is not None:
                self.recording |= self.down
                return name not in MODIFIERS          # don't let the keys being recorded type anything
            action = self.bindings.get(frozenset(self.down))
            if action:
                self.on_action(action)
                return True
            return False
        self.down.discard(name)
        if self.recording is not None and not self.down:
            keys, self.recording = self.recording, None
            if keys - set(MODIFIERS):                 # needs at least one ordinary key
                self.on_recorded(combo_text(keys))
            else:
                self.on_recorded(None)
        return False

    def _thread(self):
        u32, k32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32")

        class KBD(ctypes.Structure):
            _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]
        PROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u32.SetWindowsHookExW.argtypes = (ctypes.c_int, PROC, wintypes.HINSTANCE, wintypes.DWORD)
        u32.SetWindowsHookExW.restype = wintypes.HHOOK
        u32.CallNextHookEx.argtypes = (wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        u32.CallNextHookEx.restype = ctypes.c_ssize_t
        k32.GetModuleHandleW.restype = wintypes.HMODULE

        def proc(code, wparam, lparam):
            if code == 0:
                kb = ctypes.cast(lparam, ctypes.POINTER(KBD)).contents
                if not kb.flags & 0x10:               # ignore injected (synthetic) keys
                    try:
                        if self._handle(kb.vkCode, wparam in (0x100, 0x104)):
                            return 1
                    except Exception:
                        pass
            return u32.CallNextHookEx(None, code, wparam, lparam)

        self._proc = PROC(proc)                       # keep a reference, or Windows calls freed memory
        u32.SetWindowsHookExW(13, self._proc, k32.GetModuleHandleW(None), 0)   # WH_KEYBOARD_LL
        msg = wintypes.MSG()
        while u32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass


def icon_image(size=64):
    from PIL import Image, ImageDraw
    k = size / 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((4 * k, 10 * k, 60 * k, 54 * k), radius=10 * k, fill=(17, 17, 19, 255))
    d.rounded_rectangle((12 * k, 18 * k, 52 * k, 46 * k), radius=4 * k, outline=(211, 164, 151, 255), width=max(1, int(4 * k)))
    return img


# ---------------------------------------------------------------- app
class App:
    def __init__(self):
        self.cfg = agent.load_config()
        self.keys = {**DEFAULT_KEYS, **self.cfg.get("hotkeys", {})}
        self.state = {}
        self.events = queue.Queue()                   # from other threads -> Tk thread
        self.recording_for = None

        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:                                          # one agent owns the USB port: is one running already?
            probe.bind(("127.0.0.1", agent.CONTROL_PORT))
            self.own_agent = True
        except OSError:
            self.own_agent = False
        probe.close()

        self.root = tk.Tk()
        self.root.title("Desk Companion")
        self.root.configure(bg=PAPER)
        self.root.resizable(False, False)
        try:
            from PIL import ImageTk
            self._icon = ImageTk.PhotoImage(icon_image(32))
            self.root.iconphoto(True, self._icon)
        except ImportError:
            pass
        self.root.protocol("WM_DELETE_WINDOW", self.root.withdraw)   # close = hide to the tray
        self.build()
        self.hot = Hotkeys(lambda a: self.events.put(("action", a)), lambda c: self.events.put(("recorded", c)))
        self.hot.set_bindings(self.keys)
        self.tray()
        if "--hidden" in sys.argv:
            self.root.withdraw()
        # Start the agent last: two threads importing modules at once can break an import in the .exe
        if self.own_agent:
            for m in ("asyncio", "psutil", "serial", "serial.tools.list_ports", "winrt.windows.media.control",
                      "comtypes.client"):
                try:                                  # load what the agent imports lazily, here, first
                    __import__(m)
                except ImportError:
                    pass
            self.agent_thread = threading.Thread(target=self.run_agent, daemon=True)
            self.agent_thread.start()
        self.root.after(100, self.tick)

    def run_agent(self):
        """The agent. If it ever stops, log why (agent.log), say so in the window, and start it again."""
        while True:
            try:
                agent.run(self.state)
            except BaseException:
                traceback.print_exc()
            self.state.update(error=True, link=None, screen="")
            time.sleep(5)
            self.state["error"] = False

    def listen_for_second_launch(self, sock):
        while True:
            try:
                sock.recv(16)
                self.events.put(("show", None))
            except OSError:
                return

    # ------------------------------------------------ widgets
    def section(self, title=None, last=False):
        f = tk.Frame(self.root, bg=PAPER, padx=18, pady=14)
        f.pack(fill="x")
        if not last:
            tk.Frame(self.root, bg=LINE, height=1).pack(fill="x")
        if title:
            tk.Label(f, text=title.upper(), bg=PAPER, fg=DIM, font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 8))
        return f

    def button(self, parent, text, cmd, primary=False):
        b = tk.Label(parent, text=text, font=FONT, padx=12, pady=5, cursor="hand2",
                     bg=ROSE if primary else "white", fg="white" if primary else INK,
                     highlightthickness=1, highlightbackground=ROSE if primary else LINE)
        b.bind("<Button-1>", lambda e: cmd())
        return b

    def build(self):
        s = self.section()
        top = tk.Frame(s, bg=PAPER)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=10, height=10, bg=PAPER, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 8))
        self.status = tk.Label(top, text="Starting...", bg=PAPER, fg=INK, font=FONT_B)
        self.status.pack(side="left")
        self.port = tk.Label(top, text="", bg=PAPER, fg=DIM, font=FONT_S)
        self.port.pack(side="right")
        now = tk.Frame(s, bg=PAPER)
        now.pack(fill="x", pady=(12, 0))
        self.button(now, "‹ Prev", lambda: self.do("prev")).pack(side="left")
        self.button(now, "Next ›", lambda: self.do("next")).pack(side="right")
        self.now = tk.Label(now, text="", bg=WASH, fg=INK, font=FONT_B, pady=6)
        self.now.pack(side="left", fill="x", expand=True, padx=10)
        self.media = tk.Label(s, text="", bg=PAPER, fg=DIM, font=FONT_S, anchor="w")
        self.media.pack(fill="x", pady=(8, 0))

        s = self.section("Panels in the rotation  (click a name to show it now)")
        chips = tk.Frame(s, bg=PAPER)
        chips.pack(fill="x")
        self.on_panels = set(self.cfg["screens"])
        self.chip_w = {}
        for i, (key, label) in enumerate(PANELS):
            c = tk.Frame(chips, bg=PAPER)
            c.grid(row=i // 4, column=i % 4, sticky="w", padx=(0, 6), pady=3)
            box = tk.Label(c, text="", font=FONT, width=2, cursor="hand2", bg=PAPER)
            box.pack(side="left")
            box.bind("<Button-1>", lambda e, k=key: self.toggle_panel(k))
            name = tk.Label(c, text=label, font=FONT, cursor="hand2", bg=PAPER, fg=INK)
            name.pack(side="left")
            name.bind("<Button-1>", lambda e, k=key: self.do(k))
            self.chip_w[key] = box
        self.paint_chips()
        self.auto = tk.BooleanVar(value=bool(self.cfg["auto_rotate"]))
        tk.Checkbutton(s, text="Rotate through these panels  (off = stay on the one you pick)", variable=self.auto,
                       command=self.toggle_auto, bg=PAPER, fg=INK, font=FONT, activebackground=PAPER,
                       selectcolor="white").pack(anchor="w", pady=(8, 0))

        s = self.section("Orientation")
        seg = tk.Frame(s, bg=LINE, padx=1, pady=1)
        seg.pack(anchor="w")
        self.rot = self.cfg["rotation"]
        self.rot_w = {}
        for r, label in ROTATIONS:
            l = tk.Label(seg, text=label, font=FONT, padx=10, pady=5, cursor="hand2")
            l.pack(side="left", padx=(0, 1))
            l.bind("<Button-1>", lambda e, r=r: self.set_rotation(r))
            self.rot_w[r] = l
        self.paint_rot()

        s = self.section("Shortcuts (work in any app)")
        self.key_w = {}
        for action, label in ACTIONS:
            row = tk.Frame(s, bg=PAPER)
            row.pack(fill="x", pady=1)
            tk.Label(row, text=label, bg=PAPER, fg=INK, font=FONT, width=18, anchor="w").pack(side="left")
            k = tk.Label(row, text="", bg="white", fg=INK, font=MONO, padx=6, pady=1,
                         highlightthickness=1, highlightbackground=LINE)
            k.pack(side="left")
            for text, cmd in (("Change", lambda a=action: self.start_record(a)), ("Clear", lambda a=action: self.set_key(a, ""))):
                b = tk.Label(row, text=text, bg=PAPER, fg=ROSE, font=FONT_S, cursor="hand2")
                b.pack(side="right", padx=(10, 0))
                b.bind("<Button-1>", lambda e, c=cmd: c())
            self.key_w[action] = k
        self.paint_keys()
        tk.Label(s, text="Change, then press the new keys together. The last key is swallowed so it isn't typed;\n"
                         "keys that start a shortcut (Ctrl+S in Ctrl+S+K) still reach the app you're in.",
                 bg=PAPER, fg=DIM, font=FONT_S, justify="left").pack(anchor="w", pady=(8, 0))

        s = self.section("ASCII art")
        row = tk.Frame(s, bg=PAPER)
        row.pack(fill="x")
        files = [os.path.basename(f) for f in agent.art_files()]
        self.art = tk.StringVar(value=files[0] if files else "")
        ttk.Combobox(row, textvariable=self.art, values=files, width=18, state="readonly").pack(side="left")
        self.button(row, "Show now", self.show_art, primary=True).pack(side="right")
        self.button(row, "Open folder", lambda: os.startfile(agent.ART_DIR)).pack(side="right", padx=6)

        s = self.section(last=True)
        self.autostart = tk.BooleanVar(value=os.path.exists(STARTUP_LNK))
        self.led = tk.BooleanVar(value=bool(self.cfg["led"]))
        self.lyrics = tk.BooleanVar(value=bool(self.cfg["lyrics"]))
        for text, var, cmd in (("Start with Windows", self.autostart, self.toggle_autostart),
                               ("LED on the board", self.led, self.toggle_led),
                               ("Lyrics / captions", self.lyrics, self.toggle_lyrics)):
            tk.Checkbutton(s, text=text, variable=var, command=cmd, bg=PAPER, fg=INK, font=FONT,
                           activebackground=PAPER, selectcolor="white").pack(side="left", padx=(0, 16))

    def paint_chips(self):
        for k, w in self.chip_w.items():
            w.config(text="◉" if k in self.on_panels else "○", fg=ROSE if k in self.on_panels else DIM)

    def paint_rot(self):
        for r, w in self.rot_w.items():
            w.config(bg=WASH if r == self.rot else "white", fg=ROSE if r == self.rot else INK,
                     font=FONT_B if r == self.rot else FONT)

    def paint_keys(self):
        for a, w in self.key_w.items():
            if a == self.recording_for:
                w.config(text="press keys...", fg=ROSE)
            else:
                c = self.keys.get(a, "")
                w.config(text=" + ".join(t.capitalize() if len(t) > 1 else t.upper() for t in c.split("+")) if c else "-",
                         fg=INK if c else DIM)

    # ------------------------------------------------ actions
    def do(self, action):
        if action == "rotate":
            self.set_rotation({1: 0, 0: 3, 3: 2, 2: 1}[self.rot])   # turn 90 degrees each press
        elif action == "pause":
            self.auto.set(not self.auto.get())
            self.toggle_auto()
        else:   # rotating: show it for 20 s, then carry on. Not rotating: it becomes the panel to stay on
            hold = 20 if self.auto.get() and action not in ("next", "prev", "auto") else 0
            agent.send_control([{"t": "show", "s": action, "hold": hold}])

    def toggle_auto(self):
        agent.save_config({"auto_rotate": self.auto.get()})
        agent.send_control([{"t": "cfg", "auto": int(self.auto.get())}])

    def toggle_panel(self, key):
        self.on_panels ^= {key}
        if not self.on_panels:
            self.on_panels = {"clock"}
        screens = [k for k, _ in PANELS if k in self.on_panels]
        agent.save_config({"screens": screens})
        agent.send_control([{"t": "cfg", "scr": ",".join(screens)}])
        self.paint_chips()

    def set_rotation(self, r):
        self.rot = r
        agent.save_config({"rotation": r})
        agent.send_control([{"t": "cfg", "rot": r}])
        self.paint_rot()

    def show_art(self):
        if self.art.get():
            with open(os.path.join(agent.ART_DIR, self.art.get()), encoding="utf-8") as f:
                agent.send_control(agent.art_messages(f.read()) + [{"t": "show", "s": "art", "hold": 30 if self.auto.get() else 0}])

    def start_record(self, action):
        self.recording_for = action
        self.hot.record()
        self.paint_keys()

    def set_key(self, action, combo):
        if combo:                                     # a combo belongs to one action
            for a, c in list(self.keys.items()):
                if a != action and parse_combo(c) == parse_combo(combo):
                    self.keys[a] = ""
        self.keys[action] = combo
        agent.save_config({"hotkeys": self.keys})
        self.hot.set_bindings(self.keys)
        self.paint_keys()

    def toggle_led(self):
        agent.save_config({"led": self.led.get()})
        agent.send_control([{"t": "cfg", "led": int(self.led.get())}])

    def toggle_lyrics(self):
        agent.save_config({"lyrics": self.lyrics.get()})
        agent.send_control([{"t": "set", "lyrics": self.lyrics.get()}])

    def toggle_autostart(self):
        if self.autostart.get():
            if agent.FROZEN:                          # installed: Desk Companion.exe --hidden
                target, args = sys.executable, "--hidden"
            else:                                     # from source: pythonw app.py --hidden
                target = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
                args = f'"{os.path.abspath(__file__)}" --hidden'
            ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
                  "$s.TargetPath=$env:TARGET;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:DIR;$s.Save()")
            subprocess.run(["powershell", "-NoProfile", "-Command", ps], creationflags=0x08000000,
                           env={**os.environ, "LNK": STARTUP_LNK, "TARGET": target, "ARGS": args,
                                "DIR": os.path.dirname(target)})
        elif os.path.exists(STARTUP_LNK):
            os.remove(STARTUP_LNK)
        self.autostart.set(os.path.exists(STARTUP_LNK))

    # ------------------------------------------------ tray + polling
    def tray(self):
        try:
            import pystray
            img = icon_image()
        except ImportError:
            return
        menu = pystray.Menu(
            pystray.MenuItem("Open", lambda: self.events.put(("show", None)), default=True),
            pystray.MenuItem("Next panel", lambda: self.events.put(("action", "next"))),
            pystray.MenuItem("Previous panel", lambda: self.events.put(("action", "prev"))),
            pystray.MenuItem("Stop / start rotating", lambda: self.events.put(("action", "pause"))),
            pystray.MenuItem("Quit", lambda: self.events.put(("quit", None))))
        self.icon = pystray.Icon("desk_companion", img, "Desk Companion", menu)
        self.icon.run_detached()

    def tick(self):
        while not self.events.empty():
            kind, val = self.events.get()
            if kind == "action":
                self.do(val)
            elif kind == "recorded":
                action, self.recording_for = self.recording_for, None
                if action and val:
                    self.set_key(action, val)
                self.paint_keys()
            elif kind == "show":
                self.root.deiconify()
                self.root.lift()
            elif kind == "quit":
                if getattr(self, "icon", None):
                    self.icon.stop()
                self.root.destroy()
                return
        link = self.state.get("link")
        if self.state.get("error") or (self.own_agent and not self.agent_thread.is_alive()):
            text, col = f"Agent stopped, restarting (details in {agent.DATA}\\agent.log)", ROSE
        elif not self.own_agent:
            text, col = "Another agent is running (controls still work)", DIM
        elif link:
            text, col = ("Connected over USB" if link.startswith("USB") else "Connected over WiFi"), ROSE
        else:
            text, col = "Looking for the board...", DIM
        self.status.config(text=text)
        self.port.config(text=(link or "").split(" ", 1)[-1] if link else "")
        self.dot.delete("all")
        self.dot.create_oval(1, 1, 9, 9, fill=col, outline=col)
        names = dict(PANELS)
        scr = self.state.get("screen")
        self.now.config(text=f"Now showing: {names.get(scr, scr)}" if scr else "Current panel shows over USB")
        m = self.state.get("media") or {}
        self.media.config(text=f"♪ {m.get('name')}: {m.get('ti')}" if m.get("on") else "")
        self.root.after(300, self.tick)


def main():
    one = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        one.bind(("127.0.0.1", APP_PORT))
    except OSError:                                   # already running: bring that window up instead
        one.sendto(b"show", ("127.0.0.1", APP_PORT))
        return
    agent.ensure_data()
    # No console when installed: everything printed, and any crash in any thread, goes to agent.log
    try:
        log = open(os.path.join(agent.DATA, "agent.log"), "w", encoding="utf-8", buffering=1)
    except OSError:
        log = open(os.path.join(os.environ.get("TEMP", agent.DATA), "DeskCompanion-agent.log"), "w",
                   encoding="utf-8", buffering=1)
    if agent.FROZEN or sys.stdout is None:
        sys.stdout = sys.stderr = log
    app = App()
    threading.Thread(target=app.listen_for_second_launch, args=(one,), daemon=True).start()
    app.root.mainloop()


if __name__ == "__main__":
    main()
