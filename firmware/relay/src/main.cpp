// LIGHTINGALE relay (gateway) firmware — Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262)
//
// Listens on LoRa 433 MHz for LIGHTINGALE frames and bridges them to the
// FastAPI backend ("the internet side") over Wi-Fi / a 4G hotspot:
//
//   SOS  ->  ACK RECEIVED_BY_RELAY  ->  POST /api/v1/relay/frames
//            -> 200: ACK DELIVERED_TO_RESCUE
//            -> 401/403/422: ACK REJECTED
//            -> network/5xx: store in NVS queue, ACK FORWARDED, retry later
//   CANCEL / HEARTBEAT -> POST /api/v1/relay/frames (no ACK defined in v1)
//   own health -> POST /api/v1/relay/heartbeat every LG_HEARTBEAT_INTERVAL_S
//
// Frames are forwarded byte-for-byte. The relay never rewrites an SOS (the
// optional MIC covers TTL too), so multi-hop repeaters must forward verbatim.

#include <Arduino.h>
#include <RadioLib.h>
#include <U8g2lib.h>
#include <WiFi.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <HTTPClient.h>
#include <Preferences.h>
#include <time.h>

#include <lg_board.h>
#include <lightingale_protocol.h>

#if __has_include("secrets.h")
#include "secrets.h"
#else
#error "Missing include/secrets.h — copy include/secrets.example.h to include/secrets.h and edit it."
#endif

namespace {

constexpr char FW_VERSION[] = "1.0.0";
constexpr uint32_t HTTP_TIMEOUT_MS = 5000;
constexpr uint32_t FLUSH_PERIOD_MS = 15000;
constexpr uint32_t WIFI_RETRY_MS = 10000;
constexpr uint32_t QUEUE_ITEM_FRESH_MS = 15UL * 60UL * 1000UL;  // ACK only recent queued SOS
constexpr int Q_MAX = 12;

U8G2_SSD1306_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE, lgcfg::PIN_OLED_SCL, lgcfg::PIN_OLED_SDA);
SX1262 radio = new Module(lgcfg::PIN_LORA_NSS, lgcfg::PIN_LORA_DIO1, lgcfg::PIN_LORA_RST, lgcfg::PIN_LORA_BUSY);
Preferences prefs;

volatile bool rxFlag = false;
void onRadioRx() { rxFlag = true; }

bool radioReady = false;
uint8_t relayId[3] = {0, 0, 0};

struct QueuedFrame {
  uint8_t data[lg::MAX_SOS_FRAME_BYTES];
  size_t len = 0;
  int8_t rssi = -127;
  int8_t snr = 0;
  uint32_t epoch = 0;  // unix seconds when queued (0 if clock was not set)
  uint32_t ms = 0;     // millis() when queued, for freshness without a clock
};
QueuedFrame queueBuf[Q_MAX];
int qCount = 0;

struct Stats {
  uint32_t sosRx = 0;
  uint32_t acksTx = 0;
  uint32_t delivered = 0;   // HTTP 2xx for an SOS
  uint32_t queued = 0;      // SOS stored for later delivery
  uint32_t flushed = 0;     // queued frames later accepted by backend
  uint32_t rejected = 0;    // server said 4xx
  uint32_t badFrames = 0;
  uint32_t cancellations = 0;
  uint32_t heartbeats = 0;
  uint16_t lastHttp = 0;    // last HTTP status (0 = none yet)
} stats;

uint16_t batMv = 0;
uint8_t batPct = 0;
uint16_t solarMv = 0;
uint32_t lastBatteryMs = 0;
uint32_t lastHeartbeatMs = 0;
uint32_t lastFlushMs = 0;
uint32_t lastWifiRetryMs = 0;
uint32_t lastOledMs = 0;
uint32_t lastRadioRetryMs = 0;
bool heartbeatDue = true;
bool flushDue = true;
bool ntpStarted = false;
bool lastWifiUp = false;
int16_t lastRssi = 0;
int8_t lastSnr = 0;

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

int clampInt(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

int hexVal(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

bool parseHex3(const char* hex, uint8_t out[3]) {
  if (strlen(hex) != 6) return false;
  for (int i = 0; i < 3; ++i) {
    const int hi = hexVal(hex[i * 2]);
    const int lo = hexVal(hex[i * 2 + 1]);
    if (hi < 0 || lo < 0) return false;
    out[i] = static_cast<uint8_t>((hi << 4) | lo);
  }
  return true;
}

uint32_t nowEpoch() {
  const time_t t = time(nullptr);
  return t > 1700000000 ? static_cast<uint32_t>(t) : 0;
}

String toHex(const uint8_t* data, size_t len) {
  String out;
  out.reserve(len * 2);
  for (size_t i = 0; i < len; ++i) {
    char b[3];
    snprintf(b, sizeof(b), "%02x", data[i]);
    out += b;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Persistent store-and-forward queue (NVS string, one "hex,rssi,snr,epoch" per line)
// ---------------------------------------------------------------------------

void saveQueue() {
  String out;
  out.reserve(1600);
  for (int i = 0; i < qCount; ++i) {
    if (i > 0) out += '\n';
    out += toHex(queueBuf[i].data, queueBuf[i].len);
    out += ',';
    out += String(static_cast<int>(queueBuf[i].rssi));
    out += ',';
    out += String(static_cast<int>(queueBuf[i].snr));
    out += ',';
    out += String(static_cast<unsigned long>(queueBuf[i].epoch));
  }
  prefs.putString("frames", out);
}

void loadQueue() {
  qCount = 0;
  String in = prefs.getString("frames", "");
  int start = 0;
  while (start < static_cast<int>(in.length()) && qCount < Q_MAX) {
    int end = in.indexOf('\n', start);
    if (end < 0) end = in.length();
    String line = in.substring(start, end);
    start = end + 1;
    const int c1 = line.indexOf(',');
    const int c2 = line.indexOf(',', c1 + 1);
    const int c3 = line.indexOf(',', c2 + 1);
    if (c1 <= 0 || c2 < 0 || c3 < 0) continue;
    const String hex = line.substring(0, c1);
    if (hex.length() < 16 || hex.length() > lg::MAX_SOS_FRAME_BYTES * 2 || (hex.length() % 2) != 0) continue;
    QueuedFrame& f = queueBuf[qCount];
    f.len = hex.length() / 2;
    bool ok = true;
    for (size_t i = 0; i < f.len; ++i) {
      const int hi = hexVal(hex[i * 2]);
      const int lo = hexVal(hex[i * 2 + 1]);
      if (hi < 0 || lo < 0) {
        ok = false;
        break;
      }
      f.data[i] = static_cast<uint8_t>((hi << 4) | lo);
    }
    if (!ok) continue;
    f.rssi = static_cast<int8_t>(clampInt(line.substring(c1 + 1, c2).toInt(), -128, 127));
    f.snr = static_cast<int8_t>(clampInt(line.substring(c2 + 1, c3).toInt(), -128, 127));
    f.epoch = static_cast<uint32_t>(line.substring(c3 + 1).toInt());
    f.ms = millis();
    qCount++;
  }
}

bool queueAdd(const uint8_t* data, size_t len, int rssi, int snr) {
  if (qCount >= Q_MAX || len > lg::MAX_SOS_FRAME_BYTES) return false;
  QueuedFrame& f = queueBuf[qCount];
  memcpy(f.data, data, len);
  f.len = len;
  f.rssi = static_cast<int8_t>(clampInt(rssi, -128, 127));
  f.snr = static_cast<int8_t>(clampInt(snr, -128, 127));
  f.epoch = nowEpoch();
  f.ms = millis();
  qCount++;
  saveQueue();
  return true;
}

void queueRemoveAt(int idx) {
  if (idx < 0 || idx >= qCount) return;
  for (int i = idx; i < qCount - 1; ++i) queueBuf[i] = queueBuf[i + 1];
  qCount--;
  saveQueue();
}

// ---------------------------------------------------------------------------
// HTTP (Wi-Fi uplink)
// ---------------------------------------------------------------------------

int httpPostJson(const char* path, const String& body) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  const String url = String(LG_BACKEND_URL) + path;
  HTTPClient http;
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);

  WiFiClient plain;
  WiFiClientSecure secure;
  bool began = false;
  if (url.startsWith("https://")) {
    secure.setInsecure();  // pilot v1: encrypts but does not pin; see README
    began = http.begin(secure, url);
  } else {
    began = http.begin(plain, url);
  }
  if (!began) {
    stats.lastHttp = 0;
    return -2;
  }
  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Relay-Token", LG_RELAY_TOKEN);
  const int code = http.POST(body);
  http.end();
  stats.lastHttp = code > 0 ? static_cast<uint16_t>(code) : 0;
  return code;
}

int postFrame(const uint8_t* frame, size_t len, int rssi, int snr, int hop) {
  String body;
  body.reserve(160 + len * 2);
  body = "{\"relay_id\":\"";
  body += LG_RELAY_ID;
  body += "\",\"frame\":\"";
  body += toHex(frame, len);
  body += "\",\"rssi\":";
  body += String(rssi);
  body += ",\"snr\":";
  body += String(snr);  // integer part; LoRa SNR is reported with 0.5 dB steps
  body += ".0";
  body += ",\"hop_count\":";
  body += String(hop);
  body += "}";
  return httpPostJson("/api/v1/relay/frames", body);
}

int postHeartbeat() {
  String body;
  body.reserve(180);
  body = "{\"node_id\":\"";
  body += LG_RELAY_ID;
  body += "\",\"name\":\"";
  body += LG_RELAY_NAME;
  body += "\",\"battery_pct\":";
  body += String(static_cast<unsigned>(batPct));
  body += ",\"battery_mv\":";
  body += String(batMv);
  body += ",\"solar_mv\":";
  body += String(solarMv);
  body += ",\"queue_len\":";
  body += String(qCount);
  body += ",\"internet_up\":true}";
  return httpPostJson("/api/v1/relay/heartbeat", body);
}

// ---------------------------------------------------------------------------
// Radio
// ---------------------------------------------------------------------------

bool initRadio() {
  const ConfigLoRa_t cfg = lgcfg::loraConfig();
  int16_t state = radio.begin(cfg);
  if (state != RADIOLIB_ERR_NONE) {
    Serial.printf("LoRa init failed: %d\n", state);
    return false;
  }
  radio.setPacketReceivedAction(onRadioRx);
  state = radio.startReceive();
  return state == RADIOLIB_ERR_NONE;
}

void sendAck(const lg::SosFrame& sos, uint8_t status, int rssi, int snr) {
  if (!radioReady) return;
  lg::AckFrame ack;
  ack.ttl = 1;
  ack.msg_id = sos.msg_id;
  memcpy(ack.device_id, sos.device_id, 3);
  memcpy(ack.relay_id, relayId, 3);
  ack.status = status;
  ack.hop_count = 1;
  ack.rssi = static_cast<int8_t>(clampInt(rssi, -128, 127));
  ack.snr = static_cast<int8_t>(clampInt(snr, -128, 127));
  ack.timestamp = nowEpoch();

  uint8_t buf[lg::ACK_BYTES];
  const size_t n = lg::encodeAck(ack, buf, sizeof(buf));
  if (n == 0) return;
  const int16_t state = radio.transmit(buf, n);
  radio.startReceive();
  if (state == RADIOLIB_ERR_NONE) {
    stats.acksTx++;
  } else {
    Serial.printf("ACK TX failed: %d\n", state);
  }
}

void handleSos(const uint8_t* frame, size_t len, const lg::SosFrame& sos, int rssi, int snr) {
  stats.sosRx++;
  Serial.printf("SOS msg=%u dev=%02X%02X%02X rssi=%d snr=%d text_len=%u\n", sos.msg_id, sos.device_id[0],
                sos.device_id[1], sos.device_id[2], rssi, snr, sos.text_len);

  // 1) Acknowledge reception immediately so the sender stops retrying.
  sendAck(sos, lg::ACK_RECEIVED_BY_RELAY, rssi, snr);

  // 2) Forward verbatim to the bridge.
  const int code = postFrame(frame, len, rssi, snr, 1);
  if (code >= 200 && code < 300) {
    stats.delivered++;
    sendAck(sos, lg::ACK_DELIVERED_TO_RESCUE, rssi, snr);
    Serial.printf("SOS forwarded, HTTP %d -> ACK delivered\n", code);
  } else if (code >= 400 && code < 500) {
    stats.rejected++;
    sendAck(sos, lg::ACK_REJECTED, rssi, snr);
    Serial.printf("SOS rejected by backend, HTTP %d -> ACK rejected\n", code);
  } else {
    // No uplink or server error: keep the frame in NVS until the link is back.
    if (queueAdd(frame, len, rssi, snr)) {
      stats.queued++;
      sendAck(sos, lg::ACK_FORWARDED, rssi, snr);
      Serial.println("SOS queued (no uplink) -> ACK forwarded");
    } else {
      stats.rejected++;
      sendAck(sos, lg::ACK_REJECTED, rssi, snr);
      Serial.println("SOS dropped: queue full -> ACK rejected");
    }
  }
}

void handleRadioFrame(const uint8_t* buf, size_t len, float rssiF, float snrF) {
  const uint8_t version = static_cast<uint8_t>((buf[0] >> lg::VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(buf[0] & lg::TYPE_MASK);
  if (version != lg::PROTOCOL_VERSION) {
    stats.badFrames++;
    return;
  }
  const int rssi = static_cast<int>(lroundf(rssiF));
  const int snr = static_cast<int>(lroundf(snrF));
  lastRssi = static_cast<int16_t>(rssi);
  lastSnr = static_cast<int8_t>(clampInt(snr, -128, 127));

  if (type == lg::FRAME_SOS) {
    lg::SosFrame sos;
    if (lg::decodeSos(buf, len, sos) != lg::PARSE_OK) {
      stats.badFrames++;
      return;
    }
    handleSos(buf, len, sos, rssi, snr);
  } else if (type == lg::FRAME_CANCEL) {
    lg::CancelFrame cancel;
    if (lg::decodeCancel(buf, len, cancel) != lg::PARSE_OK) {
      stats.badFrames++;
      return;
    }
    stats.cancellations++;
    const int code = postFrame(buf, len, rssi, snr, 1);
    if (code >= 200 && code < 300) {
      Serial.printf("CANCEL forwarded, HTTP %d\n", code);
    } else if (!(code >= 400 && code < 500)) {
      if (queueAdd(buf, len, rssi, snr)) {
        stats.queued++;
        Serial.println("CANCEL queued");
      }
    }
  } else if (type == lg::FRAME_HEARTBEAT) {
    lg::HeartbeatFrame hb;
    if (lg::decodeHeartbeat(buf, len, hb) != lg::PARSE_OK) return;
    stats.heartbeats++;
    postFrame(buf, len, rssi, snr, 1);  // stale telemetry is not queued
  } else {
    // ACK and unknown types are ignored: relays never ACK ACKs.
    stats.badFrames++;
  }
}

void flushQueue() {
  if (qCount == 0 || WiFi.status() != WL_CONNECTED) return;
  int attempts = 0;
  int i = 0;
  while (i < qCount && attempts < 2) {  // at most 2 HTTP posts per cycle, keeps RX responsive
    attempts++;
    const uint8_t* data = queueBuf[i].data;
    const size_t len = queueBuf[i].len;
    const int rssi = queueBuf[i].rssi;
    const int snr = queueBuf[i].snr;
    const uint32_t epoch = queueBuf[i].epoch;
    const uint32_t ms = queueBuf[i].ms;
    const int code = postFrame(data, len, rssi, snr, 1);
    if (code >= 200 && code < 300) {
      uint8_t copy[lg::MAX_SOS_FRAME_BYTES];
      memcpy(copy, data, len);
      queueRemoveAt(i);
      stats.flushed++;
      const uint32_t now = millis();
      const bool fresh = (epoch != 0 && nowEpoch() != 0) ? (nowEpoch() >= epoch && nowEpoch() - epoch < 900UL)
                                                         : (now - ms < QUEUE_ITEM_FRESH_MS);
      if (fresh && (copy[0] & lg::TYPE_MASK) == lg::FRAME_SOS) {
        lg::SosFrame sos;
        if (lg::decodeSos(copy, len, sos) == lg::PARSE_OK) {
          sendAck(sos, lg::ACK_DELIVERED_TO_RESCUE, rssi, snr);
        }
      }
      Serial.printf("queue flushed %d -> HTTP %d (left %d)\n", i, code, qCount);
      continue;
    }
    if (code >= 400 && code < 500) {
      queueRemoveAt(i);
      stats.rejected++;
      Serial.printf("queue item rejected, HTTP %d\n", code);
      continue;
    }
    break;  // still offline / server error: try again next cycle
  }
}

// ---------------------------------------------------------------------------
// Display
// ---------------------------------------------------------------------------

void renderOled(bool force = false) {
  const uint32_t now = millis();
  if (!force && now - lastOledMs < 500) return;
  lastOledMs = now;

  const bool wifiUp = WiFi.status() == WL_CONNECTED;
  char line[32];
  u8g2.clearBuffer();
  u8g2.setFont(u8g2_font_6x10_tf);

  u8g2.drawStr(0, 9, "LIGHTINGALE RELAY");
  if (wifiUp) {
    snprintf(line, sizeof(line), "WiFi %s", WiFi.localIP().toString().c_str());
  } else {
    snprintf(line, sizeof(line), "WiFi connecting...");
  }
  u8g2.drawStr(0, 19, line);
  snprintf(line, sizeof(line), "Q %d SOS %lu OK %lu", qCount, static_cast<unsigned long>(stats.sosRx),
           static_cast<unsigned long>(stats.delivered));
  u8g2.drawStr(0, 29, line);
  snprintf(line, sizeof(line), "HTTP %u FL %lu REJ %lu", static_cast<unsigned>(stats.lastHttp),
           static_cast<unsigned long>(stats.flushed), static_cast<unsigned long>(stats.rejected));
  u8g2.drawStr(0, 39, line);
  if (solarMv > 0) {
    snprintf(line, sizeof(line), "BAT %u%% %u.%02uV S %u.%01uV", static_cast<unsigned>(batPct),
             static_cast<unsigned>(batMv / 1000), static_cast<unsigned>((batMv % 1000) / 10),
             static_cast<unsigned>(solarMv / 1000), static_cast<unsigned>((solarMv % 1000) / 100));
  } else {
    snprintf(line, sizeof(line), "BAT %u%% %u.%02uV S --", static_cast<unsigned>(batPct),
             static_cast<unsigned>(batMv / 1000), static_cast<unsigned>((batMv % 1000) / 10));
  }
  u8g2.drawStr(0, 49, line);
  if (!radioReady) {
    snprintf(line, sizeof(line), "LoRa: INIT ERR");
  } else {
    snprintf(line, sizeof(line), "RX %d dBm SNR %d", static_cast<int>(lastRssi), static_cast<int>(lastSnr));
  }
  u8g2.drawStr(0, 59, line);
  u8g2.sendBuffer();
}

void updateBattery() {
  batMv = lgcfg::readBatteryMillivolts();
  batPct = lgcfg::batteryPercent(batMv);
  solarMv = lgcfg::readSolarMillivolts();
}

}  // namespace

void setup() {
  lgcfg::powerPeripheralsOn();
  Serial.begin(115200);
  pinMode(lgcfg::PIN_LED, OUTPUT);
  lgcfg::ledWrite(false);

  u8g2.begin();
  u8g2.setFont(u8g2_font_6x10_tf);
  u8g2.clearBuffer();
  u8g2.drawStr(0, 12, "LIGHTINGALE RELAY");
  u8g2.drawStr(0, 26, "booting...");
  u8g2.sendBuffer();

  if (!parseHex3(LG_RELAY_ID, relayId)) {
    Serial.println("LG_RELAY_ID must be 6 hex chars; using 000001");
    relayId[1] = 0x00;
    relayId[2] = 0x01;
  }
  Serial.printf("LIGHTINGALE relay %s id=%s name=%s\n", FW_VERSION, LG_RELAY_ID, LG_RELAY_NAME);

  lgcfg::setupBatteryAdc();
  updateBattery();

  prefs.begin("lgq", false);
  loadQueue();
  Serial.printf("queued frames restored from NVS: %d\n", qCount);

  radioReady = initRadio();
  if (radioReady) {
    Serial.println("LoRa RX started: 433.0 MHz SF9 BW125 CR4/5 sync 0x12 20 dBm");
  }

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(LG_WIFI_SSID, LG_WIFI_PASSWORD);
  Serial.printf("WiFi connecting to %s\n", LG_WIFI_SSID);

  renderOled(true);
}

void loop() {
  const uint32_t now = millis();

  // ---- Wi-Fi state transitions -------------------------------------------
  const bool wifiUp = WiFi.status() == WL_CONNECTED;
  if (wifiUp && !lastWifiUp) {
    Serial.printf("WiFi connected, IP %s\n", WiFi.localIP().toString().c_str());
    if (!ntpStarted) {
      ntpStarted = true;
      configTime(0, 0, "pool.ntp.org", "time.google.com");
    }
    heartbeatDue = true;
    flushDue = true;
  }
  lastWifiUp = wifiUp;
  lgcfg::ledWrite(wifiUp);

  if (!wifiUp && now - lastWifiRetryMs >= WIFI_RETRY_MS) {
    lastWifiRetryMs = now;
    WiFi.reconnect();
  }

  // ---- Retry radio init (e.g. SX1262 not ready yet) ----------------------
  if (!radioReady && now - lastRadioRetryMs >= 3000) {
    lastRadioRetryMs = now;
    radioReady = initRadio();
    if (radioReady) Serial.println("LoRa init OK on retry");
  }

  // ---- LoRa receive -------------------------------------------------------
  if (radioReady && rxFlag) {
    rxFlag = false;
    uint8_t buf[64];
    const size_t len = radio.getPacketLength();
    if (len > 0 && len <= sizeof(buf)) {
      const int16_t state = radio.readData(buf, len);
      if (state == RADIOLIB_ERR_NONE) {
        const float rssi = radio.getRSSI();
        const float snr = radio.getSNR();
        radio.startReceive();
        handleRadioFrame(buf, len, rssi, snr);
      } else {
        radio.startReceive();
      }
    } else {
      radio.startReceive();
    }
  }

  // ---- Own heartbeat ------------------------------------------------------
  if (wifiUp && heartbeatDue) {
    heartbeatDue = false;
    lastHeartbeatMs = now;
    const int code = postHeartbeat();
    Serial.printf("heartbeat HTTP %d (q=%d)\n", code, qCount);
  } else if (wifiUp && now - lastHeartbeatMs >= static_cast<uint32_t>(LG_HEARTBEAT_INTERVAL_S) * 1000UL) {
    lastHeartbeatMs = now;
    const int code = postHeartbeat();
    Serial.printf("heartbeat HTTP %d (q=%d)\n", code, qCount);
  }

  // ---- Flush store-and-forward queue -------------------------------------
  if (wifiUp && (flushDue || now - lastFlushMs >= FLUSH_PERIOD_MS)) {
    flushDue = false;
    lastFlushMs = now;
    flushQueue();
  }

  // ---- Battery / solar (once a minute) -----------------------------------
  if (now - lastBatteryMs >= 60000) {
    lastBatteryMs = now;
    updateBattery();
  }

  renderOled();
  delay(2);
}
