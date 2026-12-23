// LIGHTINGALE board support for the Heltec WiFi LoRa 32 V3 (ESP32-S3 + SX1262).
// Shared by firmware/dongle and firmware/relay. Plain Arduino-ESP32 calls,
// no RadioLib state: only pin maps, the LoRa profile and battery helpers.
//
// If you use a different board, change the pin map and LoRa profile here.

#pragma once

#include <Arduino.h>
#include <RadioLib.h>

namespace lgcfg {

// --------------------------------------------------------------------------
// Radio + LoRa profile (must match lg_protocol/constants.py LORA_PROFILE)
// --------------------------------------------------------------------------

constexpr int PIN_LORA_SCK = 9;
constexpr int PIN_LORA_MISO = 11;
constexpr int PIN_LORA_MOSI = 10;
constexpr int PIN_LORA_NSS = 8;
constexpr int PIN_LORA_RST = 12;
constexpr int PIN_LORA_BUSY = 13;
constexpr int PIN_LORA_DIO1 = 14;

// Heltec WiFi LoRa 32 V3 extras
constexpr int PIN_OLED_SDA = 17;
constexpr int PIN_OLED_SCL = 18;
constexpr int PIN_VEXT = 36;   // active LOW: powers the 3V3 peripheral rail (OLED)
constexpr int PIN_LED = 35;    // user LED, active LOW on V3 / V3.1
constexpr int PIN_BUTTON = 0;
constexpr int PIN_VBAT_ADC = 1;    // battery divider output (390k / 100k)
constexpr int PIN_VBAT_CTRL = 37;  // divider enable: LOW on V3/V3.1, HIGH on V3.2

constexpr uint8_t LED_ON = LOW;
constexpr uint8_t LED_OFF = HIGH;

// Set to 1 on Heltec V3.2 boards where the battery divider is enabled by HIGH.
#ifndef LG_VBAT_CTRL_ENABLE_HIGH
#define LG_VBAT_CTRL_ENABLE_HIGH 0
#endif

constexpr float BAT_ADC_DIVIDER = 4.9f;

// Optional external solar divider input. Heltec V3 has no solar ADC channel;
// wire your own divider to a free ADC1 pin and set this to that GPIO, or leave
// -1 to report solar_mv = 0. Must be an ADC1 pin if Wi-Fi is running (relay).
#ifndef LG_SOLAR_ADC_PIN
#define LG_SOLAR_ADC_PIN -1
#endif
constexpr int PIN_SOLAR_ADC = LG_SOLAR_ADC_PIN;
constexpr float SOLAR_ADC_DIVIDER = 6.0f;

// 433.0 MHz, 125 kHz, SF9, CR 4/5, private sync word 0x12, 20 dBm, preamble 8.
inline ConfigLoRa_t loraConfig() {
  ConfigLoRa_t c;
  c.frequency = 433.0f;
  c.bandwidth = 125.0f;
  c.spreadingFactor = 9;
  c.codingRate = 5;   // RadioLib: 5 == 4/5
  c.syncWord = 0x12;  // RADIOLIB_LORA_SYNC_WORD_PRIVATE
  c.power = 20;
  c.preambleLength = 8;
  return c;
}

// RadioLib's SX1262 defaults tcxoVoltage to 1.6 V, which is what the Heltec V3
// module needs; begin(ConfigLoRa_t) applies it automatically on DIO3.

// --------------------------------------------------------------------------
// Power rail, LED, battery
// --------------------------------------------------------------------------

inline void powerPeripheralsOn() {
  pinMode(PIN_VEXT, OUTPUT);
  digitalWrite(PIN_VEXT, LOW);  // 3V3 rail on
  delay(20);
}

inline void ledWrite(bool on) { digitalWrite(PIN_LED, on ? LED_ON : LED_OFF); }

inline void setupBatteryAdc() {
  pinMode(PIN_VBAT_CTRL, OUTPUT);
  // Divider off until a measurement is requested (saves the ~13 uA bleed).
  digitalWrite(PIN_VBAT_CTRL, LG_VBAT_CTRL_ENABLE_HIGH ? LOW : HIGH);
  analogReadResolution(12);
  analogSetAttenuation(ADC_11db);
}

// Returns battery voltage in millivolts (cell side of the 390k/100k divider).
inline uint16_t readBatteryMillivolts() {
  pinMode(PIN_VBAT_CTRL, OUTPUT);
  digitalWrite(PIN_VBAT_CTRL, LG_VBAT_CTRL_ENABLE_HIGH ? HIGH : LOW);
  delay(10);
  uint32_t sum = 0;
  for (int i = 0; i < 8; ++i) {
    sum += analogReadMilliVolts(PIN_VBAT_ADC);
    delayMicroseconds(200);
  }
  digitalWrite(PIN_VBAT_CTRL, LG_VBAT_CTRL_ENABLE_HIGH ? LOW : HIGH);
  return static_cast<uint16_t>((sum / 8.0f) * BAT_ADC_DIVIDER);
}

// Returns solar voltage in millivolts, or 0 when no solar divider is configured.
inline uint16_t readSolarMillivolts() {
#if LG_SOLAR_ADC_PIN >= 0
  pinMode(PIN_SOLAR_ADC, INPUT);
  uint32_t sum = 0;
  for (int i = 0; i < 8; ++i) {
    sum += analogReadMilliVolts(PIN_SOLAR_ADC);
    delayMicroseconds(200);
  }
  return static_cast<uint16_t>((sum / 8.0f) * SOLAR_ADC_DIVIDER);
#else
  return 0;
#endif
}

// Rough 1S Li-ion state of charge from voltage (3.3 V empty, 4.2 V full).
inline uint8_t batteryPercent(uint16_t mv) {
  if (mv <= 3300) return 0;
  if (mv >= 4200) return 100;
  return static_cast<uint8_t>((static_cast<uint32_t>(mv) - 3300) * 100 / 900);
}

}  // namespace lgcfg
