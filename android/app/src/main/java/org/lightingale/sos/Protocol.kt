package org.lightingale.sos

import java.util.UUID

/** Shared constants for the LIGHTINGALE v1 air protocol (must match lg_protocol/constants.py). */
object Protocol {
    const val VERSION = 1
    const val VERSION_SHIFT = 5
    const val TYPE_MASK = 0x1F

    const val MAX_SOS_FRAME_BYTES = 50
    const val MAX_TEXT_BYTES = 21
    const val DEFAULT_TTL = 5
    const val MIC_BYTES = 4
    const val GNSS_SCALE = 1e7
    const val UNKNOWN_BATTERY = 255
    const val UNKNOWN_ACCURACY = 0xFFFF

    const val TYPE_SOS = 0x01
    const val TYPE_ACK = 0x02
    const val TYPE_HEARTBEAT = 0x03
    const val TYPE_CANCEL = 0x04

    // BLE GATT identifiers — must match firmware/dongle/src/main.cpp and lg_protocol/constants.py
    val SERVICE_UUID: UUID = UUID.fromString("6c696768-7469-6e67-616c-650000000001")
    val RX_CHAR_UUID: UUID = UUID.fromString("6c696768-7469-6e67-616c-650000000002")
    val TX_CHAR_UUID: UUID = UUID.fromString("6c696768-7469-6e67-616c-650000000003")
    val STATUS_CHAR_UUID: UUID = UUID.fromString("6c696768-7469-6e67-616c-650000000004")
    val CCCD_UUID: UUID = UUID.fromString("00002902-0000-1000-8000-00805f9b34fb")

    const val DONGLE_NAME_PREFIX = "Lightingale-D-"
}

class ProtocolException(message: String) : Exception(message)

enum class Need(val code: Int, val label: String, val priority: String) {
    OTHER(0, "Other", "medium"),
    MEDICAL(1, "Medical", "critical"),
    WATER(2, "Water", "high"),
    FOOD(3, "Food", "high"),
    VEHICLE(4, "Vehicle", "medium"),
    FIRE(5, "Fire", "critical"),
    STRANDED(6, "Stranded", "high"),
    SAFETY(7, "Safety", "critical");

    companion object {
        fun fromCode(code: Int): Need =
            entries.firstOrNull { it.code == code } ?: throw ProtocolException("unknown need code $code")

        /** Order used by the SOS screen: most time-critical needs first. */
        val pickerOrder: List<Need> = listOf(MEDICAL, WATER, FOOD, STRANDED, SAFETY, FIRE, VEHICLE, OTHER)
    }
}

enum class AckStatus(val code: Int, val label: String) {
    RECEIVED_BY_RELAY(0, "Received by relay"),
    FORWARDED(1, "Forwarded by relay"),
    DELIVERED_TO_RESCUE(2, "Delivered to Rescue 1122"),
    REJECTED(3, "Rejected");

    companion object {
        fun fromCode(code: Int): AckStatus =
            entries.firstOrNull { it.code == code } ?: throw ProtocolException("unknown ACK status $code")
    }
}

enum class CancelReason(val code: Int, val label: String) {
    FALSE_ALARM(0, "False alarm"),
    NO_LONGER_NEEDED(1, "No longer needed"),
    RESOLVED(2, "Resolved");

    companion object {
        fun fromCode(code: Int): CancelReason =
            entries.firstOrNull { it.code == code } ?: throw ProtocolException("unknown cancel reason $code")
    }
}

data class SosFrame(
    val msgId: Int,
    val deviceId: ByteArray,
    val need: Need,
    val people: Int,
    val battery: Int,
    val timestamp: Long,
    val latitude: Double,
    val longitude: Double,
    val accuracy: Int,
    val text: String,
    val ttl: Int = Protocol.DEFAULT_TTL,
    val micPresent: Boolean = false,
    val micVerified: Boolean? = null,
) {
    val batteryPct: Int? get() = if (battery == Protocol.UNKNOWN_BATTERY) null else battery
    val accuracyM: Int? get() = if (accuracy == Protocol.UNKNOWN_ACCURACY) null else accuracy
}

data class AckFrame(
    val msgId: Int,
    val deviceId: ByteArray,
    val relayId: ByteArray,
    val status: AckStatus,
    val hopCount: Int,
    val rssi: Int,
    val snr: Int,
    val timestamp: Long,
    val ttl: Int,
) {
    val relayIdHex: String get() = relayId.toHex()
}

data class CancelFrame(
    val msgId: Int,
    val deviceId: ByteArray,
    val reason: CancelReason,
    val ttl: Int,
)

data class HeartbeatFrame(
    val nodeId: ByteArray,
    val batteryPct: Int,
    val batteryMv: Int,
    val solarMv: Int,
    val queueLen: Int,
    val internetUp: Boolean,
    val timestamp: Long,
    val ttl: Int,
)

/** Parsed `LGSTAT1 ...` line notified by the dongle's STATUS characteristic. */
data class DongleStatus(
    val firmware: String,
    val batteryPct: Int?,
    val batteryMv: Int,
    val solarMv: Int,
    val queueLen: Int,
    val txOk: Long,
    val acksRx: Long,
    val lastRssi: Int,
    val lastSnr: Int,
    val errCode: Int,
) {
    companion object {
        fun parse(raw: String): DongleStatus? {
            val parts = raw.trim().split(Regex("\\s+"))
            if (parts.isEmpty() || parts[0] != "LGSTAT1") return null
            val kv = HashMap<String, String>()
            for (part in parts.drop(1)) {
                val idx = part.indexOf('=')
                if (idx > 0 && idx < part.length - 1) kv[part.substring(0, idx)] = part.substring(idx + 1)
            }
            return DongleStatus(
                firmware = kv["fw"] ?: "?",
                batteryPct = kv["bat"]?.toIntOrNull()?.takeIf { it in 0..100 },
                batteryMv = kv["mv"]?.toIntOrNull() ?: 0,
                solarMv = kv["sol"]?.toIntOrNull() ?: 0,
                queueLen = kv["q"]?.toIntOrNull() ?: 0,
                txOk = kv["tx"]?.toLongOrNull() ?: 0L,
                acksRx = kv["ack"]?.toLongOrNull() ?: 0L,
                lastRssi = kv["rssi"]?.toIntOrNull() ?: 0,
                lastSnr = kv["snr"]?.toIntOrNull() ?: 0,
                errCode = kv["err"]?.toIntOrNull() ?: 0,
            )
        }
    }
}

fun ByteArray.toHex(): String {
    val sb = StringBuilder(size * 2)
    for (b in this) {
        val v = b.toInt() and 0xFF
        sb.append("0123456789abcdef"[v ushr 4])
        sb.append("0123456789abcdef"[v and 0x0F])
    }
    return sb.toString()
}

fun hexToBytes(hex: String): ByteArray {
    val cleaned = hex.trim()
    require(cleaned.length % 2 == 0) { "hex string must have an even length" }
    val out = ByteArray(cleaned.length / 2)
    for (i in out.indices) {
        out[i] = cleaned.substring(i * 2, i * 2 + 2).toInt(16).toByte()
    }
    return out
}
