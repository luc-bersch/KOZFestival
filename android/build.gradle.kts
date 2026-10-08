plugins {
    id("com.android.application") version "9.4.1" apply false
    // Sinds AGP 9 compileert de Android-plugin Kotlin zelf. Deze regel zet
    // alleen de Kotlin Gradle-plugin op een versie zonder CVE-2026-53914
    // (onveilige deserialisatie in de buildcache, opgelost in 2.4.20).
    id("org.jetbrains.kotlin.android") version "2.4.21" apply false
}
