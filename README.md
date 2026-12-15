# Desk Companion

A little desktop companion running on the **Waveshare ESP32-C6-LCD-1.47** (172×320 screen). It rotates between a clock, weather, your calendar, and now your laptop: **Claude Code task progress**, **CPU / GPU / RAM load and temperatures**, **what's playing** (Spotify, YouTube, any player), **Ribbon reminders**, and **ASCII art** you pick. A small desktop app controls it, with global keyboard shortcuts to flip between panels. It lives in a 3D-printed pod that clips magnetically onto the side of a laptop lid or monitor, in landscape or portrait.

## Build stages

- [x] **Stage 1**: WiFi clock
- [x] **Stage 2**: Screen rotation + cat animations
- [x] **Stage 3**: Weather, shown through the cat
- [x] **Stage 4**: Calendar (Google iCal link)
- [x] **Stage 5**: Laptop link: Claude progress, system stats, Ribbon, ASCII art; landscape or portrait ← you are here
- [x] **Stage 6**: Printable pod + clip-on magnetic mounts
- [x] **Stage 7**: Media panel (Spotify / YouTube / any player) and the desktop app with global shortcuts

## How it fits together

```
 Laptop                                          ESP32-C6 pod
 ┌──────────────────────────────┐   USB-C (power + data)   ┌───────────────┐
 │ agent/desk_agent.py          │ ───────────────────────► │ Clock         │
 │  • Claude Code transcripts   │      or WiFi (UDP)       │ Weather       │
 │  • psutil, nvidia-smi, LHM   │ ───────────────────────► │ Calendar      │
 │  • Windows media sessions    │                          │ Claude        │
 │  • Ribbon's nudge.json       │                          │ System        │
 │  • art/*.txt                 │                          │ Media         │
 │ agent/app.py: tray app,      │                          │ Ribbon        │
 │   controls, global shortcuts │                          │ ASCII art     │
 └──────────────────────────────┘                          └───────────────┘
```

The agent sends one line of JSON per message; the board shows whatever is fresh and skips screens that have nothing to show (no PC = the original clock/weather/calendar rotation).

### Screens

| Screen | Shows |
|---|---|
| **Claude** | Task title, elapsed time (counts live), output / context / total tokens, plan progress bar (3/7) with the current step, and the tool running now. When a task finishes it jumps to this screen for 20 s and the RGB LED blinks. |
| **System** | CPU, GPU, RAM: load %, temperature, and a detail line (CPU name, VRAM used, RAM used). Temperatures at 85 °C+ turn rose gold. |
| **Media** | Whatever Windows shows in its media flyout: the app's icon (Spotify, YouTube, Netflix, Twitch; a play icon for other browsers, a note for other players), title, artist or channel, and a progress bar with elapsed / total time that moves smoothly. Shows while playing and for 5 minutes after you pause. Jumps here for 8 s when a new track starts. |
| **Ribbon** | Reminders that are due (the "notifications", rose dot, LED glows) then what's coming up, with times. Jumps here for 20 s when one comes due. |
| **ASCII art** | Any text file, auto-sized to the biggest monospace font that fits. |
| Clock / Weather / Calendar | As before. Weather is landscape-only (the scene is drawn for 320×172). The clock also works with no WiFi: it takes its time from the PC. |

Colours follow Ribbon: near-black, silver text, one rose-gold accent.

## 1. Flash the board

One-time Arduino IDE setup:

1. **File → Preferences** → "Additional boards manager URLs": `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
2. **Tools → Board → Boards Manager**: install "esp32 by Espressif Systems" 3.x.
3. **Tools → Manage Libraries**: install **GFX Library for Arduino**, **U8g2** (fonts) and **ArduinoJson** (7.x).

Then:

1. Copy `DeskCompanion/secrets.example.h` to `DeskCompanion/secrets.h` and fill in WiFi (leave it `""` for USB-only) and, optionally, your calendar link. `secrets.h` is git-ignored.
2. **Tools → Board → "ESP32C6 Dev Module"**
3. **Tools → USB CDC On Boot → Enabled** (that's how the laptop talks to it over the same cable)
4. **Tools → Partition Scheme → "Huge APP (3MB No OTA/1MB SPIFFS)"** (the sketch is now a bit over the default 1.2 MB)
5. Upload.

Command line equivalent (replace COM5 with your port):

```powershell
arduino-cli compile --upload -p COM5 -b "esp32:esp32:esp32c6:CDCOnBoot=cdc,PartitionScheme=huge_app" DeskCompanion
```

## 2. Run the desktop app

```powershell
cd agent
python -m pip install -r requirements.txt
```

**Install it as a normal program** (once, and again after you change the code):

```powershell
python -m pip install pyinstaller
python install.py
```

That builds `Desk Companion.exe`, installs it to `%LOCALAPPDATA%\Programs\Desk Companion`, and puts a **Desk Companion** shortcut on your Desktop and in the Start menu. Its settings, your art and `agent.log` (if something goes wrong) live in `%APPDATA%\DeskCompanion`. Opening it a second time just brings the window back.

From source instead: double-click `agent/Desk Companion.cmd` (or `pythonw app.py`).

The app runs the agent, sits in the tray (closing the window hides it; Quit is in the tray menu), and lets you:

- step to the **next / previous panel**, or click a panel's name to jump to it (it stays 20 s, then rotation carries on);
- pick which **panels rotate**, or **stop rotating** entirely (untick "Rotate through these panels"): the screen then stays on the panel you pick with Next / Prev, a shortcut or a click. Timed jumps (task finished, new song, reminder due) still happen and then go back to your panel;
- the **orientation** and the **LED**;
- **Lyrics / captions** on the Media panel. Music (Spotify and other music apps) gets time-synced lyrics from [LRCLIB](https://lrclib.net), a free lyrics database: only the song title, artist and length are sent. Videos get captions from Windows 11 **Live Captions** (Win+Ctrl+L; accept its first-run prompt once): while its window is open, its latest words show on the panel;
- send **ASCII art** from `agent/art/`;
- set **global shortcuts** (they work in any app): click **Change**, press the keys together, let go. Defaults: next panel **Ctrl+S+K**, previous **Ctrl+Alt+←**, stop / start rotating **Ctrl+Alt+↓**, Claude **Ctrl+Alt+C**, media **Ctrl+Alt+M**. Any combination works, including two ordinary keys plus modifiers. The last key of a shortcut is swallowed, so the K in Ctrl+S+K isn't typed, but the keys before it still reach the app you're in (Ctrl+S will still save). If that bothers you, pick a combo like Ctrl+Alt+→;
- turn on **Start with Windows** (adds a shortcut to your Startup folder; it starts hidden in the tray).

Shortcuts and settings are saved in `config.json` (in `%APPDATA%\DeskCompanion` for the installed app, `agent/` from source). Over USB the app also shows which panel the board is on.

The agent also runs on its own without the window: `python desk_agent.py`.

It finds the board on USB by itself (Espressif USB ID). With no cable it sends over WiFi to `deskcompanion.local` (the board announces that name; it also prints its IP on USB as `DESK hello ip=…`). To force one, copy `config.example.json` to `config.json` and set `"transport": "usb"` or `"wifi"` (and `"wifi_host": "192.168.x.x"` if `.local` names don't resolve on your network).

**Start it with Windows** (hidden, no console window), run from the `agent` folder:

```powershell
$s=(New-Object -ComObject WScript.Shell).CreateShortcut("$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup\DeskCompanion.lnk"); $s.TargetPath=(Get-Command pythonw).Source; $s.Arguments='"' + (Resolve-Path .\desk_agent.py) + '"'; $s.WorkingDirectory=(Get-Location).Path; $s.Save()
```

### Where the data comes from

- **Claude Code**: reads the newest transcript in `~/.claude/projects/*/*.jsonl` (the CLI and the desktop app both write there). Nothing to install, no hooks. Tokens are counted once per API response; "context" is the size of the last request, "total" is everything sent and received in this task. Plan progress comes from the task list (TodoWrite / the desktop app's plan). A task starts at your prompt and ends when Claude's turn ends. With several sessions open, it follows the one that wrote last.
- **GPU**: `nvidia-smi` (ships with the NVIDIA driver).
- **CPU / RAM load**: `psutil`.
- **CPU temperature** (and RAM temperature, if your sticks have a sensor: most laptop SODIMMs don't): Windows has no API for these, so install **[LibreHardwareMonitor](https://github.com/LibreHardwareMonitor/LibreHardwareMonitor)** (open source), run it as admin, tick **Options → Remote Web Server → Run** and **Options → Run on Windows Startup**. The agent reads `http://127.0.0.1:8085/data.json`. Without it, those show `--`.
- **Media**: Windows' media sessions (the same list as the volume flyout), through the `winrt` packages. Browsers don't say which site is playing, so YouTube / Netflix / Twitch are recognised from the tab title.
- **Ribbon**: reads (never writes) `%APPDATA%\com.nudge\nudge\nudge.json`, the file the Ribbon laptop app keeps in sync with your phone. Due = past its time, or "next time the laptop starts". Repeating reminders use their stored next time.

### Commands (while the agent runs)

```powershell
python desk_agent.py art cat.txt                    # show agent/art/cat.txt now
python desk_agent.py art C:\path\any.txt --hold 60  # pin it for 60 s
"hello" | python desk_agent.py art -                # from stdin
python desk_agent.py show sys --hold 0              # pin a screen (0 = until the next show)
python desk_agent.py show next                      # next / prev panel
python desk_agent.py show auto                      # back to rotating
python desk_agent.py rotate 0                       # 0/2 portrait, 1/3 landscape (saved on the board)
```

Drop your own `.txt` files into `agent/art/`. With `"art": "random"` the art screen picks a new one every 10 minutes. Art is up to 40 lines × 80 columns; characters outside Latin-1 become `?`.

`config.json` also picks which screens rotate (`"screens"`), turns the LED off (`"led": false`) and sets how long the "task done" / "reminder due" / "new track" jumps hold (`0` turns one off).

Test the agent's parsing without a board: `python agent/test_agent.py`.

## 3. Print the pod and a mount

**Sending it to someone with a printer:** give them the STLs and [`case/PRINTING.md`](case/PRINTING.md) (what to print, which way up, which material). Because the clip gaps are guesses, `case/out/sizes/` has each clip in four thicknesses (laptop 5.5–7.0 mm, monitor 7.0–8.5 mm): print all of them and keep the one that grips.

Files are in `case/out/` (STL to print, STEP to edit, PNG previews). Everything comes from `case/desk_pod.py`; change a number at the top and rerun:

```powershell
& "$env:LOCALAPPDATA\Programs\FreeCAD 1.1\bin\freecadcmd.exe" case\desk_pod.py
```

| Part | Print | Notes |
|---|---|---|
| `pod_shell` | front face down, no supports | 45° chamfered window |
| `pod_lid` | outer (magnet) face down | ribs press the board onto the bezel |
| `mount_clip_laptop` / `mount_clip_monitor` | on its side (the L-profile flat on the bed), **PETG** if you can: it has to spring | hooks over the side edge of the screen |
| `mount_stick_on` | flat | VHB tape, for anywhere else |
| `test_fit_gauge` | flat | print this first, see below |

0.2 mm layers, 3 walls, 20 % infill is plenty.

**Hardware:** 8× 6×2 mm neodymium disc magnets (4 in the pod, 4 per mount), 4× M2×10 self-tapping screws (the holes are 1.6 mm pilots), a drop of CA glue, optionally a thin felt or silicone strip inside the clip.

**Magnets:** glue all four in each part with the **same pole facing out**, and the opposite pole on the mount (check with a spare magnet before the glue sets). Then the pod snaps on at any 90° turn: landscape, portrait, or flipped. The square key stops it sliding. Turn the display to match with `python desk_agent.py rotate N`. Keep the pod away from the lid's bottom corners, where laptops often hide the lid-closed magnet sensor.

**Fit the clip to your screens:** the clip's gap comes from the display edge thickness `T`. Your Omen 16 lid and VA249HG edge haven't been measured, so the defaults (6.0 and 7.5 mm) are estimates. Slide the **test_fit_gauge** (slots 5.0 → 9.0 mm in 0.5 steps, the notched end is 5.0) onto each edge; the slot that grips snugly is `T`. Put it in `DISPLAYS` at the top of `desk_pod.py`, rerun, print. `front_reach` is how far the front lip reaches over the bezel: keep it under your bezel width. The clip sits on the side edge so it doesn't cover the screen; the pod sits beside the display with its face about 1 mm in front of the screen.

**Assembly:** board in face-down (USB-C into the slot at the bottom end, side buttons into their pockets), lid on, four screws. The pin holes on the sides reach BOOT and RESET with a paperclip; the slot at the top end lets the RGB LED glow through.

If the board's fit is off, `FIT` (clearance per side) and the "est." values at the top of the script are the knobs. The board outline, window and button position come from Waveshare's dimension drawing; the USB-C position and the depth behind the board were read off that drawing by eye.

## Protocol

The board accepts newline-terminated JSON on USB serial, or one JSON object per UDP datagram on port 47400. Message types (`claude`, `sys`, `media`, `rib`, `art`, `show`, `cfg`) are documented at the top of [`DeskCompanion/pc_link.h`](DeskCompanion/pc_link.h). Anything on your LAN can send to the UDP port; it can only change what's on the screen.

## Getting your Google Calendar link

1. Google Calendar → hover your calendar → **⋮ → Settings and sharing** → "Integrate calendar".
2. Copy the "Secret address in iCal format" (ends in `.ics`) into `CAL_ICS_URL` in `secrets.h`.

Keep that link private: anyone with it can read your calendar.

## If something's off

- Black screen: board is **ESP32C6 Dev Module**, esp32 core 3.x.
- "Sketch too big" on upload: set the **Huge APP** partition.
- Agent says nothing about USB: **USB CDC On Boot** must be **Enabled**, and close the Arduino Serial Monitor (only one program can hold the port).

## Project structure

```
Desk-Companion/
├── DeskCompanion/
│   ├── DeskCompanion.ino     # main sketch: clock, weather, calendar, rotation
│   ├── pc_link.h             # USB/WiFi link + Claude, System, Ribbon, art screens
│   └── secrets.example.h     # copy to secrets.h (git-ignored)
├── agent/
│   ├── app.py                # desktop app: tray, controls, global shortcuts
│   ├── install.py            # builds Desk Companion.exe, installs it, adds shortcuts
│   ├── Desk Companion.cmd    # double-click to start the app
│   ├── desk_agent.py         # laptop agent + art/show/rotate commands
│   ├── test_agent.py
│   ├── config.example.json
│   └── art/*.txt
└── case/
    ├── desk_pod.py           # parametric FreeCAD script
    └── out/                  # STL, STEP, preview PNGs
```
