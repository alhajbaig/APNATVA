# APNATVA — SAATHI Hardware Companion (Phase 8)

ESP32 Wi-Fi companion node displaying live APNATVA state (SOS alerts, reminders, Voice Companion text, and caregiver updates) over HTTP polling (`GET /api/saathi/state?code=APN-XXXX`).

## Wiring Summary

| Component Pin | ESP32 Pin | Notes |
| --- | --- | --- |
| OLED `VCC` | `3.3V` | Check module label (`3.3V` / `5V`) |
| OLED `GND` | `GND` | Common ground |
| OLED `SDA` | `GPIO 21` | I2C Data (`0x3C`, `128x64`) |
| OLED `SCL` | `GPIO 22` | I2C Clock |
| LED `+` | `GPIO 2` | Through 220Ω resistor to `GND` |
| Buzzer `+` | `GPIO 4` | Active buzzer (`-` to `GND`) |

## Required Arduino IDE Libraries

Install via **Sketch → Include Library → Manage Libraries**:
1. **ArduinoJson** (by Benoit Blanchon)
2. **Adafruit GFX Library**
3. **Adafruit SSD1306**

*(Built into ESP32 board core: `WiFi.h`, `HTTPClient.h`, `Wire.h`.)*

## Find Your Laptop's Local IP

- **Windows:** run `ipconfig` → copy **IPv4 Address** under Wi-Fi / Hotspot (e.g., `192.168.1.42`).
- **macOS / Linux:** run `ifconfig` or `hostname -I` → copy the `192.168.x.x` address.

Paste it into `iot/saathi_node/saathi_node.ino`:

```cpp
const char* SERVER_URL = "http://192.168.1.42:5000";
const char* ELDER_CODE = "APN-XXXX";
```
