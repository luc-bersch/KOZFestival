package nl.feestbouwers.nfc

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class EndpointPolicyTest {
    private val policy = EndpointPolicy("https://feestbouwers.example")

    @Test
    fun acceptsOnlyThePinnedProvisioningEndpoint() {
        assertEquals(
            "https://feestbouwers.example/api/nfc/configureren/",
            policy.provisioningEndpoint(
                "https://feestbouwers.example/api/nfc/configureren/",
            ),
        )
        assertThrows(IllegalArgumentException::class.java) {
            policy.provisioningEndpoint(
                "https://aanvaller.example/api/nfc/configureren/",
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            policy.provisioningEndpoint(
                "https://feestbouwers.example.evil/api/nfc/configureren/",
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            policy.provisioningEndpoint(
                "https://feestbouwers.example/api/nfc/proeftap/",
            )
        }
    }

    @Test
    fun rejectsDowngradeCustomPortAndUserInfo() {
        listOf(
            "http://feestbouwers.example/api/nfc/configureren/",
            "https://feestbouwers.example:8443/api/nfc/configureren/",
            "https://aanvaller@feestbouwers.example/api/nfc/configureren/",
        ).forEach { endpoint ->
            assertThrows(IllegalArgumentException::class.java) {
                policy.provisioningEndpoint(endpoint)
            }
        }
    }
}
