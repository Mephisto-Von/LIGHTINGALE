// LIGHTINGALE v1 air protocol — plain C++17, no Arduino dependencies.
// Shared by the dongle firmware (opaque relay of SOS frames), the relay firmware
// (decode SOS, build ACK / HEARTBEAT frames) and the native host unit test.
//
// Wire format is little-endian. See docs/protocol.md for the byte tables.
// Keep this file in sync with lg_protocol/codec.py and the Kotlin encoder.

#pragma once

#include <cstddef>
#include <cstdint>
#include <cstring>

namespace lg {

constexpr uint8_t PROTOCOL_VERSION = 1;
constexpr uint8_t VERSION_SHIFT = 5;
constexpr uint8_t TYPE_MASK = 0x1F;
constexpr size_t MAX_SOS_FRAME_BYTES = 50;
constexpr size_t MAX_TEXT_BYTES = 21;
constexpr size_t MIC_BYTES = 4;
constexpr uint8_t DEFAULT_TTL = 5;

enum FrameType : uint8_t {
  FRAME_SOS = 0x01,
  FRAME_ACK = 0x02,
  FRAME_HEARTBEAT = 0x03,
  FRAME_CANCEL = 0x04,
};

enum Need : uint8_t {
  NEED_OTHER = 0,
  NEED_MEDICAL = 1,
  NEED_WATER = 2,
  NEED_FOOD = 3,
  NEED_VEHICLE = 4,
  NEED_FIRE = 5,
  NEED_STRANDED = 6,
  NEED_SAFETY = 7,
};

enum AckStatus : uint8_t {
  ACK_RECEIVED_BY_RELAY = 0,
  ACK_FORWARDED = 1,
  ACK_DELIVERED_TO_RESCUE = 2,
  ACK_REJECTED = 3,
};

enum CancelReason : uint8_t {
  CANCEL_FALSE_ALARM = 0,
  CANCEL_NO_LONGER_NEEDED = 1,
  CANCEL_RESOLVED = 2,
};

enum ParseResult : uint8_t {
  PARSE_OK = 0,
  PARSE_TOO_SHORT,
  PARSE_BAD_VERSION,
  PARSE_BAD_TYPE,
  PARSE_BAD_LENGTH,
  PARSE_OUT_OF_RANGE,
};

constexpr size_t SOS_HEADER_BYTES = 24;
constexpr size_t ACK_BYTES = 18;
constexpr size_t HEARTBEAT_BYTES = 16;
constexpr size_t CANCEL_BYTES = 8;
constexpr uint16_t UNKNOWN_ACCURACY = 0xFFFF;
constexpr uint8_t UNKNOWN_BATTERY = 255;

inline uint8_t makeHeader(FrameType type) {
  return static_cast<uint8_t>((PROTOCOL_VERSION << VERSION_SHIFT) | (static_cast<uint8_t>(type) & TYPE_MASK));
}

inline void putU16(uint8_t* p, uint16_t v) {
  p[0] = static_cast<uint8_t>(v & 0xFF);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFF);
}
inline void putU32(uint8_t* p, uint32_t v) {
  p[0] = static_cast<uint8_t>(v & 0xFF);
  p[1] = static_cast<uint8_t>((v >> 8) & 0xFF);
  p[2] = static_cast<uint8_t>((v >> 16) & 0xFF);
  p[3] = static_cast<uint8_t>((v >> 24) & 0xFF);
}
inline uint16_t getU16(const uint8_t* p) {
  return static_cast<uint16_t>(p[0] | (static_cast<uint16_t>(p[1]) << 8));
}
inline uint32_t getU32(const uint8_t* p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}
inline int32_t getI32(const uint8_t* p) { return static_cast<int32_t>(getU32(p)); }

// ---------------------------------------------------------------------------
// SOS
// ---------------------------------------------------------------------------

struct SosFrame {
  uint8_t ttl = DEFAULT_TTL;
  uint16_t msg_id = 0;
  uint8_t device_id[3] = {0, 0, 0};
  uint8_t need = NEED_OTHER;
  uint8_t people = 0;  // 0 unknown, 7 means 7+
  uint8_t battery = UNKNOWN_BATTERY;
  uint32_t timestamp = 0;
  int32_t lat_e7 = 0;
  int32_t lon_e7 = 0;
  uint16_t accuracy = UNKNOWN_ACCURACY;
  uint8_t text_len = 0;
  char text[MAX_TEXT_BYTES + 1] = {0};
  bool mic_present = false;
};

// Encodes an unauthenticated SOS frame (no MIC). Returns bytes written, or 0 on error.
inline size_t encodeSos(const SosFrame& f, uint8_t* out, size_t out_cap) {
  if (out == nullptr || f.text_len > MAX_TEXT_BYTES || f.people > 7 || f.need > 7) return 0;
  const size_t total = SOS_HEADER_BYTES + f.text_len;
  if (total > out_cap || total > MAX_SOS_FRAME_BYTES) return 0;
  out[0] = makeHeader(FRAME_SOS);
  out[1] = f.ttl;
  putU16(out + 2, f.msg_id);
  std::memcpy(out + 4, f.device_id, 3);
  out[7] = static_cast<uint8_t>((f.need & 0x07) | ((f.people & 0x07) << 3));  // MIC bit = 0
  out[8] = f.battery;
  putU32(out + 9, f.timestamp);
  putU32(out + 13, static_cast<uint32_t>(f.lat_e7));
  putU32(out + 17, static_cast<uint32_t>(f.lon_e7));
  putU16(out + 21, f.accuracy);
  out[23] = f.text_len;
  if (f.text_len > 0) std::memcpy(out + 24, f.text, f.text_len);
  return total;
}

// Decodes an SOS frame. Frames carrying a 4-byte MIC are accepted structurally;
// MIC verification is the backend's job (firmware relays frames untouched).
inline ParseResult decodeSos(const uint8_t* data, size_t len, SosFrame& out) {
  if (data == nullptr || len < SOS_HEADER_BYTES) return PARSE_TOO_SHORT;
  const uint8_t version = static_cast<uint8_t>((data[0] >> VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(data[0] & TYPE_MASK);
  if (version != PROTOCOL_VERSION) return PARSE_BAD_VERSION;
  if (type != FRAME_SOS) return PARSE_BAD_TYPE;
  if (len > MAX_SOS_FRAME_BYTES) return PARSE_BAD_LENGTH;
  const uint8_t flags = data[7];
  if ((flags & 0x80) != 0) return PARSE_OUT_OF_RANGE;
  const uint8_t need = static_cast<uint8_t>(flags & 0x07);
  const uint8_t people = static_cast<uint8_t>((flags >> 3) & 0x07);
  const bool mic = ((flags >> 6) & 0x01) != 0;
  const uint8_t text_len = data[23];
  if (text_len > MAX_TEXT_BYTES) return PARSE_OUT_OF_RANGE;
  const size_t expected = SOS_HEADER_BYTES + text_len + (mic ? MIC_BYTES : 0);
  if (len != expected) return PARSE_BAD_LENGTH;
  if (need > 7 || people > 7) return PARSE_OUT_OF_RANGE;
  const uint8_t battery = data[8];
  if (battery > 100 && battery != UNKNOWN_BATTERY) return PARSE_OUT_OF_RANGE;
  const int32_t lat = getI32(data + 13);
  const int32_t lon = getI32(data + 17);
  if (lat < -900000000 || lat > 900000000) return PARSE_OUT_OF_RANGE;
  if (lon < -1800000000 || lon > 1800000000) return PARSE_OUT_OF_RANGE;

  out.ttl = data[1];
  out.msg_id = getU16(data + 2);
  std::memcpy(out.device_id, data + 4, 3);
  out.need = need;
  out.people = people;
  out.battery = battery;
  out.timestamp = getU32(data + 9);
  out.lat_e7 = lat;
  out.lon_e7 = lon;
  out.accuracy = getU16(data + 21);
  out.text_len = text_len;
  if (text_len > 0) std::memcpy(out.text, data + 24, text_len);
  out.text[text_len] = '\0';
  out.mic_present = mic;
  return PARSE_OK;
}

// ---------------------------------------------------------------------------
// ACK (relay -> phone, relayed by the dongle over BLE)
// ---------------------------------------------------------------------------

struct AckFrame {
  uint8_t ttl = 1;
  uint16_t msg_id = 0;
  uint8_t device_id[3] = {0, 0, 0};
  uint8_t relay_id[3] = {0, 0, 0};
  uint8_t status = ACK_RECEIVED_BY_RELAY;
  uint8_t hop_count = 1;
  int8_t rssi = -127;
  int8_t snr = 0;
  uint32_t timestamp = 0;
};

inline size_t encodeAck(const AckFrame& f, uint8_t* out, size_t out_cap) {
  if (out == nullptr || out_cap < ACK_BYTES) return 0;
  out[0] = makeHeader(FRAME_ACK);
  out[1] = f.ttl;
  putU16(out + 2, f.msg_id);
  std::memcpy(out + 4, f.device_id, 3);
  std::memcpy(out + 7, f.relay_id, 3);
  out[10] = f.status;
  out[11] = f.hop_count;
  out[12] = static_cast<uint8_t>(f.rssi);
  out[13] = static_cast<uint8_t>(f.snr);
  putU32(out + 14, f.timestamp);
  return ACK_BYTES;
}

inline ParseResult decodeAck(const uint8_t* data, size_t len, AckFrame& out) {
  if (data == nullptr || len < ACK_BYTES) return PARSE_TOO_SHORT;
  if (len != ACK_BYTES) return PARSE_BAD_LENGTH;
  const uint8_t version = static_cast<uint8_t>((data[0] >> VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(data[0] & TYPE_MASK);
  if (version != PROTOCOL_VERSION) return PARSE_BAD_VERSION;
  if (type != FRAME_ACK) return PARSE_BAD_TYPE;
  out.ttl = data[1];
  out.msg_id = getU16(data + 2);
  std::memcpy(out.device_id, data + 4, 3);
  std::memcpy(out.relay_id, data + 7, 3);
  out.status = data[10];
  out.hop_count = data[11];
  out.rssi = static_cast<int8_t>(data[12]);
  out.snr = static_cast<int8_t>(data[13]);
  out.timestamp = getU32(data + 14);
  return PARSE_OK;
}

// ---------------------------------------------------------------------------
// HEARTBEAT (relay/dongle health)
// ---------------------------------------------------------------------------

struct HeartbeatFrame {
  uint8_t ttl = 1;
  uint8_t node_id[3] = {0, 0, 0};
  uint8_t battery_pct = UNKNOWN_BATTERY;
  uint16_t battery_mv = 0;
  uint16_t solar_mv = 0;
  uint8_t queue_len = 0;
  bool internet_up = false;
  uint32_t timestamp = 0;
};

inline size_t encodeHeartbeat(const HeartbeatFrame& f, uint8_t* out, size_t out_cap) {
  if (out == nullptr || out_cap < HEARTBEAT_BYTES) return 0;
  out[0] = makeHeader(FRAME_HEARTBEAT);
  out[1] = f.ttl;
  std::memcpy(out + 2, f.node_id, 3);
  out[5] = f.battery_pct;
  putU16(out + 6, f.battery_mv);
  putU16(out + 8, f.solar_mv);
  out[10] = f.queue_len;
  out[11] = f.internet_up ? 1 : 0;
  putU32(out + 12, f.timestamp);
  return HEARTBEAT_BYTES;
}

inline ParseResult decodeHeartbeat(const uint8_t* data, size_t len, HeartbeatFrame& out) {
  if (data == nullptr || len < HEARTBEAT_BYTES) return PARSE_TOO_SHORT;
  if (len != HEARTBEAT_BYTES) return PARSE_BAD_LENGTH;
  const uint8_t version = static_cast<uint8_t>((data[0] >> VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(data[0] & TYPE_MASK);
  if (version != PROTOCOL_VERSION) return PARSE_BAD_VERSION;
  if (type != FRAME_HEARTBEAT) return PARSE_BAD_TYPE;
  out.ttl = data[1];
  std::memcpy(out.node_id, data + 2, 3);
  out.battery_pct = data[5];
  out.battery_mv = getU16(data + 6);
  out.solar_mv = getU16(data + 8);
  out.queue_len = data[10];
  out.internet_up = data[11] != 0;
  out.timestamp = getU32(data + 12);
  return PARSE_OK;
}

// ---------------------------------------------------------------------------
// CANCEL (sender retracts a false alarm over BLE -> LoRa)
// ---------------------------------------------------------------------------

struct CancelFrame {
  uint8_t ttl = DEFAULT_TTL;
  uint16_t msg_id = 0;
  uint8_t device_id[3] = {0, 0, 0};
  uint8_t reason = CANCEL_FALSE_ALARM;
};

inline size_t encodeCancel(const CancelFrame& f, uint8_t* out, size_t out_cap) {
  if (out == nullptr || out_cap < CANCEL_BYTES) return 0;
  out[0] = makeHeader(FRAME_CANCEL);
  out[1] = f.ttl;
  putU16(out + 2, f.msg_id);
  std::memcpy(out + 4, f.device_id, 3);
  out[7] = f.reason;
  return CANCEL_BYTES;
}

inline ParseResult decodeCancel(const uint8_t* data, size_t len, CancelFrame& out) {
  if (data == nullptr || len < CANCEL_BYTES) return PARSE_TOO_SHORT;
  if (len != CANCEL_BYTES) return PARSE_BAD_LENGTH;
  const uint8_t version = static_cast<uint8_t>((data[0] >> VERSION_SHIFT) & 0x07);
  const uint8_t type = static_cast<uint8_t>(data[0] & TYPE_MASK);
  if (version != PROTOCOL_VERSION) return PARSE_BAD_VERSION;
  if (type != FRAME_CANCEL) return PARSE_BAD_TYPE;
  out.ttl = data[1];
  out.msg_id = getU16(data + 2);
  std::memcpy(out.device_id, data + 4, 3);
  out.reason = data[7];
  return PARSE_OK;
}

}  // namespace lg
