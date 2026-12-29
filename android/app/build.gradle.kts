import java.io.File

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

// Debug uses Android's standard per-user debug key. Release credentials are external.
val releaseSigningNames = listOf(
    "ROOFTOPTV_KEYSTORE", "ROOFTOPTV_STORE_PASSWORD", "ROOFTOPTV_KEY_ALIAS", "ROOFTOPTV_KEY_PASSWORD"
)
val releaseSigningValues = releaseSigningNames.associateWith { providers.environmentVariable(it).orNull }
val hasReleaseSigning = releaseSigningValues.values.all { !it.isNullOrBlank() }
if (releaseSigningValues.values.any { it != null } && !hasReleaseSigning) {
    throw GradleException("Release signing requires all four ROOFTOPTV signing environment variables; see android/README.md")
}
val releaseKeystore = if (hasReleaseSigning) {
    val key = file(releaseSigningValues.getValue("ROOFTOPTV_KEYSTORE")!!).canonicalFile
    if (!File(releaseSigningValues.getValue("ROOFTOPTV_KEYSTORE")!!).isAbsolute ||
        !key.isFile || key.toPath().startsWith(rootProject.projectDir.parentFile.canonicalFile.toPath())) {
        throw GradleException("ROOFTOPTV_KEYSTORE must name an existing absolute keystore path outside the repository")
    }
    key
} else null

android {
    namespace = "com.netscooby.rooftoptv"
    compileSdk = 34

    defaultConfig {
        applicationId = "com.netscooby.rooftoptv"
        minSdk = 26            // Android TV 12 / Google TV 14 are far above this; phones/tablets later
        targetSdk = 34
        versionCode = 12
        versionName = "0.2.2-beta"
    }

    signingConfigs {
        if (hasReleaseSigning) {
            create("privateRelease") {
                storeFile = releaseKeystore
                storePassword = releaseSigningValues.getValue("ROOFTOPTV_STORE_PASSWORD")
                keyAlias = releaseSigningValues.getValue("ROOFTOPTV_KEY_ALIAS")
                keyPassword = releaseSigningValues.getValue("ROOFTOPTV_KEY_PASSWORD")
            }
        }
    }
    buildTypes {
        release {
            isMinifyEnabled = false
            // No credentials => unsigned release, never a debug-signed release.
            signingConfig = if (hasReleaseSigning) signingConfigs.getByName("privateRelease") else null
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { compose = true }
    composeOptions { kotlinCompilerExtensionVersion = "1.5.14" }
    packaging { resources { merges += "/META-INF/{AL2.0,LGPL2.1,LICENSE,LICENSE.txt,NOTICE,NOTICE.txt}" } }

    // Google Play's encrypted SDK metadata changes on every APK build. Exclude
    // that optional signing-block entry so direct-distribution APKs reproduce.
    // Runtime dependencies and bundled license/NOTICE assets are unchanged;
    // App Bundle metadata retains its default for future Play use.
    dependenciesInfo { includeInApk = false }
}

// Explicit maintenance task: inventory the exact resolved runtime and its POMs.
tasks.register("writeRuntimeInventory") {
    doLast {
        val artifacts = configurations.getByName("debugRuntimeClasspath").resolvedConfiguration.resolvedArtifacts
        val rows = artifacts.sortedBy { it.moduleVersion.id.toString() }.map { artifact ->
            val id = artifact.moduleVersion.id
            val pom = configurations.detachedConfiguration(dependencies.create("${id.group}:${id.name}:${id.version}@pom")).singleFile
            listOf(id.toString(), artifact.file.absolutePath, pom.absolutePath).joinToString("\t")
        }
        val output = layout.buildDirectory.file("runtime-inventory.tsv").get().asFile
        output.parentFile.mkdirs()
        output.writeText(rows.joinToString("\n") + "\n")
    }
}

// Ship the canonical project license offline alongside unchanged dependency notices.
val projectLicenseAssets = layout.buildDirectory.dir("generated/projectLicenseAssets")
val copyProjectLicense by tasks.registering(Copy::class) {
    from(rootProject.file("../LICENSE"))
    into(projectLicenseAssets)
    rename { "project-license.txt" }
}
android.sourceSets.getByName("main").assets.srcDir(projectLicenseAssets)
tasks.named("preBuild") { dependsOn(copyProjectLicense) }

dependencies {
    // Media3's transitive version predates the CompactHashMap deserialization fix.
    implementation("com.google.guava:guava:33.7.2-android")
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.activity:activity-compose:1.9.2")
    implementation(platform("androidx.compose:compose-bom:2024.09.00"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.foundation:foundation")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.6")
    implementation("androidx.lifecycle:lifecycle-viewmodel-compose:2.8.6")
    implementation("androidx.media3:media3-exoplayer:1.4.1")
    implementation("androidx.media3:media3-exoplayer-hls:1.4.1")
    implementation("androidx.media3:media3-ui:1.4.1")
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1")
}
