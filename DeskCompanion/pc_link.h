/* ============================================================
   PC link: data pushed from the laptop by agent/desk_agent.py

   Transport: newline-delimited JSON, one message per line.
     - USB:  the C6's native USB port (same cable as power)
     - WiFi: UDP datagrams to port PC_UDP_PORT (one message each)
   Both feed the same parser, so the agent can use either.

   Messages (all optional, any order, full state each time):
     {"t":"claude","on":1,"st":"working","title":"..","step":"..",
      "tool":"Bash","el":123,"ctx":121000,"out":4500,"tot":2100000,
      "pd":3,"pt":7}
     {"t":"sys","cpu":23,"cpuT":71.5,"gpu":29,"gpuT":62,"ram":61,
      "ramT":-1,"cpuS":"..","gpuS":"..","ramS":"..","ep":1765200000}
     {"t":"rib","due":[{"w":"14:30","x":".."}],"up":[{"w":"Tue 09:00","x":".."}]}
     {"t":"media","on":1,"app":"spotify","name":"Spotify","ti":"..","ar":"..",
      "pos":83.2,"dur":221,"play":1}    (app: spotify|youtube|netflix|twitch|browser|other)
     {"t":"art","o":0,"n":12,"l":["line",...]}   (chunked by offset)
     {"t":"show","s":"art","hold":60}          (hold 0 = until next show)
     {"t":"show","s":"next"} / "prev"          (step through the rotation)
     {"t":"show","s":"auto"}                   (back to rotating)
   The board answers on USB with "DESK scr=<name>" whenever the panel changes.
     {"t":"cfg","rot":1,"scr":"clock,weather,calendar,claude,sys,media,rib,art","led":1,"auto":1}
       auto 0 = stop rotating: stay on the chosen panel. Timed jumps (task done,
       new track...) then return to it; panels with nothing to show are still skipped.
   ============================================================ */
#pragma once
#include <ArduinoJson.h>
#include <WiFiUdp.h>
#include <ESPmDNS.h>
#include <Preferences.h>
#include <sys/time.h>

#define PC_UDP_PORT   47400
#define PC_STALE_MS   15000       // PC data older than this = PC gone
#define LINE_MAX      2048
#define RGB_LED_PIN   8           // onboard WS2812 on the Waveshare C6-LCD-1.47
#define ART_MAX_LINES 40
#define RIB_MAX       6

/* ---------- Palette: black + silver, rose-gold accent ------ */
#define C565(r, g, b) (uint16_t)((((r) & 0xF8) << 8) | (((g) & 0xFC) << 3) | ((b) >> 3))
#define P_BG    C565(0x11, 0x11, 0x13)
#define P_TEXT  C565(0xE6, 0xE7, 0xEA)
#define P_DIM   C565(0x8A, 0x8C, 0x93)
#define P_LINE  C565(0x2C, 0x2C, 0x31)
#define P_ROSE  C565(0xD3, 0xA4, 0x97)

/* ---------- State received from the PC --------------------- */
struct {
  bool on = false; String st = "idle", title, step, tool;
  long el = 0; unsigned long rx = 0; double ctx = 0, out = 0, tot = 0; int pd = 0, pt = 0;
} cl;
struct {
  float cpu = -1, cpuT = -1, gpu = -1, gpuT = -1, ram = -1, ramT = -1;
  String cpuS, gpuS, ramS; unsigned long rx = 0;
} sy;
struct RibItem { String w, x; };
RibItem ribDue[RIB_MAX], ribUp[RIB_MAX];
int ribDueN = 0, ribUpN = 0; unsigned long ribRx = 0;
String artLines[ART_MAX_LINES]; int artN = 0;
struct {
  bool on = false, play = false; String app, name, ti, ar; float pos = 0, dur = 0; unsigned long rx = 0;
  String ly, ly2; float lyn = -1; bool lyc = false;   // lyric line + next (switch in lyn s) / captions
} md;

int      dispRot   = 1;            // 0/2 portrait, 1/3 landscape
uint32_t scrMask   = 0xFFFFFFFF;   // which screens are in the rotation
bool     ledOn     = true;
int      holdScreen = -1; unsigned long holdUntil = 0;  // 0 = hold forever
bool     autoRotate = true;
int      homeScreen = SCR_CLOCK;   // with autoRotate off: the panel to stay on

WiFiUDP  udp;
Preferences prefs;
char lineBuf[LINE_MAX]; size_t lineLen = 0;

bool fresh(unsigned long rx) { return rx && millis() - rx < PC_STALE_MS; }
bool landscape() { return gfx->width() > gfx->height(); }

/* Same order as enum Screen */
const char *const SCREEN_NAMES[SCR_COUNT] = {"clock", "weather", "calendar", "claude", "sys", "media", "rib", "art"};

int screenByName(const char *s) {
  for (int i = 0; s && i < SCR_COUNT; i++) if (!strcmp(s, SCREEN_NAMES[i])) return i;
  return -1;
}

bool screenAvailable(int s);
/* Next (dir 1) or previous (dir -1) screen that has something to show */
int stepScreen(int from, int dir) {
  int s = from;
  for (int i = 0; i < SCR_COUNT; i++) {
    s = (s + dir + SCR_COUNT) % SCR_COUNT;
    if (screenAvailable(s)) return s;
  }
  return SCR_CLOCK;
}

void goScreen(int s) {
  currentScreen = s; screenStart = millis(); enterScreen(s);
}

void applyRotation(int r) {
  dispRot = r & 3;
  gfx->setRotation(dispRot);
}

/* ---------- Parsing --------------------------------------- */
void readRib(JsonArray a, RibItem *dst, int &n) {
  n = 0;
  for (JsonObject o : a) {
    if (n >= RIB_MAX) break;
    dst[n].w = o["w"] | ""; dst[n].x = o["x"] | ""; n++;
  }
}

void handleMessage(const char *line) {
  JsonDocument doc;
  if (deserializeJson(doc, line)) return;          // bad/partial line: drop it
  const char *t = doc["t"] | "";

  if (!strcmp(t, "claude")) {
    cl.on = doc["on"] | 0; cl.st = doc["st"] | "idle";
    cl.title = doc["title"] | ""; cl.step = doc["step"] | ""; cl.tool = doc["tool"] | "";
    cl.el = doc["el"] | 0L; cl.ctx = doc["ctx"] | 0.0; cl.out = doc["out"] | 0.0; cl.tot = doc["tot"] | 0.0;
    cl.pd = doc["pd"] | 0; cl.pt = doc["pt"] | 0; cl.rx = millis();
  } else if (!strcmp(t, "sys")) {
    sy.cpu = doc["cpu"] | -1.0f; sy.cpuT = doc["cpuT"] | -1.0f;
    sy.gpu = doc["gpu"] | -1.0f; sy.gpuT = doc["gpuT"] | -1.0f;
    sy.ram = doc["ram"] | -1.0f; sy.ramT = doc["ramT"] | -1.0f;
    sy.cpuS = doc["cpuS"] | ""; sy.gpuS = doc["gpuS"] | ""; sy.ramS = doc["ramS"] | "";
    sy.rx = millis();
    long ep = doc["ep"] | 0L;           // PC clock: lets the clock work with no WiFi
    struct tm tt;
    if (ep > 1700000000L && !getLocalTime(&tt, 0)) {
      struct timeval tv = { ep, 0 }; settimeofday(&tv, nullptr);
      setenv("TZ", TIMEZONE, 1); tzset();
    }
  } else if (!strcmp(t, "rib")) {
    readRib(doc["due"], ribDue, ribDueN); readRib(doc["up"], ribUp, ribUpN); ribRx = millis();
  } else if (!strcmp(t, "art")) {
    int o = doc["o"] | 0, n = doc["n"] | 0;
    if (n > ART_MAX_LINES) n = ART_MAX_LINES;
    if (o == 0) artN = n;
    int i = o;
    for (JsonVariant v : doc["l"].as<JsonArray>()) { if (i >= artN) break; artLines[i++] = v.as<String>(); }
  } else if (!strcmp(t, "media")) {
    md.on = doc["on"] | 0; md.play = doc["play"] | 0;
    md.app = doc["app"] | "other"; md.name = doc["name"] | ""; md.ti = doc["ti"] | ""; md.ar = doc["ar"] | "";
    md.pos = doc["pos"] | 0.0f; md.dur = doc["dur"] | 0.0f; md.rx = millis();
    md.ly = doc["ly"][0] | ""; md.ly2 = doc["ly"][1] | ""; md.lyn = doc["lyn"] | -1.0f; md.lyc = doc["lyc"] | 0;
  } else if (!strcmp(t, "show")) {
    const char *name = doc["s"] | "";
    int s = screenByName(name);
    if (s >= 0) {
      unsigned long hold = doc["hold"] | 0UL;
      if (!autoRotate && !hold) {     // rotation off: this is now the panel to stay on
        holdScreen = -1; homeScreen = s;
      } else {                        // a timed jump, or (rotating) pinned until next/prev/auto
        holdScreen = s; holdUntil = hold ? millis() + hold * 1000UL : 0;
      }
      goScreen(s);
    } else if (!strcmp(name, "next") || !strcmp(name, "prev")) {
      holdScreen = -1;                // step, then keep rotating from there
      goScreen(stepScreen(currentScreen, name[0] == 'n' ? 1 : -1));
      homeScreen = currentScreen;
    } else holdScreen = -1;           // "auto" = back to rotation
  } else if (!strcmp(t, "cfg")) {
    if (doc["rot"].is<int>() && (doc["rot"].as<int>() & 3) != dispRot) {
      applyRotation(doc["rot"].as<int>()); prefs.putUChar("rot", dispRot);
    }
    if (doc["scr"].is<const char *>()) {
      String s = doc["scr"].as<String>() + ","; uint32_t m = 0; int a = 0, b;
      while ((b = s.indexOf(',', a)) >= 0) { int id = screenByName(s.substring(a, b).c_str()); if (id >= 0) m |= 1u << id; a = b + 1; }
      if (m) { scrMask = m; prefs.putUInt("scr", m); }
    }
    if (!doc["led"].isNull()) ledOn = doc["led"] | 1;
    if (!doc["auto"].isNull() && (bool)(doc["auto"] | 1) != autoRotate) {
      autoRotate = doc["auto"] | 1; prefs.putBool("auto", autoRotate);
      homeScreen = currentScreen;      // stop = stay on what's showing now
      holdScreen = -1;                 // either way, drop any pin from before
    }
  }
}

void feedByte(char c) {
  if (c == '\n' || c == '\r') {
    if (lineLen) { lineBuf[lineLen] = 0; handleMessage(lineBuf); lineLen = 0; }
  } else if (lineLen < LINE_MAX - 1) lineBuf[lineLen++] = c;
  else lineLen = 0;                    // overlong line: throw it away
}

void pcLinkBegin() {
  prefs.begin("desk", false);
  scrMask = prefs.getUInt("scr", 0xFFFFFFFF);
  autoRotate = prefs.getBool("auto", true);
  if (WiFi.status() == WL_CONNECTED) {
    udp.begin(PC_UDP_PORT);
    MDNS.begin("deskcompanion");       // agent can use deskcompanion.local
  }
}

void pcLinkPoll() {
  while (Serial.available()) feedByte((char)Serial.read());
  if (WiFi.status() == WL_CONNECTED) {
    int n;
    while ((n = udp.parsePacket()) > 0) {
      if (n >= LINE_MAX) { udp.clear(); continue; }
      int len = udp.read(lineBuf, LINE_MAX - 1); lineBuf[len] = 0; lineLen = 0;
      handleMessage(lineBuf);
    }
  }
  static unsigned long hello = 0;      // lets the agent find the right serial port
  if (millis() - hello > 3000) {
    hello = millis();
    Serial.printf("DESK hello ip=%s\n", WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString().c_str() : "-");
  }
}

/* ---------- Which screens can show right now -------------- */
bool screenAvailable(int s) {
  if (!(scrMask & (1u << s))) return false;
  switch (s) {
    case SCR_WEATHER:  return landscape() && WiFi.status() == WL_CONNECTED;  // scene is drawn for 320x172
    case SCR_CALENDAR: return strncmp(CAL_ICS_URL, "http", 4) == 0;
    case SCR_CLAUDE:   return fresh(cl.rx) && cl.on;
    case SCR_SYS:      return fresh(sy.rx);
    case SCR_MEDIA:    return fresh(md.rx) && md.on;
    case SCR_RIBBON:   return fresh(ribRx) && (ribDueN + ribUpN) > 0;
    case SCR_ART:      return artN > 0;
  }
  return true;
}

/* Onboard RGB LED: soft rose when a reminder is due, white blink
   while Claude waits on you (done), off otherwise.               */
void updateLed() {
  static unsigned long last = 0;
  if (millis() - last < 100) return;
  last = millis();
  uint8_t r = 0, g = 0, b = 0;
  if (ledOn && fresh(ribRx) && ribDueN) { r = 40; g = 14; b = 10; }
  else if (ledOn && fresh(cl.rx) && cl.st == "done" && (millis() / 600) % 2) { r = g = b = 18; }
  rgbLedWrite(RGB_LED_PIN, r, g, b);
}

/* ---------- Drawing helpers (u8g2 fonts) ------------------ */
int textW(const String &s) {
  int16_t x1, y1; uint16_t w, h;
  gfx->getTextBounds(s.c_str(), 0, 0, &x1, &y1, &w, &h);
  return w;
}

/* Cut to fit maxW, adding "..." */
String fit(String s, int maxW) {
  if (textW(s) <= maxW) return s;
  while (s.length() > 1 && textW(s + "...") > maxW) s.remove(s.length() - 1);
  return s + "...";
}

/* align: 0 left, 1 center, 2 right.  y = baseline */
void txt(const String &s, int x, int y, const uint8_t *font, uint16_t col, int align = 0, int maxW = 0) {
  gfx->setFont(font); gfx->setTextColor(col);
  String t = maxW ? fit(s, maxW) : s;
  int w = align ? textW(t) : 0;
  gfx->setCursor(align == 1 ? x - w / 2 : align == 2 ? x - w : x, y);
  gfx->print(t);
}

/* Word-wrap into at most `lines` lines; returns baseline after the last one */
int wrap(const String &s, int x, int y, int maxW, int lh, int lines, const uint8_t *font, uint16_t col) {
  gfx->setFont(font);
  String rest = s; rest.trim();
  for (int i = 0; i < lines && rest.length(); i++, y += lh) {
    int cut = rest.length();
    while (cut > 0 && textW(rest.substring(0, cut)) > maxW) {
      int sp = rest.lastIndexOf(' ', cut - 1);
      cut = sp > 0 ? sp : cut - 1;
    }
    if (cut <= 0) cut = 1;
    String part = rest.substring(0, cut);
    rest = rest.substring(cut); rest.trim();
    if (i == lines - 1 && rest.length()) part = fit(part + " " + rest, maxW);
    txt(part, x, y, font, col);
  }
  return y;
}

void bar(int x, int y, int w, int h, float frac, uint16_t col) {
  if (frac < 0) frac = 0; if (frac > 1) frac = 1;
  gfx->fillRect(x, y, w, h, P_LINE);
  gfx->fillRect(x, y, (int)(w * frac), h, col);
}

String fmtTok(double n) {
  char b[16];
  if (n >= 1e6)      snprintf(b, sizeof b, "%.1fM", n / 1e6);
  else if (n >= 1e3) snprintf(b, sizeof b, "%.1fk", n / 1e3);
  else               snprintf(b, sizeof b, "%d", (int)n);
  return b;
}

void header(const char *name, const String &right, uint16_t rightCol) {
  int W = gfx->width();
  txt(name, 8, 15, u8g2_font_helvB10_tf, P_ROSE);
  txt(right, W - 8, 15, u8g2_font_helvB10_tf, rightCol, 2);
  gfx->drawFastHLine(8, 21, W - 16, P_LINE);
}

void waitingFor(const char *what) {
  int W = gfx->width(), H = gfx->height();
  txt(what, W / 2, H / 2, u8g2_font_helvR10_tf, P_DIM, 1);
}

/* ============================================================
   SCREEN: Claude task progress
   ============================================================ */
void drawClaudeFrame() {
  int W = gfx->width(), H = gfx->height(); bool land = landscape();
  gfx->fillScreen(P_BG);
  if (!fresh(cl.rx)) { header("CLAUDE", "", P_DIM); waitingFor("Waiting for PC..."); return; }

  String st = cl.st; st.toUpperCase();
  header("CLAUDE", st, cl.st == "done" ? P_ROSE : P_TEXT);

  int y = wrap(cl.title.length() ? cl.title : "No task yet", 8, 36, W - 16, 14, land ? 1 : 2, u8g2_font_helvB10_tf, P_TEXT);

  /* elapsed: count up locally between messages while working */
  long el = cl.el + ((cl.st == "done" || cl.st == "idle") ? 0 : (long)((millis() - cl.rx) / 1000));
  char eb[16];
  if (el >= 3600) snprintf(eb, sizeof eb, "%ld:%02ld:%02ld", el / 3600, (el / 60) % 60, el % 60);
  else            snprintf(eb, sizeof eb, "%ld:%02ld", el / 60, el % 60);

  int tokX, tokY;
  if (land) {
    txt(eb, 8, y + 34, u8g2_font_logisoso32_tn, P_TEXT);
    tokX = W - 8; tokY = y + 6;
  } else {
    txt(eb, W / 2, y + 36, u8g2_font_logisoso32_tn, P_TEXT, 1);
    tokX = W - 8; tokY = y + 52;
  }
  /* tokens: label left of value, right-aligned column */
  const char *lab[3] = {"OUT", "CONTEXT", "TOTAL"};
  double val[3] = {cl.out, cl.ctx, cl.tot};
  int lx = land ? W - 120 : 8;
  for (int i = 0; i < 3; i++) {
    int ty = tokY + i * 15;
    txt(lab[i], lx, ty, u8g2_font_helvR10_tf, P_DIM);
    txt(fmtTok(val[i]), tokX, ty, u8g2_font_helvB10_tf, P_TEXT, 2);
  }

  /* plan progress */
  int py = land ? H - 40 : tokY + 56;
  float frac = cl.pt ? (float)cl.pd / cl.pt : 0;
  bar(8, py, W - 16, 4, frac, P_ROSE);
  String prog = cl.pt ? String(cl.pd) + "/" + String(cl.pt) : String("");
  txt(prog, W - 8, py + 17, u8g2_font_helvB10_tf, P_TEXT, 2);
  int progW = cl.pt ? textW(prog) + 10 : 0;
  if (land) txt(cl.step, 8, py + 17, u8g2_font_helvR10_tf, P_TEXT, 0, W - 16 - progW);
  else      wrap(cl.step, 8, py + 17, W - 16 - progW, 14, 3, u8g2_font_helvR10_tf, P_TEXT);

  if (cl.tool.length() && cl.st != "done")
    txt("> " + cl.tool, 8, H - 6, u8g2_font_helvR10_tf, P_DIM, 0, W - 16);
}

/* ============================================================
   SCREEN: CPU / GPU / RAM
   ============================================================ */
void gauge(int x, int y, int w, int h, const char *name, float util, float temp, const String &sub) {
  txt(name, x, y + 11, u8g2_font_helvB10_tf, P_DIM);
  if (temp >= 0) {
    char tb[12]; snprintf(tb, sizeof tb, "%.0f\xC2\xB0" "C", temp);   // UTF-8 degree sign
    txt(tb, x + w, y + 10, u8g2_font_helvB10_tf, temp >= 85 ? P_ROSE : P_TEXT, 2);
  }
  String u = util >= 0 ? String((int)(util + 0.5f)) : "--";
  txt(u, x, y + 42, u8g2_font_logisoso28_tn, P_TEXT);
  gfx->setFont(u8g2_font_logisoso28_tn);
  int uw = textW(u);
  txt("%", x + uw + 3, y + 42, u8g2_font_helvB10_tf, P_DIM);
  bar(x, y + h - 22, w, 4, util / 100.0f, util >= 90 ? P_ROSE : P_TEXT);
  txt(sub, x, y + h - 6, u8g2_font_helvR10_tf, P_DIM, 0, w);
}

void drawSysFrame() {
  int W = gfx->width(), H = gfx->height();
  gfx->fillScreen(P_BG);
  header("SYSTEM", "", P_DIM);
  if (!fresh(sy.rx)) { waitingFor("Waiting for PC..."); return; }
  const char *nm[3] = {"CPU", "GPU", "RAM"};
  float u[3] = {sy.cpu, sy.gpu, sy.ram}, t[3] = {sy.cpuT, sy.gpuT, sy.ramT};
  String s[3] = {sy.cpuS, sy.gpuS, sy.ramS};
  for (int i = 0; i < 3; i++) {
    if (landscape()) {
      int cw = (W - 16 - 2 * 12) / 3, x = 8 + i * (cw + 12);
      gauge(x, 28, cw, H - 32, nm[i], u[i], t[i], s[i]);
      if (i) gfx->drawFastVLine(x - 6, 32, H - 44, P_LINE);
    } else {
      int ch = (H - 28) / 3, y = 26 + i * ch;
      gauge(8, y, W - 16, ch - 4, nm[i], u[i], t[i], s[i]);
    }
  }
}

/* ============================================================
   SCREEN: Ribbon reminders (due now = notifications, then upcoming)
   ============================================================ */
void drawRibbonFrame() {
  int W = gfx->width(), H = gfx->height();
  gfx->fillScreen(P_BG);
  header("RIBBON", ribDueN ? String(ribDueN) + " DUE" : String("UP NEXT"), ribDueN ? P_ROSE : P_DIM);
  if (!fresh(ribRx)) { waitingFor("Waiting for PC..."); return; }
  int y = 40, row = 22, tw = 66;
  for (int pass = 0; pass < 2; pass++) {
    RibItem *it = pass ? ribUp : ribDue; int n = pass ? ribUpN : ribDueN;
    for (int i = 0; i < n && y < H - 4; i++, y += row) {
      uint16_t c = pass ? P_TEXT : P_ROSE;
      if (!pass) gfx->fillCircle(11, y - 4, 3, P_ROSE);
      txt(it[i].w, pass ? 8 : 18, y, u8g2_font_helvB10_tf, pass ? P_DIM : P_ROSE, 0, tw - 10);
      txt(it[i].x, 8 + tw, y, u8g2_font_helvR10_tf, c, 0, W - 16 - tw);
    }
    if (!pass && ribDueN && ribUpN) { gfx->drawFastHLine(8, y - row + 8, W - 16, P_LINE); y += 4; }
  }
}

/* ============================================================
   SCREEN: now playing (any app in the Windows media flyout)
   ============================================================ */
/* Brand icons from plain shapes, s = size in px, (cx, cy) = centre */
void mediaIcon(const String &app, int cx, int cy, int s) {
  int r = s / 2;
  if (app == "spotify") {
    gfx->fillCircle(cx, cy, r, C565(0x1D, 0xB9, 0x54));
    /* three arcs: tops of circles centred below the icon (0 deg = 3 o'clock, clockwise) */
    const float R[3] = {1.30f, 1.05f, 0.85f}, K[3] = {0.95f, 1.05f, 1.15f}, TH[3] = {0.17f, 0.15f, 0.13f}, SPAN[3] = {29, 30, 30};
    for (int i = 0; i < 3; i++)
      gfx->fillArc(cx, cy + (int)(K[i] * r), (int)(R[i] * r), (int)((R[i] - TH[i]) * r), 270 - SPAN[i], 270 + SPAN[i], P_BG);
  } else if (app == "youtube") {
    gfx->fillRoundRect(cx - r, cy - r * 7 / 10, s, s * 7 / 10, r * 4 / 10, C565(0xFF, 0x00, 0x00));
    gfx->fillTriangle(cx - r / 4, cy - r * 3 / 10, cx - r / 4, cy + r * 3 / 10 - 1, cx + r * 3 / 10, cy, RGB565_WHITE);
  } else if (app == "netflix") {
    uint16_t red = C565(0xE5, 0x09, 0x14); int w = s / 6, h = s * 8 / 10, x0 = cx - s * 3 / 10, x1 = cx + s * 3 / 10 - w, y0 = cy - h / 2;
    gfx->fillRect(x0, y0, w, h, red); gfx->fillRect(x1, y0, w, h, red);
    gfx->fillTriangle(x0, y0, x0 + w, y0, x1 + w, y0 + h, red);
    gfx->fillTriangle(x0, y0, x1, y0 + h, x1 + w, y0 + h, red);
  } else if (app == "twitch") {
    uint16_t pur = C565(0x91, 0x46, 0xFF);
    gfx->fillRoundRect(cx - r * 8 / 10, cy - r, s * 8 / 10, s * 8 / 10, r / 5, pur);
    gfx->fillTriangle(cx - r * 4 / 10, cy + r * 6 / 10 - 1, cx, cy + r * 6 / 10 - 1, cx - r * 4 / 10, cy + r, pur);
    gfx->fillRect(cx - r * 3 / 10, cy - r / 2, s / 10, r * 6 / 10, RGB565_WHITE);
    gfx->fillRect(cx + r / 10, cy - r / 2, s / 10, r * 6 / 10, RGB565_WHITE);
  } else if (app == "browser") {          // play button in a ring
    gfx->fillCircle(cx, cy, r, P_DIM); gfx->fillCircle(cx, cy, r - 3, P_BG);
    gfx->fillTriangle(cx - r / 4, cy - r * 4 / 10, cx - r / 4, cy + r * 4 / 10, cx + r * 4 / 10, cy, P_TEXT);
  } else {                                // music note
    gfx->fillCircle(cx, cy, r, P_ROSE);
    int hx = cx - r / 5, hy = cy + r / 3;
    gfx->fillCircle(hx, hy, r / 4, P_BG);
    gfx->fillRect(hx + r / 4 - 3, cy - r / 2, 3, hy - (cy - r / 2), P_BG);
    gfx->fillTriangle(hx + r / 4 - 3, cy - r / 2, hx + r / 4 + r / 3, cy - r / 4, hx + r / 4 - 3, cy - r / 6, P_BG);
  }
}

String fmtTime(float sec) {
  long t = sec < 0 ? 0 : (long)sec; char b[16];
  if (t >= 3600) snprintf(b, sizeof b, "%ld:%02ld:%02ld", t / 3600, (t / 60) % 60, t % 60);
  else           snprintf(b, sizeof b, "%ld:%02ld", t / 60, t % 60);
  return b;
}

void drawMediaFrame() {
  int W = gfx->width(), H = gfx->height(); bool land = landscape();
  gfx->fillScreen(P_BG);
  String nm = md.name.length() ? md.name : String("MEDIA"); nm.toUpperCase();
  header(nm.c_str(), md.play ? "PLAYING" : "PAUSED", md.play ? P_TEXT : P_DIM);
  if (!fresh(md.rx) || !md.on) { waitingFor("Nothing playing"); return; }

  float pos = md.pos + (md.play ? (millis() - md.rx) / 1000.0f : 0);
  if (md.dur > 0 && pos > md.dur) pos = md.dur;

  /* lyrics: the next line takes over on time, between messages */
  String cur = md.ly, nxt = md.ly2;
  if (md.lyn >= 0 && md.play && millis() - md.rx > md.lyn * 1000) { cur = nxt; nxt = ""; }
  bool words = md.ly.length() || md.ly2.length();

  int y;
  if (words) {                        // small title row, the words get the space
    if (land) {
      mediaIcon(md.app, 8 + 10, 38, 20);
      txt(md.ti, 34, 43, u8g2_font_helvB10_tf, P_DIM, 0, W - 42);
      y = 72;
    } else {
      mediaIcon(md.app, W / 2, 50, 40);
      y = wrap(md.ti, 8, 94, W - 16, 15, 2, u8g2_font_helvB10_tf, P_DIM);
      y += 24;
    }
    if (md.lyc) {                     // captions: one running block of the latest words
      wrap(cur, 8, y - 4, W - 16, 17, land ? 4 : 8, u8g2_font_helvB12_tf, P_TEXT);
    } else {
      y = wrap(cur.length() ? cur : String("..."), 8, y, W - 16, 19, land ? 2 : 4, u8g2_font_helvB14_tf,
               cur.length() ? P_TEXT : P_DIM);
      wrap(nxt, 8, y + 2, W - 16, 14, land ? 1 : 3, u8g2_font_helvR10_tf, P_DIM);
    }
  } else if (land) {
    mediaIcon(md.app, 8 + 24, 32 + 24, 48);
    y = wrap(md.ti, 68, 44, W - 76, 16, 2, u8g2_font_helvB12_tf, P_TEXT);
    txt(md.ar, 68, y + 2, u8g2_font_helvR10_tf, P_DIM, 0, W - 76);
  } else {
    mediaIcon(md.app, W / 2, 70, 64);
    y = wrap(md.ti, 8, 132, W - 16, 16, 3, u8g2_font_helvB12_tf, P_TEXT);
    wrap(md.ar, 8, y + 2, W - 16, 14, 2, u8g2_font_helvR10_tf, P_DIM);
  }
  int by = H - 30;
  if (md.dur > 0) {
    bar(8, by, W - 16, 4, pos / md.dur, P_TEXT);
    txt(fmtTime(pos), 8, by + 18, u8g2_font_helvB10_tf, P_DIM);
    txt(fmtTime(md.dur), W - 8, by + 18, u8g2_font_helvB10_tf, P_DIM, 2);
  } else {
    txt(fmtTime(pos), 8, by + 18, u8g2_font_helvB10_tf, P_DIM);   // live stream: no length
  }
}

/* ============================================================
   SCREEN: ASCII art, biggest monospace font that fits
   ============================================================ */
struct ArtFont { const uint8_t *f; int cw, ch; };
const ArtFont ART_FONTS[] = {
  {u8g2_font_10x20_mf, 10, 20}, {u8g2_font_9x15_mf, 9, 15}, {u8g2_font_8x13_mf, 8, 13},
  {u8g2_font_7x13_mf, 7, 13},   {u8g2_font_6x10_mf, 6, 10}, {u8g2_font_5x7_mf, 5, 7},
  {u8g2_font_4x6_mf, 4, 6},
};

void drawArtFrame() {
  int W = gfx->width(), H = gfx->height();
  gfx->fillScreen(P_BG);
  if (!artN) { waitingFor("No art loaded"); return; }
  int cols = 1;
  for (int i = 0; i < artN; i++) cols = max(cols, (int)artLines[i].length());
  const ArtFont *af = &ART_FONTS[6];
  for (auto &f : ART_FONTS) if (cols * f.cw <= W - 4 && artN * f.ch <= H - 4) { af = &f; break; }
  int x0 = (W - cols * af->cw) / 2, y0 = (H - artN * af->ch) / 2;
  gfx->setFont(af->f); gfx->setTextColor(P_TEXT);
  for (int i = 0; i < artN; i++) {
    gfx->setCursor(x0, y0 + (i + 1) * af->ch - (af->ch > 10 ? 4 : 1));
    gfx->print(artLines[i]);
  }
}
