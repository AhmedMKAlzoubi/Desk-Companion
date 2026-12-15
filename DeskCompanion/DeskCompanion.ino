/* ============================================================
   Desk Companion  —  Stage 2c: white cat, black & white scenes
   Board:  Waveshare ESP32-C6-LCD-1.47  (172x320 ST7789 IPS)

   Screens cycle automatically:
     1. Clock
     2. Happy cat face (white cat, black background)
     3. White cat running through detailed terrain
        (grass -> desert -> snow), all black & white.
     4. Weather cat: the cat reacts to the REAL current weather
        in Ajman (sun / clouds / rain+umbrella / storm / snow /
        fog), with temperature + wind shown.

   Weather comes from Open-Meteo (free, no API key needed).
   Drawing uses an off-screen framebuffer (Canvas) for smooth,
   flicker-free animation.
   ============================================================ */

#include <WiFi.h>
#include <time.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <U8g2lib.h>            // fonts for the PC screens (install "U8g2" in Library Manager)
#include <Arduino_GFX_Library.h>

/* ---------- 1) FILL THESE IN -------------------------------- */
/* WiFi name/password live in secrets.h (not committed).
   Copy secrets.example.h to secrets.h and fill it in.          */
#include "secrets.h"

/* ---------- 2) YOUR TIMEZONE -------------------------------- */
const char* TIMEZONE = "GST-4";         // Ajman, UAE (UTC+4, no daylight saving)
const char* NTP_SERVER = "pool.ntp.org";

/* ---------- 3) HOW LONG EACH SCREEN SHOWS (milliseconds) ---- */
const unsigned long CLOCK_MS   = 12000;
const unsigned long ANIM_MS    = 9000;
const unsigned long TERRAIN_MS = 3000;
const unsigned long PC_MS      = 10000;   // Claude / system / Ribbon / art screens

/* ---------- 4) YOUR LOCATION (for weather) ------------------
   Default is Ajman, UAE. Change if you move.                  */
const char* WX_LAT = "25.4052";
const char* WX_LON = "55.5136";
const char* WX_PLACE = "AJMAN";
const unsigned long WX_REFRESH_MS = 600000;   // re-fetch every 10 min

/* Approx local sunrise/sunset hour, used only to place the sun
   along its arc across the day. Tweak to match your season.   */
const float SUNRISE_H = 5.8;
const float SUNSET_H  = 18.8;

/* ---------- 5) YOUR CALENDAR --------------------------------
   Paste your Google Calendar "Secret address in iCal format"
   here (see README for how to get it). Leave as-is to disable. */
/* CAL_ICS_URL is in secrets.h too (it is a private link). */
const unsigned long CAL_MS         = 14000;    // calendar screen show time
const unsigned long CAL_REFRESH_MS = 1800000;  // re-fetch every 30 min

/* ============================================================ */
#define LCD_SCLK 7
#define LCD_MOSI 6
#define LCD_CS   14
#define LCD_DC   15
#define LCD_RST  21
#define LCD_BL   22
#define BACKLIGHT 128   // screen brightness, 0-255 (255 = full)

/* Rotation is set at runtime (0/2 portrait, 1/3 landscape) and saved;
   the PC agent can change it. The canvas stays in the panel's native
   172x320 and rotates its drawing, so switching needs no realloc.
   The boot animation and weather scene are drawn for landscape.  */
#define SCR_W 320
#define SCR_H 172

Arduino_DataBus *bus = new Arduino_ESP32SPI(LCD_DC, LCD_CS, LCD_SCLK, LCD_MOSI);
Arduino_GFX *output = new Arduino_ST7789(
    bus, LCD_RST, 0, true, 172, 320, 34, 0, 34, 0);
Arduino_Canvas *gfx = new Arduino_Canvas(172, 320, output);

/* ---------- Colors (black & white theme) ------------------- */
#define COL_BG     RGB565_BLACK
#define WHITE      RGB565_WHITE
#define GREY_L     0xC618        // light grey
#define GREY_M     0x8410        // mid grey
#define GREY_D     0x4208        // dark grey
#define COL_SECS   0x07FF        // cyan (clock only)
#define COL_DATE   0xFFE0        // yellow (clock only)
#define COL_STATUS 0x8410

/* ---------- Helpers ---------------------------------------- */
/* Small grey caption in a readable font. y = top of the letters, like the built-in font. */
void smallText(int x, int y, const String &text, bool alignRight) {
  gfx->setFont(u8g2_font_helvR10_tf); gfx->setTextColor(GREY_L);
  if (alignRight) {
    int16_t x1, y1; uint16_t w, h;
    gfx->getTextBounds(text.c_str(), 0, 0, &x1, &y1, &w, &h);
    x -= w;
  }
  gfx->setCursor(x, y + 10); gfx->print(text);
  gfx->setFont((const GFXfont *)NULL);   // back to the built-in font for the big text
}

void drawCentered(const String &text, int y, uint8_t size, uint16_t color) {
  int16_t x1, y1; uint16_t w, h;
  gfx->setTextSize(size);
  gfx->getTextBounds(text.c_str(), 0, y, &x1, &y1, &w, &h);
  int x = (gfx->width() - (int)w) / 2;
  gfx->setTextColor(color);
  gfx->setCursor(x, y);
  gfx->print(text);
}

void thickLine(int x0, int y0, int x1, int y1, uint16_t c) {
  gfx->drawLine(x0, y0, x1, y1, c);
  gfx->drawLine(x0 + 1, y0, x1 + 1, y1, c);
  gfx->drawLine(x0, y0 + 1, x1, y1 + 1, c);
}

/* ============================================================
   SCREEN ROTATION
   ============================================================ */
enum Screen { SCR_CLOCK, SCR_WEATHER, SCR_CALENDAR, SCR_CLAUDE, SCR_SYS, SCR_MEDIA, SCR_RIBBON, SCR_ART, SCR_COUNT };
int           currentScreen = SCR_CLOCK;
unsigned long screenStart   = 0;
unsigned long screenDuration(int s) {
  if (s == SCR_CLOCK)    return CLOCK_MS;
  if (s == SCR_CALENDAR) return CAL_MS;
  if (s >= SCR_CLAUDE)   return PC_MS;
  return ANIM_MS;
}

/* ============================================================
   SCREEN 1: CLOCK
   ============================================================ */
void drawClockFrame() {
  gfx->fillScreen(COL_BG);
  struct tm t;
  if (!getLocalTime(&t)) { drawCentered("No time yet", 80, 2, COL_STATUS); return; }
  char buf[32];
  int h12 = t.tm_hour % 12; if (h12 == 0) h12 = 12;
  const char* ampm = (t.tm_hour < 12) ? "AM" : "PM";
  snprintf(buf, sizeof(buf), "%d:%02d %s", h12, t.tm_min, ampm);
  bool wide = gfx->width() > gfx->height();
  int  y0 = wide ? 0 : 70;               // portrait: centre the block vertically
  drawCentered(buf, y0 + 40, wide ? 5 : 3, WHITE);
  snprintf(buf, sizeof(buf), ":%02d", t.tm_sec);
  drawCentered(buf, y0 + (wide ? 98 : 80), 3, WHITE);
  strftime(buf, sizeof(buf), "%a  %d %b", &t);
  drawCentered(buf, y0 + (wide ? 138 : 120), 2, WHITE);
  uint16_t dot = (WiFi.status() == WL_CONNECTED) ? RGB565_GREEN : RGB565_RED;
  gfx->fillCircle(gfx->width() / 2, gfx->height() - 12, 4, dot);
}

/* (The happy-cat-face screen was removed to reduce clutter.) */

/* ============================================================
   BOOT LOADING SCREEN: white cat running through terrain
   (Shown only while connecting to WiFi at startup.)
   ============================================================ */
#define GROUNDY 134
#define NPROPS  5
#define SNOW_N  16

const char* const TERRAIN_NAME[3] = {"GRASS", "DESERT", "SNOW"};

float         propX[NPROPS];
int           propVar[NPROPS];
float         bgScroll = 0;
float         birdX = 0;
float         sfX[SNOW_N], sfY[SNOW_N];   // snowflakes
float         catScroll = 0;
int           catTheme = 0;
unsigned long catThemeStart = 0;
int           catLegPhase = 0;
unsigned long catLegLast = 0;

void initCatRun() {
  float spacing = (SCR_W + 60.0) / NPROPS;
  for (int i = 0; i < NPROPS; i++) { propX[i] = i * spacing + 40; propVar[i] = random(0, 2); }
  for (int i = 0; i < SNOW_N; i++) { sfX[i] = random(0, SCR_W); sfY[i] = random(0, GROUNDY); }
  bgScroll = 0; birdX = SCR_W; catScroll = 0;
  catTheme = 0; catThemeStart = millis();
  catLegPhase = 0; catLegLast = millis();
}

/* --- Scrolling background silhouettes (dark grey) --- */
void drawBackground(int theme) {
  if (theme == 0) {                          // rolling hills
    int sp = 80, off = (int)bgScroll % sp;
    for (int x = -off; x < SCR_W + sp; x += sp) gfx->fillCircle(x, GROUNDY + 8, 38, GREY_D);
  } else if (theme == 1) {                   // dunes
    int sp = 110, off = (int)bgScroll % sp;
    for (int x = -off; x < SCR_W + sp; x += sp) gfx->fillCircle(x, GROUNDY + 28, 60, GREY_D);
  } else {                                   // distant pines
    int sp = 46, off = (int)bgScroll % sp;
    for (int x = -off; x < SCR_W + sp; x += sp)
      gfx->fillTriangle(x - 10, GROUNDY, x + 10, GROUNDY, x, GROUNDY - 26, GREY_D);
  }
}

/* --- Sky accents --- */
void drawSky(int theme, unsigned long now) {
  if (theme == 0) {                          // birds
    for (int b = 0; b < 3; b++) {
      int x = ((int)birdX + b * 80) % (SCR_W + 80) - 40;
      int y = 26 + b * 10;
      gfx->drawLine(x - 6, y, x, y - 4, GREY_L);
      gfx->drawLine(x, y - 4, x + 6, y, GREY_L);
    }
  } else if (theme == 1) {                   // sun with rays
    gfx->fillCircle(272, 32, 15, GREY_L);
    for (int a = 0; a < 360; a += 45) {
      float r = a * PI / 180.0;
      gfx->drawLine(272 + cos(r) * 19, 32 + sin(r) * 19, 272 + cos(r) * 25, 32 + sin(r) * 25, GREY_L);
    }
  } else {                                   // moon + stars
    gfx->fillCircle(272, 30, 14, GREY_L);
    gfx->fillCircle(279, 26, 14, COL_BG);    // crescent bite
    const int sx[6] = {30, 80, 150, 200, 240, 300};
    const int sy[6] = {20, 42, 18, 34, 52, 22};
    for (int i = 0; i < 6; i++) gfx->fillCircle(sx[i], sy[i], 1, WHITE);
  }
}

/* --- Foreground props (white) --- */
void drawProp(int x, int theme, int v) {
  if (theme == 0) {                          // GRASS
    if (v == 0) {
      for (int k = -3; k <= 3; k++) gfx->drawLine(x + k * 3, GROUNDY, x + k * 2, GROUNDY - 12, WHITE);
    } else {                                 // flower
      gfx->drawLine(x, GROUNDY, x, GROUNDY - 16, GREY_L);
      gfx->fillCircle(x, GROUNDY - 18, 3, WHITE);
      gfx->fillCircle(x - 4, GROUNDY - 18, 2, WHITE);
      gfx->fillCircle(x + 4, GROUNDY - 18, 2, WHITE);
      gfx->fillCircle(x, GROUNDY - 22, 2, WHITE);
      gfx->fillCircle(x, GROUNDY - 14, 2, WHITE);
    }
  } else if (theme == 1) {                   // DESERT
    if (v == 0) {                            // tall cactus
      gfx->fillRoundRect(x - 3, GROUNDY - 34, 7, 34, 3, WHITE);
      gfx->fillRoundRect(x - 12, GROUNDY - 22, 6, 12, 2, WHITE);
      gfx->fillRoundRect(x - 12, GROUNDY - 22, 12, 5, 2, WHITE);
      gfx->fillRoundRect(x + 4, GROUNDY - 26, 6, 16, 2, WHITE);
      gfx->fillRoundRect(x - 2, GROUNDY - 26, 12, 5, 2, WHITE);
    } else {                                 // rocks
      gfx->fillCircle(x, GROUNDY - 4, 7, GREY_L);
      gfx->fillCircle(x + 8, GROUNDY - 2, 5, GREY_L);
    }
  } else {                                   // SNOW
    if (v == 0) {                            // pine tree
      gfx->fillTriangle(x - 12, GROUNDY, x + 12, GROUNDY, x, GROUNDY - 30, WHITE);
      gfx->fillTriangle(x - 9, GROUNDY - 12, x + 9, GROUNDY - 12, x, GROUNDY - 34, WHITE);
      gfx->fillRect(x - 2, GROUNDY, 4, 4, GREY_M);
    } else {                                 // snow mound
      gfx->fillCircle(x, GROUNDY + 5, 12, WHITE);
    }
  }
}

/* --- The running cat (white, simplified) --- */
void drawRunningCat(int bx, int bobY, int phase) {
  int by = GROUNDY - 22 + bobY;
  int bw = 46, bh = 20;
  int legTop = by + bh / 2 - 2;

  /* Tail (wags) */
  int wag = (int)(sin(millis() / 90.0) * 6);
  thickLine(bx - bw / 2, by, bx - bw / 2 - 10, by - 10 + wag, WHITE);
  thickLine(bx - bw / 2 - 10, by - 10 + wag, bx - bw / 2 - 8, by - 22 + wag, WHITE);

  /* Legs (alternate to look like running) */
  int legX[4] = {bx - 14, bx - 6, bx + 6, bx + 14};
  for (int i = 0; i < 4; i++) {
    int tilt = (((i + phase) % 2) == 0) ? 7 : -7;
    thickLine(legX[i], legTop, legX[i] + tilt, GROUNDY, WHITE);
  }

  /* Body */
  gfx->fillRoundRect(bx - bw / 2, by - bh / 2, bw, bh, 9, WHITE);

  /* Head + ear + face (facing right) */
  int hx = bx + bw / 2 - 2, hy = by - 7;
  gfx->fillCircle(hx, hy, 12, WHITE);
  gfx->fillTriangle(hx - 2, hy - 10, hx + 4, hy - 20, hx + 11, hy - 9, WHITE);
  gfx->fillCircle(hx + 5, hy - 1, 2, COL_BG);                         // eye
  gfx->fillTriangle(hx + 10, hy + 2, hx + 14, hy + 2, hx + 12, hy + 5, GREY_M); // nose
}

void drawCatRunFrame() {
  unsigned long now = millis();

  if (now - catThemeStart > TERRAIN_MS) { catTheme = (catTheme + 1) % 3; catThemeStart = now; }
  if (now - catLegLast > 110) { catLegPhase ^= 1; catLegLast = now; }

  catScroll += 3.0;
  bgScroll  += 1.2;                       // background moves slower (parallax)
  birdX -= 0.4; if (birdX < 0) birdX += (SCR_W + 80);
  for (int i = 0; i < NPROPS; i++) {
    propX[i] -= 3.0;
    if (propX[i] < -30) { propX[i] += (SCR_W + 60); propVar[i] = random(0, 2); }
  }

  /* --- Draw --- */
  gfx->fillScreen(COL_BG);                 // black background
  drawSky(catTheme, now);
  drawBackground(catTheme);
  gfx->fillRect(0, GROUNDY, SCR_W, SCR_H - GROUNDY, COL_BG); // clip silhouettes below horizon
  gfx->fillRect(0, GROUNDY, SCR_W, 2, WHITE);               // ground line

  /* ground speed dashes */
  int off = (int)catScroll % 26;
  for (int x = -off; x < SCR_W; x += 26) gfx->fillRect(x, GROUNDY + 12, 12, 2, GREY_M);

  for (int i = 0; i < NPROPS; i++) drawProp((int)propX[i], catTheme, propVar[i]);

  /* falling snow on snow terrain */
  if (catTheme == 2) {
    for (int i = 0; i < SNOW_N; i++) {
      sfY[i] += 1.2 + (i % 3) * 0.3;
      sfX[i] += sin(now / 300.0 + i) * 0.3;
      if (sfY[i] > GROUNDY) { sfY[i] = -2; sfX[i] = random(0, SCR_W); }
      gfx->fillCircle((int)sfX[i], (int)sfY[i], 1 + (i % 2), WHITE);
    }
  }

  int bob = (int)(fabs(sin(now / 90.0)) * -5);
  drawRunningCat(95, bob, catLegPhase);

  gfx->setTextSize(1);
  gfx->setTextColor(WHITE);
  gfx->setCursor(7, 8);
  gfx->print(TERRAIN_NAME[catTheme]);
}

/* ============================================================
   SCREEN 4: WEATHER CAT  (cat reacts to real weather)
   ============================================================ */
enum WxEffect { WX_CLEAR, WX_CLOUD, WX_RAIN, WX_SNOW, WX_STORM, WX_FOG };

float         wxTemp = 0, wxWind = 0, wxHumidity = 0;
int           wxCode = 0;
int           wxEffect = WX_CLOUD;
const char*   wxText = "...";
bool          wxValid = false;
bool          wxIsDay = true;
unsigned long wxLastFetch = 0;
unsigned long wxNextFlash = 0, wxFlashUntil = 0;
int           wxBoltX = 160;

/* Pull a number that follows "key" out of the JSON text */
float jsonNum(const String &s, const char *key, bool *ok) {
  int i = s.indexOf(key);
  if (i < 0) { if (ok) *ok = false; return 0; }
  i += strlen(key);
  if (ok) *ok = true;
  return s.substring(i).toFloat();
}

void mapWeather(int c) {
  if (c == 0)                    { wxEffect = WX_CLEAR; wxText = "CLEAR"; }
  else if (c <= 3)               { wxEffect = WX_CLOUD; wxText = "CLOUDY"; }
  else if (c == 45 || c == 48)   { wxEffect = WX_FOG;   wxText = "FOG"; }
  else if (c >= 51 && c <= 67)   { wxEffect = WX_RAIN;  wxText = "RAIN"; }
  else if (c >= 71 && c <= 77)   { wxEffect = WX_SNOW;  wxText = "SNOW"; }
  else if (c >= 80 && c <= 82)   { wxEffect = WX_RAIN;  wxText = "SHOWERS"; }
  else if (c >= 85 && c <= 86)   { wxEffect = WX_SNOW;  wxText = "SNOW"; }
  else if (c >= 95)              { wxEffect = WX_STORM; wxText = "STORM"; }
  else                           { wxEffect = WX_CLOUD; wxText = "CLOUDY"; }
}

bool fetchWeather() {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  String url = "http://api.open-meteo.com/v1/forecast?latitude=" + String(WX_LAT) +
               "&longitude=" + String(WX_LON) +
               "&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m,is_day";
  if (!http.begin(url)) return false;
  int code = http.GET();
  bool ok = false;
  if (code == 200) {
    String p = http.getString();
    /* IMPORTANT: parse from inside the "current" object. The response also has a
       "current_units" section first, where values are text like "°C" / "km/h"
       that would wrongly parse as 0. */
    int ci = p.indexOf("\"current\":");
    String cur = (ci >= 0) ? p.substring(ci) : p;
    bool a, b, c, d, e;
    float t    = jsonNum(cur, "\"temperature_2m\":", &a);
    float hum  = jsonNum(cur, "\"relative_humidity_2m\":", &b);
    float w    = jsonNum(cur, "\"weather_code\":", &c);
    float wind = jsonNum(cur, "\"wind_speed_10m\":", &d);
    float day  = jsonNum(cur, "\"is_day\":", &e);
    if (a && c) {
      wxTemp = t; wxHumidity = hum; wxCode = (int)w; wxWind = wind;
      wxIsDay = (day >= 0.5);
      mapWeather(wxCode); wxValid = true; ok = true;
    }
  }
  http.end();
  wxLastFetch = millis();
  Serial.printf("Weather: code=%d temp=%.1f hum=%.0f wind=%.1f day=%d ok=%d\n",
                wxCode, wxTemp, wxHumidity, wxWind, wxIsDay, ok);
  return ok;
}

/* --- Sun / Moon across the sky, with moon phase --- */
const double MOON_SYNODIC = 29.530588853;

double moonAgeDays() {
  time_t nowt = time(NULL);
  if (nowt < 100000) return 0;                          // clock not set yet
  double days = (double)(nowt - 947182440) / 86400.0;   // since a known new moon
  double age = fmod(days, MOON_SYNODIC);
  if (age < 0) age += MOON_SYNODIC;
  return age;
}

const char* moonPhaseName(double age) {
  if (age < 1.85)  return "NEW MOON";
  if (age < 5.5)   return "WAX CRESCENT";
  if (age < 9.2)   return "FIRST QTR";
  if (age < 12.9)  return "WAX GIBBOUS";
  if (age < 16.6)  return "FULL MOON";
  if (age < 20.3)  return "WAN GIBBOUS";
  if (age < 24.0)  return "LAST QTR";
  if (age < 27.7)  return "WAN CRESCENT";
  return "NEW MOON";
}

void drawSunAt(int x, int y, int r, unsigned long now) {
  float base = now / 1200.0;
  for (int a = 0; a < 360; a += 30) {
    float rr = a * PI / 180.0 + base;
    gfx->drawLine(x + cos(rr) * (r + 4), y + sin(rr) * (r + 4),
                  x + cos(rr) * (r + 11), y + sin(rr) * (r + 11), WHITE);
  }
  gfx->fillCircle(x, y, r, WHITE);
}

/* Moon drawn with the correct illuminated fraction for today */
void drawMoonAt(int x, int y, int r, double age) {
  double phi = 2.0 * PI * age / MOON_SYNODIC;
  double c = cos(phi);
  bool waxing = (age < MOON_SYNODIC / 2.0);
  gfx->fillCircle(x, y, r, GREY_L);                     // fully-lit disk
  for (int yy = -r; yy <= r; yy++) {                    // paint the shadow
    int xe = (int)(sqrt((double)(r * r - yy * yy)) + 0.5);
    int left  = waxing ? -xe          : (int)(-c * xe);
    int right = waxing ? (int)(c * xe) : xe;
    if (left <= right) gfx->drawLine(x + left, y + yy, x + right, y + yy, COL_BG);
  }
  gfx->drawCircle(x, y, r, GREY_D);                     // faint rim
}

/* Place sun (day) or moon (night) along an arc according to the time */
void drawSkyBody(unsigned long now) {
  struct tm t;
  if (!getLocalTime(&t)) return;
  float hh = t.tm_hour + t.tm_min / 60.0;

  float frac;
  if (wxIsDay) {
    frac = (hh - SUNRISE_H) / (SUNSET_H - SUNRISE_H);
  } else {
    float nightLen = (24.0 - SUNSET_H) + SUNRISE_H;
    frac = (hh >= SUNSET_H) ? (hh - SUNSET_H) / nightLen
                            : ((24.0 - SUNSET_H) + hh) / nightLen;
  }
  if (frac < 0) frac = 0;
  if (frac > 1) frac = 1;

  int bx = 28 + (int)(frac * (SCR_W - 56));
  int by = 52 - (int)(sin(frac * PI) * 32);

  /* faint dotted arc path */
  for (float f = 0; f <= 1.0; f += 0.04) {
    int px = 28 + (int)(f * (SCR_W - 56));
    int py = 52 - (int)(sin(f * PI) * 32);
    gfx->drawPixel(px, py, GREY_D);
  }

  if (wxIsDay) {
    drawSunAt(bx, by, 11, now);
  } else {
    const int sx[5] = {40, 110, 175, 250, 300};
    const int sy[5] = {24, 14, 40, 20, 46};
    for (int i = 0; i < 5; i++) gfx->fillCircle(sx[i], sy[i], 1, WHITE);
    double age = moonAgeDays();
    drawMoonAt(bx, by, 12, age);
    const char* nm = moonPhaseName(age);
    smallText(SCR_W - 6, 5, nm, true);
  }
}

void wxClouds(unsigned long now) {
  int base = (int)(now / 40);
  for (int c = 0; c < 3; c++) {
    int x = (c * 130 - base) % (SCR_W + 120);
    if (x < 0) x += (SCR_W + 120);
    x -= 60;
    int y = 22 + c * 16;
    gfx->fillCircle(x, y, 12, GREY_M);
    gfx->fillCircle(x + 14, y + 3, 10, GREY_M);
    gfx->fillCircle(x - 12, y + 4, 9, GREY_M);
  }
}

void wxRain(unsigned long now) {
  for (int i = 0; i < 40; i++) {
    int x = (i * 37 + (int)(now / 4)) % (SCR_W + 40) - 20;
    int y = (i * 53 + (int)(now / 3)) % GROUNDY;
    gfx->drawLine(x, y, x - 3, y + 8, GREY_L);
  }
}

void wxFog(unsigned long now) {
  for (int k = 0; k < 5; k++) {
    int y = 18 + k * 22;
    int sh = (int)(now / 30 + k * 40) % 60;
    for (int x = -sh; x < SCR_W; x += 60) gfx->fillRect(x, y, 36, 4, GREY_D);
  }
}

void wxLightning(unsigned long now) {
  if (now > wxNextFlash) {
    wxFlashUntil = now + 140;
    wxNextFlash = now + random(2500, 6000);
    wxBoltX = random(70, SCR_W - 70);
  }
  if (now < wxFlashUntil) {
    int x = wxBoltX, y = 8;
    thickLine(x, y, x - 10, y + 28, WHITE);
    thickLine(x - 10, y + 28, x + 6, y + 28, WHITE);
    thickLine(x + 6, y + 28, x - 6, y + 60, WHITE);
  }
}

void drawSittingCat(int cx, int gy) {
  gfx->fillRoundRect(cx - 18, gy - 40, 36, 40, 14, WHITE);            // body
  gfx->fillCircle(cx, gy - 48, 15, WHITE);                           // head
  gfx->fillTriangle(cx - 14, gy - 54, cx - 4, gy - 70, cx + 2, gy - 52, WHITE); // ear L
  gfx->fillTriangle(cx + 14, gy - 54, cx + 4, gy - 70, cx - 2, gy - 52, WHITE); // ear R
  gfx->fillCircle(cx - 6, gy - 48, 2, COL_BG);                       // eyes
  gfx->fillCircle(cx + 6, gy - 48, 2, COL_BG);
  gfx->fillTriangle(cx - 2, gy - 44, cx + 2, gy - 44, cx, gy - 41, GREY_M); // nose
  thickLine(cx + 16, gy - 6, cx + 30, gy - 12, WHITE);               // tail
  thickLine(cx + 30, gy - 12, cx + 30, gy - 28, WHITE);
  gfx->fillCircle(cx - 8, gy - 3, 4, WHITE);                         // paws
  gfx->fillCircle(cx + 8, gy - 3, 4, WHITE);
}

void drawUmbrella(int cx, int gy) {
  int topY = gy - 82;
  gfx->fillCircle(cx, topY, 28, GREY_L);                 // dome
  gfx->fillRect(cx - 30, topY, 62, 36, COL_BG);          // cut to a half-dome
  for (int i = -2; i <= 2; i++)                          // ribs
    gfx->drawLine(cx, topY, cx + i * 13, topY, WHITE);
  gfx->drawLine(cx, topY - 28, cx, topY - 33, WHITE);    // tip
  gfx->drawLine(cx, topY, cx, gy - 30, GREY_L);          // handle
}

void initWeather() {
  for (int i = 0; i < SNOW_N; i++) { sfX[i] = random(0, SCR_W); sfY[i] = random(0, GROUNDY); }
  wxNextFlash = millis() + 1500;
}

void drawWeatherFrame() {
  unsigned long now = millis();
  gfx->fillScreen(COL_BG);

  /* Sun or moon, positioned by time of day (moon shows tonight's phase) */
  drawSkyBody(now);

  /* Weather condition effects, layered on top */
  switch (wxEffect) {
    case WX_CLEAR: break;                 // clear sky: nothing extra
    case WX_CLOUD: wxClouds(now); break;
    case WX_RAIN:  wxClouds(now); wxRain(now); break;
    case WX_STORM: wxClouds(now); wxRain(now); wxLightning(now); break;
    case WX_SNOW:
      wxClouds(now);
      for (int i = 0; i < SNOW_N; i++) {
        sfY[i] += 1.2 + (i % 3) * 0.3;
        sfX[i] += sin(now / 300.0 + i) * 0.3;
        if (sfY[i] > GROUNDY) { sfY[i] = -2; sfX[i] = random(0, SCR_W); }
        gfx->fillCircle((int)sfX[i], (int)sfY[i], 1 + (i % 2), WHITE);
      }
      break;
    case WX_FOG:   wxFog(now); break;
  }

  /* Ground */
  gfx->fillRect(0, GROUNDY, SCR_W, 2, WHITE);

  /* Cat (+ umbrella when wet) */
  int catX = 205;
  drawSittingCat(catX, GROUNDY);
  if (wxEffect == WX_RAIN || wxEffect == WX_STORM) drawUmbrella(catX, GROUNDY);

  /* Text overlay */
  smallText(8, 5, WX_PLACE, false);

  gfx->setTextSize(2); gfx->setTextColor(WHITE);
  gfx->setCursor(8, 20); gfx->print(wxText);

  if (wxValid) {
    gfx->setTextSize(4); gfx->setTextColor(WHITE);
    String ts = String((int)round(wxTemp));
    gfx->setCursor(8, 42); gfx->print(ts);
    int degX = 8 + ts.length() * 24 + 5;
    gfx->drawCircle(degX, 46, 3, WHITE);                 // degree symbol
    gfx->setCursor(degX + 9, 42); gfx->print("C");

    smallText(8, 84, "wind " + String((int)round(wxWind)) + " km/h", false);
    smallText(8, 99, "humidity " + String((int)round(wxHumidity)) + "%", false);
  } else {
    smallText(8, 44, "weather unavailable", false);
  }
}

/* ============================================================
   SCREEN 5: CALENDAR  (next events from a Google iCal link)
   ============================================================ */
#define CAL_MAX 4
struct CalEvent { time_t when; bool allDay; String summary; };
CalEvent      calEv[CAL_MAX];
int           calCount = 0;
bool          calValid = false;
String        calMsg = "Loading...";
unsigned long calLastFetch = 0;

/* parser state for the event currently being read */
bool   icsInEvent = false, icsHaveStart = false, icsAllDay = false;
time_t icsWhen = 0;
String icsSummary;
int    icsEventsSeen = 0;

/* days since 1970-01-01 for a civil date (Howard Hinnant's algorithm) */
long daysFromCivil(int y, int m, int d) {
  y -= m <= 2;
  long era = (y >= 0 ? y : y - 399) / 400;
  int yoe = y - era * 400;
  int doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  int doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097L + doe - 719468L;
}
time_t epochFromUTC(int Y, int Mo, int D, int h, int mi, int s) {
  return (time_t)(daysFromCivil(Y, Mo, D) * 86400L) + h * 3600 + mi * 60 + s;
}

void insertCalEvent(time_t w, bool ad, const String &s) {
  time_t now = time(NULL);
  time_t cutoff = ad ? (now - 12 * 3600) : now;   // still show today's all-day events
  if (w < cutoff) return;
  int idx;
  if (calCount < CAL_MAX) {
    idx = calCount++;
  } else {
    if (w >= calEv[CAL_MAX - 1].when) return;       // not sooner than the ones we have
    idx = CAL_MAX - 1;
  }
  calEv[idx].when = w; calEv[idx].allDay = ad; calEv[idx].summary = s;
  while (idx > 0 && calEv[idx].when < calEv[idx - 1].when) {  // keep sorted by time
    CalEvent tmp = calEv[idx]; calEv[idx] = calEv[idx - 1]; calEv[idx - 1] = tmp; idx--;
  }
}

void parseDtStart(const String &line) {
  bool isDate = (line.indexOf("VALUE=DATE") >= 0);
  int colon = line.indexOf(':');
  if (colon < 0) return;
  String v = line.substring(colon + 1); v.trim();
  if (v.length() < 8) return;
  int Y = v.substring(0, 4).toInt();
  int Mo = v.substring(4, 6).toInt();
  int D = v.substring(6, 8).toInt();
  int h = 0, mi = 0, s = 0; bool utc = false;
  if (v.length() >= 15 && v[8] == 'T') {
    h = v.substring(9, 11).toInt();
    mi = v.substring(11, 13).toInt();
    s = v.substring(13, 15).toInt();
    utc = (v.indexOf('Z') >= 0);
  }
  if (isDate || v.length() == 8) {
    struct tm tmv = {0};
    tmv.tm_year = Y - 1900; tmv.tm_mon = Mo - 1; tmv.tm_mday = D; tmv.tm_isdst = 0;
    icsWhen = mktime(&tmv); icsAllDay = true;
  } else if (utc) {
    icsWhen = epochFromUTC(Y, Mo, D, h, mi, s); icsAllDay = false;
  } else {
    struct tm tmv = {0};
    tmv.tm_year = Y - 1900; tmv.tm_mon = Mo - 1; tmv.tm_mday = D;
    tmv.tm_hour = h; tmv.tm_min = mi; tmv.tm_sec = s; tmv.tm_isdst = 0;
    icsWhen = mktime(&tmv); icsAllDay = false;
  }
  icsHaveStart = true;
}

void processICSLine(const String &line) {
  if (line.startsWith("BEGIN:VEVENT")) {
    icsInEvent = true; icsHaveStart = false; icsAllDay = false; icsSummary = ""; icsEventsSeen++;
  } else if (line.startsWith("END:VEVENT")) {
    if (icsInEvent && icsHaveStart)
      insertCalEvent(icsWhen, icsAllDay, icsSummary.length() ? icsSummary : String("(no title)"));
    icsInEvent = false;
  } else if (icsInEvent) {
    if (line.startsWith("DTSTART")) {
      parseDtStart(line);
    } else if (line.startsWith("SUMMARY")) {
      int c = line.indexOf(':');
      if (c >= 0) {
        String su = line.substring(c + 1);
        su.replace("\\,", ","); su.replace("\\;", ";"); su.replace("\\n", " ");
        su.trim();
        if (su.length() > 38) su = su.substring(0, 38);
        icsSummary = su;
      }
    }
  }
}

bool fetchCalendar() {
  if (WiFi.status() != WL_CONNECTED) { calMsg = "No WiFi"; return false; }
  if (String(CAL_ICS_URL).startsWith("PASTE")) { calMsg = "Set CAL_ICS_URL in secrets.h"; calValid = true; return false; }

  calCount = 0; icsEventsSeen = 0; icsInEvent = false;
  WiFiClientSecure client;
  client.setInsecure();                 // skip cert check (data is not sensitive)
  HTTPClient http;
  http.useHTTP10(true);                 // forces non-chunked -> simple line streaming
  http.setFollowRedirects(HTTPC_FORCE_FOLLOW_REDIRECTS);
  if (!http.begin(client, CAL_ICS_URL)) { calMsg = "Bad URL"; return false; }

  int code = http.GET();
  if (code != 200) { http.end(); calMsg = "HTTP error " + String(code); calValid = true; return false; }

  WiFiClient *stream = http.getStreamPtr();
  stream->setTimeout(120);
  String logical = "";
  unsigned long budget = millis() + 9000;
  while ((http.connected() || stream->available()) && millis() < budget) {
    if (stream->available()) {
      String line = stream->readStringUntil('\n');
      if (line.endsWith("\r")) line.remove(line.length() - 1);
      if (line.length() && (line[0] == ' ' || line[0] == '\t')) {
        if (logical.length() < 200) logical += line.substring(1);   // unfold continuation
      } else {
        if (logical.length()) processICSLine(logical);
        logical = line;
      }
      if (icsEventsSeen > 800) break;
    } else {
      delay(3);
    }
  }
  if (logical.length()) processICSLine(logical);
  http.end();

  calLastFetch = millis();
  calValid = true;
  calMsg = (calCount == 0) ? "No upcoming events" : "";
  Serial.printf("Calendar: events seen=%d upcoming=%d\n", icsEventsSeen, calCount);
  return true;
}

void drawCalendarFrame() {
  gfx->fillScreen(COL_BG);
  gfx->setTextSize(2); gfx->setTextColor(WHITE);
  gfx->setCursor(8, 6); gfx->print("CALENDAR");
  gfx->drawFastHLine(8, 27, gfx->width() - 16, GREY_D);

  if (calCount == 0) {
    smallText(10, 40, calMsg.length() ? calMsg : "No upcoming events", false);
    return;
  }

  int y = 34;
  for (int i = 0; i < calCount; i++) {
    struct tm lt; localtime_r(&calEv[i].when, &lt);
    char dbuf[40];
    if (calEv[i].allDay) strftime(dbuf, sizeof(dbuf), "%a %d %b  -  all day", &lt);
    else                 strftime(dbuf, sizeof(dbuf), "%a %d %b  %H:%M", &lt);

    smallText(10, y, dbuf, false);

    gfx->setTextSize(2); gfx->setTextColor(WHITE);
    gfx->setCursor(10, y + 14);
    String su = calEv[i].summary;
    int maxc = (gfx->width() - 20) / 12;
    if ((int)su.length() > maxc) su = su.substring(0, maxc);
    gfx->print(su);

    y += 34;
  }
}

/* ============================================================ */
void enterScreen(int s);
#include "pc_link.h"

void enterScreen(int s) {
  switch (s) {
    case SCR_CALENDAR:
      if (!calValid || millis() - calLastFetch > CAL_REFRESH_MS) {
        gfx->fillScreen(COL_BG);
        drawCentered("Updating calendar...", 80, 1, COL_STATUS);
        gfx->flush();
        fetchCalendar();
      }
      break;
    case SCR_WEATHER:
      if (!wxValid || millis() - wxLastFetch > WX_REFRESH_MS) {
        gfx->fillScreen(COL_BG);
        drawCentered("Updating weather...", 80, 1, COL_STATUS);
        gfx->flush();
        fetchWeather();
      }
      initWeather();
      break;
  }
}

/* Bottom status text drawn over the loading animation */
void drawLoadingOverlay(const char *msg) {
  int16_t x1, y1; uint16_t w, h;
  gfx->setTextSize(1);
  gfx->getTextBounds(msg, 0, 0, &x1, &y1, &w, &h);
  gfx->setTextColor(WHITE);
  gfx->setCursor((SCR_W - (int)w) / 2, SCR_H - 13);
  gfx->print(msg);
}

void setup() {
  Serial.setRxBufferSize(4096);   // PC messages keep arriving during slow HTTP fetches
  Serial.begin(115200);
  randomSeed(esp_random());

  analogWrite(LCD_BL, BACKLIGHT);

  gfx->begin();
  gfx->setUTF8Print(true);
  gfx->setRotation(1);            // boot animation is landscape
  gfx->fillScreen(COL_BG);

  /* Loading screen = the cat running through terrain, shown while
     we connect to WiFi and load the first data. */
  initCatRun();
  WiFi.mode(WIFI_STA);
  if (strlen(WIFI_SSID)) WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long start = millis();
  while (strlen(WIFI_SSID) && WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    drawCatRunFrame();
    drawLoadingOverlay("Connecting to WiFi...");
    gfx->flush();
    delay(20);
  }

  if (WiFi.status() == WL_CONNECTED) {
    Serial.println("\nWiFi connected: " + WiFi.localIP().toString());
    configTzTime(TIMEZONE, NTP_SERVER);
    struct tm t; int tries = 0;
    while (!getLocalTime(&t) && tries < 20) {
      drawCatRunFrame();
      drawLoadingOverlay("Getting time...");
      gfx->flush();
      delay(40); tries++;
    }
    drawCatRunFrame();
    drawLoadingOverlay("Loading weather...");
    gfx->flush();
    fetchWeather();                 // get first weather reading
  } else {
    Serial.println("\nWiFi failed.");
  }

  pcLinkBegin();
  applyRotation(prefs.getUChar("rot", 1));
  currentScreen = SCR_CLOCK;
  screenStart = millis();
  enterScreen(currentScreen);
}

void loop() {
  pcLinkPoll();
  updateLed();

  if (holdScreen >= 0 && holdUntil && millis() > holdUntil) holdScreen = -1;   // timed jump is over
  bool held = holdScreen >= 0;
  if (!held) {
    if (!autoRotate && currentScreen != homeScreen && screenAvailable(homeScreen))
      goScreen(homeScreen);                         // rotation off: go back to the chosen panel
    else if (!screenAvailable(currentScreen) ||
             (autoRotate && millis() - screenStart > screenDuration(currentScreen)))
      goScreen(stepScreen(currentScreen, 1));
  }
  static int reported = -1;                         // tell the desktop app which panel is up
  if (currentScreen != reported) { reported = currentScreen; Serial.printf("DESK scr=%s\n", SCREEN_NAMES[currentScreen]); }
  gfx->setFont((const GFXfont *)NULL);  // original screens use the built-in font
  gfx->setTextSize(1);
  switch (currentScreen) {
    case SCR_CLOCK:    drawClockFrame();    break;
    case SCR_WEATHER:
      if (landscape()) drawWeatherFrame();
      else { gfx->fillScreen(COL_BG); drawCentered("Weather: landscape only", 150, 1, COL_STATUS); }
      break;
    case SCR_CALENDAR: drawCalendarFrame(); break;
    case SCR_CLAUDE:   drawClaudeFrame();   break;
    case SCR_SYS:      drawSysFrame();      break;
    case SCR_MEDIA:    drawMediaFrame();    break;
    case SCR_RIBBON:   drawRibbonFrame();   break;
    case SCR_ART:      drawArtFrame();      break;
  }
  gfx->flush();
  delay(20);
}
