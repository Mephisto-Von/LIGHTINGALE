package org.lightingale.sos.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlinx.coroutines.launch
import org.lightingale.sos.AckStatus
import org.lightingale.sos.Need
import org.lightingale.sos.Protocol
import org.lightingale.sos.UiState

private const val HOLD_MILLIS = 1_500

/** The one screen of the app: hold the lantern to call for help. */
@Composable
fun SosScreen(
    state: UiState,
    onScan: () -> Unit,
    onConnect: (String) -> Unit,
    onDisconnect: () -> Unit,
    onSelectNeed: (Need) -> Unit,
    onPeopleChange: (Int) -> Unit,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onCancel: () -> Unit,
    onRefreshFix: () -> Unit,
    onDismissError: () -> Unit,
) {
    Surface(color = PetrolDeep, modifier = Modifier.fillMaxSize()) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 18.dp, vertical = 16.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Header(state)
            if (state.error != null) {
                ErrorBanner(state.error, onDismissError)
            }
            DonglePanel(state, onScan, onConnect, onDisconnect)

            Box(
                modifier = Modifier.fillMaxWidth(),
                contentAlignment = Alignment.Center,
            ) {
                SosButton(
                    enabled = state.connected && !state.sending,
                    sending = state.sending,
                    onTriggered = onSend,
                )
            }

            Text(
                text = if (state.connected) {
                    "Hold the button for 1.5 s to send. The frame is at most ${Protocol.MAX_SOS_FRAME_BYTES} bytes."
                } else {
                    "Connect the dongle first. The phone has no internet permission by design."
                },
                color = SandDim,
                fontSize = 12.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )

            Panel("What do you need?") {
                Need.entries.chunked(4).forEach { rowNeeds ->
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        rowNeeds.forEach { need ->
                            FilterChip(
                                selected = state.need == need,
                                onClick = { onSelectNeed(need) },
                                label = { Text(need.label, fontSize = 13.sp) },
                                colors = FilterChipDefaults.filterChipColors(
                                    selectedContainerColor = Amber,
                                    selectedLabelColor = PetrolDeep,
                                ),
                                modifier = Modifier.weight(1f),
                            )
                        }
                    }
                    Spacer(Modifier.height(8.dp))
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text("People", color = Sand, fontSize = 14.sp)
                    Spacer(Modifier.width(12.dp))
                    OutlinedButton(
                        onClick = { onPeopleChange(state.people - 1) },
                        enabled = state.people > 0,
                    ) { Text("−") }
                    Text(
                        text = if (state.people == 0) "?" else if (state.people == 7) "7+" else "${state.people}",
                        color = Sand,
                        fontSize = 20.sp,
                        fontWeight = FontWeight.SemiBold,
                        textAlign = TextAlign.Center,
                        modifier = Modifier.width(56.dp),
                    )
                    OutlinedButton(
                        onClick = { onPeopleChange(state.people + 1) },
                        enabled = state.people < 7,
                    ) { Text("+") }
                }
            }

            Panel("Short note (optional)") {
                val bytes = state.text.toByteArray(Charsets.UTF_8).size
                OutlinedTextField(
                    value = state.text,
                    onValueChange = onTextChange,
                    modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text("e.g. water, 2 children", color = SandDim, fontSize = 14.sp) },
                    supportingText = {
                        Text(
                            "$bytes / ${Protocol.MAX_TEXT_BYTES} UTF-8 bytes",
                            color = if (bytes > Protocol.MAX_TEXT_BYTES) Vermilion else SandDim,
                            fontSize = 11.sp,
                        )
                    },
                    maxLines = 2,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                )
            }

            Panel("Position and power") {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    InfoChip(
                        title = "GPS",
                        value = when {
                            state.locating -> "Locating…"
                            state.fix != null -> state.fix.display
                            else -> "No fix"
                        },
                        modifier = Modifier.weight(1f),
                    )
                    InfoChip(
                        title = "Battery",
                        value = state.battery?.let { "$it%" } ?: "Unknown",
                        modifier = Modifier.weight(0.6f),
                    )
                }
                Spacer(Modifier.height(8.dp))
                Row(verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = onRefreshFix, enabled = !state.locating) {
                        Text("Get a new fix", fontSize = 13.sp)
                    }
                    Spacer(Modifier.weight(1f))
                    state.fix?.accuracyM?.let {
                        Text("±$it m", color = SandDim, fontSize = 12.sp)
                    }
                }
            }

            Panel("Last ACK") {
                if (state.lastAck == null) {
                    Text(
                        "No ACK yet. The relay answers over the radio when it receives your SOS.",
                        color = SandDim,
                        fontSize = 13.sp,
                    )
                } else {
                    val ack = state.lastAck
                    Text(
                        text = state.lastAckText ?: ack.status.label,
                        color = if (ack.status == AckStatus.DELIVERED_TO_RESCUE) Green else Amber,
                        fontSize = 15.sp,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Spacer(Modifier.height(4.dp))
                    Text(
                        "message #${ack.msgId} · RSSI ${ack.rssi} dBm · SNR ${ack.snr} dB · hops ${ack.hopCount}",
                        color = SandDim,
                        fontSize = 12.sp,
                    )
                }
                if (state.sentAt != null && state.sentFrameHex != null) {
                    Spacer(Modifier.height(8.dp))
                    Text("Sent at ${state.sentAt}", color = SandDim, fontSize = 12.sp)
                    Text(
                        state.sentFrameHex,
                        color = SandDim,
                        fontSize = 10.sp,
                        fontFamily = FontFamily.Monospace,
                    )
                }
                Spacer(Modifier.height(10.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    OutlinedButton(
                        onClick = onCancel,
                        enabled = state.connected && state.canCancel,
                    ) { Text("Cancel SOS") }
                    if (state.sending) {
                        Text("Retrying…", color = Amber, fontSize = 13.sp, modifier = Modifier.padding(top = 12.dp))
                    }
                }
            }

            if (state.log.isNotEmpty()) {
                Panel("Activity") {
                    state.log.take(6).forEach { line ->
                        Text(
                            line,
                            color = SandDim,
                            fontSize = 11.sp,
                            fontFamily = FontFamily.Monospace,
                        )
                    }
                }
            }

            Text(
                "LIGHTINGALE · offline SOS · LoRa 433 MHz",
                color = PetrolLight,
                fontSize = 11.sp,
                textAlign = TextAlign.Center,
                modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

@Composable
private fun Header(state: UiState) {
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(
            "LIGHTINGALE",
            color = Sand,
            fontSize = 22.sp,
            fontWeight = FontWeight.Bold,
            letterSpacing = 4.sp,
        )
        Text(
            "Offline emergency messaging",
            color = SandDim,
            fontSize = 12.sp,
        )
        Spacer(Modifier.height(10.dp))
        Row(verticalAlignment = Alignment.CenterVertically) {
            Box(
                modifier = Modifier
                    .size(9.dp)
                    .clip(CircleShape)
                    .background(if (state.connected) Green else if (state.scanning) Amber else Vermilion),
            )
            Spacer(Modifier.width(8.dp))
            Text(state.linkLabel, color = Sand, fontSize = 13.sp)
            state.dongleStatus?.let { status ->
                Spacer(Modifier.width(10.dp))
                Text(
                    buildString {
                        append("batt ")
                        append(status.batteryPct?.let { "$it%" } ?: "?")
                        append(" · queue ")
                        append(status.queueLen)
                    },
                    color = SandDim,
                    fontSize = 11.sp,
                )
            }
        }
    }
}

@Composable
private fun ErrorBanner(message: String, onDismiss: () -> Unit) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(Vermilion.copy(alpha = 0.14f), RoundedCornerShape(14.dp))
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(message, color = Vermilion, fontSize = 13.sp, modifier = Modifier.weight(1f))
        TextButton(onClick = onDismiss) { Text("OK", fontSize = 12.sp) }
    }
}

@Composable
private fun DonglePanel(
    state: UiState,
    onScan: () -> Unit,
    onConnect: (String) -> Unit,
    onDisconnect: () -> Unit,
) {
    Panel("Dongle") {
        if (state.foundDevices.isEmpty()) {
            Text(
                if (state.scanning) "Scanning for a LIGHTINGALE dongle…" else "No dongle found yet.",
                color = SandDim,
                fontSize = 13.sp,
            )
        } else {
            state.foundDevices.forEach { (name, address) ->
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(name, color = Sand, fontSize = 14.sp)
                        Text(address, color = SandDim, fontSize = 11.sp, fontFamily = FontFamily.Monospace)
                    }
                    TextButton(onClick = { onConnect(address) }) { Text("Connect") }
                }
            }
        }
        Spacer(Modifier.height(6.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Button(
                onClick = onScan,
                enabled = !state.scanning && !state.connected,
                colors = ButtonDefaults.buttonColors(containerColor = Amber, contentColor = PetrolDeep),
            ) { Text(if (state.scanning) "Scanning…" else "Scan for dongle") }
            if (state.connected) {
                OutlinedButton(onClick = onDisconnect) { Text("Disconnect") }
            }
        }
    }
}

@Composable
private fun SosButton(enabled: Boolean, sending: Boolean, onTriggered: () -> Unit) {
    val progress = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()

    Box(
        modifier = Modifier
            .size(224.dp)
            .pointerInput(enabled) {
                detectTapGestures(
                    onPress = {
                        if (!enabled) return@detectTapGestures
                        progress.snapTo(0f)
                        val job = scope.launch {
                            progress.animateTo(1f, tween(HOLD_MILLIS, easing = LinearEasing))
                            onTriggered()
                        }
                        tryAwaitRelease()
                        job.cancel()
                        if (progress.value < 1f) {
                            progress.snapTo(0f)
                        } else {
                            progress.animateTo(0f, tween(150))
                        }
                    },
                )
            },
        contentAlignment = Alignment.Center,
    ) {
        Canvas(modifier = Modifier.fillMaxSize()) {
            val stroke = Stroke(width = 10.dp.toPx(), cap = StrokeCap.Round)
            val inset = 5.dp.toPx()
            drawCircle(
                color = PetrolLight,
                radius = size.minDimension / 2f - inset,
                style = stroke,
            )
            if (progress.value > 0f) {
                drawArc(
                    color = Vermilion,
                    startAngle = -90f,
                    sweepAngle = 360f * progress.value,
                    useCenter = false,
                    topLeft = androidx.compose.ui.geometry.Offset(inset, inset),
                    size = Size(size.width - inset * 2, size.height - inset * 2),
                    style = Stroke(width = 10.dp.toPx(), cap = StrokeCap.Round),
                )
            }
        }
        Box(
            modifier = Modifier
                .size(178.dp)
                .clip(CircleShape)
                .background(if (enabled) Vermilion else PetrolLight),
            contentAlignment = Alignment.Center,
        ) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Text(
                    if (sending) "SENDING" else "SOS",
                    color = if (enabled) PetrolDeep else SandDim,
                    fontSize = 34.sp,
                    fontWeight = FontWeight.Black,
                    letterSpacing = 2.sp,
                )
                Text(
                    if (enabled) "hold ${HOLD_MILLIS / 1000} s" else "connect first",
                    color = if (enabled) PetrolDeep.copy(alpha = 0.75f) else SandDim,
                    fontSize = 12.sp,
                )
            }
        }
    }
}

@Composable
private fun InfoChip(title: String, value: String, modifier: Modifier = Modifier) {
    Column(
        modifier = modifier
            .background(PetrolLight, RoundedCornerShape(12.dp))
            .padding(horizontal = 12.dp, vertical = 10.dp),
    ) {
        Text(title.uppercase(), color = SandDim, fontSize = 9.sp, letterSpacing = 1.sp)
        Text(value, color = Sand, fontSize = 13.sp, fontFamily = FontFamily.Monospace)
    }
}

@Composable
private fun Panel(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Petrol, RoundedCornerShape(18.dp))
            .padding(16.dp),
    ) {
        Text(
            title.uppercase(),
            color = SandDim,
            fontSize = 10.sp,
            letterSpacing = 1.5.sp,
            fontWeight = FontWeight.SemiBold,
        )
        Spacer(Modifier.height(10.dp))
        content()
    }
}
