package nl.feestbouwers.nfc

import org.junit.Assert.assertArrayEquals
import org.junit.Test

class CmacTest {
    @Test
    fun matchesRfc4493EmptyMessageVector() {
        assertArrayEquals(
            hex("bb1d6929e95937287fa37d129b756746"),
            aesCmac(
                hex("2b7e151628aed2a6abf7158809cf4f3c"),
                byteArrayOf(),
            ),
        )
    }

    @Test
    fun matchesRfc4493OneBlockVector() {
        assertArrayEquals(
            hex("070a16b46b4d4144f79bdd9dd04a287c"),
            aesCmac(
                hex("2b7e151628aed2a6abf7158809cf4f3c"),
                hex("6bc1bee22e409f96e93d7e117393172a"),
            ),
        )
    }

    private fun hex(value: String): ByteArray =
        value.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
}
