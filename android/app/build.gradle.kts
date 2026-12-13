plugins { id("com.android.application") }

android {
    namespace = "com.intruderguard.app"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.intruderguard.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 3
        versionName = "3.0"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
