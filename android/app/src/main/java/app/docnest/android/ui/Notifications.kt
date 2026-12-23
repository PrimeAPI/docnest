package app.docnest.android.ui

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.BatteryAlert
import androidx.compose.material.icons.outlined.Notifications
import androidx.compose.material.icons.outlined.NotificationsActive
import androidx.compose.material.icons.outlined.NotificationsOff
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import app.docnest.android.push.Push
import app.docnest.android.push.PushState
import kotlinx.coroutines.flow.filterNotNull
import kotlinx.coroutines.launch

/** Registers this phone at every unlock, and asks for the permissions the first time. */
@Composable
fun NotificationSetup(version: Int, onArrived: () -> Unit) {
    val context = LocalContext.current
    val session = LocalSession.current
    val api = LocalApi.current
    var requested by remember { mutableStateOf(false) }

    val ask = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (granted) allowInBackground(context)
    }
    LaunchedEffect(Unit) {
        if (!Push.firstTime(context)) return@LaunchedEffect
        if (Build.VERSION.SDK_INT >= 33 && !Push.allowed(context)) {
            ask.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            allowInBackground(context)
        }
    }
    LaunchedEffect(version) { // tried again whenever the app is reopened, until it worked
        if (requested && Push.state.value == PushState.On) return@LaunchedEffect
        session.attempt { api.pushKey().key }
            .onSuccess { Push.register(context, it); requested = true }
            .onFailure { Push.state.value = PushState.Failed(it.userMessage()) }
    }
    LaunchedEffect(version) {
        Push.registration.filterNotNull().collect { registration ->
            session.attempt { api.pushRegister(registration) }
                .onSuccess { Push.state.value = PushState.On }
                .onFailure { Push.state.value = PushState.Failed(it.userMessage()) }
        }
    }
    LaunchedEffect(Unit) { Push.arrived.collect { onArrived() } }
}

private fun runsInBackground(context: Context) =
    context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)

/**
 * Android's own dialog. Some manufacturers put apps that were not opened for days to sleep and
 * drop their notifications; this keeps DocNest off that list. It does no work in the background.
 */
@SuppressLint("BatteryLife") // not distributed through Google Play
private fun allowInBackground(context: Context) {
    if (runsInBackground(context)) return
    runCatching {
        context.startActivity(
            Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:${context.packageName}")),
        )
    }
}

@Composable
fun NotificationSettings() {
    val context = LocalContext.current
    val session = LocalSession.current
    val api = LocalApi.current
    val nav = LocalNav.current
    val scope = rememberCoroutineScope()
    val state by Push.state.collectAsState()
    // Read again after coming back from the Android settings
    val allowed = remember(nav.version) { Push.allowed(context) }
    val background = remember(nav.version) { runsInBackground(context) }

    fun openAndroidSettings() = context.startActivity(
        Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, context.packageName),
    )

    if (!allowed) {
        SettingsItem(Icons.Outlined.NotificationsOff, "Notifications are off", "Tap to allow them in the Android settings.") { openAndroidSettings() }
        return
    }
    SettingsItem(
        Icons.Outlined.Notifications,
        "Notifications",
        when (val s = state) {
            PushState.On -> "On. You hear about every new document, also while DocNest is closed. Tap for sound and lock screen."
            PushState.Connecting -> "Connecting…"
            is PushState.Failed -> "Not connected. ${s.reason}"
        },
    ) { openAndroidSettings() }
    if (!background) {
        SettingsItem(
            Icons.Outlined.BatteryAlert,
            "Allow in the background",
            "Without this, some phones hold notifications back when you have not opened DocNest for a few days.",
        ) { allowInBackground(context) }
    }
    if (state == PushState.On) {
        SettingsItem(Icons.Outlined.NotificationsActive, "Send a test notification", "Your DocNest server sends one to this phone now.") {
            scope.launch { session.attempt { api.pushTest() }.onFailure { nav.toast(it.userMessage()) } }
        }
    }
}
