# Desk Companion

A little desktop companion running on the **Waveshare ESP32-C6-LCD-1.47**. It rotates between silly animations, a clock, weather, and your calendar. Everything runs over **WiFi** (no Bluetooth, no phone needed nearby).

## Build stages

- [x] **Stage 1** — WiFi clock
- [x] **Stage 2** — Screen rotation + cat animations (happy cat face, cat running through terrain)
- [x] **Stage 3** — Weather, shown through the cat (cat reacts to real weather)
- [x] **Stage 4** — Calendar (next events from a Google iCal link) ← you are here

## How it works now

**At startup** a white cat runs through scrolling terrain (grass/desert/snow) as a **loading screen** while the device connects to WiFi and loads the first data.

Then it cycles automatically through three screens: **Clock → Weather → Calendar → back to Clock.**

The **Weather** screen fetches the real current weather (Open-Meteo, free, no API key) and the cat reacts: sun, clouds, rain (umbrella), storm (lightning), snow, or fog — plus **temperature, wind, humidity**. A **sun or moon** moves across the sky by time of day, and at night the **moon shows its real phase**.

The **Calendar** screen shows your next few upcoming events from a Google Calendar iCal link (see setup below). The cat-running animation now only appears as the boot loading screen, not in the main rotation.

> Note: this version reliably shows one-off events. Fully expanding recurring events (e.g. "every Monday") is not yet supported.

Tweak near the top of the sketch:

- `CLOCK_MS` / `ANIM_MS` / `CAL_MS` — how long each screen shows
- `TERRAIN_MS` — how fast terrain changes while the cat runs
- `WX_LAT` / `WX_LON` / `WX_PLACE` — your location for weather (default Ajman)

Drawing uses an off-screen framebuffer (Canvas) so the animation is smooth.

## One-time setup in the Arduino IDE

### 1. Add the ESP32 boards

- Open **File → Preferences**.
- In "Additional boards manager URLs" paste: `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
- Open **Tools → Board → Boards Manager**, search **esp32**, and install "esp32 by Espressif Systems" (version 3.0.0 or newer — the C6 needs 3.x).

### 2. Install the screen library

- Open **Tools → Manage Libraries**.
- Search **GFX Library for Arduino** (by Moononournation) and install it.

### 3. Pick the board

- **Tools → Board → ESP32 Arduino → "ESP32C6 Dev Module"**.
- Plug the board into USB-C and choose its port under **Tools → Port**.

## Before uploading

Open `DeskCompanion/DeskCompanion.ino` and edit the lines near the top:

1. `WIFI_SSID` / `WIFI_PASS` → your home WiFi name and password.
2. `TIMEZONE` → already set for Ajman (GST-4).
3. `CAL_ICS_URL` → your Google Calendar secret link (see below). Optional — leave it as-is and the calendar screen just says "Set CAL_ICS_URL".

Then press **Upload** (the → arrow). The screen should show a splash, connect to WiFi, then start the rotation.

## Getting your Google Calendar link

1. On a computer, open **Google Calendar** → hover your calendar on the left → **⋮ → Settings and sharing**.
2. Scroll to "Integrate calendar".
3. Copy the "Secret address in iCal format" (it ends in `.ics`).
4. Paste it into `CAL_ICS_URL` in the sketch, between the quotes, and re-upload.

> Keep that link private — anyone with it can read your calendar. Don't commit the `.ino` file publicly with the link (or your WiFi password) inside it.

## If the screen stays black

- Double-check the board is **ESP32C6 Dev Module**.
- Make sure the esp32 core is version 3.x.
- Try changing `#define ROTATION 0` to `2`.

## Project structure

```
Desk-Companion/
└── DeskCompanion/
    ├── DeskCompanion.ino   # main sketch
    └── README.md           # additional notes
```
