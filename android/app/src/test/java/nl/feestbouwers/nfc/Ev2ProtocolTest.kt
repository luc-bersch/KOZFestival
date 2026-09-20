package nl.feestbouwers.nfc

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertThrows
import org.junit.Test

/** Published AN12196 rev 2.0 vectors, not self-generated MACs. */
class Ev2ProtocolTest {
    @Test fun writeDataMatchesNxpTable21IncludingResponseMac() {
        val session = Ev2Session(hex("7614281A"), hex("7A93D6571E4B180FCA6AC90C9A7488D4"), hex("FC4AF159B62E549B5812394CAB1918CC"))
        val channel = CardChannel { command ->
            assertArrayEquals(hex("908D00001F030000000A00006B5E6804909962FC4E3FF5522CF0F8436C0C53315B9C73AA00"), command)
            hex("C26D236E4A7C046D9100")
        }
        session.secureCommand(channel, 0x8D, hex("030000000A0000"), hex("0102030405060708090A"))
    }

    @Test fun activeKeyChangeMatchesNxpTable26AndAcceptsBareSuccess() {
        val session = Ev2Session(hex("7614281A"), hex("4CF3CB41A22583A61E89B158D252FC53"), hex("5529860B2FC5FB6154B7F28361D30BF9"), 3)
        val channel = CardChannel { command ->
            assertArrayEquals(hex("90C400002900C0EB4DEEFEDDF0B513A03A95A75491818580503190D4D05053FF75668A01D6FDA6610234BDED643200"), command)
            hex("9100")
        }
        session.secureCommand(channel, 0xC4, hex("00"), hex("5004BF991F408672B1EF00F08F9E864701"), responseMac = false)
    }

    @Test fun changeOtherKeyUsesNxpCrcNotZipCrc() {
        assertArrayEquals(hex("789DFADC"), ntagCrc32(hex("F3847D627727ED3BC9C4CC050489B966")))
    }

    @Test fun ordinaryCommandsNeverAcceptMissingOrWrongResponseMac() {
        for (response in listOf("9100", "00000000000000009100")) {
            val session = Ev2Session(hex("7614281A"), hex("7A93D6571E4B180FCA6AC90C9A7488D4"), hex("FC4AF159B62E549B5812394CAB1918CC"))
            assertThrows(IllegalStateException::class.java) {
                session.secureCommand(CardChannel { hex(response) }, 0x8D, hex("030000000A0000"), hex("0102030405060708090A"))
            }
        }
    }

    private fun hex(value: String) = value.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
}
