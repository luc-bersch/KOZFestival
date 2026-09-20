package nl.feestbouwers.nfc

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL
import java.util.Base64

data class TagConfiguration(
    val key: ByteArray,
    val currentKey: ByteArray,
    val keyVersion: Int,
    val factoryKeys: Boolean,
    val sdmUrl: String,
    val validationUrl: String,
    val lockNdef: Boolean,
    val completed: Boolean = false,
)

class ProvisioningApi(private val endpoint: String) {
    fun claim(token: String, uid: String): TagConfiguration {
        val response = post(endpoint, JSONObject().put("token", token).put("uid", uid))
        return TagConfiguration(
            Base64.getDecoder().decode(response.getString("key")),
            Base64.getDecoder().decode(response.getString("current_key")),
            response.getInt("key_version"),
            response.getBoolean("factory_keys"),
            response.getString("sdm_url"),
            response.getString("validation_url"),
            response.getBoolean("lock_ndef"),
            response.optBoolean("completed", false),
        )
    }

    fun validate(url: String, token: String, uid: String, counter: Int, cmac: String) {
        val response = post(
            url,
            JSONObject()
                .put("token", token)
                .put("uid", uid)
                .put("counter", counter)
                .put("cmac", cmac),
        )
        check(response.optBoolean("ok")) { response.optString("error", "Servervalidatie mislukt.") }
    }

    private fun post(url: String, body: JSONObject): JSONObject {
        val connection = URL(url).openConnection() as HttpURLConnection
        connection.instanceFollowRedirects = false
        connection.requestMethod = "POST"
        connection.connectTimeout = 8000
        connection.readTimeout = 8000
        connection.setRequestProperty("Content-Type", "application/json")
        connection.doOutput = true
        connection.outputStream.use { it.write(body.toString().toByteArray()) }
        val status = connection.responseCode
        val stream = if (status in 200..299) connection.inputStream else connection.errorStream
        val responseText = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
        val result = if (responseText.isBlank()) JSONObject() else JSONObject(responseText)
        check(status in 200..299) { result.optString("error", "Serverfout $status") }
        return result
    }
}
