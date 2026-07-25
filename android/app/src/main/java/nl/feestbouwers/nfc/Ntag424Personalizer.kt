package nl.feestbouwers.nfc

import android.nfc.tech.IsoDep
import java.security.SecureRandom
import javax.crypto.Cipher
import javax.crypto.Mac
import javax.crypto.spec.IvParameterSpec
import javax.crypto.spec.SecretKeySpec

data class TestTap(val counter: Int, val cmac: String)

/**
 * NTAG 424 DNA personalization profile used by the server.
 *
 * The APDU/status checks intentionally fail closed: a partly executed command
 * never marks a tag usable. Production acceptance still requires NXP test
 * vectors and real-tag regression tests for the exact silicon revision.
 */
class Ntag424Personalizer(private val tag: IsoDep) {
    fun personalize(config: TagConfiguration): TestTap {
        require(config.key.size == 16) { "NTAG 424 DNA gebruikt AES-128-sleutels." }
        require(config.currentKey.size == 16) { "De bestaande tagsleutel is ongeldig." }

        val currentManagementKey =
            if (config.factoryKeys) config.currentKey else derive(config.currentKey, "MGMT")
        val currentSdmKey = config.currentKey
        val managementKey = derive(config.key, "MGMT")
        val sdmKey = config.key

        // Every key transition is resumable. If a tap was interrupted, a new
        // attempt first discovers whether each key is still old or already new.
        if (!authenticates(managementKey, 0)) {
            val currentSession = sessionFor(currentManagementKey, 0)
            changeKey(
                currentSession,
                0,
                currentManagementKey,
                managementKey,
                config.keyVersion,
            )
        }
        ensureKey(
            1,
            listOf(currentSdmKey),
            sdmKey,
            managementKey,
            config.keyVersion,
        )
        for (number in 2..4) {
            val label = if (number == 2) "AUX" else "AUX$number"
            val oldCandidates = buildList {
                add(if (config.factoryKeys) config.currentKey else derive(config.currentKey, label))
                // Oudere configuraties gebruikten sleutel 3 en 4 niet. Deze
                // nulwaarde is uitsluitend een herstelpad tijdens de rotatie.
                if (!config.factoryKeys && number >= 3) add(ByteArray(16))
            }
            ensureKey(
                number,
                oldCandidates,
                derive(config.key, label),
                managementKey,
                config.keyVersion,
            )
        }

        val finalSession = sessionFor(managementKey, 0)
        val ndef = buildNdef(config.sdmUrl)
        writeNdef(finalSession, ndef)
        configureSdm(finalSession, ndef, config.lockNdef)

        // Reading the SDM file increments the PICC counter and returns the
        // mirrored UID/counter/MAC URL. Parse it for the server-side proeftap.
        val dynamicUrl = readDynamicNdefUrl()
        val uri = java.net.URI(dynamicUrl)
        val query = uri.rawQuery.split("&").associate {
            val parts = it.split("=", limit = 2)
            parts[0] to parts.getOrElse(1) { "" }
        }
        return TestTap(
            query.getValue("ctr").toInt(16),
            query.getValue("cmac"),
        )
    }

    private fun selectNdefApplication() {
        val response = tag.transceive(hex("00A4040C07D276000085010100"))
        check(response.endsWith(hex("9000"))) { "Geen echte NTAG 424 DNA NDEF-applicatie gevonden." }
    }

    private fun sessionFor(key: ByteArray, number: Int): Ev2Session {
        selectNdefApplication()
        return authenticateEv2First(key, number)
    }

    private fun authenticates(key: ByteArray, number: Int): Boolean =
        try {
            sessionFor(key, number)
            true
        } catch (_: Exception) {
            false
        }

    private fun ensureKey(
        number: Int,
        currentCandidates: List<ByteArray>,
        fresh: ByteArray,
        managementKey: ByteArray,
        version: Int,
    ) {
        if (authenticates(fresh, number)) return
        val current = currentCandidates.firstOrNull { authenticates(it, number) }
        check(current != null) {
            "Sleutel $number heeft een onbekende status; veilig hervatten is niet mogelijk."
        }
        val managementSession = sessionFor(managementKey, 0)
        changeKey(managementSession, number, current, fresh, version)
        check(authenticates(fresh, number)) {
            "De nieuwe sleutel $number kon niet worden bevestigd."
        }
    }

    private fun authenticateEv2First(key: ByteArray, number: Int): Ev2Session {
        val first = native(0x71, byteArrayOf(number.toByte(), 0x00))
        check(first.status == 0x91AF) { "EV2-authenticatie kon niet starten." }
        val rndB = aesCbc(false, key, ByteArray(16), first.data)
        val rndA = ByteArray(16).also(SecureRandom()::nextBytes)
        val challenge = rndA + rotateLeft(rndB)
        val second = native(0xAF, aesCbc(true, key, ByteArray(16), challenge))
        check(second.status == 0x9100) { "EV2-authenticatie is geweigerd." }
        val decoded = aesCbc(false, key, ByteArray(16), second.data)
        val transactionId = decoded.copyOfRange(0, 4)
        check(decoded.copyOfRange(4, 20).contentEquals(rotateLeft(rndA))) { "EV2-kaartbewijs ongeldig." }
        return Ev2Session(
            transactionId,
            deriveSessionKey(key, rndA, rndB, 0xA55A),
            deriveSessionKey(key, rndA, rndB, 0x5AA5),
        )
    }

    private fun changeKey(session: Ev2Session, number: Int, old: ByteArray, fresh: ByteArray, version: Int) {
        val payload = if (number == 0) {
            fresh + byteArrayOf(version.toByte())
        } else {
            val xorKey = ByteArray(16) { fresh[it].toInt().xor(old[it].toInt()).toByte() }
            xorKey + byteArrayOf(version.toByte()) + crc32(fresh)
        }
        session.secureCommand(tag, 0xC4, byteArrayOf(number.toByte()), payload)
    }

    private fun writeNdef(session: Ev2Session, ndef: ByteArray) {
        val offset = byteArrayOf(0, 0, 0)
        val length = little3(ndef.size)
        session.secureCommand(tag, 0x8D, byteArrayOf(0x02) + offset + length, ndef)
    }

    private fun configureSdm(session: Ev2Session, ndef: ByteArray, lock: Boolean) {
        val uidOffset = indexOf(ndef, "uid=".toByteArray()) + 4
        val counterOffset = indexOf(ndef, "ctr=".toByteArray()) + 4
        val macOffset = indexOf(ndef, "cmac=".toByteArray()) + 5
        check(uidOffset > 0 && counterOffset > uidOffset && macOffset > counterOffset)
        val fileOption = 0x40.toByte() // SDM enabled, plain communication.
        // 00E0: read remains free, while write/read-write/change require key 0.
        val access = if (lock) hex("00E0") else hex("E0EE")
        val sdmOptions = 0xC1.toByte() // UID + read counter + SDM MAC.
        val sdmAccess = hex("F121") // counter key 1, meta key 2, SDM MAC key 1.
        val settings = byteArrayOf(fileOption) + access + byteArrayOf(sdmOptions) + sdmAccess +
            little3(uidOffset) + little3(counterOffset) + little3(macOffset) + little3(macOffset)
        session.secureCommand(tag, 0x5F, byteArrayOf(0x02), settings)
    }

    private fun readDynamicNdefUrl(): String {
        val selectFile = tag.transceive(hex("00A4000C02E104"))
        check(selectFile.endsWith(hex("9000")))
        val result = tag.transceive(hex("00B0000000"))
        check(result.endsWith(hex("9000")))
        return result.copyOf(result.size - 2).toString(Charsets.UTF_8)
            .substringAfter("http")
            .let { "http$it" }
            .trimEnd('\u0000')
    }

    private fun buildNdef(url: String): ByteArray {
        val payload = url.toByteArray()
        require(payload.size < 250) { "De SDM-URL is te lang voor dit NDEF-profiel." }
        // NDEF URI record without URI prefix compression, preceded by NLEN.
        val record = byteArrayOf(0xD1.toByte(), 0x01, (payload.size + 1).toByte(), 0x55, 0x00) + payload
        return byteArrayOf((record.size shr 8).toByte(), record.size.toByte()) + record
    }

    private fun native(ins: Int, data: ByteArray): NativeResponse {
        val apdu = byteArrayOf(0x90.toByte(), ins.toByte(), 0x00, 0x00, data.size.toByte()) + data + byteArrayOf(0x00)
        val result = tag.transceive(apdu)
        require(result.size >= 2)
        return NativeResponse(result.copyOf(result.size - 2), (result[result.size - 2].toInt() and 0xff) shl 8 or (result.last().toInt() and 0xff))
    }
}

data class NativeResponse(val data: ByteArray, val status: Int)

class Ev2Session(
    private val transactionId: ByteArray,
    private val encKey: ByteArray,
    private val macKey: ByteArray,
) {
    private var counter = 0

    fun secureCommand(tag: IsoDep, ins: Int, header: ByteArray, plain: ByteArray) {
        val ivInput = hex("A55A") + transactionId + little2(counter) + ByteArray(8)
        val iv = aesCbc(true, encKey, ByteArray(16), ivInput)
        val padded = iso7816Pad(plain)
        val encrypted = aesCbc(true, encKey, iv, padded)
        val macInput = byteArrayOf(ins.toByte()) + little2(counter) + transactionId + header + encrypted
        val mac = truncate(aesCmac(macKey, macInput))
        val data = header + encrypted + mac
        val apdu = byteArrayOf(0x90.toByte(), ins.toByte(), 0, 0, data.size.toByte()) + data + byteArrayOf(0)
        val result = tag.transceive(apdu)
        check(result.size >= 2 && result[result.size - 2] == 0x91.toByte() && result.last() == 0x00.toByte()) {
            "Beveiligde NTAG-opdracht ${ins.toString(16)} geweigerd."
        }
        val responseBody = result.copyOf(result.size - 2)
        check(responseBody.size >= 8) { "Beveiligd NTAG-antwoord mist een MAC." }
        val responseData = responseBody.copyOf(responseBody.size - 8)
        val receivedMac = responseBody.copyOfRange(responseBody.size - 8, responseBody.size)
        val responseMacInput = byteArrayOf(0x00) + little2(counter + 1) + transactionId + responseData
        check(receivedMac.contentEquals(truncate(aesCmac(macKey, responseMacInput)))) {
            "Integriteitscontrole van NTAG-antwoord mislukt."
        }
        counter += 1
    }
}

private fun derive(base: ByteArray, label: String): ByteArray = aesCmac(base, label.toByteArray())
private fun deriveSessionKey(base: ByteArray, a: ByteArray, b: ByteArray, marker: Int): ByteArray {
    val vector = byteArrayOf((marker shr 8).toByte(), marker.toByte(), 0, 1, 0, 0x80.toByte()) +
        a.copyOfRange(0, 2) +
        ByteArray(6) { a[it + 2].toInt().xor(b[it].toInt()).toByte() } +
        b.copyOfRange(6, 16) + a.copyOfRange(8, 16)
    return aesCmac(base, vector)
}
private fun aesCbc(encrypt: Boolean, key: ByteArray, iv: ByteArray, data: ByteArray): ByteArray =
    Cipher.getInstance("AES/CBC/NoPadding").run {
        init(if (encrypt) Cipher.ENCRYPT_MODE else Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"), IvParameterSpec(iv))
        doFinal(data)
    }
internal fun aesCmac(key: ByteArray, data: ByteArray): ByteArray {
    // Android providers do not consistently expose AES-CMAC, so implement
    // RFC 4493 using AES-ECB.
    val cipher = Cipher.getInstance("AES/ECB/NoPadding").apply { init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES")) }
    val zero = cipher.doFinal(ByteArray(16))
    val k1 = leftShift(zero).also { if (zero[0].toInt() and 0x80 != 0) it[15] = (it[15].toInt() xor 0x87).toByte() }
    val k2 = leftShift(k1).also { if (k1[0].toInt() and 0x80 != 0) it[15] = (it[15].toInt() xor 0x87).toByte() }
    val complete = data.isNotEmpty() && data.size % 16 == 0
    val blocks = if (data.isEmpty()) 1 else (data.size + 15) / 16
    val last = ByteArray(16)
    val start = (blocks - 1) * 16
    val remaining = data.size - start
    if (remaining > 0) System.arraycopy(data, start, last, 0, remaining)
    if (!complete) last[remaining] = 0x80.toByte()
    val subKey = if (complete) k1 else k2
    for (i in 0..15) last[i] = (last[i].toInt() xor subKey[i].toInt()).toByte()
    var state = ByteArray(16)
    for (block in 0 until blocks - 1) {
        val input = data.copyOfRange(block * 16, block * 16 + 16)
        state = cipher.doFinal(ByteArray(16) { input[it].toInt().xor(state[it].toInt()).toByte() })
    }
    return cipher.doFinal(ByteArray(16) { last[it].toInt().xor(state[it].toInt()).toByte() })
}
private fun leftShift(value: ByteArray): ByteArray {
    val result = ByteArray(value.size)
    var carry = 0
    for (i in value.indices.reversed()) {
        val current = value[i].toInt() and 0xff
        result[i] = ((current shl 1) or carry).toByte()
        carry = current ushr 7
    }
    return result
}
private fun rotateLeft(value: ByteArray) = value.copyOfRange(1, value.size) + value[0]
private fun truncate(value: ByteArray) = ByteArray(8) { value[it * 2 + 1] }
private fun iso7816Pad(value: ByteArray): ByteArray {
    val result = ByteArray(((value.size + 1 + 15) / 16) * 16)
    System.arraycopy(value, 0, result, 0, value.size)
    result[value.size] = 0x80.toByte()
    return result
}
private fun little2(value: Int) = byteArrayOf(value.toByte(), (value shr 8).toByte())
private fun little3(value: Int) = byteArrayOf(value.toByte(), (value shr 8).toByte(), (value shr 16).toByte())
private fun crc32(value: ByteArray): ByteArray {
    val crc = java.util.zip.CRC32().apply { update(value) }.value.toInt()
    return byteArrayOf(crc.toByte(), (crc shr 8).toByte(), (crc shr 16).toByte(), (crc shr 24).toByte())
}
private fun hex(value: String): ByteArray = value.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
private fun ByteArray.endsWith(suffix: ByteArray) =
    size >= suffix.size && copyOfRange(size - suffix.size, size).contentEquals(suffix)
private fun indexOf(haystack: ByteArray, needle: ByteArray): Int {
    for (offset in 0..haystack.size - needle.size) {
        if (needle.indices.all { haystack[offset + it] == needle[it] }) return offset
    }
    return -1
}
