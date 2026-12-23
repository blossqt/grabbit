plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// What tools/pack.py lays out: Python and the downloader's programs. Not in git.
val packed = layout.projectDirectory.dir("../generated")
val abi = providers.gradleProperty("abi").getOrElse("arm64-v8a")

android {
    namespace = "com.grabbit.nativeapp"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        // Not the Kivy app's id, so this installs beside it and touches none of its data.
        applicationId = "com.grabbit.nativeapp"
        minSdk = 26
        targetSdk = 36
        versionCode = providers.gradleProperty("build").getOrElse("1").toInt()
        versionName = "0.1.${versionCode}"
        ndk { abiFilters += abi }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("boolean", "DEMO", "false")
    }

    signingConfigs {
        // A key made for these test builds alone, kept by CI so that one installs over the last.
        create("test") {
            storeFile = file(System.getenv("NATIVE_KEYSTORE") ?: "test.keystore")
            storePassword = "android"
            keyAlias = "androiddebugkey"
            keyPassword = "android"
        }
    }

    buildTypes {
        // Compose is several times slower in a debuggable build, so what goes on a phone never is one.
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            signingConfig = signingConfigs.getByName("test")
        }
        // The same build with made-up downloads in it, for screenshots and frame timings.
        create("demo") {
            initWith(getByName("release"))
            buildConfigField("boolean", "DEMO", "true")
            matchingFallbacks += "release"
        }
        debug {
            buildConfigField("boolean", "DEMO", "true")
        }
    }

    sourceSets.getByName("main") {
        jniLibs.directories.add(packed.dir("jniLibs").asFile.path)
        assets.directories.add(packed.dir("assets").asFile.path)
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }
    // python.zip is compressed already.
    androidResources { noCompress += "zip" }
    packaging {
        // Android runs a program only from the folder it unpacks an app's libraries into, so
        // they have to be unpacked; and Python and FFmpeg come stripped.
        jniLibs {
            useLegacyPackaging = true
            keepDebugSymbols += "**/*.so"
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    lint { checkReleaseBuilds = false }
}

dependencies {
    val compose = platform("androidx.compose:compose-bom:2026.12.00")
    implementation(compose)
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.animation:animation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.activity:activity-compose:1.13.0")
    implementation("androidx.core:core-ktx:1.19.1")
    implementation("androidx.core:core-splashscreen:1.2.0")
    implementation("androidx.lifecycle:lifecycle-runtime-compose:2.11.1")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.11.1")
    // Hands Compose's hot paths to Android, which compiles them once the phone lies idle on its charger.
    implementation("androidx.profileinstaller:profileinstaller:1.4.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("io.coil-kt.coil3:coil-compose:3.3.0")
    implementation("io.coil-kt.coil3:coil-network-okhttp:3.3.0")

    testImplementation("junit:junit:4.13.2")
    testImplementation("org.json:json:20250517")
    testImplementation("org.jetbrains.kotlinx:kotlinx-coroutines-test:1.10.2")
    androidTestImplementation(compose)
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.3.0")
    androidTestImplementation("androidx.test:runner:1.7.0")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
