package com.voxellive.independent

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import android.util.Log
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

class VoxelLiveService : Service() {
    companion object {
        private const val TAG = "VoxelLiveService"
        private const val CHANNEL_ID = "voxellive_connection_status"
        private const val NOTIFICATION_ID = 6464
        private const val ACTION_STOP = "com.voxellive.independent.action.STOP_RUNTIME"
        private const val STATUS_URL = "http://127.0.0.1:8767/status"
        private const val STATUS_POLL_INTERVAL_MS = 2000L
    }

    private val statusHandler = Handler(Looper.getMainLooper())
    private var wakeLock: PowerManager.WakeLock? = null
    @Volatile private var startupLaunched = false
    @Volatile private var statusPollInProgress = false
    @Volatile private var tiktokConnected = false
    @Volatile private var minecraftConnected = false
    @Volatile private var finityConnected = false

    private val statusPoller = object : Runnable {
        override fun run() {
            pollConnectionStatus()
            statusHandler.postDelayed(this, STATUS_POLL_INTERVAL_MS)
        }
    }

    override fun onCreate() {
        super.onCreate()
        createNotificationChannel()
        startForeground(NOTIFICATION_ID, buildNotification())
        acquireWakeLock()
        statusHandler.post(statusPoller)
        launchBackend()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopRuntimeFromNotification()
            return START_NOT_STICKY
        }
        if (!startupLaunched) launchBackend()
        return START_STICKY
    }

    private fun stopRuntimeFromNotification() {
        // Stop the foreground service and then end this app process so the embedded
        // Python runtime and its local sockets are stopped together as well.
        statusHandler.removeCallbacksAndMessages(null)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } else {
            @Suppress("DEPRECATION")
            stopForeground(true)
        }
        stopSelf()
        Handler(Looper.getMainLooper()).postDelayed({
            android.os.Process.killProcess(android.os.Process.myPid())
        }, 200L)
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun launchBackend() {
        if (startupLaunched) return
        startupLaunched = true

        thread(name = "VoxelLive-Python-Startup") {
            try {
                val paths = RuntimePayload.prepare(applicationContext)

                if (!Python.isStarted()) {
                    Python.start(AndroidPlatform(applicationContext))
                }

                val python = Python.getInstance()
                val launcher = python.getModule("local_launcher")
                val result = launcher.callAttr(
                    "start",
                    paths.runtimeDirectory.absolutePath,
                    paths.dependenciesDirectory.absolutePath,
                    paths.dataDirectory.absolutePath
                )
                Log.i(TAG, result.toString())
            } catch (error: Throwable) {
                Log.e(TAG, "Gagal menjalankan backend VoxelLive", error)
                startupLaunched = false
            }
        }
    }

    private fun pollConnectionStatus() {
        if (statusPollInProgress) return
        statusPollInProgress = true
        thread(name = "VoxelLive-Notification-Status") {
            var nextTikTok = false
            var nextMinecraft = false
            var nextFinity = false
            var receivedStatus = false
            var connection: HttpURLConnection? = null
            try {
                connection = (URL(STATUS_URL).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 900
                    readTimeout = 900
                    requestMethod = "GET"
                    useCaches = false
                }
                if (connection.responseCode in 200..299) {
                    val payload = connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                    val json = JSONObject(payload)
                    if (json.optBoolean("ok", false)) {
                        nextTikTok = json.optBoolean("tiktok_connected", false)
                        nextMinecraft = json.optBoolean("minecraft_connected", false)
                        nextFinity = json.optBoolean("finity_connected", false)
                        receivedStatus = true
                    }
                }
            } catch (error: Exception) {
                Log.d(TAG, "Status bridge belum tersedia: ${error.javaClass.simpleName}")
            } finally {
                connection?.disconnect()
            }

            statusHandler.post {
                // When the backend/bridge cannot be reached, show NOT CONNECTED
                // instead of leaving a stale green status in the notification.
                val finalTikTok = receivedStatus && nextTikTok
                val finalMinecraft = receivedStatus && nextMinecraft
                val finalFinity = receivedStatus && nextFinity
                if (tiktokConnected != finalTikTok || minecraftConnected != finalMinecraft || finityConnected != finalFinity) {
                    tiktokConnected = finalTikTok
                    minecraftConnected = finalMinecraft
                    finityConnected = finalFinity
                    updateNotification()
                }
                statusPollInProgress = false
            }
        }
    }

    private fun acquireWakeLock() {
        try {
            val powerManager = getSystemService(POWER_SERVICE) as PowerManager
            wakeLock = powerManager.newWakeLock(
                PowerManager.PARTIAL_WAKE_LOCK,
                "$packageName:VoxelLiveLocalRuntime"
            ).apply {
                setReferenceCounted(false)
                // Keep the local LIVE/Minecraft bridge responsive while the foreground
                // service is active. The lock is always released when the service ends.
                acquire(8L * 60L * 60L * 1000L)
            }
        } catch (error: Exception) {
            Log.w(TAG, "Wake lock tidak tersedia", error)
        }
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "VoxelLive connection status",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Menampilkan status koneksi TikTok, Minecraft, dan Finity selama VoxelLive aktif."
                setShowBadge(false)
            }
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun statusText(label: String, connected: Boolean): String {
        val dot = if (connected) "🟢" else "🔴"
        val state = if (connected) "CONNECTED" else "NOT CONNECTED"
        return "$label: $dot $state"
    }

    private fun buildNotification(): Notification {
        val openApp = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val tiktokLine = statusText("TikTok", tiktokConnected)
        val minecraftLine = statusText("Minecraft", minecraftConnected)
        val finityLine = statusText("Finity", finityConnected)
        val combinedText = "TikTok: ${if (tiktokConnected) "ON" else "OFF"} · MC: ${if (minecraftConnected) "ON" else "OFF"} · Finity: ${if (finityConnected) "ON" else "OFF"}"
        val expandedText = "$tiktokLine\n$minecraftLine\n$finityLine"
        val stopRuntimeIntent = Intent(this, VoxelLiveService::class.java).apply {
            action = ACTION_STOP
        }
        val stopRuntimePendingIntent = PendingIntent.getService(
            this,
            1,
            stopRuntimeIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val builder = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            Notification.Builder(this, CHANNEL_ID)
        } else {
            @Suppress("DEPRECATION")
            Notification.Builder(this)
        }

        return builder
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setContentTitle("VoxelLive · Status koneksi")
            .setContentText(combinedText)
            .setStyle(Notification.BigTextStyle().bigText(expandedText))
            .setContentIntent(openApp)
            .setCategory(Notification.CATEGORY_SERVICE)
            .setVisibility(Notification.VISIBILITY_PUBLIC)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .addAction(android.R.drawable.ic_media_pause, "STOP", stopRuntimePendingIntent)
            .build()
    }

    private fun updateNotification() {
        try {
            val manager = getSystemService(NotificationManager::class.java)
            manager.notify(NOTIFICATION_ID, buildNotification())
        } catch (error: Exception) {
            Log.w(TAG, "Gagal memperbarui status notifikasi", error)
        }
    }

    override fun onDestroy() {
        statusHandler.removeCallbacksAndMessages(null)
        try {
            wakeLock?.let { if (it.isHeld) it.release() }
        } catch (error: Exception) {
            Log.w(TAG, "Gagal melepas wake lock", error)
        }
        wakeLock = null
        super.onDestroy()
    }
}
