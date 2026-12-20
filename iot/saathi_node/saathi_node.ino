/*
 * APNATVA (अपनात्व) — Phase 8+: SAATHI ESP32 Companion Node
 * WITH Offline Fallback + Local Flash (NVS) Alarm Engine
 *
 * Hardware: ESP32 DevKit + 0.96" I2C OLED (SSD1306 128x64) + LED + Active Buzzer
 * Zero DHT11 / temperature / humidity sensors.
 *
 * Pinout:
 *   OLED SDA  -> GPIO 21
 *   OLED SCL  -> GPIO 22
 *   OLED VCC  -> 3.3V (or 5V if module supports)
 *   OLED GND  -> GND
 *   LED (+)   -> GPIO 2  (via 220-ohm resistor to GND; mirrors built-in LED)
 *   Buzzer(+) -> GPIO 4  (negative to GND)
 *
 * Required Arduino IDE Libraries:
 *   1. ArduinoJson         (by Benoit Blanchon)
 *   2. Adafruit GFX Library
 *   3. Adafruit SSD1306
 *   (WiFi.h, HTTPClient.h, Wire.h, Preferences.h are built into ESP32 Arduino core)
 */

#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>

// ===================== CONFIG BLOCK (EDIT THESE) =====================
const char* WIFI_SSID     = "YOUR_WIFI_OR_HOTSPOT_NAME";
const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";
const char* SERVER_URL    = "http://192.168.1.100:5000"; // Laptop IP from ipconfig/ifconfig
const char* ELDER_CODE    = "APN-XXXX";                  // Elder's unique Login ID
// =====================================================================

#define OLED_SDA      21
#define OLED_SCL      22
#define OLED_WIDTH    128
#define OLED_HEIGHT   64
#define OLED_ADDR     0x3C

#define LED_PIN       2
#define BUZZER_PIN    4

#define MAX_CACHED_MEDS         12
#define OFFLINE_FAIL_THRESHOLD  3
#define OFFLINE_ALARM_WINDOW_MS 120000UL  // Ring local alarm for up to 2 min per due dose

const unsigned long POLL_INTERVAL_MS    = 1500;
const unsigned long OFFLINE_TICK_MS     = 1000;
const unsigned long WIFI_RETRY_MS       = 15000;

Adafruit_SSD1306 display(OLED_WIDTH, OLED_HEIGHT, &Wire, -1);
Preferences prefs;

// Cached medicine entry stored in RAM + NVS flash
struct CachedMed {
  String name;
  String hhmm; // "HH:MM" 24-hour IST
  bool taken;
};

CachedMed cachedMeds[MAX_CACHED_MEDS];
int cachedMedCount = 0;
String lastSavedScheduleJson = "";

// Offline clock state (synced from server_epoch + tz_offset — NO external NTP required)
unsigned long syncedEpochSec = 0;
unsigned long syncedAtMillis = 0;
long tzOffsetSec = 19800L; // Default IST +05:30

// Live polled / offline state
String currentMode  = "idle";
String currentLine1 = "SAATHI READY";
String currentLine2 = "Connecting...";
String currentLed   = "off";
bool currentBuzzer  = false;
long lastNotifId    = -1;

// Offline fallback state
int consecutiveFails       = 0;
bool isOfflineMode         = false;
bool offlineAlarmActive    = false;
unsigned long offlineAlarmStartedAt = 0;
String offlineAlarmMedName = "";
String offlineAlarmTime    = "";
String lastOfflineAlarmKey = ""; // "dayIndex_HH:MM_name" to avoid repeat ringing

// Non-blocking timers
unsigned long lastPollAt      = 0;
unsigned long lastOfflineTick = 0;
unsigned long lastWifiRetryAt = 0;
unsigned long lastBlinkAt     = 0;
bool blinkState               = false;
bool oneShotBlinkActive       = false;
unsigned long oneShotBlinkEnd = 0;

// -------------------------------------------------------------------
// Clock & NVS Flash Helpers
// -------------------------------------------------------------------
bool hasValidClock() {
  return syncedEpochSec > 1700000000UL;
}

unsigned long currentLocalEpoch() {
  if (!hasValidClock()) return 0;
  unsigned long elapsedSec = (millis() - syncedAtMillis) / 1000UL;
  return syncedEpochSec + elapsedSec + (unsigned long)tzOffsetSec;
}

void formatLocalClock(String& hhmmOut, unsigned long& dayIndexOut) {
  unsigned long localEpoch = currentLocalEpoch();
  if (localEpoch == 0) {
    hhmmOut = "--:--";
    dayIndexOut = 0;
    return;
  }
  dayIndexOut = localEpoch / 86400UL;
  unsigned long secInDay = localEpoch % 86400UL;
  int hr = (int)(secInDay / 3600UL);
  int mn = (int)((secInDay % 3600UL) / 60UL);
  char buf[6];
  snprintf(buf, sizeof(buf), "%02d:%02d", hr, mn);
  hhmmOut = String(buf);
}

void parseScheduleIntoRam(JsonArrayConst arr) {
  cachedMedCount = 0;
  for (JsonObjectConst item : arr) {
    if (cachedMedCount >= MAX_CACHED_MEDS) break;
    cachedMeds[cachedMedCount].name  = String((const char*)(item["name"] | "Medicine"));
    cachedMeds[cachedMedCount].hhmm  = String((const char*)(item["time"] | "09:00"));
    cachedMeds[cachedMedCount].taken = item["taken"] | false;
    cachedMedCount++;
  }
}

void saveStateToNvs(unsigned long epochUtc, long tzOff, const String& schedJson) {
  prefs.putULong("epoch", epochUtc);
  prefs.putLong("tz", tzOff);
  if (schedJson.length() > 2 && schedJson != lastSavedScheduleJson) {
    prefs.putString("sched", schedJson);
    lastSavedScheduleJson = schedJson;
    Serial.println("[NVS] Schedule cached to flash.");
  }
}

void loadStateFromNvs() {
  unsigned long savedEpoch = prefs.getULong("epoch", 0);
  long savedTz             = prefs.getLong("tz", 19800L);
  String savedSched        = prefs.getString("sched", "[]");
  lastSavedScheduleJson    = savedSched;
  lastOfflineAlarmKey      = prefs.getString("lastAlarm", "");

  if (savedEpoch > 1700000000UL) {
    syncedEpochSec = savedEpoch;
    syncedAtMillis = millis();
    tzOffsetSec    = savedTz;
    Serial.printf("[NVS] Restored clock epoch=%lu tz=%ld\n", savedEpoch, savedTz);
  }

  DynamicJsonDocument doc(2048);
  if (!deserializeJson(doc, savedSched) && doc.is<JsonArray>()) {
    parseScheduleIntoRam(doc.as<JsonArrayConst>());
    Serial.printf("[NVS] Restored %d cached medicine(s).\n", cachedMedCount);
  }
}

// -------------------------------------------------------------------
// OLED Rendering
// -------------------------------------------------------------------
void drawWrappedText(int x, int y, int maxCharsPerLine, const String& text, int maxLines) {
  int len = text.length();
  int start = 0;
  int linesDrawn = 0;

  while (start < len && linesDrawn < maxLines) {
    int end = min(start + maxCharsPerLine, len);
    if (end < len) {
      int lastSpace = text.lastIndexOf(' ', end);
      if (lastSpace > start) end = lastSpace;
    }
    String line = text.substring(start, end);
    line.trim();
    display.setCursor(x, y + linesDrawn * 10);
    display.println(line);
    start = end;
    while (start < len && text.charAt(start) == ' ') start++;
    linesDrawn++;
  }
}

void renderOled() {
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);

  if (currentMode == "sos") {
    display.fillRect(0, 0, OLED_WIDTH, 20, SSD1306_WHITE);
    display.setTextColor(SSD1306_BLACK);
    display.setTextSize(1);
    display.setCursor(16, 6);
    display.println("!! EMERGENCY SOS !!");
    display.setTextColor(SSD1306_WHITE);
    display.setTextSize(2);
    display.setCursor(6, 30);
    display.println("Alert!");
    display.setTextSize(1);
    display.setCursor(6, 52);
    display.println(currentLine2);
  } else if (currentMode == "offline_alarm") {
    display.fillRect(0, 0, OLED_WIDTH, 18, SSD1306_WHITE);
    display.setTextColor(SSD1306_BLACK);
    display.setTextSize(1);
    display.setCursor(10, 5);
    display.println("OFFLINE MED ALARM");
    display.setTextColor(SSD1306_WHITE);
    display.setTextSize(1);
    drawWrappedText(0, 26, 21, currentLine1, 2);
    display.setCursor(0, 50);
    display.println(currentLine2);
  } else if (currentMode == "offline") {
    display.setTextSize(1);
    display.setCursor(0, 2);
    display.println(currentLine1);
    display.drawLine(0, 14, OLED_WIDTH, 14, SSD1306_WHITE);
    drawWrappedText(0, 24, 21, currentLine2, 2);
    display.setCursor(0, 54);
    display.printf("NVS cached: %d meds", cachedMedCount);
  } else if (currentMode == "reminder") {
    display.setTextSize(1);
    display.setCursor(0, 2);
    display.println(currentLine1);
    display.drawLine(0, 14, OLED_WIDTH, 14, SSD1306_WHITE);
    drawWrappedText(0, 22, 21, currentLine2, 3);
    display.setCursor(0, 54);
    display.println("Please respond on app");
  } else if (currentMode == "voice") {
    display.setTextSize(1);
    display.setCursor(0, 2);
    display.println(currentLine1);
    display.drawLine(0, 14, OLED_WIDTH, 14, SSD1306_WHITE);
    drawWrappedText(0, 20, 21, currentLine2, 4);
  } else if (currentMode == "notification") {
    display.setTextSize(1);
    display.setCursor(0, 2);
    display.println("NEW UPDATE");
    display.drawLine(0, 14, OLED_WIDTH, 14, SSD1306_WHITE);
    drawWrappedText(0, 22, 21, currentLine2, 4);
  } else {
    display.setTextSize(1);
    display.setCursor(0, 4);
    display.println(currentLine1);
    display.drawLine(0, 16, OLED_WIDTH, 16, SSD1306_WHITE);

    int nl = currentLine2.indexOf('\n');
    if (nl >= 0) {
      String rowA = currentLine2.substring(0, nl);
      String rowB = currentLine2.substring(nl + 1);
      rowA.trim();
      rowB.trim();
      display.setCursor(0, 26);
      display.println(rowA);
      display.setCursor(0, 39);
      display.println(rowB);
    } else {
      drawWrappedText(0, 26, 21, currentLine2, 2);
    }
    display.setCursor(0, 54);
    display.print("ID: ");
    display.println(ELDER_CODE);
  }

  display.display();
}

// -------------------------------------------------------------------
// Non-Blocking LED & Buzzer Patterns
// -------------------------------------------------------------------
void updateOutputs() {
  unsigned long now = millis();

  if (currentMode == "sos") {
    // Urgent fast blink + continuous beep pattern (180ms toggle)
    if (now - lastBlinkAt >= 180) {
      lastBlinkAt = now;
      blinkState = !blinkState;
      digitalWrite(LED_PIN, blinkState ? HIGH : LOW);
      digitalWrite(BUZZER_PIN, (currentBuzzer && blinkState) ? HIGH : LOW);
    }
    return;
  }

  if (currentMode == "offline_alarm") {
    // Gentle double-pulse alarm pattern for local flash medicine alarm
    unsigned long phase = now % 2000;
    bool beepOn = (phase < 160) || (phase >= 320 && phase < 480);
    digitalWrite(LED_PIN, (phase < 1000) ? HIGH : LOW);
    digitalWrite(BUZZER_PIN, beepOn ? HIGH : LOW);
    return;
  }

  // Buzzer strictly silent outside SOS / offline alarm
  digitalWrite(BUZZER_PIN, LOW);

  if (currentLed == "solid") {
    digitalWrite(LED_PIN, HIGH);
  } else if (oneShotBlinkActive) {
    if (now < oneShotBlinkEnd) {
      digitalWrite(LED_PIN, HIGH);
    } else {
      oneShotBlinkActive = false;
      digitalWrite(LED_PIN, LOW);
    }
  } else {
    digitalWrite(LED_PIN, LOW);
  }
}

// -------------------------------------------------------------------
// Offline Local Clock + NVS Medicine Alarm Engine
// -------------------------------------------------------------------
void evaluateOfflineMode() {
  unsigned long nowMs = millis();

  // Auto-stop local alarm after OFFLINE_ALARM_WINDOW_MS (2 minutes)
  if (offlineAlarmActive && (nowMs - offlineAlarmStartedAt >= OFFLINE_ALARM_WINDOW_MS)) {
    offlineAlarmActive = false;
    currentMode = "offline";
  }

  String hhmmNow;
  unsigned long dayIdx = 0;
  formatLocalClock(hhmmNow, dayIdx);

  // Check cached schedule for due untaken medicine
  if (hasValidClock() && !offlineAlarmActive) {
    for (int i = 0; i < cachedMedCount; i++) {
      if (cachedMeds[i].taken) continue;
      if (cachedMeds[i].hhmm == hhmmNow) {
        String key = String(dayIdx) + "_" + cachedMeds[i].hhmm + "_" + cachedMeds[i].name;
        if (key != lastOfflineAlarmKey) {
          lastOfflineAlarmKey = key;
          prefs.putString("lastAlarm", key);
          offlineAlarmActive = true;
          offlineAlarmStartedAt = nowMs;
          offlineAlarmMedName = cachedMeds[i].name;
          offlineAlarmTime = cachedMeds[i].hhmm;

          currentMode = "offline_alarm";
          currentLine1 = offlineAlarmMedName;
          currentLine2 = "Due @ " + offlineAlarmTime + " (Offline)";
          currentLed = "blink";
          currentBuzzer = true;
          renderOled();
          Serial.printf("[OFFLINE ALARM] %s @ %s\n", offlineAlarmMedName.c_str(), offlineAlarmTime.c_str());
          return;
        }
      }
    }
  }

  if (offlineAlarmActive) return;

  // Calm offline status screen showing local IST clock & next cached dose
  String nextInfo = "No cached meds";
  if (cachedMedCount > 0) {
    int chosen = -1;
    for (int i = 0; i < cachedMedCount; i++) {
      if (!cachedMeds[i].taken && (hhmmNow == "--:--" || cachedMeds[i].hhmm >= hhmmNow)) {
        chosen = i;
        break;
      }
    }
    if (chosen < 0) {
      for (int i = 0; i < cachedMedCount; i++) {
        if (!cachedMeds[i].taken) { chosen = i; break; }
      }
    }
    if (chosen >= 0) {
      nextInfo = "Next: " + cachedMeds[chosen].name + " @ " + cachedMeds[chosen].hhmm;
    } else {
      nextInfo = "All meds taken!";
    }
  }

  String l1 = "OFFLINE  " + hhmmNow + " IST";
  bool changed = (currentMode != "offline" || currentLine1 != l1 || currentLine2 != nextInfo);
  currentMode = "offline";
  currentLine1 = l1;
  currentLine2 = nextInfo;
  currentLed = "off";
  currentBuzzer = false;
  if (changed) renderOled();
}

// -------------------------------------------------------------------
// Wi-Fi & Online Polling (Non-Blocking Fallback)
// -------------------------------------------------------------------
void startWiFiNonBlocking() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  lastWifiRetryAt = millis();
}

void markPollFailure() {
  consecutiveFails++;
  if (consecutiveFails >= OFFLINE_FAIL_THRESHOLD && !isOfflineMode) {
    isOfflineMode = true;
    Serial.println("[NET] Entering Offline Fallback mode (using NVS schedule).");
    evaluateOfflineMode();
  }
}

void pollBackendState() {
  if (WiFi.status() != WL_CONNECTED) {
    markPollFailure();
    if (millis() - lastWifiRetryAt >= WIFI_RETRY_MS) {
      Serial.println("[WIFI] Retrying connection in background...");
      WiFi.disconnect();
      startWiFiNonBlocking();
    }
    return;
  }

  HTTPClient http;
  String url = String(SERVER_URL) + "/api/saathi/state?code=" + String(ELDER_CODE);
  http.setTimeout(3500);
  http.begin(url);

  int httpCode = http.GET();
  if (httpCode != HTTP_CODE_OK) {
    Serial.printf("HTTP %d from %s\n", httpCode, url.c_str());
    http.end();
    markPollFailure();
    return;
  }

  String payload = http.getString();
  http.end();

  DynamicJsonDocument doc(3072);
  DeserializationError err = deserializeJson(doc, payload);
  if (err) {
    Serial.print("JSON error: ");
    Serial.println(err.c_str());
    markPollFailure();
    return;
  }

  // Online poll succeeded — reset offline state!
  if (isOfflineMode) {
    Serial.println("[NET] Back online — resuming live APNATVA sync.");
  }
  consecutiveFails = 0;
  isOfflineMode = false;
  offlineAlarmActive = false;

  // Sync local clock & cache schedule in NVS flash
  unsigned long srvEpoch = doc["server_epoch"] | 0UL;
  long srvTz             = doc["tz_offset"] | 19800L;
  if (srvEpoch > 1700000000UL) {
    syncedEpochSec = srvEpoch;
    syncedAtMillis = millis();
    tzOffsetSec    = srvTz;
  }
  if (doc.containsKey("schedule") && doc["schedule"].is<JsonArray>()) {
    JsonArrayConst schedArr = doc["schedule"].as<JsonArrayConst>();
    parseScheduleIntoRam(schedArr);
    String schedJson;
    serializeJson(schedArr, schedJson);
    saveStateToNvs(srvEpoch, srvTz, schedJson);
  }

  String nextMode   = String((const char*)(doc["mode"]  | "idle"));
  String nextLine1  = String((const char*)(doc["line1"] | "SAATHI READY"));
  String nextLine2  = String((const char*)(doc["line2"] | ""));
  String nextLed    = String((const char*)(doc["led"]   | "off"));
  bool nextBuzzer   = doc["buzzer"] | false;
  long nextNotifId  = doc["notif_id"] | -1L;

  if (nextMode == "notification" && nextNotifId > 0 && nextNotifId != lastNotifId) {
    lastNotifId = nextNotifId;
    oneShotBlinkActive = true;
    oneShotBlinkEnd = millis() + 450;
  }

  bool changed = (nextMode != currentMode || nextLine1 != currentLine1 || nextLine2 != currentLine2);
  currentMode   = nextMode;
  currentLine1  = nextLine1;
  currentLine2  = nextLine2;
  currentLed    = nextLed;
  currentBuzzer = nextBuzzer;

  if (changed) {
    renderOled();
    Serial.printf("[%s] %s | %s\n", currentMode.c_str(), currentLine1.c_str(), currentLine2.c_str());
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);
  digitalWrite(LED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);

  prefs.begin("saathi", false);
  loadStateFromNvs();

  Wire.begin(OLED_SDA, OLED_SCL);
  if (!display.begin(SSD1306_SWITCHCAPVCC, OLED_ADDR)) {
    Serial.println("SSD1306 OLED not found at 0x3C! Check wiring.");
    while (true) {
      digitalWrite(LED_PIN, HIGH);
      delay(200);
      digitalWrite(LED_PIN, LOW);
      delay(200);
    }
  }

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(10, 22);
  display.println("Booting SAATHI...");
  display.setCursor(10, 38);
  display.printf("NVS cached: %d meds", cachedMedCount);
  display.display();

  startWiFiNonBlocking();
  int attempts = 0;
  while (WiFi.status() != WL_CONNECTED && attempts < 18) {
    delay(350);
    Serial.print(".");
    attempts++;
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("Wi-Fi Connected! IP: ");
    Serial.println(WiFi.localIP());
    pollBackendState();
  } else {
    Serial.println("[WIFI] Offline at boot — activating NVS fallback immediately.");
    isOfflineMode = true;
    evaluateOfflineMode();
  }
  lastPollAt = millis();
  lastOfflineTick = millis();
}

void loop() {
  updateOutputs();

  unsigned long now = millis();
  if (now - lastPollAt >= POLL_INTERVAL_MS) {
    lastPollAt = now;
    pollBackendState();
  }
  if (isOfflineMode && (now - lastOfflineTick >= OFFLINE_TICK_MS)) {
    lastOfflineTick = now;
    evaluateOfflineMode();
  }
}
