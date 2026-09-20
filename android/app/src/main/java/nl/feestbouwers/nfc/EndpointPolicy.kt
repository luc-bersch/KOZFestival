package nl.feestbouwers.nfc

import java.net.URI

class EndpointPolicy(origin: String) {
    private val allowedOrigin = URI(origin).also {
        require(it.scheme == "https" && !it.host.isNullOrBlank()) {
            "De vaste beheerorigin moet een geldige HTTPS-origin zijn."
        }
        require(it.rawPath.isNullOrEmpty() || it.rawPath == "/") {
            "De vaste beheerorigin mag geen pad bevatten."
        }
        require(it.rawUserInfo == null && it.rawQuery == null && it.rawFragment == null)
    }

    fun provisioningEndpoint(value: String): String =
        validate(value, "/api/nfc/configureren/")

    fun validationEndpoint(value: String): String =
        validate(value, "/api/nfc/proeftap/")

    fun sdmEndpoint(value: String): String =
        validate(value, if (URI(value).rawPath == "/bewijs/pasje/") "/bewijs/pasje/" else "/bewijs/nfc/", allowQuery = true)

    private fun validate(value: String, expectedPath: String, allowQuery: Boolean = false): String {
        val candidate = URI(value)
        require(
            candidate.scheme == allowedOrigin.scheme &&
                candidate.host.equals(allowedOrigin.host, ignoreCase = true) &&
                effectivePort(candidate) == effectivePort(allowedOrigin)
        ) { "De instellink verwijst niet naar de vaste FeestBouwers-server." }
        require(candidate.rawUserInfo == null && candidate.rawFragment == null) {
            "Het serveradres bevat niet-toegestane onderdelen."
        }
        require(candidate.rawPath == expectedPath) {
            "Het serveradres verwijst naar een onbekende beheerfunctie."
        }
        require(allowQuery || candidate.rawQuery == null) {
            "Het serveradres bevat onverwachte gegevens."
        }
        return candidate.toASCIIString()
    }

    private fun effectivePort(uri: URI): Int = if (uri.port == -1) 443 else uri.port
}
