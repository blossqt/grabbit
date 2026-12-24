plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.plugin.compose")
}

// What tools/pack.py lays out: Python and the downloader's programs. Not in git.
val packed = layout.projectDirectory.dir("../generated")
val abi = providers.gradleProperty("abi").getOrElse("arm64-v8a")

// -Pstable=1.6.0 builds the update to the older, Kivy Grabbit: its id, and a version of its kind.
val stable = providers.gradleProperty("stable").orNull
// Above every code the older app had (1.5.87 was 102410587), and rising with the version.
val stableCode = stable?.let { version ->
    val parts = Regex("""(\d{1,3})\.(\d{1,2})\.(\d{1,2})""").matchEntire(version)
        ?: throw GradleException("stable must be x.y.z, with y and z at most 99: $version")
    val (major, minor, patch) = parts.destructured
    200_000_000 + major.toInt() * 10_000 + minor.toInt() * 100 + patch.toInt()
}

android {
    namespace = "com.grabbit.nativeapp"
    compileSdk {
        version = release(37) { minorApiLevel = 2 }
    }

    defaultConfig {
        // The early version does not have the Kivy app's id, so it installs beside it and touches
        // none of its data. The stable one does, so it installs over it and keeps them.
        applicationId = if (stable == null) "com.grabbit.nativeapp" else "com.grabbit.downloader"
        minSdk = 26
        targetSdk = 36
        versionCode = stableCode ?: providers.gradleProperty("build").getOrElse("1").toInt()
        versionName = stable ?: "0.1.${versionCode}"
        ndk { abiFilters += abi }
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        buildConfigField("boolean", "DEMO", "false")
        buildConfigField("boolean", "STABLE", "${stable != null}")
        // Which component carries the home-screen icon: see the manifest.
        val launcher = "android.intent.category.LAUNCHER"
        val none = "android.intent.category.DEFAULT"
        manifestPlaceholders["activityCategory"] = if (stable == null) launcher else none
        manifestPlaceholders["aliasCategory"] = launcher
        manifestPlaceholders["aliasEnabled"] = "${stable != null}"
    }

    signingConfigs {
        // Grabbit's own key, which CI brings, so that one build installs over the last.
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
