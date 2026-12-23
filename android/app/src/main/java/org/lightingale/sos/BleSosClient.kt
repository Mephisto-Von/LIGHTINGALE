package org.lightingale.sos

import android.Manifest
import android.annotation.SuppressLint
import android.bluetooth.BluetoothAdapter
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothGatt
import android.bluetooth.BluetoothGattCallback
import android.bluetooth.BluetoothGattCharacteristic
import android.bluetooth.BluetoothGattDescriptor
import android.bluetooth.BluetoothManager
import android.bluetooth.BluetoothProfile
import android.bluetooth.le.ScanCallback
import android.bluetooth.le.ScanFilter
import android.bluetooth.le.ScanResult
import android.bluetooth.le.ScanSettings
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.os.ParcelUuid
import androidx.core.content.ContextCompat
import java.util.ArrayDeque
import java.nio.charset.StandardCharsets

/**
 * Talks to the LIGHTINGALE dongle over BLE.
 *
 * The phone writes whole protocol frames to the RX characteristic and receives
 * ACK frames plus `LGSTAT1 ...` status lines on the TX characteristic. There is
 * no internet involved: this class only uses the local Bluetooth stack.
 */
class BleSosClient(private val context: Context) {

    enum class State { IDLE, SCANNING, CONNECTING, CONNECTED, UNSUPPORTED, ERROR }

    var onState: ((State, String?) -> Unit)? = null
    var onDeviceFound: ((name: String, address: String) -> Unit)? = null
    var onAck: ((AckFrame) -> Unit)? = null
    var onStatus: ((DongleStatus) -> Unit)? = null
    var onLog: ((String) -> Unit)? = null

    private val manager: BluetoothManager? =
        context.getSystemService(Context.BLUETOOTH_SERVICE) as? BluetoothManager
    private val adapter: BluetoothAdapter? get() = manager?.adapter

    private var gatt: BluetoothGatt? = null
    private var rx: BluetoothGattCharacteristic? = null
    private var tx: BluetoothGattCharacteristic? = null
    private val writeQueue = ArrayDeque<ByteArray>()
    private var writeBusy = false
    private var notificationsReady = false

    val isBluetoothOn: Boolean
        get() = try {
            adapter?.isEnabled == true
        } catch (e: SecurityException) {
            false
        }

    // ------------------------------------------------------------ permissions

    private fun granted(permission: String): Boolean =
        ContextCompat.checkSelfPermission(context, permission) == PackageManager.PERMISSION_GRANTED

    private fun hasScanPermission(): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            granted(Manifest.permission.BLUETOOTH_SCAN)
        } else {
            granted(Manifest.permission.ACCESS_FINE_LOCATION)
        }

    private fun hasConnectPermission(): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            granted(Manifest.permission.BLUETOOTH_CONNECT)
        } else {
            true
        }

    // ------------------------------------------------------------------ scan

    @SuppressLint("MissingPermission")
    fun startScan() {
        val scanner = adapter?.bluetoothLeScanner
        if (scanner == null) {
            onState?.invoke(State.UNSUPPORTED, "This phone has no Bluetooth LE")
            return
        }
        if (!hasScanPermission()) {
            onState?.invoke(State.ERROR, "Bluetooth scan permission is missing")
            return
        }
        stopScan()
        val filter = ScanFilter.Builder()
            .setServiceUuid(ParcelUuid(Protocol.SERVICE_UUID))
            .build()
        val settings = ScanSettings.Builder()
            .setScanMode(ScanSettings.SCAN_MODE_LOW_LATENCY)
            .build()
        try {
            scanner.startScan(listOf(filter), settings, scanCallback)
            onState?.invoke(State.SCANNING, "Scanning for a dongle")
        } catch (e: SecurityException) {
            onState?.invoke(State.ERROR, "Bluetooth scan was refused by Android")
        }
    }

    @SuppressLint("MissingPermission")
    fun stopScan() {
        if (!hasScanPermission()) return
        try {
            adapter?.bluetoothLeScanner?.stopScan(scanCallback)
        } catch (e: SecurityException) {
            // Nothing to undo.
        }
    }

    private val scanCallback = object : ScanCallback() {
        override fun onScanResult(callbackType: Int, result: ScanResult) {
            val device = result.device ?: return
            val name = try {
                device.name
            } catch (e: SecurityException) {
                null
            } ?: Protocol.DONGLE_NAME_PREFIX
            onDeviceFound?.invoke(name, device.address)
        }

        override fun onScanFailed(errorCode: Int) {
            onState?.invoke(State.ERROR, "Scan failed (code $errorCode)")
        }
    }

    // --------------------------------------------------------------- connect

    @SuppressLint("MissingPermission")
    fun connect(address: String) {
        if (!hasConnectPermission()) {
            onState?.invoke(State.ERROR, "Bluetooth connect permission is missing")
            return
        }
        val device: BluetoothDevice = try {
            adapter?.getRemoteDevice(address)
        } catch (e: IllegalArgumentException) {
            null
        } ?: run {
            onState?.invoke(State.ERROR, "That dongle address is not valid")
            return
        }
        stopScan()
        disconnect()
        onState?.invoke(State.CONNECTING, "Connecting to $address")
        gatt = try {
            device.connectGatt(context, false, gattCallback, BluetoothDevice.TRANSPORT_LE)
        } catch (e: SecurityException) {
            onState?.invoke(State.ERROR, "Bluetooth connect was refused by Android")
            return
        }
    }

    @SuppressLint("MissingPermission")
    fun disconnect() {
        writeQueue.clear()
        writeBusy = false
        notificationsReady = false
        rx = null
        tx = null
        val current = gatt ?: return
        gatt = null
        try {
            current.disconnect()
            current.close()
        } catch (e: SecurityException) {
            // The link is already gone.
        }
    }

    // ----------------------------------------------------------------- write

    /** Queue a protocol frame for the dongle (whole frames only, <= MTU). */
    fun write(frame: ByteArray) {
        if (frame.isEmpty()) return
        if (gatt == null || rx == null) {
            onLog?.invoke("Frame not sent: dongle is not connected")
            return
        }
        if (frame.size > MAX_WRITE_BYTES) {
            onLog?.invoke("Frame not sent: ${frame.size} bytes is larger than ${MAX_WRITE_BYTES}")
            return
        }
        writeQueue.addLast(frame.copyOf())
        pumpWrites()
    }

    val isConnected: Boolean get() = gatt != null && rx != null && notificationsReady

    @SuppressLint("MissingPermission")
    private fun pumpWrites() {
        val g = gatt ?: return
        val characteristic = rx ?: return
        if (writeBusy || writeQueue.isEmpty()) return
        val frame = writeQueue.removeFirst()
        writeBusy = true
        val accepted = try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                g.writeCharacteristic(characteristic, frame, BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT) ==
                    BluetoothGatt.GATT_SUCCESS
            } else {
                @Suppress("DEPRECATION")
                characteristic.writeType = BluetoothGattCharacteristic.WRITE_TYPE_DEFAULT
                @Suppress("DEPRECATION")
                characteristic.value = frame
                @Suppress("DEPRECATION")
                g.writeCharacteristic(characteristic)
            }
        } catch (e: SecurityException) {
            false
        }
        if (!accepted) {
            writeBusy = false
            onLog?.invoke("Android refused the BLE write")
        }
    }

    // -------------------------------------------------------------- callbacks

    private val gattCallback = object : BluetoothGattCallback() {
        @SuppressLint("MissingPermission")
        override fun onConnectionStateChange(g: BluetoothGatt, status: Int, newState: Int) {
            if (newState == BluetoothProfile.STATE_CONNECTED) {
                onState?.invoke(State.CONNECTING, "Discovering services")
                try {
                    g.requestMtu(MAX_WRITE_BYTES + 3)
                    g.discoverServices()
                } catch (e: SecurityException) {
                    onState?.invoke(State.ERROR, "Android refused the GATT setup")
                }
            } else if (newState == BluetoothProfile.STATE_DISCONNECTED) {
                writeQueue.clear()
                writeBusy = false
                notificationsReady = false
                rx = null
                tx = null
                onState?.invoke(State.IDLE, if (status == BluetoothGatt.GATT_SUCCESS) "Dongle disconnected" else "Link lost (status $status)")
            }
        }

        @SuppressLint("MissingPermission")
        override fun onServicesDiscovered(g: BluetoothGatt, status: Int) {
            if (status != BluetoothGatt.GATT_SUCCESS) {
                onState?.invoke(State.ERROR, "Service discovery failed (status $status)")
                return
            }
            val service = g.getService(Protocol.SERVICE_UUID)
            if (service == null) {
                onState?.invoke(State.ERROR, "This device is not a LIGHTINGALE dongle")
                g.disconnect()
                return
            }
            rx = service.getCharacteristic(Protocol.RX_CHAR_UUID)
            tx = service.getCharacteristic(Protocol.TX_CHAR_UUID)
            if (rx == null || tx == null) {
                onState?.invoke(State.ERROR, "Dongle is missing its protocol characteristics")
                g.disconnect()
                return
            }
            try {
                g.setCharacteristicNotification(tx, true)
                val cccd = tx!!.getDescriptor(Protocol.CCCD_UUID)
                if (cccd != null) {
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                        g.writeDescriptor(cccd, BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE)
                    } else {
                        @Suppress("DEPRECATION")
                        cccd.value = BluetoothGattDescriptor.ENABLE_NOTIFICATION_VALUE
                        @Suppress("DEPRECATION")
                        g.writeDescriptor(cccd)
                    }
                } else {
                    markReady(g)
                }
            } catch (e: SecurityException) {
                onState?.invoke(State.ERROR, "Android refused to enable notifications")
            }
        }

        override fun onDescriptorWrite(g: BluetoothGatt, descriptor: BluetoothGattDescriptor, status: Int) {
            if (status == BluetoothGatt.GATT_SUCCESS && descriptor.uuid == Protocol.CCCD_UUID) {
                markReady(g)
            }
        }

        override fun onCharacteristicWrite(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            status: Int,
        ) {
            writeBusy = false
            if (status != BluetoothGatt.GATT_SUCCESS) {
                onLog?.invoke("BLE write failed (status $status)")
            }
            pumpWrites()
        }

        // Android 13+ passes the value explicitly.
        override fun onCharacteristicChanged(
            g: BluetoothGatt,
            characteristic: BluetoothGattCharacteristic,
            value: ByteArray,
        ) {
            handleNotification(value)
        }

        @Deprecated("Used on Android 12 and older")
        @Suppress("DEPRECATION")
        override fun onCharacteristicChanged(g: BluetoothGatt, characteristic: BluetoothGattCharacteristic) {
            val value = characteristic.value ?: return
            handleNotification(value)
        }
    }

    private fun markReady(g: BluetoothGatt) {
        notificationsReady = true
        onState?.invoke(State.CONNECTED, "Dongle connected")
        pumpWrites()
    }

    private fun handleNotification(value: ByteArray) {
        val text = String(value, StandardCharsets.UTF_8)
        if (text.startsWith(STATUS_PREFIX)) {
            DongleStatus.parse(text)?.let { onStatus?.invoke(it) }
            return
        }
        if (value.size == 18) {
            try {
                onAck?.invoke(PayloadCodec.decodeAck(value))
                return
            } catch (e: ProtocolException) {
                // Fall through to the log below.
            }
        }
        onLog?.invoke("Dongle sent ${value.size} bytes: ${value.toHex()}")
    }

    companion object {
        const val MAX_WRITE_BYTES = 80
        private const val STATUS_PREFIX = "LGSTAT1"
    }
}
