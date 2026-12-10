plugins { id("com.android.application"); id("org.jetbrains.kotlin.android") }
val appUrl = providers.gradleProperty("AAROGYAN_URL").orElse("https://example.invalid").get().trimEnd('/')
require(Regex("https://[A-Za-z0-9.-]+\\.onrender\\.com").matches(appUrl) || appUrl == "https://example.invalid") { "Use the HTTPS Render service URL, without a path." }
android {
    namespace = "in.aarogyan.mobile"
    compileSdk = 35
    defaultConfig {
        applicationId = "in.aarogyan.mobile"
        minSdk = 28
        targetSdk = 35
        versionCode = 1
        versionName = "1.0-demo"
        buildConfigField("String", "APP_URL", "\"$appUrl\"")
    }
    buildFeatures { buildConfig = true }
    compileOptions { sourceCompatibility = JavaVersion.VERSION_17; targetCompatibility = JavaVersion.VERSION_17 }
    kotlinOptions { jvmTarget = "17" }
}
dependencies {
    implementation("androidx.activity:activity-ktx:1.10.1")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.health.connect:connect-client:1.1.0")
}
