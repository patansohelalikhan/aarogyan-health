package `in`.aarogyan.mobile

import android.app.AlertDialog
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.webkit.*
import android.widget.*
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.lifecycle.lifecycleScope
import androidx.health.connect.client.HealthConnectClient
import androidx.health.connect.client.PermissionController
import androidx.health.connect.client.permission.HealthPermission
import androidx.health.connect.client.records.*
import androidx.health.connect.client.request.ReadRecordsRequest
import androidx.health.connect.client.request.AggregateRequest
import androidx.health.connect.client.time.TimeRangeFilter
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.time.Instant
import java.time.Duration
import java.time.LocalDate
import java.time.ZoneId

class PrivacyActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(TextView(this).apply {
            setPadding(32, 48, 32, 32); textSize = 18f
            text = "Aarogyan hackathon demo\n\nHealth Connect reads only permissions you grant. Your selected profile receives a snapshot only after you review and approve it. Revoke access at any time in Health Connect settings. Use test data only: the demonstration server does not provide durable medical storage."
        })
    }
}

class MainActivity : ComponentActivity() {
    private lateinit var web: WebView
    private var fileCallback: ValueCallback<Array<Uri>>? = null
    private var geo: Pair<String, GeolocationPermissions.Callback>? = null
    private val origin = BuildConfig.APP_URL
    private val required = setOf(
        HealthPermission.getReadPermission(HeartRateRecord::class),
        HealthPermission.getReadPermission(OxygenSaturationRecord::class),
        HealthPermission.getReadPermission(BloodPressureRecord::class),
        HealthPermission.getReadPermission(StepsRecord::class),
        HealthPermission.getReadPermission(TotalCaloriesBurnedRecord::class),
        HealthPermission.getReadPermission(SleepSessionRecord::class)
    )
    private val permissions = registerForActivityResult(PermissionController.createRequestPermissionResultContract()) { readHealth() }
    private val files = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        fileCallback?.onReceiveValue(WebChromeClient.FileChooserParams.parseResult(result.resultCode, result.data)); fileCallback = null
    }
    private val location = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        geo?.let { (o, cb) -> cb.invoke(o, granted.values.any { it }, false) }; geo = null
    }
    private fun trusted(url: String?): Boolean = try {
        val u = Uri.parse(url ?: ""); val base = Uri.parse(origin)
        u.scheme == "https" && u.host == base.host && u.port == base.port && u.userInfo == null
    } catch (_: Exception) { false }
    private fun message(s: String) { Toast.makeText(this, s, Toast.LENGTH_LONG).show() }
    private fun external(url: String) {
        try { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url))) } catch (_: Exception) { message("No app can open this link") }
    }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val layout = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL; setPadding(0, 36, 0, 0) }
        val button = Button(this).apply { text = "Sync Android Health Connect"; setOnClickListener { connect() } }
        layout.addView(button)
        web = WebView(this).apply {
            settings.javaScriptEnabled = true; settings.domStorageEnabled = true
            settings.allowFileAccess = false; settings.allowContentAccess = true
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
            settings.setSupportMultipleWindows(false)
            settings.setGeolocationEnabled(true)
            CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, false)
            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val url = request.url.toString()
                    if (trusted(url)) return false
                    if (request.isForMainFrame && request.url.scheme in setOf("https", "tel", "whatsapp")) external(url)
                    return true
                }
            }
            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(w: WebView, cb: ValueCallback<Array<Uri>>, params: FileChooserParams): Boolean {
                    fileCallback?.onReceiveValue(null); fileCallback = cb
                    try { files.launch(params.createIntent()) } catch (_: Exception) { cb.onReceiveValue(null); fileCallback = null }
                    return true
                }
                override fun onGeolocationPermissionsShowPrompt(o: String, cb: GeolocationPermissions.Callback) {
                    if (!trusted(o)) { cb.invoke(o, false, false); return }
                    geo = o to cb
                    location.launch(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION))
                }
            }
        }
        layout.addView(web, LinearLayout.LayoutParams(-1, 0, 1f)); setContentView(layout)
        web.loadUrl(origin)
    }
    private fun connect() {
        if (!trusted(web.url)) { message("Open and sign in to your Aarogyan server first"); return }
        when (HealthConnectClient.getSdkStatus(this)) {
            HealthConnectClient.SDK_AVAILABLE -> lifecycleScope.launch {
                try {
                    val c = HealthConnectClient.getOrCreate(this@MainActivity)
                    val g = c.permissionController.getGrantedPermissions()
                    if (g.containsAll(required)) readHealth() else permissions.launch(required)
                } catch (_: Exception) { message("Could not open Health Connect permissions") }
            }
            HealthConnectClient.SDK_UNAVAILABLE_PROVIDER_UPDATE_REQUIRED -> external("https://play.google.com/store/apps/details?id=com.google.android.apps.healthdata")
            else -> message("Health Connect is not available on this phone")
        }
    }
    private fun readHealth() = lifecycleScope.launch {
        try {
            val c = HealthConnectClient.getOrCreate(this@MainActivity)
            val g = c.permissionController.getGrantedPermissions()
            val now = Instant.now(); val range = TimeRangeFilter.between(now.minus(Duration.ofHours(48)), now)
            val day = TimeRangeFilter.between(LocalDate.now().atStartOfDay(ZoneId.systemDefault()).toInstant(), now)
            val j = JSONObject()
            suspend fun allowed(p: String, read: suspend () -> Unit) { if (p in g) try { read() } catch (_: Exception) { /* Missing/failed fields stay absent. */ } }
            allowed(HealthPermission.getReadPermission(HeartRateRecord::class)) {
                val r = c.readRecords(ReadRecordsRequest(HeartRateRecord::class, range, ascendingOrder=false, pageSize=100)).records.flatMap { it.samples }.maxByOrNull { it.time }
                if (r != null) { j.put("hr", r.beatsPerMinute); j.put("hr_at", r.time.toString()) }
            }
            allowed(HealthPermission.getReadPermission(OxygenSaturationRecord::class)) {
                val r = c.readRecords(ReadRecordsRequest(OxygenSaturationRecord::class, range, ascendingOrder=false, pageSize=1)).records.firstOrNull()
                if (r != null) { j.put("spo2", r.percentage.value); j.put("spo2_at", r.time.toString()) }
            }
            allowed(HealthPermission.getReadPermission(BloodPressureRecord::class)) {
                val r = c.readRecords(ReadRecordsRequest(BloodPressureRecord::class, range, ascendingOrder=false, pageSize=1)).records.firstOrNull()
                if (r != null) { j.put("bp", "${r.systolic.inMillimetersOfMercury.toInt()}/${r.diastolic.inMillimetersOfMercury.toInt()}"); j.put("bp_at", r.time.toString()) }
            }
            allowed(HealthPermission.getReadPermission(StepsRecord::class)) {
                val n = c.aggregate(AggregateRequest(setOf(StepsRecord.COUNT_TOTAL), day))[StepsRecord.COUNT_TOTAL]
                if (n != null) j.put("steps_today", n)
            }
            allowed(HealthPermission.getReadPermission(TotalCaloriesBurnedRecord::class)) {
                val n = c.aggregate(AggregateRequest(setOf(TotalCaloriesBurnedRecord.ENERGY_TOTAL), day))[TotalCaloriesBurnedRecord.ENERGY_TOTAL]
                if (n != null) j.put("calories_today", n.inKilocalories)
            }
            allowed(HealthPermission.getReadPermission(SleepSessionRecord::class)) {
                val r = c.readRecords(ReadRecordsRequest(SleepSessionRecord::class, range, ascendingOrder=false, pageSize=1)).records.firstOrNull()
                if (r != null) { j.put("last_sleep_minutes", Duration.between(r.startTime, r.endTime).toMinutes()); j.put("sleep_end", r.endTime.toString()) }
            }
            if (j.length() == 0) { message("No permitted readings found. Sync the watch companion app to Health Connect first."); return@launch }
            if (!trusted(web.url)) return@launch
            web.evaluateJavascript("window.aarogyanHealthPreview ? window.aarogyanHealthPreview(${j}) : false", null)
        } catch (_: Exception) { message("Health Connect could not read data. Check permissions and try again.") }
    }
}
