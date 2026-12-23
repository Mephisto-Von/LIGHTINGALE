package org.lightingale.sos

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Byte-exact checks against the shared golden vectors in `lg_protocol/vectors.json`.
 * The Python reference codec, the C++ firmware codec and this Kotlin port must
 * produce the same bytes, so a change here means the radio protocol changed.
 */
class PayloadCodecTest {

    private val psk = "demo-psk-not-secret"

    @Test
    fun `sos medical matches golden vector`() {
        val frame = PayloadCodec.encodeSos(
            msgId = 0x1234,
            deviceId = hexToBytes("a1b2c3"),
            need = Need.MEDICAL,
            latitude = 24.8607,
            longitude = 67.0011,
            timestamp = 1_767_225_600L,
            battery = 87,
            accuracy = 12,
            people = 2,
            text = "need insulin",
        )
        assertEquals(36, frame.size)
        assertEquals(
            "21053412a1b2c3115700b955691871d10e788eef270c000c6e65656420696e73756c696e",
            frame.toHex(),
        )
    }

    @Test
    fun `minimal water sos matches golden vector`() {
        val frame = PayloadCodec.encodeSos(
            msgId = 0x0001,
            deviceId = hexToBytes("010203"),
            need = Need.WATER,
            latitude = 27.0238,
            longitude = 69.0,
            timestamp = 1_767_312_000L,
            battery = Protocol.UNKNOWN_BATTERY,
            accuracy = Protocol.UNKNOWN_ACCURACY,
            people = 1,
            text = "",
        )
        assertEquals(24, frame.size)
        assertEquals("210501000102030aff800a576930811b1080902029ffff00", frame.toHex())
    }

    @Test
    fun `urdu sos with mic matches golden vector`() {
        val frame = PayloadCodec.encodeSos(
            msgId = 0xBEEF,
            deviceId = hexToBytes("d00d01"),
            need = Need.STRANDED,
            latitude = 31.4187,
            longitude = 64.0,
            timestamp = 1_767_398_400L,
            battery = 9,
            accuracy = 35,
            people = 7,
            text = "\u067e\u0627\u0646\u06cc",
            psk = psk,
        )
        assertEquals(
            "2105efbed00d017e09005c5869f81cba1200a02526230008d9bed8a7d986db8c19df8bb6",
            frame.toHex(),
        )
        val decoded = PayloadCodec.decodeSos(frame, psk = psk)
        assertEquals("\u067e\u0627\u0646\u06cc", decoded.text)
        assertEquals(true, decoded.micVerified)
        assertEquals(Need.STRANDED, decoded.need)
    }

    @Test
    fun `largest sos with mic matches golden vector`() {
        val frame = PayloadCodec.encodeSos(
            msgId = 0xFFFF,
            deviceId = hexToBytes("ffffff"),
            need = Need.SAFETY,
            latitude = -90.0,
            longitude = 180.0,
            timestamp = 0xFFFFFFFFL,
            battery = 100,
            accuracy = 65534,
            people = 7,
            text = "123456789012345678901",
            psk = psk,
        )
        assertEquals(49, frame.size)
        assertTrue(frame.size < Protocol.MAX_SOS_FRAME_BYTES)
        assertEquals(
            "2105ffffffffff7f64ffffffff00175bca00d2496bfeff15313233343536373839303132333435363738393031e27bccd2",
            frame.toHex(),
        )
    }

    @Test
    fun `ack frames match golden vectors`() {
        val received = PayloadCodec.encodeAck(
            msgId = 0x1234,
            deviceId = hexToBytes("a1b2c3"),
            relayId = hexToBytes("c0ffee"),
            status = AckStatus.RECEIVED_BY_RELAY,
            hopCount = 1,
            rssi = -108,
            snr = 7,
            timestamp = 1_767_225_605L,
        )
        assertEquals(18, received.size)
        assertEquals("22013412a1b2c3c0ffee0001940705b95569", received.toHex())

        val delivered = PayloadCodec.decodeAck(hexToBytes("22013412a1b2c3c0ffee020288f80bb95569"))
        assertEquals(AckStatus.DELIVERED_TO_RESCUE, delivered.status)
        assertEquals(-120, delivered.rssi)
        assertEquals(-8, delivered.snr)
        assertEquals(2, delivered.hopCount)
        assertEquals("c0ffee", delivered.relayIdHex)
        assertEquals(1_767_225_611L, delivered.timestamp)
    }

    @Test
    fun `heartbeat matches golden vector`() {
        val frame = PayloadCodec.encodeHeartbeat(
            nodeId = hexToBytes("c0ffee"),
            batteryPct = 78,
            batteryMv = 3920,
            solarMv = 5120,
            queueLen = 0,
            internetUp = true,
            timestamp = 1_767_225_600L,
        )
        assertEquals(16, frame.size)
        assertEquals("2301c0ffee4e500f0014000100b95569", frame.toHex())
        assertTrue(PayloadCodec.decodeHeartbeat(frame).internetUp)
    }

    @Test
    fun `cancel matches golden vector`() {
        val frame = PayloadCodec.encodeCancel(
            msgId = 0x1234,
            deviceId = hexToBytes("a1b2c3"),
            reason = CancelReason.FALSE_ALARM,
        )
        assertEquals(8, frame.size)
        assertEquals("24053412a1b2c300", frame.toHex())
        assertEquals(CancelReason.FALSE_ALARM, PayloadCodec.decodeCancel(frame).reason)
    }

    @Test
    fun `device id from seed is stable`() {
        assertEquals("a45801", PayloadCodec.idFromSeed("lightingale-demo-phone").toHex())
    }

    @Test
    fun `text over the limit is rejected and cleaned text is clipped`() {
        var threw = false
        try {
            PayloadCodec.encodeSos(
                msgId = 1,
                deviceId = hexToBytes("010203"),
                need = Need.OTHER,
                latitude = 0.0,
                longitude = 0.0,
                timestamp = 0L,
                text = "1234567890123456789012",
            )
        } catch (e: ProtocolException) {
            threw = true
        }
        assertTrue(threw)

        val clipped = PayloadCodec.cleanText("  water   for  two  children  right  now  ")
        assertTrue(clipped.toByteArray(Charsets.UTF_8).size <= Protocol.MAX_TEXT_BYTES)
        assertFalse(clipped.contains("  "))
    }

    @Test
    fun `unknown battery and accuracy are exposed as null`() {
        val frame = PayloadCodec.encodeSos(
            msgId = 7,
            deviceId = hexToBytes("010203"),
            need = Need.FOOD,
            latitude = 24.0,
            longitude = 67.0,
            timestamp = 1_700_000_000L,
            battery = Protocol.UNKNOWN_BATTERY,
            accuracy = Protocol.UNKNOWN_ACCURACY,
            people = 3,
            text = "food",
        )
        val decoded = PayloadCodec.decodeSos(frame)
        assertNull(decoded.batteryPct)
        assertNull(decoded.accuracyM)
        assertEquals(3, decoded.people)
        assertEquals("high", decoded.need.priority)
    }

    @Test
    fun `dongle status line is parsed`() {
        val status = DongleStatus.parse("LGSTAT1 fw=1.0.0 bat=64 mv=3710 sol=0 q=2 tx=5 ack=4 rssi=-112 snr=-7 err=0")
        assertNotNull(status)
        assertEquals("1.0.0", status!!.firmware)
        assertEquals(64, status.batteryPct)
        assertEquals(2, status.queueLen)
        assertEquals(-112, status.lastRssi)
        assertNull(DongleStatus.parse("not a status line"))
    }
}
