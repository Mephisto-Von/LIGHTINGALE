package org.lightingale.sos

import android.app.Application
import android.content.Context
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import java.security.SecureRandom
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class UiState(
    val linkLabel: String = "Not connected",
    val scanning: Boolean = false,
    val connected: Boolean = false,
    val foundDevices: List<Pair<String, String>> = emptyList(),
    val dongleStatus: DongleStatus? = null,
    val need: Need = Need.MEDICAL,
    val people: Int = 1,
    val text: String = "",
    val locating: Boolean = false,
    val fix: Fix? = null,
    val battery: Int? = null,
    val sending: Boolean = false,
    val lastAck: AckFrame? = null,
    val lastAckText: String? = null,
    val sentAt: String? = null,
    val sentFrameHex: String? = null,
    val canCancel: Boolean = false,
    val error: String? = null,
    val log: List<String> = emptyList(),
)

/**
 * Owns the phone-side SOS state: persistent random device id, message counter,
 * GPS fix, battery, BLE link, attempt retries and ACK/cancel correlation.
 *
 * No network APIs are used here. The only outbound path is
 * [BleSosClient.write] to the paired dongle.
 */
class SosViewModel(app: Application) : AndroidViewModel(app) {

    private val prefs = app.getSharedPreferences("lightingale", Context.MODE_PRIVATE)
    private val location = LocationProvider(app)
    private val ble = BleSosClient(app)

    private val _ui = MutableStateFlow(UiState(battery = location.batteryPercent()))
    val ui: StateFlow<UiState> = _ui.asStateFlow()

    private val deviceId: ByteArray
    private var msgCounter: Int
    private var attemptsJob: Job? = null
    private var activeMsgId: Int? = null
    private var ackReceived = false
    private val timeFormat = SimpleDateFormat("HH:mm:ss", Locale.US)

    init {
        val seed = prefs.getString("install_seed", null) ?: newSeed().also {
            prefs.edit().putString("install_seed", it).apply()
        }
        deviceId = PayloadCodec.idFromSeed(seed)
        msgCounter = prefs.getInt("msg_counter", 0) and 0xFFFF

        ble.onState = { state, detail -> onBleState(state, detail) }
        ble.onDeviceFound = { name, address -> onDeviceFound(name, address) }
        ble.onAck = { ack -> onAck(ack) }
        ble.onStatus = { status -> _ui.update { it.copy(dongleStatus = status) } }
        ble.onLog = { line -> appendLog(line) }

        val cached = location.lastKnownFix()
        if (cached != null) _ui.update { it.copy(fix = cached) }
        appendLog("Device ${deviceId.toHex()} · offline BLE mode")
    }

    private fun newSeed(): String {
        val bytes = ByteArray(16)
        SecureRandom().nextBytes(bytes)
        return bytes.toHex()
    }

    private fun appendLog(line: String) {
        _ui.update { state -> state.copy(log = (listOf(line) + state.log).take(20)) }
    }

    // ------------------------------------------------------------ BLE link --

    fun startScan() {
        if (!ble.isBluetoothOn) {
            _ui.update { it.copy(error = "Turn Bluetooth on — Airplane Mode is fine, Bluetooth is not") }
            return
        }
        _ui.update { it.copy(error = null, foundDevices = emptyList()) }
        ble.startScan()
    }

    fun connect(address: String) {
        _ui.update { it.copy(error = null) }
        ble.connect(address)
    }

    fun disconnect() {
        attemptsJob?.cancel()
        attemptsJob = null
        ble.disconnect()
        _ui.update {
            it.copy(
                connected = false,
                sending = false,
                scanning = false,
                dongleStatus = null,
                linkLabel = "Not connected",
            )
        }
    }

    private fun onBleState(state: BleSosClient.State, detail: String?) {
        _ui.update { ui ->
            ui.copy(
                scanning = state == BleSosClient.State.SCANNING,
                connected = state == BleSosClient.State.CONNECTED,
                linkLabel = when (state) {
                    BleSosClient.State.IDLE -> "Not connected"
                    BleSosClient.State.SCANNING -> "Scanning…"
                    BleSosClient.State.CONNECTING -> "Connecting…"
                    BleSosClient.State.CONNECTED -> "Dongle connected"
                    BleSosClient.State.UNSUPPORTED -> "No Bluetooth LE"
                    BleSosClient.State.ERROR -> "Bluetooth error"
                },
                error = if (state == BleSosClient.State.ERROR || state == BleSosClient.State.UNSUPPORTED) detail else ui.error,
            )
        }
        if (detail != null && state != BleSosClient.State.CONNECTED) appendLog(detail)
        if (state == BleSosClient.State.CONNECTED) {
            appendLog("Dongle ready · battery ${_ui.value.dongleStatus?.batteryPct ?: "?"}%")
        }
    }

    private fun onDeviceFound(name: String, address: String) {
        _ui.update { state ->
            if (state.foundDevices.any { it.second == address }) state
            else state.copy(foundDevices = (state.foundDevices + (name to address)).take(8))
        }
    }

    // --------------------------------------------------------------- Inputs --

    fun selectNeed(need: Need) = _ui.update { it.copy(need = need) }

    fun setPeople(people: Int) = _ui.update { it.copy(people = people.coerceIn(0, 7)) }

    fun setText(text: String) = _ui.update { it.copy(text = text) }

    fun clearError() = _ui.update { it.copy(error = null) }

    fun refreshFix() {
        if (!location.hasPermission()) {
            _ui.update { it.copy(error = "Location permission is needed for a GPS fix") }
            return
        }
        _ui.update { it.copy(locating = true) }
        location.requestFix(timeoutMs = 12_000L) { fix ->
            _ui.update { it.copy(locating = false, fix = fix) }
            appendLog(if (fix == null) "No GPS fix available" else "GPS ${fix.display}${fix.accuracyM?.let { " ±$it m" } ?: ""}")
        }
    }

    // ------------------------------------------------------------------ SOS --

    fun sendSos() {
        if (!ble.isConnected || _ui.value.sending) return
        _ui.update { it.copy(error = null, locating = true) }
        location.requestFix(timeoutMs = 8_000L) { fix ->
            _ui.update { state ->
                state.copy(locating = false, fix = fix ?: state.fix, battery = location.batteryPercent())
            }
            transmitSos(fix ?: _ui.value.fix)
        }
    }

    private fun transmitSos(fix: Fix?) {
        val state = _ui.value
        val msgId = nextMsgId()
        val frame = try {
            PayloadCodec.encodeSos(
                msgId = msgId,
                deviceId = deviceId,
                need = state.need,
                latitude = fix?.latitude ?: 0.0,
                longitude = fix?.longitude ?: 0.0,
                timestamp = System.currentTimeMillis() / 1000L,
                battery = state.battery ?: Protocol.UNKNOWN_BATTERY,
                accuracy = fix?.accuracyM ?: Protocol.UNKNOWN_ACCURACY,
                people = state.people,
                text = PayloadCodec.cleanText(state.text),
            )
        } catch (e: ProtocolException) {
            _ui.update { it.copy(error = e.message) }
            return
        }

        activeMsgId = msgId
        ackReceived = false
        _ui.update {
            it.copy(
                sending = true,
                lastAck = null,
                lastAckText = null,
                canCancel = true,
                sentAt = timeFormat.format(Date()),
                sentFrameHex = frame.toHex(),
            )
        }
        appendLog("SOS #$msgId · ${frame.size} B · ${state.need.label} · ${fix?.display ?: "no GPS"}")
        ble.write(frame)

        // The dongle performs 3 LoRa retries 6 s apart on its own; repeat the
        // BLE write only if no ACK arrived after the dongle's retry window.
        attemptsJob?.cancel()
        attemptsJob = viewModelScope.launch {
            for (attempt in 2..3) {
                delay(20_000L)
                if (ackReceived || !ble.isConnected || activeMsgId != msgId) break
                appendLog("No ACK yet — repeating SOS #$msgId (attempt $attempt/3)")
                ble.write(frame)
            }
            if (!ackReceived && activeMsgId == msgId) {
                _ui.update { it.copy(sending = false) }
                appendLog("Still waiting for a relay ACK for #$msgId")
            }
        }
    }

    private fun nextMsgId(): Int {
        val next = ((msgCounter + 1) and 0xFFFF).let { if (it == 0) 1 else it }
        msgCounter = next
        prefs.edit().putInt("msg_counter", next).apply()
        return next
    }

    private fun onAck(ack: AckFrame) {
        val active = activeMsgId
        if (active != null && (ack.msgId != active || !ack.deviceId.contentEquals(deviceId))) return
        ackReceived = true
        attemptsJob?.cancel()
        attemptsJob = null
        val text = when (ack.status) {
            AckStatus.RECEIVED_BY_RELAY -> "Received by relay ${ack.relayIdHex}"
            AckStatus.FORWARDED -> "Forwarded by relay ${ack.relayIdHex}"
            AckStatus.DELIVERED_TO_RESCUE -> "Delivered to Rescue 1122"
            AckStatus.REJECTED -> "Rejected by relay ${ack.relayIdHex}"
        }
        _ui.update {
            it.copy(sending = false, lastAck = ack, lastAckText = text)
        }
        appendLog("ACK #${ack.msgId} · $text · RSSI ${ack.rssi} dBm")
    }

    fun cancelLast() {
        val msgId = activeMsgId ?: return
        if (!ble.isConnected) {
            _ui.update { it.copy(error = "Dongle is not connected — cancel frame was not sent") }
            return
        }
        val frame = PayloadCodec.encodeCancel(
            msgId = msgId,
            deviceId = deviceId,
            reason = CancelReason.FALSE_ALARM,
        )
        ble.write(frame)
        attemptsJob?.cancel()
        attemptsJob = null
        _ui.update { it.copy(sending = false, canCancel = false) }
        appendLog("CANCEL #$msgId · false alarm")
    }

    override fun onCleared() {
        attemptsJob?.cancel()
        ble.disconnect()
        super.onCleared()
    }
}
