package nl.feestbouwers.nfc

import android.app.Activity
import android.app.KeyguardManager
import android.hardware.biometrics.BiometricManager.Authenticators.BIOMETRIC_STRONG
import android.hardware.biometrics.BiometricManager.Authenticators.DEVICE_CREDENTIAL
import android.hardware.biometrics.BiometricPrompt
import android.content.Intent
import android.graphics.Color
import android.nfc.NfcAdapter
import android.nfc.Tag
import android.nfc.tech.IsoDep
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

class MainActivity : Activity(), NfcAdapter.ReaderCallback {
    private val executor = Executors.newSingleThreadExecutor()
    private var token: String? = null
    private var apiUrl: String? = null
    private var authorized = false
    private val processing = AtomicBoolean(false)
    private var intentGeneration = 0
    private lateinit var status: TextView
    private lateinit var action: Button
    private val adapter by lazy { NfcAdapter.getDefaultAdapter(this) }
    private val endpointPolicy by lazy { EndpointPolicy(BuildConfig.PROVISION_ORIGIN) }

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        render()
        consumeIntent(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        consumeIntent(intent)
    }

    override fun onResume() {
        super.onResume()
        updateReadyState()
        enableReaderIfReady()
    }

    override fun onPause() {
        adapter?.disableReaderMode(this)
        super.onPause()
    }

    private fun consumeIntent(intent: Intent) {
        if (processing.get()) {
            showStatus("Rond eerst de huidige chipinstelling af en open daarna de nieuwe link.")
            return
        }
        val uri = intent.data
        val isAppLink = uri?.scheme == "https" &&
            uri.path?.startsWith(APP_LINK_PREFIX) == true
        val isLegacyScheme = uri?.scheme == "feestbouwers" && uri.host == "provision"

        if (uri == null || (!isAppLink && !isLegacyScheme)) {
            if (token == null) {
                showStatus("Open eerst ‘NFC-sticker instellen’ in het beveiligde webbeheer.")
            }
            return
        }

        try {
            val receivedToken: String
            val safeApi: String
            if (isAppLink) {
                // Android heeft deze link geverifieerd tegen assetlinks.json van
                // de server. De origin is daarmee vertrouwd en het serveradres
                // wordt daaruit afgeleid in plaats van uit een queryparameter.
                receivedToken = uri.path.orEmpty()
                    .removePrefix(APP_LINK_PREFIX)
                    .trim('/')
                require(receivedToken.isNotBlank()) { "De instellink mist een token." }
                safeApi = endpointPolicy.provisioningEndpoint(
                    uri.buildUpon()
                        .path(PROVISION_API_PATH)
                        .clearQuery()
                        .fragment(null)
                        .build()
                        .toString()
                )
            } else {
                val legacyToken = uri.getQueryParameter("token")
                val legacyApi = uri.getQueryParameter("api")
                require(!legacyToken.isNullOrBlank()) { "De instellink mist een token." }
                require(!legacyApi.isNullOrBlank()) { "De instellink mist het serveradres." }
                receivedToken = legacyToken
                safeApi = endpointPolicy.provisioningEndpoint(legacyApi)
            }
            token = receivedToken
            apiUrl = safeApi
            authorized = false
            intentGeneration += 1
            updateReadyState()
            confirmDeviceOwner()
        } catch (error: IllegalArgumentException) {
            token = null
            apiUrl = null
            showStatus(error.message ?: "De instellink is ongeldig.")
        }
    }

    private companion object {
        const val APP_LINK_PREFIX = "/nfc/instellen/"
        const val PROVISION_API_PATH = "/api/nfc/configureren/"
    }

    private fun confirmDeviceOwner() {
        val generation = intentGeneration
        val keyguard = getSystemService(KEYGUARD_SERVICE) as KeyguardManager
        if (!keyguard.isDeviceSecure) {
            showStatus("Stel eerst een pincode, patroon of wachtwoord in op dit toestel.")
            return
        }
        val promptBuilder = BiometricPrompt.Builder(this)
            .setTitle("Bevestig NFC-beheer")
            .setSubtitle("Bevestig dat jij deze sticker mag instellen.")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            promptBuilder.setAllowedAuthenticators(
                BIOMETRIC_STRONG or DEVICE_CREDENTIAL,
            )
        } else {
            @Suppress("DEPRECATION")
            promptBuilder.setDeviceCredentialAllowed(true)
        }
        val cancellation = CancellationSignal()
        promptBuilder.build().authenticate(
            cancellation,
            mainExecutor,
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(
                    result: BiometricPrompt.AuthenticationResult,
                ) {
                    if (generation != intentGeneration || token == null) return
                    authorized = true
                    updateReadyState()
                    enableReaderIfReady()
                }

                override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                    authorized = false
                    showStatus("Bevestiging geannuleerd. De sticker is niet gewijzigd.")
                }
            },
        )
    }

    private fun enableReaderIfReady() {
        val nfc = adapter ?: return
        if (!authorized || token == null || !nfc.isEnabled) return
        nfc.enableReaderMode(
            this,
            this,
            NfcAdapter.FLAG_READER_NFC_A or NfcAdapter.FLAG_READER_SKIP_NDEF_CHECK,
            Bundle().apply {
                putInt(NfcAdapter.EXTRA_READER_PRESENCE_CHECK_DELAY, 250)
            },
        )
    }

    private fun updateReadyState() {
        val nfc = adapter
        when {
            token == null -> {
                status.text = "Open eerst ‘NFC-sticker instellen’ in het beveiligde webbeheer."
                action.visibility = View.GONE
            }
            !authorized -> {
                status.text = "Bevestig eerst met de schermvergrendeling van dit toestel."
                action.text = "Toestel bevestigen"
                action.setOnClickListener { confirmDeviceOwner() }
                action.visibility = View.VISIBLE
            }
            nfc == null -> {
                status.text = "Dit toestel heeft geen NFC en kan geen stickers instellen."
                action.visibility = View.GONE
            }
            !nfc.isEnabled -> {
                status.text = "NFC staat uit. Schakel NFC in en keer daarna terug naar deze app."
                action.text = "NFC inschakelen"
                action.setOnClickListener { startActivity(Intent(Settings.ACTION_NFC_SETTINGS)) }
                action.visibility = View.VISIBLE
            }
            else -> {
                status.text = "Klaar voor de sticker.\n\nHoud één NTAG 424 DNA rustig tegen de NFC-plek van dit toestel."
                action.visibility = View.GONE
            }
        }
    }

    override fun onTagDiscovered(tag: Tag) {
        val provisioningToken = token ?: return
        val endpoint = apiUrl ?: return
        if (!authorized) return
        val isoDep = IsoDep.get(tag) ?: run {
            showStatus("Deze sticker wordt niet ondersteund. Gebruik uitsluitend een NTAG 424 DNA.")
            return
        }
        if (!processing.compareAndSet(false, true)) return
        showStatus("Sticker gevonden. Beveiligde configuratie wordt uitgevoerd…")
        executor.execute {
            try {
                isoDep.connect()
                isoDep.timeout = 8000
                val uid = tag.id.joinToString("") { "%02X".format(it) }
                val server = ProvisioningApi(endpoint)
                val receivedConfig = server.claim(provisioningToken, uid)
                val config = receivedConfig.copy(
                    sdmUrl = endpointPolicy.sdmEndpoint(receivedConfig.sdmUrl),
                    validationUrl = endpointPolicy.validationEndpoint(
                        receivedConfig.validationUrl,
                    ),
                )
                if (!config.completed) {
                    val result = Ntag424Personalizer(isoDep).personalize(config)
                    server.validate(config.validationUrl, provisioningToken, uid, result.counter, result.cmac)
                }
                token = null
                apiUrl = null
                authorized = false
                runOnUiThread {
                    status.text = "Klaar. De NFC-sticker is veilig ingesteld en door de server gecontroleerd."
                    action.visibility = View.GONE
                }
            } catch (error: Exception) {
                showStatus(
                    "Instellen is gestopt: ${error.message ?: "onbekende fout"}\n\n" +
                        "De sticker is niet vrijgegeven. Houd hem opnieuw tegen het toestel om veilig te hervatten.",
                )
            } finally {
                processing.set(false)
                try {
                    isoDep.close()
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun showStatus(value: String) = runOnUiThread { status.text = value }

    private fun render() {
        val density = resources.displayMetrics.density
        val padding = (28 * density).toInt()
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(padding, padding, padding, padding)
            setBackgroundColor(Color.rgb(247, 247, 245))
        }
        val brand = TextView(this).apply {
            text = "FEESTBOUWERS"
            setTextColor(Color.rgb(188, 72, 38))
            textSize = 13f
            letterSpacing = .1f
        }
        val title = TextView(this).apply {
            text = "NFC-sticker\ninstellen"
            setTextColor(Color.rgb(19, 36, 58))
            textSize = 42f
            setPadding(0, (18 * density).toInt(), 0, (24 * density).toInt())
        }
        status = TextView(this).apply {
            text = "Open eerst ‘NFC-sticker instellen’ in het beveiligde webbeheer."
            setTextColor(Color.rgb(91, 104, 119))
            textSize = 17f
            setLineSpacing(0f, 1.25f)
        }
        action = Button(this).apply {
            isAllCaps = false
            visibility = View.GONE
        }
        root.addView(brand)
        root.addView(title)
        root.addView(
            status,
            LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f),
        )
        root.addView(action)
        setContentView(root)
    }
}
