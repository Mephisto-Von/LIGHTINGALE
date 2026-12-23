// LIGHTINGALE dongle firmware — Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262)
//
// Bridges an Android phone (BLE GATT) to a LoRa 433 MHz relay:
//   phone --BLE write--> RX char --> pending queue --> SX1262 433 MHz SF9
//   phone <--BLE notify-- TX char <-- matching ACK frames <-- SX1262
//
// The dongle never modifies SOS bytes: it validates the frame with the shared
// header and transmits it verbatim. An SOS is retried up to 3 times until any
// ACK from a relay echoes its device_id + msg_id; CANCEL frames stop after 2
// sends. ACK frames are always forwarded to the connected phone, so the phone
// sees both "received by relay" and "delivered to Rescue 1122" ACKs.
//
// BLE GATT (see docs/protocol.md):
//   service 6c696768-7469-6e67-616c-650000000001
//   RX      ...0002  write / write-no-response : one complete LIGHTINGALE frame
//   TX      ...0003  notify + read             : raw ACK frames (18 bytes)
//   STATUS  ...0004  read + notify             : "LGSTAT1 fw=... bat=... ..."

#include <Arduino.h>
#include <RadioLib.h>
#include <U8g2lib.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

#include <lg_board.h>
#include <lightingale_protocol.h>

namespace {

constexpr char FW_VERSION[] = "1.0.0";

// Must match lg_protocol/constants.py.
constexpr char BLE_SERVICE_UUID[] = "6c696768-7469-6e67-616c-650000000001";
constexpr char BLE_RX_CHAR_UUID[] = "6c696768-7469-6e67-616c-650000000002";
constexpr char BLE_TX_CHAR_UUID[] = "6c696768-7469-6e67-616c-650000000003";
constexpr char BLE_STATUS_CHAR_UUID[] = "6c696768-7469-6e67-616c-650000000004";

U8G2_SSD1306_128X64_NONAME_F_HW_I2C u8g2(U8G2_R0, U8X8_PIN_NONE, lgcfg::PIN_OLED_SCL, lgcfg::PIN_OLED_SDA);
SX1262 radio = new Module(lgcfg::PIN_LORA_NSS, lgcfg::PIN_LORA_DIO1, lgcfg::PIN_LORA_RST, lgcfg::PIN_LORA_BUSY);

// ---------------------------------------------------------------------------
// Radio receive flag (set from the DIO1 interrupt)
// ---------------------------------------------------------------------------

volatile bool rxFlag = false;
void onRadioRx() { rxFlag = true; }

bool radioReady = false;
int16_t radioInitState = 0;
uint32_t lastRadioRetryMs = 0;

// ---------------------------------------------------------------------------
// BLE state
// ---------------------------------------------------------------------------

BLEServer* bleServer = nullptr;
BLECharacteristic* rxChar = nullptr;
BLECharacteristic* txChar = nullptr;
BLECharacteristic* statusChar = nullptr;
volatile bool bleRestartAdv = false;

constexpr uint8_t INBOX_SLOTS = 4;
struct Incoming {
  uint8_t data[64];
  size_t len;
};
Incoming inbox[INBOX_SLOTS];
volatile uint8_t inHead = 0;
volatile uint8_t inTail = 0;

class ServerCallbacks : public BLEServerCallbacks {
  void onConnect(BLEServer*) override { bleRestartAdv = false; }
  void onDisconnect(BLEServer*) override { bleRestartAdv = true; }
};

class RxCallbacks : public BLECharacteristicCallbacks {
  void onWrite(BLECharacteristic* c) override {
    std::string v = c->getValue();
    if (v.empty() || v.size() > sizeof(inbox[0].data)) return;
    uint8_t next = (inHead + 1) % INBOX_SLOTS;
    if (next == inTail) return;  // inbox full: drop; phone retries
    memcpy(inbox[inHead].data, v.data(), v.size());
    inbox[inHead].len = v.size();
    inHead = next;
  }
};

// ---------------------------------------------------------------------------
// Pending transmit queue
// ---------------------------------------------------------------------------

constexpr uint8_t MAX_PENDING = 8;
constexpr uint8_t SOS_ATTEMPTS = 3;
constexpr uint8_t CANCEL_ATTEMPTS = 2;
constexpr uint32_t SOS_RETRY_MS = 6000;
constexpr uint32_t CANCEL_RETRY_MS = 1500;
constexpr uint32_t GIVE_UP_MS = 25000;

struct Pending {
  bool used = false;
  uint8_t frame[lg::MAX_SOS_FRAME_BYTES];
  size_t len = 0;
  uint8_t type = 0;
  uint8_t deviceId[3] = {0, 0, 0};
  uint16_t msgId = 0;
  bool wantsAck = false;
  uint8_t attempts = 0;
  uint8_t maxAttempts = 1;
  uint32_t lastTxMs = 0;
  uint32_t createdAtMs = 0;
};
Pending pending[MAX_PENDING];

struct Stats {
  uint32_t txOk = 0;
  uint32_t txFail = 0;
  uint32_t acksRx = 0;
  uint32_t rejects = 0;
  int16_t lastRssi = 0;
  int8_t lastSnr = 0;
  uint8_t lastAckStatus = 0xFF;
} stats;

enum EnqueueResult : uint8_t {
  ENQ_OK = 0,
  ENQ_INVALID = 2,
  ENQ_FULL = 3,
  ENQ_DUP = 4,
};

uint8_t errCode = 0;  // 0 ok, 1 radio init failed, 2 bad phone frame, 3 tx queue full
uint16_t batMv = 0;
uint8_t batPct = 0;
uint16_t solarMv = 0;
uint32_t lastBatteryMs = 0;
uint32_t lastOledMs = 0;
uint32_t lastStatusMs = 0;
uint32_t lastStatusNotifyMs = 0;
uint32_t lastRetryBleMs = 0;
String chipSuffix = "000000";

EnqueueResult enqueueFrame(const uint8_t* data, size_t len) {
  if (len < 8 || len > lg::MAX_SOS_FRAME_BYTES) return ENQ_INVALID;
  const uint8_t version = static_cast<uint8_t>((data[0] >> lg::VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(data[0] & lg::TYPE_MASK);
  if (version != lg::PROTOCOL_VERSION) return ENQ_INVALID;

  uint8_t deviceId[3] = {0, 0, 0};
  uint16_t msgId = 0;
  if (type == lg::FRAME_SOS) {
    lg::SosFrame s;
    if (lg::decodeSos(data, len, s) != lg::PARSE_OK) return ENQ_INVALID;
    memcpy(deviceId, s.device_id, 3);
    msgId = s.msg_id;
  } else if (type == lg::FRAME_CANCEL) {
    lg::CancelFrame c;
    if (lg::decodeCancel(data, len, c) != lg::PARSE_OK) return ENQ_INVALID;
    memcpy(deviceId, c.device_id, 3);
    msgId = c.msg_id;
  } else {
    return ENQ_INVALID;  // phones only send SOS or CANCEL
  }

  Pending* slot = nullptr;
  for (auto& p : pending) {
    if (!p.used) {
      if (slot == nullptr) slot = &p;
      continue;
    }
    if (p.len == len && memcmp(p.frame, data, len) == 0) return ENQ_DUP;
  }
  if (slot == nullptr) return ENQ_FULL;

  slot->used = true;
  memcpy(slot->frame, data, len);
  slot->len = len;
  slot->type = type;
  memcpy(slot->deviceId, deviceId, 3);
  slot->msgId = msgId;
  slot->wantsAck = (type == lg::FRAME_SOS);
  slot->maxAttempts = slot->wantsAck ? SOS_ATTEMPTS : CANCEL_ATTEMPTS;
  slot->attempts = 0;
  slot->lastTxMs = 0;
  slot->createdAtMs = millis();
  return ENQ_OK;
}

bool initRadio() {
  const ConfigLoRa_t cfg = lgcfg::loraConfig();
  radioInitState = radio.begin(cfg);  // TCXO 1.6 V default applied on DIO3
  if (radioInitState != RADIOLIB_ERR_NONE) return false;
  radio.setPacketReceivedAction(onRadioRx);
  radioInitState = radio.startReceive();
  return radioInitState == RADIOLIB_ERR_NONE;
}

void forwardAckToPhone(const uint8_t* buf, size_t len) {
  if (txChar == nullptr) return;
  if (bleServer == nullptr || bleServer->getConnectedCount() == 0) return;
  txChar->setValue(std::string(reinterpret_cast<const char*>(buf), len));
  txChar->notify();
}

void handleRadioFrame(const uint8_t* buf, size_t len, float rssi, float snr) {
  lg::AckFrame ack;
  if (lg::decodeAck(buf, len, ack) != lg::PARSE_OK) return;  // dongles only act on ACKs

  stats.acksRx++;
  stats.lastRssi = static_cast<int16_t>(lroundf(rssi));
  stats.lastSnr = static_cast<int8_t>(lroundf(snr));
  stats.lastAckStatus = ack.status;

  // Any ACK for a pending SOS stops further retries. Forward every ACK to the
  // phone: a relay may send RECEIVED_BY_RELAY first and DELIVERED_TO_RESCUE
  // later, and the phone should see both.
  for (auto& p : pending) {
    if (p.used && p.wantsAck && p.msgId == ack.msg_id &&
        memcmp(p.deviceId, ack.device_id, 3) == 0) {
      p.used = false;
    }
  }
  forwardAckToPhone(buf, len);
}

void servicePending() {
  if (!radioReady) return;
  const uint32_t now = millis();
  for (auto& p : pending) {
    if (!p.used) continue;

    const uint32_t gap = p.wantsAck ? SOS_RETRY_MS : CANCEL_RETRY_MS;
    const bool due = (p.attempts == 0) || (p.attempts < p.maxAttempts && now - p.lastTxMs >= gap);
    if (!due) {
      if (p.attempts >= p.maxAttempts && now - p.lastTxMs >= GIVE_UP_MS) {
        p.used = false;  // no ACK heard after all attempts
      }
      continue;
    }

    const int16_t state = radio.transmit(p.frame, p.len);
    radio.startReceive();  // blocking TX leaves the radio in standby
    p.attempts++;
    p.lastTxMs = now;
    if (state == RADIOLIB_ERR_NONE) {
      stats.txOk++;
    } else {
      stats.txFail++;
    }
    // CANCEL has no ACK in protocol v1; transmit a second copy for redundancy.
    if (!p.wantsAck && p.attempts >= p.maxAttempts) p.used = false;
    break;  // one air transmission per loop pass keeps BLE responsive
  }
}

uint8_t pendingCount() {
  uint8_t n = 0;
  for (const auto& p : pending) {
    if (p.used) n++;
  }
  return n;
}

String buildStatus() {
  String s;
  s.reserve(128);
  s += "LGSTAT1";
  s += " fw="; s += FW_VERSION;
  s += " bat="; s += String(batPct);
  s += " mv="; s += String(batMv);
  s += " sol="; s += String(solarMv);
  s += " q="; s += String(pendingCount());
  s += " tx="; s += String(stats.txOk);
  s += " ack="; s += String(stats.acksRx);
  s += " rssi="; s += String(stats.lastRssi);
  s += " snr="; s += String(stats.lastSnr);
  s += " err="; s += String(errCode);
  return s;
}

void updateStatusCharacteristic() {
  if (statusChar == nullptr) return;
  const String s = buildStatus();
  statusChar->setValue(std::string(s.c_str(), s.length()));
  const uint32_t now = millis();
  if (bleServer != nullptr && bleServer->getConnectedCount() > 0 &&
      now - lastStatusNotifyMs >= 2000) {
    lastStatusNotifyMs = now;
    statusChar->notify();
  }
}

void updateBattery() {
  batMv = lgcfg::readBatteryMillivolts();
  batPct = lgcfg::batteryPercent(batMv);
  solarMv = lgcfg::readSolarMillivolts();
}

void renderOled(bool force = false) {
  const uint32_t now = millis();
  if (!force && now - lastOledMs < 500) return;
  lastOledMs = now;

  const bool connected = bleServer != nullptr && bleServer->getConnectedCount() > 0;
  char line[32];
  u8g2.clearBuffer();
  u8g2.setFont(u8g2_font_6x10_tf);

  u8g2.drawStr(0, 9, "LIGHTINGALE DONGLE");
  snprintf(line, sizeof(line), "BLE: %s", connected ? "connected" : "advertising");
  u8g2.drawStr(0, 19, line);
  if (radioReady) {
    snprintf(line, sizeof(line), "LoRa: RX 433 SF9");
  } else {
    snprintf(line, sizeof(line), "LoRa: INIT ERR %d", radioInitState);
  }
  u8g2.drawStr(0, 29, line);
  if (solarMv > 0) {
    snprintf(line, sizeof(line), "BAT %u%% %u.%02uV S %u.%01uV", static_cast<unsigned>(batPct),
             static_cast<unsigned>(batMv / 1000), static_cast<unsigned>((batMv % 1000) / 10),
             static_cast<unsigned>(solarMv / 1000), static_cast<unsigned>((solarMv % 1000) / 100));
  } else {
    snprintf(line, sizeof(line), "BAT %u%% %u.%02uV SOL --", static_cast<unsigned>(batPct),
             static_cast<unsigned>(batMv / 1000), static_cast<unsigned>((batMv % 1000) / 10));
  }
  u8g2.drawStr(0, 39, line);
  snprintf(line, sizeof(line), "Q %u  TX %lu  ACK %lu", static_cast<unsigned>(pendingCount()),
           static_cast<unsigned long>(stats.txOk), static_cast<unsigned long>(stats.acksRx));
  u8g2.drawStr(0, 49, line);
  snprintf(line, sizeof(line), "RSSI %d SNR %d", static_cast<int>(stats.lastRssi),
           static_cast<int>(stats.lastSnr));
  u8g2.drawStr(0, 59, line);
  u8g2.sendBuffer();
}

void setupBle() {
  const String name = String("Lightingale-D-") + chipSuffix;
  BLEDevice::init(name.c_str());
  BLEDevice::setMTU(128);  // allows a full 50-byte frame in one ATT write

  bleServer = BLEDevice::createServer();
  bleServer->setCallbacks(new ServerCallbacks());

  BLEService* svc = bleServer->createService(BLE_SERVICE_UUID);
  rxChar = svc->createCharacteristic(BLE_RX_CHAR_UUID,
                                     BLECharacteristic::PROPERTY_WRITE |
                                         BLECharacteristic::PROPERTY_WRITE_NR);
  rxChar->setCallbacks(new RxCallbacks());

  txChar = svc->createCharacteristic(BLE_TX_CHAR_UUID,
                                     BLECharacteristic::PROPERTY_NOTIFY |
                                         BLECharacteristic::PROPERTY_READ);
  txChar->addDescriptor(new BLE2902());

  statusChar = svc->createCharacteristic(BLE_STATUS_CHAR_UUID,
                                         BLECharacteristic::PROPERTY_READ |
                                             BLECharacteristic::PROPERTY_NOTIFY);
  statusChar->addDescriptor(new BLE2902());
  const String initial = buildStatus();
  statusChar->setValue(std::string(initial.c_str(), initial.length()));

  svc->start();

  BLEAdvertisementData advData;
  advData.setFlags(0x06);
  advData.setCompleteServices(BLEUUID(BLE_SERVICE_UUID));
  BLEAdvertisementData scanResp;
  scanResp.setName(name.c_str());

  BLEAdvertising* adv = bleServer->getAdvertising();
  adv->setAdvertisementData(advData);
  adv->setScanResponseData(scanResp);
  adv->setScanResponse(true);
  adv->start();
}

}  // namespace

void setup() {
  lgcfg::powerPeripheralsOn();
  Serial.begin(115200);
  pinMode(lgcfg::PIN_LED, OUTPUT);
  lgcfg::ledWrite(false);
  pinMode(lgcfg::PIN_BUTTON, INPUT_PULLUP);

  u8g2.begin();
  u8g2.setFont(u8g2_font_6x10_tf);
  u8g2.clearBuffer();
  u8g2.drawStr(0, 12, "LIGHTINGALE DONGLE");
  u8g2.drawStr(0, 26, "booting...");
  u8g2.sendBuffer();

  const uint64_t chip = ESP.getEfuseMac();
  char sfx[8];
  snprintf(sfx, sizeof(sfx), "%06lX", static_cast<unsigned long>(chip & 0xFFFFFF));
  chipSuffix = String(sfx);

  lgcfg::setupBatteryAdc();
  updateBattery();

  Serial.printf("LIGHTINGALE dongle %s (%s)\n", FW_VERSION, chipSuffix.c_str());
  radioReady = initRadio();
  if (!radioReady) {
    errCode = 1;
    Serial.printf("LoRa init failed: %d\n", radioInitState);
  } else {
    Serial.println("LoRa RX started: 433.0 MHz SF9 BW125 CR4/5 sync 0x12 20 dBm");
  }

  setupBle();
  Serial.printf("BLE advertising as %s\n", ("Lightingale-D-" + chipSuffix).c_str());

  updateStatusCharacteristic();
  renderOled(true);
}

void loop() {
  const uint32_t now = millis();

  // Retry radio init (e.g. SX1262 not soldered yet).
  if (!radioReady && now - lastRadioRetryMs >= 3000) {
    lastRadioRetryMs = now;
    radioReady = initRadio();
    if (radioReady) {
      errCode = 0;
      Serial.println("LoRa init OK on retry");
    }
  }

  // Drain frames written by the phone into the pending TX queue.
  while (inTail != inHead) {
    Incoming inc = inbox[inTail];
    inTail = static_cast<uint8_t>((inTail + 1) % INBOX_SLOTS);
    const EnqueueResult r = enqueueFrame(inc.data, inc.len);
    if (r == ENQ_OK) {
      if (errCode == 2 || errCode == 3) errCode = 0;
      Serial.printf("BLE RX frame type=0x%02X len=%u queued\n", inc.data[0] & lg::TYPE_MASK,
                    static_cast<unsigned>(inc.len));
    } else if (r == ENQ_DUP) {
      // already queued, ignore
    } else if (r == ENQ_FULL) {
      stats.rejects++;
      errCode = 3;
      Serial.println("BLE RX dropped: tx queue full");
    } else {
      stats.rejects++;
      errCode = 2;
      Serial.println("BLE RX dropped: invalid frame");
    }
  }

  // Radio RX: read packet, capture RSSI/SNR, re-arm receive, then process.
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

  if (radioReady) servicePending();

  if (now - lastBatteryMs >= 10000) {
    lastBatteryMs = now;
    updateBattery();
  }

  if (now - lastStatusMs >= 1000) {
    lastStatusMs = now;
    updateStatusCharacteristic();
  }

  renderOled();

  // LED on while a phone is connected.
  const bool connected = bleServer != nullptr && bleServer->getConnectedCount() > 0;
  lgcfg::ledWrite(connected);

  if (bleRestartAdv && now - lastRetryBleMs >= 250) {
    lastRetryBleMs = now;
    bleRestartAdv = false;
    if (bleServer != nullptr) {
      bleServer->startAdvertising();  // restarts advertising after a disconnect
    }
  }

  delay(2);
}
