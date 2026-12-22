// Lampu indikator ClassGate (ST-10). Kontrak: contracts/led.md.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <WebServer.h>
#include <WiFi.h>

#include "secrets.h"

struct Lamp {
  char code;
  uint8_t pin;
};

constexpr Lamp LAMPS[] = {{'G', 25}, {'Y', 26}, {'R', 27}};
constexpr uint32_t MAX_MS = 10000;
constexpr size_t MAX_BODY = 256;
constexpr uint32_t WIFI_RETRY_MS = 10000;
constexpr uint32_t WIFI_RESTART_MS = 300000;

WebServer server(80);
uint32_t lampSince = 0;
uint32_t lampMs = 0;
uint32_t wifiLostAt = 0;
uint32_t wifiRetryAt = 0;

void lampsOff() {
  for (const Lamp& lamp : LAMPS) digitalWrite(lamp.pin, LOW);
  lampMs = 0;
}

bool tokenMatches(const char* given) {
  const size_t expected = strlen(LED_TOKEN);
  if (given == nullptr || strlen(given) != expected) return false;
  uint8_t diff = 0;
  for (size_t i = 0; i < expected; i++) diff |= given[i] ^ LED_TOKEN[i];
  return diff == 0;
}

void handleLed() {
  const String& body = server.arg("plain");
  JsonDocument doc;
  if (body.length() > MAX_BODY || deserializeJson(doc, body)) {
    server.send(400);
    return;
  }
  if (!tokenMatches(doc["t"].as<const char*>())) {
    server.send(403);
    return;
  }
  const char* color = doc["c"].as<const char*>();
  const uint32_t ms = doc["ms"] | 1500U;
  if (color == nullptr || strlen(color) != 1 || ms == 0 || ms > MAX_MS) {
    server.send(400);
    return;
  }
  for (const Lamp& lamp : LAMPS) {
    if (lamp.code != color[0]) continue;
    lampsOff();
    digitalWrite(lamp.pin, HIGH);
    lampSince = millis();
    lampMs = ms;
    server.send(204);
    return;
  }
  server.send(400);
}

void handleHealth() {
  char reply[48];
  snprintf(reply, sizeof(reply), "{\"ok\":true,\"rssi\":%d}", static_cast<int>(WiFi.RSSI()));
  server.send(200, "application/json", reply);
}

void keepWifi() {
  const uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    wifiLostAt = now;
    return;
  }
  if (now - wifiLostAt > WIFI_RESTART_MS) ESP.restart();
  if (now - wifiRetryAt > WIFI_RETRY_MS) {
    wifiRetryAt = now;
    WiFi.reconnect();
  }
}

void setup() {
  Serial.begin(115200);
  for (const Lamp& lamp : LAMPS) pinMode(lamp.pin, OUTPUT);
  lampsOff();
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // hemat daya menambah jeda melebihi batas 300 ms
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  server.on("/led", HTTP_POST, handleLed);
  server.on("/health", HTTP_GET, handleHealth);
  server.begin();
}

void loop() {
  keepWifi();
  server.handleClient();
  if (lampMs != 0 && millis() - lampSince >= lampMs) lampsOff();
}
