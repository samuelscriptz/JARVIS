package com.jarvis.companion.network

import com.jarvis.companion.security.KeystoreCryptoManager
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.util.concurrent.Callable
import java.util.concurrent.ExecutorCompletionService
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * Handles pairing, ECDSA challenge-response WebSocket sessions,
 * authenticated Mobile HUD fetches, briefings, and on-demand Chat streaming.
 */
class JarvisSocketClient(
    private val crypto: KeystoreCryptoManager,
    private val onCommand: (commandId: String, action: String, params: JSONObject) -> Unit,
    private val onStatusChange: (status: String, online: Boolean) -> Unit,
    private val onSessionToken: (token: String) -> Unit = {}
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .build()

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(5, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    private val probeClient = OkHttpClient.Builder()
        .connectTimeout(1800, TimeUnit.MILLISECONDS)
        .readTimeout(1800, TimeUnit.MILLISECONDS)
        .build()

    data class EndpointProbeResult(
        val reachableUrl: String?,
        val diagnostics: List<String>
    )

    private var socket: WebSocket? = null
    private var pairedDeviceId: String = ""

    fun completePairing(
        serverBaseUrl: String,
        pairingToken: String,
        pairingCode: String,
        deviceName: String
    ): Result<String> {
        return try {
            val payload = JSONObject().apply {
                put("pairing_token", pairingToken)
                put("pairing_code", pairingCode)
                put("device_name", deviceName)
                put("device_public_key_pem", crypto.getPublicKeyPem())
                put("platform", "android")
            }
            val req = Request.Builder()
                .url("${serverBaseUrl.trimEnd('/')}/api/devices/pair/complete")
                .post(payload.toString().toRequestBody("application/json".toMediaType()))
                .build()

            httpClient.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return Result.failure(IllegalStateException("Pair failed (${resp.code}): $body"))
                }
                val json = JSONObject(body)
                val deviceId = json.getJSONObject("device").getString("device_id")
                pairedDeviceId = deviceId
                Result.success(deviceId)
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    fun probeReachableEndpoint(urls: List<String>): EndpointProbeResult {
        val cleanUrls = urls
            .map { it.trim().trimEnd('/') }
            .filter { it.isNotEmpty() }
            .distinct()
        if (cleanUrls.isEmpty()) {
            return EndpointProbeResult(null, listOf("No server URLs configured."))
        }

        val pool = Executors.newFixedThreadPool(minOf(cleanUrls.size, 4))
        val completion = ExecutorCompletionService<Pair<String, String?>>(pool)
        val diagnostics = mutableListOf<String>()

        return try {
            val futures = cleanUrls.map { url ->
                completion.submit(Callable {
                    try {
                        val req = Request.Builder().url("$url/api/health").get().build()
                        probeClient.newCall(req).execute().use { resp ->
                            if (resp.isSuccessful) url to null
                            else url to "HTTP ${resp.code}"
                        }
                    } catch (e: Exception) {
                        val hint = when {
                            url.contains("://100.") -> "Tailscale unreachable (turn ON Tailscale VPN)"
                            url.contains("://192.168.") || url.contains("://10.") -> "LAN unreachable (check Wi-Fi & Firewall TCP 8899)"
                            else -> e.message ?: "Connection failed"
                        }
                        url to hint
                    }
                })
            }

            var winner: String? = null
            for (i in cleanUrls.indices) {
                val (candidateUrl, err) = completion.take().get()
                if (err == null) {
                    winner = candidateUrl
                    break
                } else {
                    diagnostics.add("$candidateUrl -> $err")
                }
            }
            futures.forEach { it.cancel(true) }
            EndpointProbeResult(winner, diagnostics)
        } catch (e: Exception) {
            EndpointProbeResult(null, listOf(e.message ?: "Probe failed"))
        } finally {
            pool.shutdownNow()
        }
    }

    fun pickReachableUrl(urls: List<String>): String? {
        return probeReachableEndpoint(urls).reachableUrl
    }

    fun connectWebSocket(serverBaseUrl: String, deviceId: String) {
        disconnect()
        pairedDeviceId = deviceId
        val wsBase = serverBaseUrl.trimEnd('/')
            .replaceFirst("^https://".toRegex(), "wss://")
            .replaceFirst("^http://".toRegex(), "ws://")

        val req = Request.Builder().url("$wsBase/ws/devices/$deviceId").build()
        socket = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                onStatusChange("Authenticating...", false)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val msg = JSONObject(text)
                when (msg.optString("type")) {
                    "challenge" -> {
                        val nonce = msg.getString("nonce")
                        val ts = msg.getDouble("timestamp").toLong()
                        val sig = crypto.signChallenge(deviceId, nonce, ts)
                        val reply = JSONObject().apply {
                            put("type", "challenge_response")
                            put("nonce", nonce)
                            put("timestamp", ts)
                            put("signature", sig)
                        }
                        webSocket.send(reply.toString())
                    }
                    "auth_ok" -> {
                        val token = msg.optString("session_token", "")
                        if (token.isNotEmpty()) {
                            onSessionToken(token)
                        }
                        onStatusChange("Authenticated & Online", true)
                    }
                    "command" -> {
                        val cmdId = msg.optString("command_id")
                        val action = msg.optString("action")
                        val params = msg.optJSONObject("params") ?: JSONObject()
                        onCommand(cmdId, action, params)
                    }
                }
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                onStatusChange("Disconnected ($code): $reason", false)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                onStatusChange("Offline: ${t.message ?: "unreachable"}", false)
            }
        })
    }

    fun fetchMobileHud(serverBaseUrl: String, sessionToken: String): Result<JSONObject> {
        return try {
            val req = Request.Builder()
                .url("${serverBaseUrl.trimEnd('/')}/api/mobile/hud")
                .addHeader("Authorization", "Bearer $sessionToken")
                .get()
                .build()
            httpClient.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return Result.failure(IllegalStateException("HUD HTTP ${resp.code}: $body"))
                }
                Result.success(JSONObject(body))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    fun triggerBriefing(serverBaseUrl: String, sessionToken: String): Result<JSONObject> {
        return try {
            val req = Request.Builder()
                .url("${serverBaseUrl.trimEnd('/')}/api/autonomous/briefing")
                .addHeader("Authorization", "Bearer $sessionToken")
                .post("{}".toRequestBody("application/json".toMediaType()))
                .build()
            httpClient.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return Result.failure(IllegalStateException("Briefing HTTP ${resp.code}: $body"))
                }
                Result.success(JSONObject(body))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    fun streamChat(
        serverBaseUrl: String,
        sessionToken: String,
        message: String,
        onChunk: (String) -> Unit,
        onTool: (String) -> Unit,
        onDone: () -> Unit,
        onError: (String) -> Unit
    ) {
        try {
            val payload = JSONObject().put("message", message).toString()
            val req = Request.Builder()
                .url("${serverBaseUrl.trimEnd('/')}/api/chat")
                .addHeader("Authorization", "Bearer $sessionToken")
                .post(payload.toRequestBody("application/json".toMediaType()))
                .build()

            httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    onError("HTTP ${resp.code}: ${resp.body?.string().orEmpty()}")
                    return
                }
                val bodyStream = resp.body?.byteStream() ?: run {
                    onError("Empty chat stream")
                    return
                }
                val reader = BufferedReader(InputStreamReader(bodyStream, Charsets.UTF_8))
                var line: String?
                while (reader.readLine().also { line = it } != null) {
                    val trimmed = line!!.trim()
                    if (!trimmed.startsWith("data: ")) continue
                    val rawJson = trimmed.removePrefix("data: ").trim()
                    if (rawJson.isEmpty()) continue
                    val ev = JSONObject(rawJson)
                    when (ev.optString("type")) {
                        "chunk" -> onChunk(ev.optString("text", ""))
                        "tool" -> onTool(ev.optString("tool", ""))
                        "error" -> onError(ev.optString("error", "Unknown error"))
                        "end" -> break
                    }
                }
                onDone()
            }
        } catch (e: Exception) {
            onError(e.message ?: "Chat request failed")
        }
    }

    fun sendStatusUpdate(batteryPct: Int, isCharging: Boolean, companionUnlocked: Boolean) {
        val msg = JSONObject().apply {
            put("type", "status_update")
            put("payload", JSONObject().apply {
                put("battery_level", batteryPct)
                put("is_charging", isCharging)
                put("companion_unlocked", companionUnlocked)
            })
        }
        socket?.send(msg.toString())
    }

    fun sendCommandAck(commandId: String, ok: Boolean, detail: String) {
        val msg = JSONObject().apply {
            put("type", "command_ack")
            put("command_id", commandId)
            put("ok", ok)
            put("detail", detail)
        }
        socket?.send(msg.toString())
    }

    fun disconnect() {
        socket?.close(1000, "Client closed")
        socket = null
    }
}
