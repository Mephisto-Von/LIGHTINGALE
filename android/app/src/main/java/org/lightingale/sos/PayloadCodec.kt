package org.lightingale.sos

import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * LIGHTINGALE v1 codec — pure Kotlin/JVM port of `lg_protocol/codec.py`.
 *
 * All multi-byte fields are little-endian. The codec is tested byte-for-byte
 * against the shared golden vectors in `lg_protocol/vectors.json`.
 */
object PayloadCodec {

    fun makeHeader(type: Int): Int =
        ((Protocol.VERSION and 0x07) shl Protocol.VERSION_SHIFT) or (type and Protocol.TYPE_MASK)

    fun idFromSeed(seed: String): ByteArray =
        sha256(("lightingale-id:" + seed).toByteArray(StandardCharsets.UTF_8)).copyOfRange(0, 3)

    // ------------------------------------------------------------------ SOS --

    fun encodeSos(
        msgId: Int,
        deviceId: ByteArray,
        need: Need,
        latitude: Double,
        longitude: Double,
        timestamp: Long,
        battery: Int = Protocol.UNKNOWN_BATTERY,
        accuracy: Int = Protocol.UNKNOWN_ACCURACY,
        people: Int = 1,
        text: String = "",
        ttl: Int = Protocol.DEFAULT_TTL,
        psk: String? = null,
    ): ByteArray {
        if (msgId !in 0..0xFFFF) throw ProtocolException("msg_id must fit in uint16")
        if (deviceId.size != 3) throw ProtocolException("device_id must be exactly 3 bytes")
        if (ttl !in 0..255) throw ProtocolException("ttl must be 0..255")
        if (latitude !in -90.0..90.0) throw ProtocolException("latitude out of range")
        if (longitude !in -180.0..180.0) throw ProtocolException("longitude out of range")
        if (people !in 0..7) throw ProtocolException("people must be 0..7 (7 means 7+)")
        if (battery !in 0..100 && battery != Protocol.UNKNOWN_BATTERY) {
            throw ProtocolException("battery must be 0..100 or 255 (unknown)")
        }
        if (accuracy !in 0..0xFFFF) throw ProtocolException("accuracy must fit in uint16")
        if (timestamp !in 0L..0xFFFFFFFFL) throw ProtocolException("timestamp must fit in uint32 (unix seconds)")

        val textRaw = text.toByteArray(StandardCharsets.UTF_8)
        if (textRaw.size > Protocol.MAX_TEXT_BYTES) {
            throw ProtocolException("text is ${textRaw.size} UTF-8 bytes; max is ${Protocol.MAX_TEXT_BYTES}")
        }

        val mic = psk != null
        val needFlags = (need.code and 0x07) or ((people and 0x07) shl 3) or (if (mic) 1 shl 6 else 0)

        // The MIC is appended below; the authenticated body is header + text only.
        val buf = ByteBuffer.allocate(24 + textRaw.size)
            .order(ByteOrder.LITTLE_ENDIAN)
        buf.put(makeHeader(Protocol.TYPE_SOS).toByte())
        buf.put(ttl.toByte())
        buf.putShort(msgId.toShort())
        buf.put(deviceId, 0, 3)
        buf.put(needFlags.toByte())
        buf.put(battery.toByte())
        buf.putInt(timestamp.toInt())
        buf.putInt(Math.rint(latitude * Protocol.GNSS_SCALE).toInt())
        buf.putInt(Math.rint(longitude * Protocol.GNSS_SCALE).toInt())
        buf.putShort(accuracy.toShort())
        buf.put(textRaw.size.toByte())
        buf.put(textRaw)

        var frame = buf.array()
        if (mic) {
            val tag = computeMic(frame, psk!!.toByteArray(StandardCharsets.UTF_8))
            frame += tag
        }
        if (frame.size > Protocol.MAX_SOS_FRAME_BYTES) {
            throw ProtocolException("SOS frame is ${frame.size} bytes; max is ${Protocol.MAX_SOS_FRAME_BYTES}")
        }
        return frame
    }

    fun decodeSos(data: ByteArray, psk: String? = null, requireMic: Boolean = false): SosFrame {
        if (data.size < 24) throw ProtocolException("SOS frame shorter than 24 bytes")
        val header = data[0].toInt() and 0xFF
        val version = (header ushr Protocol.VERSION_SHIFT) and 0x07
        val type = header and Protocol.TYPE_MASK
        if (version != Protocol.VERSION) throw ProtocolException("unsupported protocol version $version")
        if (type != Protocol.TYPE_SOS) throw ProtocolException("not an SOS frame (type 0x%02x)".format(type))

        val buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        buf.position(1)
        val ttl = buf.get().toInt() and 0xFF
        val msgId = buf.short.toInt() and 0xFFFF
        val deviceId = ByteArray(3).also { buf.get(it) }
        val needFlags = buf.get().toInt() and 0xFF
        val battery = buf.get().toInt() and 0xFF
        val timestamp = buf.int.toLong() and 0xFFFFFFFFL
        val latRaw = buf.int
        val lonRaw = buf.int
        val accuracy = buf.short.toInt() and 0xFFFF
        val textLen = buf.get().toInt() and 0xFF

        val needCode = needFlags and 0x07
        val people = (needFlags ushr 3) and 0x07
        val micPresent = ((needFlags ushr 6) and 0x01) != 0
        val reserved = ((needFlags ushr 7) and 0x01) != 0
        if (reserved) throw ProtocolException("reserved need_flags bit is set")
        val need = Need.fromCode(needCode)

        if (textLen > Protocol.MAX_TEXT_BYTES) {
            throw ProtocolException("text_len $textLen exceeds ${Protocol.MAX_TEXT_BYTES}")
        }
        val expected = 24 + textLen + (if (micPresent) Protocol.MIC_BYTES else 0)
        if (data.size != expected) {
            throw ProtocolException("SOS frame length ${data.size} does not match expected $expected")
        }
        if (data.size > Protocol.MAX_SOS_FRAME_BYTES) {
            throw ProtocolException("SOS frame exceeds ${Protocol.MAX_SOS_FRAME_BYTES} bytes")
        }
        if (battery > 100 && battery != Protocol.UNKNOWN_BATTERY) throw ProtocolException("battery percent out of range")
        if (latRaw !in -900_000_000..900_000_000) throw ProtocolException("latitude out of range")
        if (lonRaw !in -1_800_000_000..1_800_000_000) throw ProtocolException("longitude out of range")

        val text = decodeUtf8Strict(data.copyOfRange(24, 24 + textLen))

        var micVerified: Boolean? = null
        if (micPresent) {
            val key = psk ?: throw ProtocolException("SOS frame carries a MIC but no PSK was supplied")
            val body = data.copyOfRange(0, data.size - Protocol.MIC_BYTES)
            val tag = data.copyOfRange(data.size - Protocol.MIC_BYTES, data.size)
            val expectedTag = computeMic(body, key.toByteArray(StandardCharsets.UTF_8))
            micVerified = MessageDigest.isEqual(expectedTag, tag)
            if (!micVerified) throw ProtocolException("SOS frame MIC verification failed")
        } else if (requireMic && psk != null) {
            throw ProtocolException("SOS frame is not authenticated (missing MIC)")
        }

        return SosFrame(
            msgId = msgId,
            deviceId = deviceId,
            need = need,
            people = people,
            battery = battery,
            timestamp = timestamp,
            latitude = latRaw / Protocol.GNSS_SCALE,
            longitude = lonRaw / Protocol.GNSS_SCALE,
            accuracy = accuracy,
            text = text,
            ttl = ttl,
            micPresent = micPresent,
            micVerified = micVerified,
        )
    }

    // ------------------------------------------------------------------ ACK --

    fun encodeAck(
        msgId: Int,
        deviceId: ByteArray,
        relayId: ByteArray,
        status: AckStatus = AckStatus.RECEIVED_BY_RELAY,
        hopCount: Int = 1,
        rssi: Int = -127,
        snr: Int = 0,
        timestamp: Long = 0L,
        ttl: Int = 1,
    ): ByteArray {
        if (msgId !in 0..0xFFFF) throw ProtocolException("msg_id must fit in uint16")
        if (deviceId.size != 3) throw ProtocolException("device_id must be exactly 3 bytes")
        if (relayId.size != 3) throw ProtocolException("relay_id must be exactly 3 bytes")
        if (ttl !in 0..255) throw ProtocolException("ttl must be 0..255")
        return ByteBuffer.allocate(18).order(ByteOrder.LITTLE_ENDIAN)
            .put(makeHeader(Protocol.TYPE_ACK).toByte())
            .put(ttl.toByte())
            .putShort(msgId.toShort())
            .put(deviceId, 0, 3)
            .put(relayId, 0, 3)
            .put(status.code.toByte())
            .put(hopCount.coerceIn(0, 255).toByte())
            .put(rssi.coerceIn(-128, 127).toByte())
            .put(snr.coerceIn(-128, 127).toByte())
            .putInt(timestamp.toInt())
            .array()
    }

    fun decodeAck(data: ByteArray): AckFrame {
        if (data.size != 18) throw ProtocolException("ACK frame must be 18 bytes, got ${data.size}")
        val header = data[0].toInt() and 0xFF
        val version = (header ushr Protocol.VERSION_SHIFT) and 0x07
        val type = header and Protocol.TYPE_MASK
        if (version != Protocol.VERSION || type != Protocol.TYPE_ACK) throw ProtocolException("not a v1 ACK frame")
        val buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        buf.position(1)
        val ttl = buf.get().toInt() and 0xFF
        val msgId = buf.short.toInt() and 0xFFFF
        val deviceId = ByteArray(3).also { buf.get(it) }
        val relayId = ByteArray(3).also { buf.get(it) }
        val status = AckStatus.fromCode(buf.get().toInt() and 0xFF)
        val hopCount = buf.get().toInt() and 0xFF
        val rssi = buf.get().toInt()
        val snr = buf.get().toInt()
        val timestamp = buf.int.toLong() and 0xFFFFFFFFL
        return AckFrame(msgId, deviceId, relayId, status, hopCount, rssi, snr, timestamp, ttl)
    }

    // --------------------------------------------------------------- CANCEL --

    fun encodeCancel(
        msgId: Int,
        deviceId: ByteArray,
        reason: CancelReason = CancelReason.FALSE_ALARM,
        ttl: Int = Protocol.DEFAULT_TTL,
    ): ByteArray {
        if (msgId !in 0..0xFFFF) throw ProtocolException("msg_id must fit in uint16")
        if (deviceId.size != 3) throw ProtocolException("device_id must be exactly 3 bytes")
        if (ttl !in 0..255) throw ProtocolException("ttl must be 0..255")
        return ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN)
            .put(makeHeader(Protocol.TYPE_CANCEL).toByte())
            .put(ttl.toByte())
            .putShort(msgId.toShort())
            .put(deviceId, 0, 3)
            .put(reason.code.toByte())
            .array()
    }

    fun decodeCancel(data: ByteArray): CancelFrame {
        if (data.size != 8) throw ProtocolException("CANCEL frame must be 8 bytes, got ${data.size}")
        val header = data[0].toInt() and 0xFF
        val version = (header ushr Protocol.VERSION_SHIFT) and 0x07
        val type = header and Protocol.TYPE_MASK
        if (version != Protocol.VERSION || type != Protocol.TYPE_CANCEL) throw ProtocolException("not a v1 CANCEL frame")
        val buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        buf.position(1)
        val ttl = buf.get().toInt() and 0xFF
        val msgId = buf.short.toInt() and 0xFFFF
        val deviceId = ByteArray(3).also { buf.get(it) }
        val reason = CancelReason.fromCode(buf.get().toInt() and 0xFF)
        return CancelFrame(msgId, deviceId, reason, ttl)
    }

    // ------------------------------------------------------------ HEARTBEAT --

    fun encodeHeartbeat(
        nodeId: ByteArray,
        batteryPct: Int = Protocol.UNKNOWN_BATTERY,
        batteryMv: Int = 0,
        solarMv: Int = 0,
        queueLen: Int = 0,
        internetUp: Boolean = false,
        timestamp: Long = 0L,
        ttl: Int = 1,
    ): ByteArray {
        if (nodeId.size != 3) throw ProtocolException("node_id must be exactly 3 bytes")
        if (batteryPct !in 0..255) throw ProtocolException("battery_pct must be 0..255")
        if (batteryMv !in 0..0xFFFF) throw ProtocolException("battery_mv must fit in uint16")
        if (solarMv !in 0..0xFFFF) throw ProtocolException("solar_mv must fit in uint16")
        if (ttl !in 0..255) throw ProtocolException("ttl must be 0..255")
        return ByteBuffer.allocate(16).order(ByteOrder.LITTLE_ENDIAN)
            .put(makeHeader(Protocol.TYPE_HEARTBEAT).toByte())
            .put(ttl.toByte())
            .put(nodeId, 0, 3)
            .put(batteryPct.toByte())
            .putShort(batteryMv.toShort())
            .putShort(solarMv.toShort())
            .put((queueLen and 0xFF).toByte())
            .put((if (internetUp) 1 else 0).toByte())
            .putInt(timestamp.toInt())
            .array()
    }

    fun decodeHeartbeat(data: ByteArray): HeartbeatFrame {
        if (data.size != 16) throw ProtocolException("HEARTBEAT frame must be 16 bytes, got ${data.size}")
        val header = data[0].toInt() and 0xFF
        val version = (header ushr Protocol.VERSION_SHIFT) and 0x07
        val type = header and Protocol.TYPE_MASK
        if (version != Protocol.VERSION || type != Protocol.TYPE_HEARTBEAT) throw ProtocolException("not a v1 HEARTBEAT frame")
        val buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN)
        buf.position(1)
        val ttl = buf.get().toInt() and 0xFF
        val nodeId = ByteArray(3).also { buf.get(it) }
        val batteryPct = buf.get().toInt() and 0xFF
        val batteryMv = buf.short.toInt() and 0xFFFF
        val solarMv = buf.short.toInt() and 0xFFFF
        val queueLen = buf.get().toInt() and 0xFF
        val internetUp = (buf.get().toInt() and 0xFF) != 0
        val timestamp = buf.int.toLong() and 0xFFFFFFFFL
        return HeartbeatFrame(nodeId, batteryPct, batteryMv, solarMv, queueLen, internetUp, timestamp, ttl)
    }

    // ------------------------------------------------------------- Helpers --

    /**
     * Collapse whitespace, drop non-printable code points and clip to at most
     * [maxBytes] UTF-8 bytes without splitting a multi-byte character.
     */
    fun cleanText(text: String, maxBytes: Int = Protocol.MAX_TEXT_BYTES): String {
        val collapsed = StringBuilder()
        var pendingSpace = false
        for (ch in text) {
            if (ch.isWhitespace()) {
                if (collapsed.isNotEmpty()) pendingSpace = true
            } else {
                if (pendingSpace) {
                    collapsed.append(' ')
                    pendingSpace = false
                }
                collapsed.append(ch)
            }
        }
        val printable = StringBuilder()
        var i = 0
        val s = collapsed.toString()
        while (i < s.length) {
            val cp = s.codePointAt(i)
            if (isPrintable(cp)) printable.appendCodePoint(cp)
            i += Character.charCount(cp)
        }
        val cleaned = printable.toString()
        if (cleaned.toByteArray(StandardCharsets.UTF_8).size <= maxBytes) return cleaned
        val clipped = StringBuilder()
        var used = 0
        i = 0
        while (i < cleaned.length) {
            val cp = cleaned.codePointAt(i)
            val size = when {
                cp < 0x80 -> 1
                cp < 0x800 -> 2
                cp < 0x10000 -> 3
                else -> 4
            }
            if (used + size > maxBytes) break
            clipped.appendCodePoint(cp)
            used += size
            i += Character.charCount(cp)
        }
        return clipped.toString()
    }

    private fun isPrintable(cp: Int): Boolean {
        if (cp == ' '.code) return true
        return when (Character.getType(cp).toByte()) {
            Character.CONTROL, Character.FORMAT, Character.SURROGATE, Character.PRIVATE_USE,
            Character.UNASSIGNED, Character.LINE_SEPARATOR, Character.PARAGRAPH_SEPARATOR,
            Character.SPACE_SEPARATOR -> false
            else -> true
        }
    }

    private fun decodeUtf8Strict(bytes: ByteArray): String {
        val decoder = StandardCharsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
        try {
            return decoder.decode(ByteBuffer.wrap(bytes)).toString()
        } catch (e: CharacterCodingException) {
            throw ProtocolException("text is not valid UTF-8")
        }
    }

    private fun sha256(bytes: ByteArray): ByteArray =
        MessageDigest.getInstance("SHA-256").digest(bytes)

    private fun computeMic(body: ByteArray, key: ByteArray): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key, "HmacSHA256"))
        return mac.doFinal(body).copyOfRange(0, Protocol.MIC_BYTES)
    }
}
