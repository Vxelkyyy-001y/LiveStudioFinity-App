package com.voxellive.independent

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.View
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import java.net.HttpURLConnection
import java.net.URL
import kotlin.concurrent.thread

class MainActivity : Activity() {
    companion object {
        private const val DASHBOARD_URL = "http://127.0.0.1:8766/"
        private const val REQUEST_NOTIFICATIONS = 3101
        private const val MAX_STARTUP_ATTEMPTS = 100
    }

    private val handler = Handler(Looper.getMainLooper())
    private lateinit var root: FrameLayout
    private lateinit var webView: WebView
    private lateinit var progress: ProgressBar
    private lateinit var statusText: TextView
    private lateinit var retryButton: Button
    private lateinit var startupOverlay: LinearLayout
    private var attempts = 0
    @Volatile private var probeRunning = false
    private var pageLoaded = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.statusBarColor = Color.rgb(12, 16, 32)
        window.navigationBarColor = Color.rgb(12, 16, 32)
        buildScreen()
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestNotificationPermissionIfNeeded()
        } else {
            startVoxelLiveService()
            waitForDashboard()
        }
    }

    private fun buildScreen() {
        root = FrameLayout(this).apply { setBackgroundColor(Color.rgb(12, 16, 32)) }
        webView = WebView(this).apply {
            setBackgroundColor(Color.rgb(12, 16, 32))
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.databaseEnabled = true
            settings.allowFileAccess = false
            settings.allowContentAccess = false
            settings.loadsImagesAutomatically = true
            settings.javaScriptCanOpenWindowsAutomatically = false
            settings.setSupportZoom(false)
            webChromeClient = WebChromeClient()
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                    val uri = request?.url ?: return false
                    val host = uri.host.orEmpty()
                    if (host == "127.0.0.1" || host == "localhost" || host == "fonts.googleapis.com" || host == "fonts.gstatic.com") {
                        return false
                    }
                    if (uri.scheme == "https") {
                        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(uri.toString()))) }
                        catch (_: Exception) { Toast.makeText(this@MainActivity, "Tidak dapat membuka tautan", Toast.LENGTH_SHORT).show() }
                        return true
                    }
                    return true
                }

                override fun onPageFinished(view: WebView?, url: String?) {
                    pageLoaded = true
                    this@MainActivity.progress.setVisibility(View.GONE)
                    statusText.visibility = View.GONE
                    retryButton.visibility = View.GONE
                    webView.visibility = View.VISIBLE
                    startupOverlay.visibility = View.GONE
                }
            }
        }

        progress = ProgressBar(this).apply { isIndeterminate = true }
        statusText = TextView(this).apply {
            text = "Menyiapkan VoxelLive dan server lokal…"
            setTextColor(Color.WHITE)
            textSize = 15f
            gravity = Gravity.CENTER
        }
        retryButton = Button(this).apply {
            text = "COBA LAGI"
            visibility = View.GONE
            setOnClickListener {
                attempts = 0
                statusText.text = "Menghubungkan ke dashboard lokal…"
                progress.visibility = View.VISIBLE
                retryButton.visibility = View.GONE
                startVoxelLiveService()
                waitForDashboard()
            }
        }

        root.addView(webView, FrameLayout.LayoutParams(-1, -1))
        startupOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setPadding(40, 32, 40, 32)
        }
        startupOverlay.addView(progress, LinearLayout.LayoutParams(56, 56).apply { gravity = Gravity.CENTER })
        startupOverlay.addView(statusText, LinearLayout.LayoutParams(-1, -2).apply { topMargin = 22 })
        startupOverlay.addView(retryButton, LinearLayout.LayoutParams(-2, -2).apply { topMargin = 18; gravity = Gravity.CENTER })
        root.addView(startupOverlay, FrameLayout.LayoutParams(-1, -1))
        setContentView(root)
        webView.visibility = View.GONE
    }

    private fun requestNotificationPermissionIfNeeded() {
        if (Build.VERSION.SDK_INT >= 33 &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
        }
    }

    @Deprecated("Deprecated in Android, retained for permission-result compatibility")
    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQUEST_NOTIFICATIONS) {
            if (grantResults.isEmpty() || grantResults[0] != PackageManager.PERMISSION_GRANTED) {
                Toast.makeText(
                    this,
                    "Izin notifikasi ditolak. Status koneksi tidak akan terlihat di panel notifikasi.",
                    Toast.LENGTH_LONG
                ).show()
            }
            // The runtime still starts so the dashboard remains usable. Android may
            // hide the foreground notification from the drawer until permission is granted.
            startVoxelLiveService()
            waitForDashboard()
        }
    }

    private fun startVoxelLiveService() {
        try {
            val intent = Intent(this, VoxelLiveService::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) startForegroundService(intent) else startService(intent)
        } catch (error: Exception) {
            statusText.text = "Tidak dapat menjalankan layanan VoxelLive: ${error.message ?: "error"}"
            retryButton.visibility = View.VISIBLE
        }
    }

    private fun waitForDashboard() {
        if (probeRunning || pageLoaded) return
        probeRunning = true
        thread(name = "VoxelLive-Dashboard-Probe") {
            var responseCode = -1
            try {
                val connection = (URL(DASHBOARD_URL).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 900
                    readTimeout = 900
                    requestMethod = "GET"
                    useCaches = false
                }
                responseCode = connection.responseCode
                connection.disconnect()
            } catch (_: Exception) {
                // The embedded server may still be starting.
            }
            runOnUiThread {
                probeRunning = false
                if (responseCode in 200..299) {
                    statusText.text = "Dashboard siap. Membuka VoxelLive…"
                    webView.loadUrl(DASHBOARD_URL)
                } else {
                    attempts++
                    if (attempts >= MAX_STARTUP_ATTEMPTS) {
                        progress.visibility = View.GONE
                        statusText.text = "Server lokal belum merespons. Tekan COBA LAGI untuk memulai ulang layanan."
                        retryButton.visibility = View.VISIBLE
                    } else {
                        statusText.text = "Menyiapkan VoxelLive… ($attempts/$MAX_STARTUP_ATTEMPTS)"
                        handler.postDelayed({ waitForDashboard() }, 500)
                    }
                }
            }
        }
    }

    @Deprecated("Deprecated in Android, retained for back-navigation compatibility")
    override fun onBackPressed() {
        if (::webView.isInitialized && webView.canGoBack()) webView.goBack() else super.onBackPressed()
    }

    override fun onResume() {
        super.onResume()
        if (::webView.isInitialized) webView.onResume()
    }

    override fun onPause() {
        if (::webView.isInitialized) webView.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        handler.removeCallbacksAndMessages(null)
        if (::webView.isInitialized) {
            webView.stopLoading()
            webView.destroy()
        }
        // The foreground service intentionally stays alive after the dashboard Activity closes.
        super.onDestroy()
    }
}
