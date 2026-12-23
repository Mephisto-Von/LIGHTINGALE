// Copy this file to firmware/relay/include/secrets.h and edit the values.
// secrets.h is git-ignored: never commit real Wi-Fi or relay credentials.

#pragma once

// --- Wi-Fi uplink -----------------------------------------------------------
// The relay needs internet access (field 4G/LTE router hotspot, camp Wi-Fi or
// a rescue-unit hotspot). 2.4 GHz networks only (ESP32-S3).
#define LG_WIFI_SSID "YOUR_WIFI_SSID"
#define LG_WIFI_PASSWORD "YOUR_WIFI_PASSWORD"

// --- Bridge backend ---------------------------------------------------------
// Base URL with no trailing slash. Plain http:// works on a LAN; use https://
// for anything routed over the internet. HTTPS uses setInsecure() in v1 (see
// README) — pin a CA certificate before any production deployment.
#define LG_BACKEND_URL "http://192.168.1.10:8000"

// Must match LIGHTINGALE_RELAY_TOKEN on the backend (default dev token below).
#define LG_RELAY_TOKEN "lightingale-dev-token"

// --- Relay identity ---------------------------------------------------------
// 3-byte relay id as 6 hex chars (lowercase). The backend node list and ACK
// frames use this id. Keep it unique per relay.
#define LG_RELAY_ID "b0b001"

// Human label shown in the dashboard; keep it ASCII and free of double quotes.
#define LG_RELAY_NAME "Relay b0b001"

// Own heartbeat interval (seconds). Backend considers a node offline after
// LIGHTINGALE_ONLINE_WINDOW_SECONDS (default 900 s).
#define LG_HEARTBEAT_INTERVAL_S 300
