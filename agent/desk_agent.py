"""Desk Companion PC agent: pushes Claude Code progress, CPU/GPU/RAM stats,
Ribbon reminders and ASCII art to the ESP32 over USB or WiFi.

  python desk_agent.py                     run the agent (leave it running)
  python desk_agent.py art cat.txt [--hold 60]   show an ASCII-art file ("-" = stdin)
  python desk_agent.py show claude|sys|media|rib|art|clock|weather|calendar [--hold 30]
  python desk_agent.py show next|prev|auto   (next/prev panel; auto = back to rotating)
  python desk_agent.py rotate 0|1|2|3      0/2 portrait, 1/3 landscape

The art/show/rotate commands talk to the running agent over 127.0.0.1.
Needs: pip install -r requirements.txt
"""
import glob
import json
import os
import random
import re
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)          # running as the installed Desk Companion.exe
# Settings + art: next to the scripts when run from source, in %APPDATA% when installed
DATA = os.path.join(os.environ.get("APPDATA", HERE), "DeskCompanion") if FROZEN else HERE
ART_DIR = os.path.join(DATA, "art")
CONTROL_PORT = 47401  # local only: CLI -> running agent


def ensure_data():
    """First run of the installed app: create the data folder and copy in the sample art."""
    if os.path.isdir(ART_DIR):
        return
    import shutil
    os.makedirs(DATA, exist_ok=True)
    shutil.copytree(os.path.join(getattr(sys, "_MEIPASS", HERE), "art"), ART_DIR)

DEFAULTS = {
    "transport": "auto",            # auto (USB if plugged in, else WiFi) | usb | wifi
    "wifi_host": "deskcompanion.local",
    "wifi_port": 47400,
    "rotation": 1,                  # 0/2 portrait, 1/3 landscape
    "screens": ["clock", "weather", "calendar", "claude", "sys", "media", "rib", "art"],
    "led": True,
    "auto_rotate": True,            # false = stay on one panel (next/prev or a shortcut changes it)
    "interval_s": 1.0,
    "claude_projects": "~/.claude/projects",
    "claude_active_hours": 2,       # hide the Claude screen after this long without activity
    "claude_show_on_done_s": 20,    # jump to the Claude screen when a task finishes (0 = off)
    "ribbon_file": "%APPDATA%/com.nudge/nudge/nudge.json",
    "ribbon_show_on_due_s": 20,     # jump to Ribbon when a reminder comes due (0 = off)
    "lhm_url": "http://127.0.0.1:8085/data.json",  # LibreHardwareMonitor web server (CPU/RAM temps)
    "art": "random",                # file name in art/, or "random" (changes every art_change_min)
    "art_change_min": 10,
    "media_show_on_change_s": 8,    # jump to Media for a few seconds when a new track starts (0 = off)
    "media_paused_hide_min": 5,     # drop the Media panel after this long paused
    "lyrics": True,                 # synced lyrics (lrclib.net) for music, Windows Live Captions for the rest
}


def load_config():
    cfg = dict(DEFAULTS)
    path = os.path.join(DATA, "config.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


# ---------------------------------------------------------------- text
_ASCII_MAP = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-",
              "—": "-", "…": "...", "•": "*", "→": "->", " ": " "}


def clean(s, limit=120):
    """The device fonts cover Latin-1 only: map what we can, '?' the rest."""
    s = "".join(_ASCII_MAP.get(c, c) for c in str(s or ""))
    out = []
    for c in s:
        if ord(c) < 256:
            out.append(c if c.isprintable() else " ")
        else:
            base = unicodedata.normalize("NFKD", c).encode("latin-1", "ignore").decode("latin-1")
            out.append(base or "?")
    return re.sub(r"\s+", " ", "".join(out)).strip()[:limit]


# ---------------------------------------------------------------- Claude Code
class ClaudeTranscript:
    """Reads one Claude Code transcript (.jsonl) incrementally."""

    def __init__(self, path):
        self.path, self.pos = path, 0
        self.title = ""
        self.custom_title = ""
        self.start = self.last = None
        self.reset_task()

    def reset_task(self):
        self.seen_ids = set()
        self.out = self.tot = self.ctx = 0
        self.plan = []          # [[content, status], ...]
        self.state = "working"
        self.tool = ""

    def poll(self):
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            data = f.read()
        end = data.rfind(b"\n") + 1          # only whole lines; the rest waits
        self.pos += end
        for raw in data[:end].splitlines():
            try:
                self.feed(json.loads(raw))
            except (ValueError, AttributeError, TypeError):
                pass

    @staticmethod
    def _ts(d):
        t = d.get("timestamp")
        return datetime.fromisoformat(t.replace("Z", "+00:00")).timestamp() if t else None

    def feed(self, d):
        t = d.get("type")
        if t == "custom-title":
            self.custom_title = d.get("customTitle", "")
            return
        msg = d.get("message") or {}
        content = msg.get("content")
        ts = self._ts(d)
        if t == "user" and not d.get("isMeta") and not d.get("isSidechain"):
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
            if any(b.get("type") == "tool_result" for b in blocks):
                self.state, self.tool = "working", ""
            else:
                texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
                prompt = next((x for x in texts if x.strip() and not x.lstrip().startswith("<")), "")
                if prompt:
                    self.reset_task()
                    self.title = prompt.strip().splitlines()[0]
                    self.start = self.last = ts
        elif t == "assistant" and not d.get("isSidechain"):
            self.last = ts or self.last
            mid = msg.get("id")
            u = msg.get("usage") or {}
            if mid and mid not in self.seen_ids and u:
                self.seen_ids.add(mid)
                ctx = (u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0)
                       + u.get("cache_creation_input_tokens", 0))
                self.ctx = ctx
                self.out += u.get("output_tokens", 0)
                self.tot += ctx + u.get("output_tokens", 0)
            tools = [b for b in content or [] if isinstance(b, dict) and b.get("type") == "tool_use"]
            for b in tools:
                self.on_tool(b.get("name", ""), b.get("input") or {})
            if tools:
                self.state = "tool"
            elif msg.get("stop_reason") == "end_turn":
                self.state, self.tool = "done", ""

    def on_tool(self, name, inp):
        short = name.split("__")[-1]
        detail = inp.get("description") or os.path.basename(str(inp.get("file_path", ""))) or inp.get("pattern", "")
        self.tool = clean(f"{short}: {detail}" if detail else short, 60)
        if short == "TodoWrite":
            self.plan = [[x.get("content", ""), x.get("status", "pending")] for x in inp.get("todos", [])]
        elif short == "update_plan":
            if "items" in inp:
                self.plan = [[x.get("content", ""), x.get("status", "pending")] for x in inp["items"]]
            for i in inp.get("done", []):
                if 0 < i <= len(self.plan):
                    self.plan[i - 1][1] = "completed"
            if inp.get("start") and 0 < inp["start"] <= len(self.plan):
                self.plan[inp["start"] - 1][1] = "in_progress"
            if inp.get("advance"):
                for p in self.plan:
                    if p[1] == "in_progress":
                        p[1] = "completed"
                nxt = next((p for p in self.plan if p[1] == "pending"), None)
                if nxt:
                    nxt[1] = "in_progress"
        elif short == "wrap_up":
            for p in self.plan:
                p[1] = "completed"

    def message(self, now, active_hours):
        done = sum(p[1] == "completed" for p in self.plan)
        cur = next((p[0] for p in self.plan if p[1] == "in_progress"), "")
        if not cur and self.plan:
            cur = "All steps done" if done == len(self.plan) else self.plan[done][0]
        end = self.last if self.state == "done" else now
        el = int(end - self.start) if self.start and end else 0
        active = bool(self.start) and now - (self.last or 0) < active_hours * 3600
        return {"t": "claude", "on": int(active), "st": self.state,
                "title": clean(self.custom_title or self.title, 90), "step": clean(cur, 90),
                "tool": self.tool if self.state != "done" else "", "el": max(el, 0),
                "ctx": self.ctx, "out": self.out, "tot": self.tot,
                "pd": done, "pt": len(self.plan)}


class ClaudeWatcher:
    def __init__(self, cfg):
        self.root = os.path.expanduser(cfg["claude_projects"])
        self.hours = cfg["claude_active_hours"]
        self.tr = None

    def poll(self, now):
        files = glob.glob(os.path.join(self.root, "*", "*.jsonl"))
        if not files:
            return None
        newest = max(files, key=os.path.getmtime)
        if not self.tr or self.tr.path != newest:
            self.tr = ClaudeTranscript(newest)
        self.tr.poll()
        return self.tr.message(now, self.hours)


# ---------------------------------------------------------------- system stats
class SysStats:
    def __init__(self, cfg):
        import psutil
        self.psutil = psutil
        psutil.cpu_percent(None)
        self.lhm_url = cfg["lhm_url"]
        self.cpu_name = clean(self._cpu_name(), 24)
        self.gpu = {}
        self.gpu_at = self.lhm_at = 0
        self.lhm = {}

    @staticmethod
    def _cpu_name():
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            name = winreg.QueryValueEx(k, "ProcessorNameString")[0]
            return re.sub(r"(AMD |Intel\(R\) Core\(TM\) |\(R\)|\(TM\)| w/.*| with .*|\s+\d+-Core.*)", "", name).strip()
        except OSError:
            return ""

    def _nvidia(self):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=utilization.gpu,temperature.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=3,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            u, t, mu, mt = [float(x) for x in out.splitlines()[0].split(",")]
            return {"util": u, "temp": t, "sub": f"VRAM {mu / 1024:.1f}/{mt / 1024:.0f} GB"}
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            return {}

    def _lhm(self):
        """CPU (and RAM, if the sticks report it) temperatures from LibreHardwareMonitor."""
        try:
            with urllib.request.urlopen(self.lhm_url, timeout=1) as r:
                tree = json.load(r)
        except (OSError, ValueError):
            return {}
        temps = []

        def walk(n):
            sid = n.get("SensorId", "")
            if "/temperature/" in sid:
                m = re.search(r"-?\d+(?:[.,]\d+)?", n.get("Value", ""))
                if m:
                    temps.append((sid, n.get("Text", ""), float(m.group().replace(",", "."))))
            for c in n.get("Children", []):
                walk(c)
        walk(tree)
        cpu = [t for t in temps if t[0].startswith(("/amdcpu", "/intelcpu"))]
        pick = next((t for t in cpu if re.search(r"Tctl|Tdie|Package", t[1])), cpu[0] if cpu else None)
        ram = [t[2] for t in temps if t[0].startswith(("/memory", "/ram"))]
        return {"cpuT": pick[2] if pick else -1, "ramT": max(ram) if ram else -1}

    def message(self, now):
        ps = self.psutil
        if now - self.gpu_at > 2:
            self.gpu, self.gpu_at = self._nvidia(), now
        if now - self.lhm_at > 2:
            self.lhm, self.lhm_at = self._lhm(), now
        vm = ps.virtual_memory()
        return {"t": "sys", "ep": int(time.time()),
                "cpu": ps.cpu_percent(None), "cpuT": self.lhm.get("cpuT", -1), "cpuS": self.cpu_name,
                "gpu": self.gpu.get("util", -1), "gpuT": self.gpu.get("temp", -1),
                "gpuS": self.gpu.get("sub", "No NVIDIA GPU"),
                "ram": vm.percent, "ramT": self.lhm.get("ramT", -1),
                "ramS": f"{vm.used / 2**30:.1f}/{vm.total / 2**30:.0f} GB"}


# ---------------------------------------------------------------- media (Windows media flyout)
BROWSERS = ("chrome", "msedge", "firefox", "opera", "brave", "comet", "vivaldi", "arc", "zen", "thorium")
SITES = (("YouTube", "youtube"), ("Netflix", "netflix"), ("Twitch", "twitch"))
APP_NAMES = {"zunemusic": "Media Player", "applemusic": "Apple Music", "vlc": "VLC", "msedge": "Edge"}


def window_titles():
    import ctypes
    from ctypes import wintypes as w
    u, titles = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def cb(h, _):
        n = u.GetWindowTextLengthW(h)
        if n and u.IsWindowVisible(h):
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            titles.append(b.value)
        return True
    u.EnumWindows(cb, 0)
    return titles


def media_kind(aumid, title, titles):
    """(icon kind, display name) for a media session's app id, e.g. 'Spotify.exe', 'Chrome'."""
    a = aumid.lower()
    base = re.split(r"[.!_]", aumid.split("\\")[-1])[0] if "zunemusic" not in a else "zunemusic"
    if "spotify" in a:
        return "spotify", "Spotify"
    if any(b in a for b in BROWSERS):
        key = title[:30]
        for t in titles:                     # browsers don't say which site: look at the tab title
            if key and key in t:
                for site, kind in SITES:
                    if site in t:
                        return kind, site
        return "browser", APP_NAMES.get(base.lower(), base.capitalize())
    return "other", APP_NAMES.get(base.lower(), base)


class MediaWatcher:
    def __init__(self, cfg):
        self.cfg, self.hide_after = cfg, cfg["media_paused_hide_min"] * 60
        self.lyrics, self.captions = Lyrics(), LiveCaptions()
        self.mgr, self.paused_since, self.key = None, None, None
        try:
            import asyncio
            from winrt.windows.media.control import \
                GlobalSystemMediaTransportControlsSessionManager as Manager
            self.loop, self.Manager = asyncio.new_event_loop(), Manager
        except ImportError:                  # pip install -r requirements.txt
            self.loop = None

    async def _read(self):
        if not self.mgr:
            self.mgr = await self.Manager.request_async()
        sessions = list(self.mgr.get_sessions())
        cur = self.mgr.get_current_session()
        playing = [x for x in sessions if x.get_playback_info().playback_status == 4]
        s = (cur if cur in playing else playing[0]) if playing else cur
        if not s:
            return None
        props = await s.try_get_media_properties_async()
        return s, props, s.get_timeline_properties(), s.get_playback_info().playback_status == 4

    def message(self, now):
        if not self.loop:
            return {"t": "media", "on": 0}
        try:
            got = self.loop.run_until_complete(self._read())
        except Exception:                    # media service restarted etc.: try again next tick
            self.mgr = None
            return {"t": "media", "on": 0}
        if not got:
            return {"t": "media", "on": 0}
        s, props, tl, playing = got
        dur = max((tl.end_time - tl.start_time).total_seconds(), 0)
        pos = tl.position.total_seconds()
        if playing and tl.last_updated_time.year > 2000:   # apps update the position now and then
            pos += max(0.0, now - tl.last_updated_time.timestamp())
        pos = min(pos, dur) if dur else pos
        key = (s.source_app_user_model_id, props.title)
        if playing or key != self.key:
            self.paused_since = None if playing else now
        self.key = key
        kind, name = media_kind(s.source_app_user_model_id, props.title or "", window_titles())
        on = playing or (self.paused_since is not None and now - self.paused_since < self.hide_after)
        msg = {"t": "media", "on": int(bool(on and props.title)), "app": kind, "name": clean(name, 20),
               "ti": clean(props.title, 90), "ar": clean(props.artist or props.album_title, 60),
               "pos": round(pos, 1), "dur": round(dur, 1), "play": int(playing)}
        if self.cfg["lyrics"] and msg["on"]:
            # music apps: synced lyrics. Videos in the browser (and anything else): Live Captions, if open
            lines = (self.lyrics.lines(props.title, props.artist, dur)
                     if kind in ("spotify", "other") and props.artist and dur else None)
            if lines:
                cur, nxt, wait = lyric_at(lines, pos + 0.3)
                msg.update(ly=[clean(cur, 120), clean(nxt, 120)], lyn=round(wait, 2))
            else:
                cap = self.captions.text()
                if cap:
                    msg.update(ly=[clean(tail(cap, 110), 120)], lyc=1)
        return msg


# ---------------------------------------------------------------- lyrics + captions
def parse_lrc(text):
    """'[01:02.50] words' lines -> sorted [(62.5, 'words'), ...]"""
    out = []
    for line in (text or "").splitlines():
        tags = re.findall(r"\[(\d+):(\d+(?:\.\d+)?)\]", line)
        words = re.sub(r"\[[^\]]*\]", "", line).strip()
        out += [(int(m) * 60 + float(sec), words) for m, sec in tags]
    return sorted(out)


def lyric_at(lines, pos):
    """(current line, next line, seconds until the next line) at `pos` seconds into the song."""
    i = -1
    for k, (t, _) in enumerate(lines):
        if t <= pos:
            i = k
    cur = lines[i][1] if i >= 0 else ""
    if i + 1 < len(lines):
        return cur, lines[i + 1][1], lines[i + 1][0] - pos
    return cur, "", -1


class Lyrics:
    """Synced lyrics from LRCLIB (free, no account). Only the song title, artist and length are sent."""
    API = "https://lrclib.net/api/"

    def __init__(self):
        self.cache, self.busy = {}, set()

    def _get(self, path, params):
        req = urllib.request.Request(self.API + path + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": "DeskCompanion/1.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.load(r)

    def _fetch(self, key, ti, ar, dur):
        found = []
        try:
            try:
                hit = self._get("get", {"track_name": ti, "artist_name": ar, "duration": round(dur)})
            except urllib.error.HTTPError:          # 404: no exact match, look for a close one
                hits = self._get("search", {"track_name": ti, "artist_name": ar})
                hit = next((h for h in hits if h.get("syncedLyrics") and
                            (not dur or abs((h.get("duration") or 0) - dur) <= 5)), {})
            found = parse_lrc(hit.get("syncedLyrics"))
        except (OSError, ValueError):
            self.busy.discard(key)                  # network trouble: try again later
            return
        self.cache[key] = found                     # [] = none for this song, don't ask again
        self.busy.discard(key)

    def lines(self, ti, ar, dur):
        key = (ti, ar)
        if key not in self.cache and key not in self.busy:
            self.busy.add(key)
            threading.Thread(target=self._fetch, args=(key, ti, ar, dur), daemon=True).start()
        return self.cache.get(key)


class LiveCaptions:
    """Text from Windows 11 Live Captions (Win+Ctrl+L), read through UI Automation."""

    def __init__(self):
        self.uia = self.el = self.hwnd = None

    def text(self):
        import ctypes
        hwnd = ctypes.windll.user32.FindWindowW("LiveCaptionsDesktopWindow", None)
        if not hwnd:
            self.el = None
            return ""
        try:
            if self.uia is None:
                import comtypes
                import comtypes.client
                comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
                comtypes.client.GetModule("UIAutomationCore.dll")
                from comtypes.gen import UIAutomationClient as U
                self.U, self.uia = U, comtypes.client.CreateObject(U.CUIAutomation, interface=U.IUIAutomation)
            if self.el is None or hwnd != self.hwnd:
                cond = self.uia.CreatePropertyCondition(self.U.UIA_AutomationIdPropertyId, "CaptionsTextBlock")
                self.el = self.uia.ElementFromHandle(hwnd).FindFirst(self.U.TreeScope_Descendants, cond)
                self.hwnd = hwnd
            return (self.el.CurrentName or "") if self.el else ""
        except (ImportError, OSError):
            self.el = None
            return ""


def tail(text, n):
    """The last ~n characters of running captions, starting at a word."""
    text = " ".join(text.split())
    if len(text) <= n:
        return text
    cut = text[-n:]
    return cut[cut.find(" ") + 1:] if " " in cut else cut


# ---------------------------------------------------------------- Ribbon
def when_label(ts, now):
    d, n = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    days = (d.date() - n.date()).days
    if days == 0:
        return d.strftime("%H:%M")
    if days == 1:
        return "Tmrw " + d.strftime("%H:%M")
    if 1 < days < 7:
        return d.strftime("%a %H:%M")
    return d.strftime("%d %b")


def ribbon_message(items, now, limit=6):
    """items: Ribbon's nudge.json "items". Read-only: never touches settings (pairing key)."""
    due, up = [], []
    for it in items:
        if it.get("deleted") or it.get("done"):
            continue
        text = clean(it.get("text") or it.get("link") or "(no text)", 80)
        at = it.get("dueAt")
        if at is None and not it.get("rule"):
            due.append((0, "start", text, it["id"]))     # "next time the laptop starts"
        elif at is not None:
            # ponytail: repeats use their stored next time (dueAt); Ribbon's own schedule
            # maths (schedule.dart) would be needed for exact missed-occurrence handling.
            s = at / 1000
            (due if s <= now else up).append((s, "now" if s <= now else when_label(s, now), text, it["id"]))
    due.sort()
    up.sort()
    return ({"t": "rib", "due": [{"w": w, "x": x} for _, w, x, _ in due[:limit]],
             "up": [{"w": w, "x": x} for _, w, x, _ in up[:limit - min(len(due), limit - 2)]]},
            {i for *_, i in due})


def read_ribbon(path):
    try:
        with open(os.path.expandvars(path), encoding="utf-8") as f:
            return json.load(f).get("items", [])
    except (OSError, ValueError):
        return None


# ---------------------------------------------------------------- art
def art_line(line):
    """Like clean(), but keeps every space (spacing is the art)."""
    s = "".join(_ASCII_MAP.get(c, c) for c in line.expandtabs(4).rstrip())
    return "".join(c if 32 <= ord(c) < 256 else "?" for c in s)[:80]


def art_messages(text, chunk=8):
    lines = [art_line(l) for l in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    while lines and not lines[0]:
        lines.pop(0)
    lines = lines[:40]
    return [{"t": "art", "o": o, "n": len(lines), "l": lines[o:o + chunk]}
            for o in range(0, max(len(lines), 1), chunk)]


def art_files():
    return sorted(glob.glob(os.path.join(ART_DIR, "*.txt")))


# ---------------------------------------------------------------- transport
class Link:
    def __init__(self, cfg):
        self.cfg, self.ser, self.udp_addr, self.kind = cfg, None, None, None
        self.screen, self.rx = "", b""          # panel the board says it's showing (USB only)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    @staticmethod
    def find_port():
        from serial.tools import list_ports
        for p in list_ports.comports():
            if p.vid == 0x303A:          # Espressif native USB
                return p.device
        return None

    def connect(self):
        mode = self.cfg["transport"]
        if mode in ("auto", "usb"):
            port = self.find_port()
            if port:
                import serial
                s = serial.Serial()
                s.port, s.baudrate, s.write_timeout = port, 115200, 1
                s.dtr = s.rts = False        # don't reset the board when opening
                s.open()
                self.ser, self.kind = s, f"USB {port}"
                return True
        if mode in ("auto", "wifi"):
            try:
                ip = socket.gethostbyname(self.cfg["wifi_host"])
                self.udp_addr, self.kind = (ip, self.cfg["wifi_port"]), f"WiFi {ip}"
                return True
            except OSError:
                pass
        return False

    def send(self, msg):
        line = json.dumps(msg, separators=(",", ":"), ensure_ascii=False)
        try:
            if self.ser:
                self.ser.write((line + "\n").encode("utf-8"))
                if self.ser.in_waiting:              # "DESK hello ..." / "DESK scr=media" lines
                    self.rx += self.ser.read(self.ser.in_waiting)
                    *lines, self.rx = self.rx.split(b"\n")
                    for l in lines:
                        m = re.search(rb"scr=(\w+)", l)
                        if m:
                            self.screen = m.group(1).decode()
            elif self.udp_addr:
                self.sock.sendto(line.encode("utf-8"), self.udp_addr)
            else:
                return False
            return True
        except Exception:                 # unplugged / network gone: reconnect next tick
            self.close()
            return False

    def close(self):
        if self.ser:
            try:
                self.ser.close()
            except Exception:
                pass
        self.ser = self.udp_addr = self.kind = None
        self.screen = ""


# ---------------------------------------------------------------- main loop
def safe(fn, *args):
    """One broken data source (odd file, driver hiccup) mustn't stop the others."""
    try:
        return fn(*args)
    except Exception as e:
        print(f"{getattr(fn, '__qualname__', fn)} failed: {e!r}")
        return None


def run(state=None):
    """Main loop. `state` (a dict) gets link / screen updates, for the desktop app."""
    state = state if state is not None else {}
    cfg = load_config()
    link = Link(cfg)
    claude, stats, media = ClaudeWatcher(cfg), SysStats(cfg), MediaWatcher(cfg)
    ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctl.bind(("127.0.0.1", CONTROL_PORT))
    ctl.setblocking(False)
    cfg_msg = {"t": "cfg", "rot": cfg["rotation"], "scr": ",".join(cfg["screens"]), "led": int(cfg["led"]),
               "auto": int(cfg["auto_rotate"])}
    last_cfg = last_art = 0
    art_msgs = []
    prev_state, prev_due, prev_track = None, set(), None
    print("Desk Companion agent running. Ctrl+C to stop.")
    while True:
        now = time.time()
        if not link.kind:
            state.update(link=None, screen="")
            if link.connect():
                print("Connected:", link.kind)
                last_cfg = last_art = 0
            else:
                time.sleep(3)
                continue
        out = []
        if now - last_cfg > 10:             # re-send now and then: the board may have rebooted
            out.append(cfg_msg)
            last_cfg = now
        files = art_files()
        if files and now - last_art > cfg["art_change_min"] * 60:
            name = cfg["art"]
            f = random.choice(files) if name == "random" else os.path.join(ART_DIR, name)
            if os.path.exists(f):
                with open(f, encoding="utf-8") as fh:
                    art_msgs = art_messages(fh.read())
            last_art = now
        if now - last_cfg < 1.5:            # art goes with cfg (after connect / reboot)
            out += art_msgs
        cm = safe(claude.poll, now)
        if cm:
            out.append(cm)
            if prev_state and prev_state != "done" and cm["st"] == "done" and cfg["claude_show_on_done_s"]:
                out.append({"t": "show", "s": "claude", "hold": cfg["claude_show_on_done_s"]})
            prev_state = cm["st"]
        sm = safe(stats.message, now)
        if sm:
            out.append(sm)
        mm = safe(media.message, now) or {"t": "media", "on": 0}
        out.append(mm)
        track = (mm.get("ti"), mm.get("ar")) if mm["on"] and mm.get("play") else None
        if track and track != prev_track and cfg["media_show_on_change_s"]:
            out.append({"t": "show", "s": "media", "hold": cfg["media_show_on_change_s"]})
        prev_track = track or prev_track
        items = read_ribbon(cfg["ribbon_file"])
        if items is not None:
            rm, due_ids = safe(ribbon_message, items, now) or ({"t": "rib", "due": [], "up": []}, set())
            out.append(rm)
            if due_ids - prev_due and cfg["ribbon_show_on_due_s"]:
                out.append({"t": "show", "s": "rib", "hold": cfg["ribbon_show_on_due_s"]})
            prev_due = due_ids
        while True:                          # commands from the CLI (art/show/rotate)
            try:
                data, _ = ctl.recvfrom(65536)
            except (BlockingIOError, ConnectionResetError):
                break
            try:
                msgs = [json.loads(l) for l in data.decode("utf-8").splitlines()]
            except ValueError:
                continue
            out += [m for m in msgs if m.get("t") != "set"]
            arts = [m for m in msgs if m.get("t") == "art"]
            if arts:
                art_msgs, last_art = arts, now   # CLI art stays until art_change_min passes
            for m in msgs:
                if m.get("t") == "set":              # agent settings from the app (not for the board)
                    cfg.update({k: v for k, v in m.items() if k != "t"})
                if m.get("t") == "cfg":
                    cfg_msg.update({k: v for k, v in m.items() if k != "t"})  # periodic cfg keeps it
        for m in out:
            if not link.send(m):
                print("Link lost, reconnecting...")
                break
        state.update(link=link.kind, screen=link.screen, media=mm)
        time.sleep(cfg["interval_s"])


def cli(argv):
    hold = 0
    if "--hold" in argv:
        i = argv.index("--hold")
        hold = int(argv[i + 1])
        del argv[i:i + 2]
    cmd, arg = argv[0], (argv[1] if len(argv) > 1 else "")
    if cmd == "art":
        if arg == "-":
            text = sys.stdin.read()
        else:
            path = arg if os.path.exists(arg) else os.path.join(ART_DIR, arg)
            with open(path, encoding="utf-8") as f:
                text = f.read()
        msgs = art_messages(text) + [{"t": "show", "s": "art", "hold": hold}]
    elif cmd == "show":
        msgs = [{"t": "show", "s": arg, "hold": hold}]
    elif cmd == "rotate":
        msgs = [{"t": "cfg", "rot": int(arg)}]
    else:
        print(__doc__)
        return
    send_control(msgs)
    print("Sent. (The agent must be running.)")


def send_control(msgs):
    """Hand messages to the running agent (it owns the USB port), which relays them to the board."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto("\n".join(json.dumps(m) for m in msgs).encode("utf-8"), ("127.0.0.1", CONTROL_PORT))
    s.close()


def save_config(changes):
    """Merge `changes` into config.json (only keys that differ from the defaults are kept)."""
    path = os.path.join(DATA, "config.json")
    cur = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            cur = json.load(f)
    cur.update(changes)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cur, f, indent=2)
    os.replace(tmp, path)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli(sys.argv[1:])
    else:
        try:
            run()
        except KeyboardInterrupt:
            pass
