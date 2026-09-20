package nl.feestbouwers.nfc

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class SdmProfileTest {
    @Test fun nxpAsciiCounterMirroringUsesBigEndian() {
        assertEquals(61, SdmProfile.counter("00003D"))
        assertEquals(255, SdmProfile.counter("0000FF"))
        assertEquals(256, SdmProfile.counter("000100"))
        assertEquals(0xFFFFFF, SdmProfile.counter("FFFFFF"))
        listOf("1", "00000000", "-00001", "gg0000").forEach {
            assertThrows(IllegalArgumentException::class.java) { SdmProfile.counter(it) }
        }
    }

    @Test fun plaintextProfileHasSeparateOffsetsAndEmptyMacInput() {
        assertArrayEquals(
            "4000E0C1F1E1200000300000400000400000".chunked(2).map { it.toInt(16).toByte() }.toByteArray(),
            SdmProfile.settings(32, 48, 64, true),
        )
    }

    @Test fun serverStickerAndBadgeContractsAreBothAccepted() {
        val policy = EndpointPolicy("https://feestbouwers.example")
        for (kind in listOf("nfc", "pasje")) {
            val url = "https://feestbouwers.example/bewijs/$kind/?uid=00000000000000&ctr=000000&cmac=0000000000000000"
            assertEquals(url, policy.sdmEndpoint(url))
            assertThrows(IllegalArgumentException::class.java) {
                policy.sdmEndpoint(url.replace("feestbouwers.example", "evil.example"))
            }
        }
        assertThrows(IllegalArgumentException::class.java) {
            policy.sdmEndpoint("https://feestbouwers.example/bewijs/qr/")
        }
    }
}
