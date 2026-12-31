package com.jarvis.companion

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.speech.RecognizerIntent
import android.view.View
import android.widget.Button
import android.widget.EditText
import android.widget.ScrollView
import android.widget.TextView
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.updatePadding
import com.google.android.material.bottomsheet.BottomSheetDialog
import com.google.android.material.card.MaterialCardView
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.jarvis.companion.ble.BleCompanionManager
import com.jarvis.companion.network.JarvisSocketClient
import com.jarvis.companion.security.BiometricAuthHelper
import com.jarvis.companion.security.KeystoreCryptoManager
import com.jarvis.companion.service.JarvisCompanionService
import com.jarvis.companion.service.JarvisServiceBus
import com.jarvis.companion.ui.OrbView
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONObject

class MainActivity : AppCompatActivity() {

    private val uiScope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val crypto by lazy { KeystoreCryptoManager() }
    private val bleManager by lazy { BleCompanionManager(this) }
    private val httpHelper by lazy {
        JarvisSocketClient(
            crypto = crypto,
            onCommand = { _, _, _ -> },
            onStatusChange = { _, _ -> }
        )
    }

    private lateinit var orbView: OrbView
    private lateinit var statusText: TextView
    private lateinit var linkBadge: TextView
    private lateinit var desktopTelemetry: TextView
    private lateinit var tasksSummary: TextView
    private lateinit var masterSwitch: MaterialSwitch
    private lateinit var stopRingingBtn: Button
    private lateinit var pairingCard: MaterialCardView
    private lateinit var serverUrlInput: EditText
    private lateinit var pairingTokenInput: EditText
    private lateinit var pairingCodeInput: EditText

    private var chatTranscriptRef: TextView? = null
    private var chatInputRef: EditText? = null
    private var chatScrollRef: ScrollView? = null
    private var hudJob: Job? = null

    private val voiceLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == RESULT_OK) {
            val spoken = result.data
                ?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
                ?.firstOrNull()
                ?.trim()
            if (!spoken.isNullOrEmpty()) {
                chatInputRef?.setText(spoken)
                sendChatFromSheet(spoken)
            }
        }
    }

    private val multiPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* Runtime permissions for notifications, calls, and contacts */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        val insetsController = WindowCompat.getInsetsController(window, window.decorView)
        insetsController.isAppearanceLightStatusBars = false
        insetsController.isAppearanceLightNavigationBars = false
        setContentView(R.layout.activity_main)
        applySystemBarInsets()
        requestNotificationPermissionIfNeeded()

        orbView = findViewById(R.id.orbView)
        statusText = findViewById(R.id.tvStatus)
        linkBadge = findViewById(R.id.tvLinkBadge)
        desktopTelemetry = findViewById(R.id.tvDesktopTelemetry)
        tasksSummary = findViewById(R.id.tvTasksSummary)
        masterSwitch = findViewById(R.id.switchMasterPower)
        stopRingingBtn = findViewById(R.id.btnStopRinging)
        pairingCard = findViewById(R.id.cardPairing)
        serverUrlInput = findViewById(R.id.etServerUrl)
        pairingTokenInput = findViewById(R.id.etPairingToken)
        pairingCodeInput = findViewById(R.id.etPairingCode)

        val prefs = getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
        val savedId = prefs.getString("device_id", "") ?: ""
        val savedUrl = prefs.getString("server_url", "") ?: ""
        val savedEnabled = prefs.getBoolean("jarvis_enabled", false)

        if (savedUrl.isNotEmpty()) serverUrlInput.setText(savedUrl)
        pairingCard.visibility = if (savedId.isEmpty()) View.VISIBLE else View.GONE

        masterSwitch.isChecked = savedEnabled
        masterSwitch.setOnCheckedChangeListener { _, isChecked ->
            if (isChecked) {
                startCompanionService()
            } else {
                stopCompanionService()
            }
        }

        if (savedEnabled && savedId.isNotEmpty()) {
            startCompanionService()
        }

        stopRingingBtn.setOnClickListener {
            val stopIntent = Intent(this, JarvisCompanionService::class.java).apply {
                action = JarvisCompanionService.ACTION_STOP_RING
            }
            startService(stopIntent)
        }

        findViewById<Button>(R.id.btnTogglePairing).setOnClickListener {
            pairingCard.visibility = if (pairingCard.visibility == View.VISIBLE) View.GONE else View.VISIBLE
        }

        findViewById<Button>(R.id.btnScanQr).setOnClickListener { launchQrScanner() }
        findViewById<Button>(R.id.btnRefreshHud).setOnClickListener { syncMobileHud() }
        findViewById<Button>(R.id.btnRunBriefing).setOnClickListener { triggerBriefing() }
        findViewById<Button>(R.id.btnOpenChat).setOnClickListener { showChatSheet() }

        findViewById<Button>(R.id.btnPairAndConnect).setOnClickListener { pairAndStartService() }
        findViewById<Button>(R.id.btnBleBeacon).setOnClickListener {
            bleManager.startAdvertising { msg -> runOnUiThread { statusText.text = msg } }
        }

        observeServiceState()
        handleIntentCommand(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntentCommand(intent)
    }

    private fun handleIntentCommand(intent: Intent?) {
        val cmdId = intent?.getStringExtra("pending_cmd_id") ?: return
        val action = intent.getStringExtra("pending_action") ?: return
        if (action == "biometric_auth_request") {
            val reason = intent.getStringExtra("pending_reason") ?: "Verify identity for J.A.R.V.I.S."
            orbView.setOrbState(OrbView.OrbState.ALERT)
            BiometricAuthHelper.promptUserAuthentication(
                activity = this,
                title = "J.A.R.V.I.S. Companion",
                subtitle = reason
            ) { ok, msg ->
                val ackIntent = Intent(this, JarvisCompanionService::class.java).apply {
                    this.action = JarvisCompanionService.ACTION_ACK_COMMAND
                    putExtra("command_id", cmdId)
                    putExtra("ok", ok)
                    putExtra("detail", msg)
                    putExtra("unlocked", ok)
                }
                startService(ackIntent)
                statusText.text = if (ok) "COMPANION UNLOCKED" else "AUTH FAILED"
                orbView.setOrbState(if (ok) OrbView.OrbState.STANDBY else OrbView.OrbState.OFFLINE)
            }
        }
    }

    private fun observeServiceState() {
        uiScope.launch {
            JarvisServiceBus.state.collectLatest { snap ->
                if (masterSwitch.isChecked != snap.enabled) {
                    masterSwitch.setOnCheckedChangeListener(null)
                    masterSwitch.isChecked = snap.enabled
                    masterSwitch.setOnCheckedChangeListener { _, checked ->
                        if (checked) startCompanionService() else stopCompanionService()
                    }
                }
                statusText.text = if (snap.isRinging) "INCOMING FIND-PHONE ALERT" else snap.statusText.uppercase()
                stopRingingBtn.visibility = if (snap.isRinging) View.VISIBLE else View.GONE
                linkBadge.text = when {
                    snap.isRinging -> "RINGING"
                    !snap.enabled -> "POWER OFF"
                    snap.online && snap.activeUrl.contains("://100.") -> "TAILSCALE SECURE"
                    snap.online -> "LAN / DIRECT ONLINE"
                    else -> "CONNECTING..."
                }
                orbView.setOrbState(
                    when {
                        snap.isRinging -> OrbView.OrbState.ALERT
                        !snap.enabled -> OrbView.OrbState.OFFLINE
                        snap.online -> OrbView.OrbState.STANDBY
                        else -> OrbView.OrbState.CONNECTING
                    }
                )
                if (snap.online && snap.sessionToken.isNotEmpty()) {
                    syncMobileHud()
                }
            }
        }

        uiScope.launch {
            JarvisServiceBus.commands.collectLatest { ev ->
                if (ev.action == "biometric_auth_request") {
                    val reason = ev.params.optString("reason", "Verify identity for J.A.R.V.I.S.")
                    BiometricAuthHelper.promptUserAuthentication(
                        activity = this@MainActivity,
                        title = "J.A.R.V.I.S. Companion",
                        subtitle = reason
                    ) { ok, msg ->
                        val ackIntent = Intent(this@MainActivity, JarvisCompanionService::class.java).apply {
                            action = JarvisCompanionService.ACTION_ACK_COMMAND
                            putExtra("command_id", ev.commandId)
                            putExtra("ok", ok)
                            putExtra("detail", msg)
                            putExtra("unlocked", ok)
                        }
                        startService(ackIntent)
                    }
                }
            }
        }
    }

    private fun launchQrScanner() {
        val options = GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .build()
        GmsBarcodeScanning.getClient(this, options)
            .startScan()
            .addOnSuccessListener { barcode ->
                val raw = barcode.rawValue ?: return@addOnSuccessListener
                try {
                    val obj = JSONObject(raw)
                    val server = obj.optString("server", "")
                    val token = obj.optString("pairing_token", "")
                    val code = obj.optString("pairing_code", "")
                    val endpointsArr = obj.optJSONArray("endpoints") ?: obj.optJSONArray("fallback_servers")
                    val fbList = mutableListOf<String>()
                    if (server.isNotEmpty()) fbList.add(server)
                    if (endpointsArr != null) {
                        for (i in 0 until endpointsArr.length()) {
                            val item = endpointsArr.optString(i, "").trim()
                            if (item.isNotEmpty() && !fbList.contains(item)) {
                                fbList.add(item)
                            }
                        }
                    }
                    getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
                        .edit()
                        .putString("fallback_urls", fbList.joinToString(","))
                        .apply()

                    if (server.isNotEmpty()) serverUrlInput.setText(server)
                    if (token.isNotEmpty()) pairingTokenInput.setText(token)
                    if (code.isNotEmpty()) pairingCodeInput.setText(code)
                    pairAndStartService()
                } catch (e: Exception) {
                    statusText.text = "Invalid QR payload"
                }
            }
            .addOnFailureListener { err ->
                statusText.text = "QR scan failed: ${err.message}"
            }
    }

    private fun pairAndStartService() {
        val url = serverUrlInput.text.toString().trim().trimEnd('/')
        val token = pairingTokenInput.text.toString().trim()
        val code = pairingCodeInput.text.toString().trim()
        val prefs = getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)

        if (url.isEmpty()) {
            statusText.text = "Enter Desktop URL or scan QR."
            return
        }
        if (token.isNotEmpty() && code.isNotEmpty()) {
            orbView.setOrbState(OrbView.OrbState.CONNECTING)
            statusText.text = "PROBING ROUTES..."

            val fallbackSaved = (prefs.getString("fallback_urls", "") ?: "")
                .split(",")
                .map { it.trim().trimEnd('/') }
                .filter { it.isNotEmpty() }
            val candidates = (listOf(url) + fallbackSaved).distinct()

            uiScope.launch(Dispatchers.IO) {
                val probe = httpHelper.probeReachableEndpoint(candidates)
                val targetUrl = probe.reachableUrl
                if (targetUrl == null) {
                    withContext(Dispatchers.Main) {
                        orbView.setOrbState(OrbView.OrbState.ALERT)
                        val summary = probe.diagnostics.joinToString("\n")
                        statusText.text = "UNREACHABLE — CHECK TAILSCALE OR WIFI/FIREWALL"
                        desktopTelemetry.text = "Route diagnostics:\n$summary"
                    }
                    return@launch
                }

                withContext(Dispatchers.Main) {
                    serverUrlInput.setText(targetUrl)
                    statusText.text = "PAIRING VIA ${if (targetUrl.contains("://100.")) "TAILSCALE" else "LAN"}..."
                }

                val res = httpHelper.completePairing(targetUrl, token, code, Build.MODEL ?: "Samsung Android")
                withContext(Dispatchers.Main) {
                    res.onSuccess { devId ->
                        prefs.edit()
                            .putString("device_id", devId)
                            .putString("server_url", targetUrl)
                            .putBoolean("jarvis_enabled", true)
                            .apply()
                        pairingCard.visibility = View.GONE
                        startCompanionService()
                    }.onFailure { err ->
                        orbView.setOrbState(OrbView.OrbState.ALERT)
                        statusText.text = "Pair failed: ${err.message}"
                    }
                }
            }
        } else if ((prefs.getString("device_id", "") ?: "").isNotEmpty()) {
            prefs.edit().putString("server_url", url).apply()
            startCompanionService()
        } else {
            statusText.text = "Scan QR or enter Token & Code."
        }
    }

    private fun syncMobileHud() {
        val snap = JarvisServiceBus.state.value
        val url = snap.activeUrl.ifEmpty {
            getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE).getString("server_url", "") ?: ""
        }
        if (url.isEmpty() || snap.sessionToken.isEmpty()) return

        hudJob?.cancel()
        hudJob = uiScope.launch(Dispatchers.IO) {
            val res = httpHelper.fetchMobileHud(url, snap.sessionToken)
            withContext(Dispatchers.Main) {
                res.onSuccess { hud ->
                    val sys = hud.optJSONObject("system")
                    val ai = hud.optJSONObject("ai")
                    val auto = hud.optJSONObject("autonomous")
                    val tasks = hud.optJSONObject("tasks")

                    val cpu = sys?.optDouble("cpu_percent", 0.0) ?: 0.0
                    val ram = sys?.optDouble("ram_percent", 0.0) ?: 0.0
                    val batt = if (sys?.has("battery_percent") == true && !sys.isNull("battery_percent")) {
                        "${sys.optInt("battery_percent")}%"
                    } else "AC"
                    val mode = ai?.optString("mode_label", "Normal") ?: "Normal"
                    val provider = ai?.optString("last_provider", "gemini")?.uppercase() ?: "GEMINI"
                    val autoState = if (auto?.optBoolean("enabled") == true) "ACTIVE" else "PAUSED"

                    desktopTelemetry.text =
                        "CPU: ${cpu.toInt()}%  |  RAM: ${ram.toInt()}%  |  Battery: $batt\n" +
                        "Mode: $mode  |  AI Core: $provider\n" +
                        "Autonomous: $autoState"

                    val urgentCount = tasks?.optInt("urgent_count", 0) ?: 0
                    val pendingCount = tasks?.optInt("pending_count", 0) ?: 0
                    val items = tasks?.optJSONArray("pending_items")
                    val sb = StringBuilder("Pending: $pendingCount  |  Urgent: $urgentCount")
                    if (items != null && items.length() > 0) {
                        for (i in 0 until minOf(items.length(), 4)) {
                            val t = items.getJSONObject(i)
                            sb.append("\n• ${t.optString("title")} (${t.optString("due_date")})")
                        }
                    }
                    tasksSummary.text = sb.toString()
                }.onFailure { err ->
                    desktopTelemetry.text = "HUD sync error: ${err.message}"
                }
            }
        }
    }

    private fun triggerBriefing() {
        val snap = JarvisServiceBus.state.value
        if (snap.activeUrl.isEmpty() || snap.sessionToken.isEmpty()) {
            statusText.text = "Connect to laptop first."
            return
        }
        orbView.setOrbState(OrbView.OrbState.THINKING)
        uiScope.launch(Dispatchers.IO) {
            val res = httpHelper.triggerBriefing(snap.activeUrl, snap.sessionToken)
            withContext(Dispatchers.Main) {
                orbView.setOrbState(OrbView.OrbState.STANDBY)
                res.onSuccess { data ->
                    val arr = data.optJSONArray("actions")
                    val lines = mutableListOf<String>()
                    if (arr != null) {
                        for (i in 0 until arr.length()) lines.add("• ${arr.getString(i)}")
                    }
                    tasksSummary.text = lines.joinToString("\n").ifEmpty { "Briefing complete." }
                }.onFailure { err ->
                    tasksSummary.text = "Briefing error: ${err.message}"
                }
            }
        }
    }

    private fun showChatSheet() {
        val dialog = BottomSheetDialog(this)
        val view = layoutInflater.inflate(R.layout.dialog_chat, null)
        dialog.setContentView(view)

        val transcript = view.findViewById<TextView>(R.id.tvChatTranscript)
        val input = view.findViewById<EditText>(R.id.etChatInput)
        val scroll = view.findViewById<ScrollView>(R.id.chatScroll)
        chatTranscriptRef = transcript
        chatInputRef = input
        chatScrollRef = scroll

        view.findViewById<Button>(R.id.btnSendChat).setOnClickListener {
            val msg = input.text.toString().trim()
            if (msg.isNotEmpty()) {
                input.setText("")
                sendChatFromSheet(msg)
            }
        }

        view.findViewById<Button>(R.id.btnVoiceInput).setOnClickListener {
            val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
                putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
                putExtra(RecognizerIntent.EXTRA_PROMPT, "Speak to J.A.R.V.I.S.")
            }
            voiceLauncher.launch(intent)
        }

        dialog.show()
    }

    private fun sendChatFromSheet(message: String) {
        val snap = JarvisServiceBus.state.value
        val transcript = chatTranscriptRef ?: return
        if (!snap.online || snap.activeUrl.isEmpty() || snap.sessionToken.isEmpty()) {
            transcript.append("\n\n[!] Turn J.A.R.V.I.S. ON and connect to laptop first.")
            return
        }

        transcript.append("\n\nYou: $message\nJ.A.R.V.I.S.: ")
        orbView.setOrbState(OrbView.OrbState.THINKING)

        uiScope.launch(Dispatchers.IO) {
            httpHelper.streamChat(
                serverBaseUrl = snap.activeUrl,
                sessionToken = snap.sessionToken,
                message = message,
                onChunk = { chunk ->
                    runOnUiThread {
                        transcript.append(chunk)
                        chatScrollRef?.fullScroll(View.FOCUS_DOWN)
                    }
                },
                onTool = { toolName ->
                    runOnUiThread {
                        transcript.append("\n[Tool: $toolName]\n")
                    }
                },
                onDone = {
                    runOnUiThread { orbView.setOrbState(OrbView.OrbState.STANDBY) }
                },
                onError = { err ->
                    runOnUiThread {
                        orbView.setOrbState(OrbView.OrbState.ALERT)
                        transcript.append("\n[Error: $err]")
                    }
                }
            )
        }
    }

    private fun startCompanionService() {
        try {
            val intent = Intent(this, JarvisCompanionService::class.java).apply {
                action = JarvisCompanionService.ACTION_START
            }
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
        } catch (e: Exception) {
            getSharedPreferences("jarvis_prefs", Context.MODE_PRIVATE)
                .edit().putBoolean("jarvis_enabled", false).apply()
            masterSwitch.isChecked = false
            statusText.text = "Cannot start 24/7 service: ${e.message}"
        }
    }

    private fun stopCompanionService() {
        bleManager.stopAdvertising()
        val intent = Intent(this, JarvisCompanionService::class.java).apply {
            action = JarvisCompanionService.ACTION_TURN_OFF
        }
        startService(intent)
    }

    private fun requestNotificationPermissionIfNeeded() {
        val needed = mutableListOf<String>()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            needed.add(Manifest.permission.POST_NOTIFICATIONS)
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CALL_PHONE) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.CALL_PHONE)
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.READ_CONTACTS) != PackageManager.PERMISSION_GRANTED) {
            needed.add(Manifest.permission.READ_CONTACTS)
        }
        if (needed.isNotEmpty()) {
            multiPermLauncher.launch(needed.toTypedArray())
        }
    }

    private fun applySystemBarInsets() {
        val root = findViewById<View>(R.id.rootHud) ?: return
        val basePad = (16 * resources.displayMetrics.density).toInt()
        ViewCompat.setOnApplyWindowInsetsListener(root) { v, windowInsets ->
            val bars = windowInsets.getInsets(
                WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout()
            )
            v.updatePadding(
                left = basePad + bars.left,
                top = basePad + bars.top,
                right = basePad + bars.right,
                bottom = basePad + bars.bottom
            )
            windowInsets
        }
    }

    override fun onDestroy() {
        uiScope.cancel()
        super.onDestroy()
    }
}
