package com.jarvis.companion.service

import android.Manifest
import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.Ringtone
import android.media.RingtoneManager
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.provider.ContactsContract
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.jarvis.companion.MainActivity
import com.jarvis.companion.network.JarvisSocketClient
import com.jarvis.companion.security.KeystoreCryptoManager
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject

data class CompanionServiceSnapshot(
    val enabled: Boolean = false,
    val online: Boolean = false,
    val statusText: String = "Companion Off",
    val activeUrl: String = "",
    val sessionToken: String = "",
    val companionUnlocked: Boolean = false,
    val isRinging: Boolean = false
)

data class PendingCommandEvent(
    val commandId: String,
    val action: String,
    val params: JSONObject
)

object JarvisServiceBus {
    private val _state = MutableStateFlow(CompanionServiceSnapshot())
    val state: StateFlow<CompanionServiceSnapshot> = _state

    private val _commands = MutableSharedFlow<PendingCommandEvent>(extraBufferCapacity = 16)
    val commands: SharedFlow<PendingCommandEvent> = _commands

    fun update(transform: (CompanionServiceSnapshot) -> CompanionServiceSnapshot) {
        _state.value = transform(_state.value)
    }

    fun emitCommand(cmd: PendingCommandEvent) {
        _commands.tryEmit(cmd)
    }
}

/**
 * 24/7 Foreground Service maintaining an authenticated Tailscale/LAN WebSocket link.
 * Turning the Master Switch OFF calls stopSelf() and removes the ongoing notification.
 */
class JarvisCompanionService : Service() {

    companion object {
        const val ACTION_START = "com.jarvis.companion.ACTION_START"
        const val ACTION_TURN_OFF = "com.jarvis.companion.ACTION_TURN_OFF"
        const val ACTION_ACK_COMMAND = "com.jarvis.companion.ACTION_ACK_COMMAND"
        const val ACTION_STOP_RING = "com.jarvis.companion.ACTION_STOP_RING"
        private const val CHANNEL_SERVICE = "jarvis_companion_service"
        private const val CHANNEL_ALERTS = "jarvis_alerts"
        private const val NOTIF_ID = 1001
        private const val RING_NOTIF_ID = 1002
        private const val RING_TIMEOUT_MS = 45_000L
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var reconnectJob: Job? = null
    private var ringTimeoutJob: Job? = null
    private var activeRingtone: Ringtone? = null
    private var pendingCallNumber: String? = null
    private var pendingCallLabel: String? = null
    private var unlockCallReceiver: BroadcastReceiver? = null
    private val crypto by lazy { KeystoreCryptoManager() }
    private lateinit var socketClient: JarvisSocketClient
    private var companionUnlocked = false

    override fun onCreate() {
        super.onCreate()
        ensureChannels()

        socketClient = JarvisSocketClient(
            crypto = crypto,
            onCommand = { cmdId, action, params -> handleCommand(cmdId, action, params) },
            onStatusChange = { status, online ->
                JarvisServiceBus.update {
                    it.copy(statusText = status, online = online)
                }
                updateServiceNotification(if (online) "Online — Connected to Laptop" else status)
                if (online) pushBatteryTelemetry()
            },
            onSessionToken = { token ->
                getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
                    .edit().putString("session_token", token).apply()
                JarvisServiceBus.update { it.copy(sessionToken = token) }
            }
        )
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_TURN_OFF -> {
                getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
                    .edit().putBoolean("jarvis_enabled", false).apply()
                shutdownService()
                return START_NOT_STICKY
            }
            ACTION_ACK_COMMAND -> {
                val cmdId = intent.getStringExtra("command_id") ?: ""
                val ok = intent.getBooleanExtra("ok", false)
                val detail = intent.getStringExtra("detail") ?: ""
                val unlocked = intent.getBooleanExtra("unlocked", companionUnlocked)
                companionUnlocked = unlocked
                JarvisServiceBus.update { it.copy(companionUnlocked = unlocked) }
                if (cmdId.isNotEmpty()) {
                    socketClient.sendCommandAck(cmdId, ok, detail)
                }
                pushBatteryTelemetry()
                return START_STICKY
            }
            ACTION_STOP_RING -> {
                stopRinging()
                return START_STICKY
            }
        }

        val prefs = getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
        val token = prefs.getString("session_token", "") ?: ""

        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIF_ID,
                    buildServiceNotification("Connecting to Laptop..."),
                    android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                )
            } else {
                startForeground(NOTIF_ID, buildServiceNotification("Connecting to Laptop..."))
            }
        } catch (e: Exception) {
            prefs.edit().putBoolean("jarvis_enabled", false).apply()
            JarvisServiceBus.update {
                it.copy(enabled = false, online = false, statusText = "Service error: ${e.message}")
            }
            stopSelf()
            return START_NOT_STICKY
        }

        prefs.edit().putBoolean("jarvis_enabled", true).apply()
        JarvisServiceBus.update { it.copy(enabled = true, sessionToken = token) }
        startReconnectLoop()
        return START_STICKY
    }

    private fun startReconnectLoop() {
        if (reconnectJob?.isActive == true) return
        reconnectJob = scope.launch {
            var backoffMs = 2000L
            while (isActive) {
                val snap = JarvisServiceBus.state.value
                val prefs = getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
                val deviceId = prefs.getString("device_id", "") ?: ""
                val primaryUrl = prefs.getString("server_url", "") ?: ""
                val fallbacksRaw = prefs.getString("fallback_urls", "") ?: ""
                val candidates = (listOf(primaryUrl) + fallbacksRaw.split(","))
                    .map { it.trim() }.filter { it.isNotEmpty() }.distinct()

                if (deviceId.isEmpty() || candidates.isEmpty()) {
                    JarvisServiceBus.update {
                        it.copy(online = false, statusText = "Pair phone to begin")
                    }
                    delay(4000L)
                    continue
                }

                if (!snap.online) {
                    val reachable = socketClient.pickReachableUrl(candidates) ?: primaryUrl
                    JarvisServiceBus.update {
                        it.copy(activeUrl = reachable, statusText = "Connecting to $reachable...")
                    }
                    socketClient.connectWebSocket(reachable, deviceId)
                    delay(backoffMs)
                    backoffMs = (backoffMs * 2).coerceAtMost(30000L)
                } else {
                    backoffMs = 2000L
                    pushBatteryTelemetry()
                    delay(30000L)
                }
            }
        }
    }

    private fun handleCommand(cmdId: String, action: String, params: JSONObject) {
        when (action) {
            "wake_screen" -> {
                wakeDisplay()
                showAlertNotification("J.A.R.V.I.S.", "Desktop requested wake screen")
                socketClient.sendCommandAck(cmdId, true, "Display wake notification posted")
            }
            "biometric_auth_request" -> {
                wakeDisplay()
                // Open MainActivity so Samsung BiometricPrompt runs visibly & securely
                val openIntent = Intent(this, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                    putExtra("pending_cmd_id", cmdId)
                    putExtra("pending_action", action)
                    putExtra("pending_reason", params.optString("reason", "Verify identity for J.A.R.V.I.S."))
                }
                startActivity(openIntent)
                JarvisServiceBus.emitCommand(PendingCommandEvent(cmdId, action, params))
            }
            "ring_find" -> {
                startRinging()
                socketClient.sendCommandAck(cmdId, true, "Ringing phone")
            }
            "stop_ring" -> {
                stopRinging()
                socketClient.sendCommandAck(cmdId, true, "Stopped ringing")
            }
            "place_call" -> {
                val target = params.optString("target", "").trim()
                handlePlaceCall(cmdId, target)
            }
            "send_notification" -> {
                showAlertNotification(
                    params.optString("title", "J.A.R.V.I.S."),
                    params.optString("message", "")
                )
                socketClient.sendCommandAck(cmdId, true, "Notification displayed")
            }
            "lock_companion" -> {
                companionUnlocked = false
                JarvisServiceBus.update { it.copy(companionUnlocked = false) }
                pushBatteryTelemetry()
                socketClient.sendCommandAck(cmdId, true, "Companion session locked")
            }
            "request_status" -> {
                pushBatteryTelemetry()
                socketClient.sendCommandAck(cmdId, true, "Status updated")
            }
            else -> socketClient.sendCommandAck(cmdId, false, "Unsupported action: $action")
        }
    }

    private fun handlePlaceCall(cmdId: String, target: String) {
        if (target.isEmpty()) {
            socketClient.sendCommandAck(cmdId, false, "No target contact or number provided")
            return
        }
        val number = resolveCallableNumber(target)
        if (number == null) {
            socketClient.sendCommandAck(cmdId, false, "Could not find contact '$target' (or READ_CONTACTS not granted)")
            showAlertNotification("J.A.R.V.I.S. // CALL", "Contact '$target' not found.")
            return
        }

        val km = getSystemService(Context.KEYGUARD_SERVICE) as? KeyguardManager
        if (km != null && km.isKeyguardLocked) {
            pendingCallNumber = number
            pendingCallLabel = target
            ensureUnlockCallReceiver()
            wakeDisplay()
            showAlertNotification("J.A.R.V.I.S. // UNLOCK TO CALL", "Unlock phone to automatically dial $target ($number).")
            socketClient.sendCommandAck(cmdId, true, "Phone locked — queued call to $target ($number) until unlocked")
        } else {
            placeDirectCall(number)
            socketClient.sendCommandAck(cmdId, true, "Dialing $target ($number)")
        }
    }

    private fun resolveCallableNumber(target: String): String? {
        val hasLetters = target.any { it.isLetter() }
        if (!hasLetters && target.count { it.isDigit() } >= 3) {
            return target.filter { it.isDigit() || it == '+' }
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            return null
        }
        val cursor = contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            arrayOf(ContactsContract.CommonDataKinds.Phone.NUMBER),
            "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ?",
            arrayOf("%$target%"),
            null
        )
        cursor?.use {
            if (it.moveToFirst()) {
                val raw = it.getString(0) ?: return null
                return raw.filter { ch -> ch.isDigit() || ch == '+' }.ifEmpty { null }
            }
        }
        return null
    }

    private fun placeDirectCall(number: String) {
        val hasCallPerm = ContextCompat.checkSelfPermission(this, Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
        val callIntent = Intent(if (hasCallPerm) Intent.ACTION_CALL else Intent.ACTION_DIAL).apply {
            data = Uri.parse("tel:$number")
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        startActivity(callIntent)
    }

    private fun ensureUnlockCallReceiver() {
        if (unlockCallReceiver != null) return
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                if (intent?.action == Intent.ACTION_USER_PRESENT) {
                    val num = pendingCallNumber
                    pendingCallNumber = null
                    pendingCallLabel = null
                    unregisterUnlockCallReceiver()
                    if (!num.isNullOrEmpty()) {
                        placeDirectCall(num)
                    }
                }
            }
        }
        unlockCallReceiver = receiver
        val filter = IntentFilter(Intent.ACTION_USER_PRESENT)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            registerReceiver(receiver, filter)
        }
    }

    private fun unregisterUnlockCallReceiver() {
        unlockCallReceiver?.let {
            try {
                unregisterReceiver(it)
            } catch (_: Exception) {
            }
        }
        unlockCallReceiver = null
    }

    private fun wakeDisplay() {
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        @Suppress("DEPRECATION")
        val wl = pm.newWakeLock(
            PowerManager.SCREEN_BRIGHT_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP,
            "jarvis:WakeDisplay"
        )
        wl.acquire(5_000L)
    }

    private fun pushBatteryTelemetry() {
        val intent = registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val pct = if (level >= 0 && scale > 0) (level * 100) / scale else -1
        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val charging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL
        if (pct >= 0) {
            socketClient.sendStatusUpdate(pct, charging, companionUnlocked)
        }
    }

    @Synchronized
    private fun startRinging() {
        stopRinging()
        val uri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
        val ringtone = RingtoneManager.getRingtone(applicationContext, uri)
        if (ringtone != null) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.LOLLIPOP) {
                ringtone.audioAttributes = AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                    .build()
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                ringtone.isLooping = true
            }
            ringtone.play()
            activeRingtone = ringtone
        }
        JarvisServiceBus.update { it.copy(isRinging = true) }
        showRingingNotification()

        ringTimeoutJob = scope.launch {
            delay(RING_TIMEOUT_MS)
            stopRinging()
        }
    }

    @Synchronized
    private fun stopRinging() {
        ringTimeoutJob?.cancel()
        ringTimeoutJob = null
        try {
            activeRingtone?.stop()
        } catch (_: Exception) {
        }
        activeRingtone = null
        val nm = getSystemService(NotificationManager::class.java)
        nm.cancel(RING_NOTIF_ID)
        JarvisServiceBus.update { it.copy(isRinging = false) }
    }

    private fun showRingingNotification() {
        val openPending = PendingIntent.getActivity(
            this, 2, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val silenceIntent = Intent(this, JarvisCompanionService::class.java).apply {
            action = ACTION_STOP_RING
        }
        val silencePending = PendingIntent.getService(
            this, 3, silenceIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val nm = getSystemService(NotificationManager::class.java)
        val notif = NotificationCompat.Builder(this, CHANNEL_ALERTS)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("J.A.R.V.I.S. // FIND MY PHONE")
            .setContentText("Ringing device — tap STOP RINGING to silence.")
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setVisibility(NotificationCompat.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setContentIntent(openPending)
            .addAction(android.R.drawable.ic_media_pause, "STOP RINGING", silencePending)
            .build()
        nm.notify(RING_NOTIF_ID, notif)
    }

    private fun shutdownService() {
        stopRinging()
        reconnectJob?.cancel()
        socketClient.disconnect()
        JarvisServiceBus.update {
            it.copy(enabled = false, online = false, isRinging = false, statusText = "Companion Off")
        }
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        stopRinging()
        unregisterUnlockCallReceiver()
        reconnectJob?.cancel()
        socketClient.disconnect()
        scope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannels() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_SERVICE, "J.A.R.V.I.S. 24/7 Connection", NotificationManager.IMPORTANCE_LOW)
            )
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ALERTS, "J.A.R.V.I.S. Alerts", NotificationManager.IMPORTANCE_HIGH)
            )
        }
    }

    private fun buildServiceNotification(subtitle: String): Notification {
        val openPending = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        val stopIntent = Intent(this, JarvisCompanionService::class.java).apply { action = ACTION_TURN_OFF }
        val stopPending = PendingIntent.getService(
            this, 1, stopIntent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
        )
        return NotificationCompat.Builder(this, CHANNEL_SERVICE)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("J.A.R.V.I.S. Companion")
            .setContentText(subtitle)
            .setOngoing(true)
            .setContentIntent(openPending)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Turn Off", stopPending)
            .build()
    }

    private fun updateServiceNotification(subtitle: String) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIF_ID, buildServiceNotification(subtitle))
    }

    private fun showAlertNotification(title: String, body: String) {
        val nm = getSystemService(NotificationManager::class.java)
        val notif = NotificationCompat.Builder(this, CHANNEL_ALERTS)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title)
            .setContentText(body)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .build()
        nm.notify((System.currentTimeMillis() % 10000).toInt() + 2000, notif)
    }
}

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED) {
            val prefs = context.getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
            val enabled = prefs.getBoolean("jarvis_enabled", false)
            val deviceId = prefs.getString("device_id", "") ?: ""
            if (enabled && deviceId.isNotEmpty()) {
                try {
                    val svc = Intent(context, JarvisCompanionService::class.java).apply {
                        action = JarvisCompanionService.ACTION_START
                    }
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        context.startForegroundService(svc)
                    } else {
                        context.startService(svc)
                    }
                } catch (_: Exception) {
                    // Android 15 restricts FGS auto-start from BOOT_COMPLETED unless battery-exempt
                    prefs.edit().putBoolean("jarvis_enabled", false).apply()
                }
            }
        }
    }
}
