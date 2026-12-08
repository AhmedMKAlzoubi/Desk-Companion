"""Desk Companion PC agent: pushes Claude Code progress, CPU/GPU/RAM stats,
Ribbon reminders and ASCII art to the ESP32 over USB or WiFi.

  python desk_agent.py                     run the agent (leave it running)
  python desk_agent.py art cat.txt [--hold 60]   show an ASCII-art file ("-" = stdin)
  python desk_agent.py show claude|sys|rib|art|clock|weather|calendar|auto [--hold 30]
  python desk_agent.py rotate 0|1|2|3      0/2 portrait, 1/3 landscape

The art/show/rotate commands talk to the running agent over 127.0.0.1.
Needs: pip install pyserial psutil
"""
import glob
import json
import os
import random
import re
import socket
import subprocess
import sys
import time
import unicodedata
import urllib.request
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
CONTROL_PORT = 47401  # local only: CLI -> running agent

DEFAULTS = {
    "transport": "auto",            # auto (USB if plugged in, else WiFi) | usb | wifi
    "wifi_host": "deskcompanion.local",
    "wifi_port": 47400,
    "rotation": 1,                  # 0/2 portrait, 1/3 landscape
    "screens": ["clock", "weather", "calendar", "claude", "sys", "rib", "art"],
    "led": True,
    "interval_s": 1.0,
    "claude_projects": "~/.claude/projects",
    "claude_active_hours": 2,       # hide the Claude screen after this long without activity
    "claude_show_on_done_s": 20,    # jump to the Claude screen when a task finishes (0 = off)
    "ribbon_file": "%APPDATA%/com.nudge/nudge/nudge.json",
    "ribbon_show_on_due_s": 20,     # jump to Ribbon when a reminder comes due (0 = off)
    "lhm_url": "http://127.0.0.1:8085/data.json",  # LibreHardwareMonitor web server (CPU/RAM temps)
    "art": "random",                # file name in art/, or "random" (changes every art_change_min)
    "art_change_min": 10,
}


def load_config():
    cfg = dict(DEFAULTS)
    path = os.path.join(HERE, "config.json")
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
    return sorted(glob.glob(os.path.join(HERE, "art", "*.txt")))


# ---------------------------------------------------------------- transport
class Link:
    def __init__(self, cfg):
        self.cfg, self.ser, self.udp_addr, self.kind = cfg, None, None, None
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
                if self.ser.in_waiting:
                    self.ser.read(self.ser.in_waiting)   # drain "DESK hello" lines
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


# ---------------------------------------------------------------- main loop
def run():
    cfg = load_config()
    link = Link(cfg)
    claude, stats = ClaudeWatcher(cfg), SysStats(cfg)
    ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctl.bind(("127.0.0.1", CONTROL_PORT))
    ctl.setblocking(False)
    cfg_msg = {"t": "cfg", "rot": cfg["rotation"], "scr": ",".join(cfg["screens"]), "led": int(cfg["led"])}
    last_cfg = last_art = 0
    art_msgs = []
    prev_state, prev_due = None, set()
    print("Desk Companion agent running. Ctrl+C to stop.")
    while True:
        now = time.time()
        if not link.kind:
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
            f = random.choice(files) if name == "random" else os.path.join(HERE, "art", name)
            if os.path.exists(f):
                with open(f, encoding="utf-8") as fh:
                    art_msgs = art_messages(fh.read())
            last_art = now
        if now - last_cfg < 1.5:            # art goes with cfg (after connect / reboot)
            out += art_msgs
        try:
            cm = claude.poll(now)
        except OSError:
            cm = None
        if cm:
            out.append(cm)
            if prev_state and prev_state != "done" and cm["st"] == "done" and cfg["claude_show_on_done_s"]:
                out.append({"t": "show", "s": "claude", "hold": cfg["claude_show_on_done_s"]})
            prev_state = cm["st"]
        out.append(stats.message(now))
        items = read_ribbon(cfg["ribbon_file"])
        if items is not None:
            rm, due_ids = ribbon_message(items, now)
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
            out += msgs
            arts = [m for m in msgs if m.get("t") == "art"]
            if arts:
                art_msgs, last_art = arts, now   # CLI art stays until art_change_min passes
            for m in msgs:
                if m.get("t") == "cfg" and "rot" in m:
                    cfg_msg["rot"] = m["rot"]    # so the periodic cfg doesn't undo it
        for m in out:
            if not link.send(m):
                print("Link lost, reconnecting...")
                break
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
            path = arg if os.path.exists(arg) else os.path.join(HERE, "art", arg)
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
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto("\n".join(json.dumps(m) for m in msgs).encode("utf-8"), ("127.0.0.1", CONTROL_PORT))
    print("Sent. (The agent must be running.)")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli(sys.argv[1:])
    else:
        try:
            run()
        except KeyboardInterrupt:
            pass
