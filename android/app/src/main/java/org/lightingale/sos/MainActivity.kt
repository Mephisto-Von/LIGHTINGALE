package org.lightingale.sos

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import org.lightingale.sos.ui.LightingaleTheme
import org.lightingale.sos.ui.SosScreen

class MainActivity : ComponentActivity() {

    private val viewModel: SosViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val permissionLauncher =
            registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
                if (grants.values.all { it }) viewModel.startScan()
            }

        setContent {
            LightingaleTheme {
                val state by viewModel.ui.collectAsStateWithLifecycle()

                LaunchedEffect(Unit) {
                    val missing = requiredPermissions().filter {
                        ContextCompat.checkSelfPermission(this@MainActivity, it) !=
                            PackageManager.PERMISSION_GRANTED
                    }
                    if (missing.isNotEmpty()) {
                        permissionLauncher.launch(missing.toTypedArray())
                    }
                }

                SosScreen(
                    state = state,
                    onScan = viewModel::startScan,
                    onConnect = viewModel::connect,
                    onDisconnect = viewModel::disconnect,
                    onSelectNeed = viewModel::selectNeed,
                    onPeopleChange = viewModel::setPeople,
                    onTextChange = viewModel::setText,
                    onSend = viewModel::sendSos,
                    onCancel = viewModel::cancelLast,
                    onRefreshFix = viewModel::refreshFix,
                    onDismissError = viewModel::clearError,
                )
            }
        }
    }

    private fun requiredPermissions(): List<String> {
        val permissions = mutableListOf(Manifest.permission.ACCESS_FINE_LOCATION)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            permissions += Manifest.permission.BLUETOOTH_SCAN
            permissions += Manifest.permission.BLUETOOTH_CONNECT
        }
        return permissions
    }
}
