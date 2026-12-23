package org.lightingale.sos

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.BatteryManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import androidx.core.content.ContextCompat

/** One GPS fix, ready to be packed into an SOS frame. */
data class Fix(
    val latitude: Double,
    val longitude: Double,
    val accuracyM: Int?,
    val ageSeconds: Long?,
    val provider: String?,
) {
    val display: String
        get() = String.format("%.5f, %.5f", latitude, longitude)
}

/**
 * Reads the phone's own GPS and battery. No network location is requested;
 * a fix is optional because the SOS frame can be sent without one.
 */
class LocationProvider(private val context: Context) {

    private val manager: LocationManager? =
        context.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
    private val main = Handler(Looper.getMainLooper())

    fun hasPermission(): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) ==
            PackageManager.PERMISSION_GRANTED

    fun gpsEnabled(): Boolean = try {
        manager?.isProviderEnabled(LocationManager.GPS_PROVIDER) == true
    } catch (e: SecurityException) {
        false
    }

    /** Newest cached fix from any provider, or null. */
    @SuppressLint("MissingPermission")
    fun lastKnownFix(): Fix? {
        val lm = manager ?: return null
        if (!hasPermission()) return null
        var best: Location? = null
        for (provider in PROVIDERS) {
            val candidate = try {
                lm.getLastKnownLocation(provider)
            } catch (e: SecurityException) {
                null
            } ?: continue
            if (best == null || candidate.time > best.time) best = candidate
        }
        return best?.let { toFix(it) }
    }

    /**
     * Asks for one fresh fix and calls [onFix] on the main thread. Falls back to
     * the last known fix when GPS is off or no answer arrives in [timeoutMs].
     */
    @SuppressLint("MissingPermission")
    fun requestFix(timeoutMs: Long = 12_000, onFix: (Fix?) -> Unit) {
        val lm = manager ?: run {
            onFix(lastKnownFix())
            return
        }
        if (!hasPermission()) {
            onFix(null)
            return
        }
        val provider = when {
            safeEnabled(lm, LocationManager.GPS_PROVIDER) -> LocationManager.GPS_PROVIDER
            safeEnabled(lm, LocationManager.NETWORK_PROVIDER) -> LocationManager.NETWORK_PROVIDER
            else -> null
        }
        if (provider == null) {
            onFix(lastKnownFix())
            return
        }

        var finished = false
        val listener = object : LocationListener {
            override fun onLocationChanged(location: Location) {
                if (finished) return
                finished = true
                stop(lm, this)
                onFix(toFix(location))
            }

            @Deprecated("Required by the platform on older versions")
            override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit

            override fun onProviderEnabled(provider: String) = Unit

            override fun onProviderDisabled(provider: String) {
                if (finished) return
                finished = true
                stop(lm, this)
                onFix(lastKnownFix())
            }
        }

        try {
            lm.requestSingleUpdate(provider, listener, Looper.getMainLooper())
        } catch (e: SecurityException) {
            onFix(lastKnownFix())
            return
        }

        main.postDelayed({
            if (finished) return@postDelayed
            finished = true
            stop(lm, listener)
            onFix(lastKnownFix())
        }, timeoutMs)
    }

    /** Battery level as 0..100, or null when Android will not report it. */
    fun batteryPercent(): Int? {
        val intent: Intent = try {
            context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        } catch (e: Exception) {
            null
        } ?: return null
        val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
        val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
        if (level < 0 || scale <= 0) return null
        return (level * 100 / scale).coerceIn(0, 100)
    }

    @SuppressLint("MissingPermission")
    private fun stop(lm: LocationManager, listener: LocationListener) {
        try {
            lm.removeUpdates(listener)
        } catch (e: SecurityException) {
            // Nothing to undo.
        }
    }

    private fun safeEnabled(lm: LocationManager, provider: String): Boolean = try {
        lm.isProviderEnabled(provider)
    } catch (e: Exception) {
        false
    }

    private fun toFix(location: Location): Fix {
        val age = if (location.time > 0L) {
            ((System.currentTimeMillis() - location.time) / 1000L).coerceAtLeast(0L)
        } else {
            null
        }
        val accuracy = if (location.hasAccuracy()) location.accuracy.toInt().coerceIn(0, 65_534) else null
        return Fix(location.latitude, location.longitude, accuracy, age, location.provider)
    }

    companion object {
        private val PROVIDERS = listOf(
            LocationManager.GPS_PROVIDER,
            LocationManager.NETWORK_PROVIDER,
            LocationManager.PASSIVE_PROVIDER,
        )
    }
}
