// Binnen het android-blok verwijst `java` naar de Gradle-extensie, niet naar
// het pakket; java.net.URI is daar dus onbereikbaar. Vandaar deze import.
import java.net.URI

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "nl.feestbouwers.nfc"
    compileSdk = 35

    defaultConfig {
        applicationId = "nl.feestbouwers.nfc"
        minSdk = 29
        targetSdk = 35
        // Android weigert een update met een gelijke versionCode. Ophogen is
        // dus verplicht bij iedere APK die over een bestaande installatie
        // heen gaat. 2 = eerste versie met de App Link-intentfilter.
        versionCode = 2
        versionName = "1.1.0"

        val provisionOrigin = System.getenv("FEESTBOUWERS_PROVISION_ORIGIN")
            ?: "https://feestbouwers.steeghs.cc"
        buildConfigField("String", "PROVISION_ORIGIN", "\"${provisionOrigin.replace("\"", "\\\"")}\"")
        // De App Link-intentfilter in het manifest heeft de kale hostnaam nodig.
        manifestPlaceholders["provisionHost"] =
            URI(provisionOrigin).host
                ?: error("FEESTBOUWERS_PROVISION_ORIGIN mist een hostnaam.")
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

    val releaseStore = System.getenv("FEESTBOUWERS_KEYSTORE_FILE")
    if (!releaseStore.isNullOrBlank()) {
        signingConfigs {
            create("releaseSecret") {
                storeFile = file(releaseStore)
                storePassword = System.getenv("FEESTBOUWERS_KEYSTORE_PASSWORD")
                keyAlias = System.getenv("FEESTBOUWERS_KEY_ALIAS")
                keyPassword = System.getenv("FEESTBOUWERS_KEY_PASSWORD")
                enableV3Signing = true
                enableV4Signing = true
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = true
            isShrinkResources = true
            proguardFiles(getDefaultProguardFile("proguard-android-optimize.txt"), "proguard-rules.pro")
            if (!releaseStore.isNullOrBlank()) {
                signingConfig = signingConfigs.getByName("releaseSecret")
            }
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.16.0")
    testImplementation("junit:junit:4.13.2")
}
