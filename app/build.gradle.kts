plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.voxellive.independent"
    compileSdk = 36

    defaultConfig {
        // A new application ID lets the new build be installed beside the old APK.
        // This avoids overwriting or deleting the previous installation's private data.
        applicationId = "com.voxellive.independent"
        minSdk = 24
        targetSdk = 35
        versionCode = 330
        versionName = "3.3.0-independent"

        ndk {
            // The uploaded reference APK contains the Python 3.14 arm64 runtime only.
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildFeatures {
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    androidResources {
        // The .imy files are already ZIP archives. Avoid compressing them again in the APK.
        noCompress += listOf("imy")
    }
}

chaquopy {
    defaultConfig {
        // The bundled server.pyc and native package payload were built for CPython 3.14.
        version = "3.14"
        // setup-python installs python3.14 on the GitHub Actions PATH.
        buildPython("python3.14")
    }
}
