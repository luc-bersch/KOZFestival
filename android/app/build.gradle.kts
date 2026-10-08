// Binnen het android-blok verwijst `java` naar de Gradle-extensie, niet naar
// het pakket; java.net.URI is daar dus onbereikbaar. Vandaar deze import.
import java.net.URI

plugins {
    // Kotlin zit sinds AGP 9 in de Android-plugin zelf; de versie van de
    // Kotlin-compiler staat in de build.gradle.kts in de hoofdmap.
    id("com.android.application")
}

android {
    namespace = "nl.feestbouwers.nfc"
    // androidx.core 1.19 vraagt compileSdk 37. targetSdk blijft 35: dat
    // bepaalt het gedrag van de app op het toestel, en daar verandert deze
    // update niets aan.
    compileSdk = 37

    defaultConfig {
        applicationId = "nl.feestbouwers.nfc"
        minSdk = 29
        targetSdk = 35
        // Android weigert een update met een gelijke versionCode. Ophogen is
        // dus verplicht bij iedere APK die over een bestaande installatie
        // heen gaat. 2 = eerste versie met de App Link-intentfilter.
        versionCode = 3
        versionName = "1.2.0"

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

    // Met de ingebouwde Kotlin-ondersteuning volgt jvmTarget deze instelling.
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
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
    implementation("androidx.core:core-ktx:1.19.1")
    testImplementation("junit:junit:4.13.2")
}
