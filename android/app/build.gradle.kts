plugins { id("com.android.application") }

android {
    namespace = "com.intruderguard.app"
    compileSdk = 36
    defaultConfig {
        applicationId = "com.intruderguard.app"
        minSdk = 24
        targetSdk = 34
        versionCode = 5
        versionName = "3.2"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}
