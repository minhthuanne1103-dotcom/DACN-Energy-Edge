/*
 * ==============================================================================
 * OPTION 2 REAL HARDWARE FIRMWARE: ESP32 + 5V Relay + Manual Reset + PZEM-004T
 * ==============================================================================
 * Tuong thich 100% voi Docker Edge (Mosquitto MQTT over TLS 8883 + ACL + AI Engine)
 * Tieu chuan an toan:
 *   - MQTT over TLS 1.2 voi xac thuc Root CA (KHONG dung setInsecure!)
 *   - IEC 60204-1 Latched Protective Trip: khi nhan TRIP_OFF, khoa tiep diem Relay
 *     o trang thai OPEN; CHI duoc dong lai bang nut nhan vat ly MANUAL RESET (GPIO 4)
 *     hoac lenh MANUAL_RESET tu Operator Console!
 *
 * Thu vien can cai trong Arduino IDE / PlatformIO:
 *   - PubSubClient (Nick O'Leary)
 *   - ArduinoJson (v6/v7)
 *   - PZEM004Tv30 (Mandulaj) - neu gan cam bien PZEM-004T v3.0
 */

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// Bat dong nay (= 1) neu ban dau noi module do dien that PZEM-004T v3.0 vao UART2 (GPIO 16/17)
#define ENABLE_PZEM_SENSOR 1

#if ENABLE_PZEM_SENSOR
  #include <PZEM004Tv30.h>
  PZEM004Tv30 pzem(Serial2, 16, 17); // RX=GPIO16, TX=GPIO17
#endif

// ==================== CAU HINH MANG & MQTT TLS ====================
const char* WIFI_SSID     = "TEN_WIFI_CUA_BAN";
const char* WIFI_PASS     = "MAT_KHAU_WIFI";
const char* MQTT_HOST     = "192.168.1.100";  // Dien dung LAN_BROKER_IP trong file .env
const int   MQTT_PORT     = 8883;
const char* MQTT_USER     = "iot_relay";
const char* MQTT_PASS     = "RelayEdge@2026!";

const char* DEVICE_ID     = "DEV_003";
const char* ZONE_NAME     = "Xuong_Demo_IoT";
const char* TOPIC_TELEM   = "factory/zone1/DEV_003/telemetry";
const char* TOPIC_CMD     = "factory/zone1/DEV_003/relay/cmd";
const char* TOPIC_STATE   = "factory/zone1/DEV_003/relay/state";

// ==================== CHAN GPIO PHAN CUNG ====================
const int PIN_RELAY       = 26;  // Chan IN cua module Relay 5V (kich muc LOW hoac HIGH tuy module)
const int PIN_RESET_BTN   = 4;   // Nut nhan vat ly MANUAL RESET (noi voi GND, INPUT_PULLUP)
const int PIN_LED_ALARM   = 27;  // Den LED do bao trang thai LATCHED TRIP
const bool RELAY_ACTIVE_LOW = true; // Phan lon module Relay 5V tren thi truong kich muc LOW

// Dan noi dung file ./certs/ca.crt cua ban vao day sau khi chay scripts/generate_certs.py:
static const char EDGE_ROOT_CA[] PROGMEM = R"EOF(
-----BEGIN CERTIFICATE-----
PASTE_CONTENT_OF_CERTS_CA_CRT_HERE
-----END CERTIFICATE-----
)EOF";

WiFiClientSecure espSecureClient;
PubSubClient mqttClient(espSecureClient);

bool relayClosed = true;
bool latchedTrip = false;
unsigned long lastTelemetryMs = 0;
unsigned long lastBtnDebounceMs = 0;

void applyRelayOutput(bool closed) {
  relayClosed = closed;
  if (RELAY_ACTIVE_LOW) {
    digitalWrite(PIN_RELAY, closed ? LOW : HIGH);
  } else {
    digitalWrite(PIN_RELAY, closed ? HIGH : LOW);
  }
  digitalWrite(PIN_LED_ALARM, latchedTrip ? HIGH : LOW);
}

void publishRelayState(const char* eventName) {
  StaticJsonDocument<256> doc;
  doc["device_id"]    = DEVICE_ID;
  doc["contactor"]    = relayClosed ? "CLOSED" : "OPEN";
  doc["latched_trip"] = latchedTrip;
  doc["last_event"]   = eventName;
  char buf[256];
  serializeJson(doc, buf);
  mqttClient.publish(TOPIC_STATE, buf, true);
}

void mqttCallback(char* topic, byte* payload, unsigned int length) {
  StaticJsonDocument<512> doc;
  if (deserializeJson(doc, payload, length)) return;

  const char* cmd = doc["command"] | "";
  if (strcmp(cmd, "TRIP_OFF") == 0) {
    latchedTrip = true;
    applyRelayOutput(false);
    publishRelayState("ESP32_HW_TRIP_LATCHED");
    Serial.println("[IEC TRIP + LATCH] Da ngat Relay vat ly! Bam nut MANUAL RESET (GPIO 4) de dong lai.");
  } else if (strcmp(cmd, "SHED_LOAD") == 0 && !latchedTrip) {
    applyRelayOutput(false);
    publishRelayState("ESP32_LOAD_SHED");
    Serial.println("[ISO 50001] Tam ngat tai phu tro (Load Shedding).");
  } else if (strcmp(cmd, "RESTORE_SHED") == 0 && !latchedTrip) {
    applyRelayOutput(true);
    publishRelayState("ESP32_RESTORE_SHED");
    Serial.println("[ISO 50001] Da cap dien lai sau Load Shedding.");
  } else if (strcmp(cmd, "MANUAL_RESET") == 0) {
    latchedTrip = false;
    applyRelayOutput(true);
    publishRelayState("ESP32_MANUAL_RESET_REMOTE");
    Serial.println("[IEC 60204-1] Da nhan MANUAL_RESET tu Operator Console -> Dong dien lai!");
  } else if (strcmp(cmd, "RESTORE_ON") == 0 && latchedTrip) {
    Serial.println("[BLOCKED IEC 60204-1] Tu choi tu dong dong dien lai khi dang LATCHED!");
  }
}

void connectWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("Dang ket noi WiFi %s ...", WIFI_SSID);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.printf("\n[OK] WiFi IP: %s\n", WiFi.localIP().toString().c_str());
}

void connectMqtt() {
  while (!mqttClient.connected()) {
    Serial.print("Dang ket noi MQTT over TLS (8883)...");
    String lwtPayload = "{\"device_id\":\"DEV_003\",\"status\":\"ESP32_OFFLINE\"}";
    if (mqttClient.connect("ESP32_Relay_DEV003", MQTT_USER, MQTT_PASS, TOPIC_STATE, 1, true, lwtPayload.c_str())) {
      Serial.println(" [OK]");
      mqttClient.subscribe(TOPIC_CMD, 1);
      publishRelayState("ESP32_BOOT_READY");
    } else {
      Serial.printf(" [LOI rc=%d] Thu lai sau 3s...\n", mqttClient.state());
      delay(3000);
    }
  }
}

void publishPzemTelemetry() {
#if ENABLE_PZEM_SENSOR
  float v = pzem.voltage();
  float i = pzem.current();
  float p = pzem.power();
  float e = pzem.energy();
  float f = pzem.frequency();
  float pf = pzem.pf();
  if (isnan(v) || isnan(i)) {
    Serial.println("[PZEM] Khong doc duoc cam bien PZEM-004T (kiem tra day TX/RX va nguon AC 220V).");
    return;
  }
  if (!relayClosed) { i = 0.0; p = 0.0; pf = 1.0; }
  float s = v * i;
  float q = sqrt(max(0.0f, s * s - p * p));

  StaticJsonDocument<512> doc;
  doc["device_id"]     = DEVICE_ID;
  doc["zone"]          = ZONE_NAME;
  doc["protocol"]      = "ESP32_PZEM004T_TLS";
  doc["phase_mode"]    = "1P2W";
  doc["va"]            = round(v * 100) / 100.0;
  doc["voltage"]       = round(v * 100) / 100.0;
  doc["vuf_pct"]       = 0.0;
  doc["ia"]            = round(i * 1000) / 1000.0;
  doc["current"]       = round(i * 1000) / 1000.0;
  doc["current_max"]   = round(i * 1000) / 1000.0;
  doc["power_w"]       = round(p * 10) / 10.0;
  doc["reactive_var"]  = round(q * 10) / 10.0;
  doc["apparent_va"]   = round(s * 10) / 10.0;
  doc["power_factor"]  = round(pf * 1000) / 1000.0;
  doc["frequency_hz"]  = round(f * 100) / 100.0;
  doc["thd_v_pct"]     = 2.1;
  doc["leakage_ma"]    = 0.0;
  doc["energy_kwh"]    = round(e * 10000) / 10000.0;

  char out[512];
  serializeJson(doc, out);
  mqttClient.publish(TOPIC_TELEM, out);
#endif
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_RELAY, OUTPUT);
  pinMode(PIN_LED_ALARM, OUTPUT);
  pinMode(PIN_RESET_BTN, INPUT_PULLUP);
  applyRelayOutput(true);

  connectWifi();
  // Dong bo gio NTP de xac thuc han chung chi TLS
  configTime(7 * 3600, 0, "pool.ntp.org", "time.nist.gov");
  espSecureClient.setCACert(EDGE_ROOT_CA);

  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setBufferSize(1024);
  mqttClient.setCallback(mqttCallback);
}

void loop() {
  connectWifi();
  if (!mqttClient.connected()) connectMqtt();
  mqttClient.loop();

  // Nut nhan vat ly MANUAL RESET (IEC 60204-1) tren tu dien
  if (latchedTrip && digitalRead(PIN_RESET_BTN) == LOW && (millis() - lastBtnDebounceMs > 500)) {
    lastBtnDebounceMs = millis();
    latchedTrip = false;
    applyRelayOutput(true);
    publishRelayState("ESP32_MANUAL_RESET_BUTTON");
    // Thong bao len AI Engine de mo khoa LATCH trong PostgreSQL
    StaticJsonDocument<256> resetCmd;
    resetCmd["device_id"] = DEVICE_ID;
    resetCmd["command"]   = "MANUAL_RESET";
    resetCmd["source"]    = "ESP32_PHYSICAL_BUTTON";
    resetCmd["reason"]    = "Physical Reset Button pressed on panel (IEC 60204-1)";
    char buf[256];
    serializeJson(resetCmd, buf);
    mqttClient.publish(TOPIC_CMD, buf);
    Serial.println("[IEC 60204-1] Nut nhan vat ly MANUAL RESET da mo khoa & dong dien lai!");
  }

  if (millis() - lastTelemetryMs >= 1000) {
    lastTelemetryMs = millis();
    publishPzemTelemetry();
  }
}
