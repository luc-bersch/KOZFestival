package nl.feestbouwers.nfc

/** AN12196: plaintext UID/read-counter, ASCII encoding, empty MAC input. */
internal object SdmProfile {
    fun counter(value: String): Int {
        require(Regex("[0-9a-fA-F]{6}").matches(value)) { "Ongeldige NFC-teller." }
        // NT4H2421Gx §9.3.1: ASCII is MSB first, binary crypto is LSB first.
        return value.toInt(16)
    }

    fun settings(uid: Int, counter: Int, mac: Int, lock: Boolean): ByteArray {
        require(uid >= 0 && counter > uid && mac > counter)
        fun offset(value: Int) = byteArrayOf(value.toByte(), (value shr 8).toByte(), (value shr 16).toByte())
        // FileOption=SDM+Plain; RW/CAR=0; Read=free, Write=0.
        // RFU=F, CtrRet=1, MetaRead=E (plain), FileRead=1 (MAC).
        return byteArrayOf(0x40, if (lock) 0x00 else 0xE0.toByte(), if (lock) 0xE0.toByte() else 0xEE.toByte(), 0xC1.toByte(), 0xF1.toByte(), 0xE1.toByte()) +
            offset(uid) + offset(counter) + offset(mac) + offset(mac)
    }
}
