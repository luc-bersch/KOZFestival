"""Het bankbestand voor een uitbetaalronde: SEPA credit transfer, ISO 20022.

Standaard ``pain.001.001.03``. Dat is de versie die elke Nederlandse bank
accepteert; ``pain.001.001.09`` staat als keuze klaar voor wie de nieuwere
versie al gebruikt. De structuur van beide is voor een gewone SEPA-opdracht
gelijk; alleen de naamruimte verschilt.

Het bestand wordt bij elke download opnieuw opgebouwd uit de vastgelegde
regels van de ronde. Het staat dus nergens op schijf: het bevat de
rekeningnummers van alle vrijwilligers tegelijk.
"""

import unicodedata
from decimal import Decimal
from xml.etree import ElementTree

# De tekenset die banken voor SEPA accepteren. Alles daarbuiten wordt
# omgezet of vervangen; weigeren zou betekenen dat iemand met een accent in
# zijn naam niet uitbetaald kan worden.
ALLOWED = set(
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789"
    "/-?:().,'+ "
)
REPLACEMENTS = {
    "ß": "ss",
    "æ": "ae",
    "Æ": "AE",
    "ø": "o",
    "Ø": "O",
    "å": "a",
    "Å": "A",
    "đ": "d",
    "Đ": "D",
    "ł": "l",
    "Ł": "L",
    "þ": "th",
    "Þ": "TH",
    "ð": "d",
    "Ð": "D",
}

NAME_LENGTH = 70
REMITTANCE_LENGTH = 140
IDENTIFIER_LENGTH = 35


def sepa_text(value, max_length=NAME_LENGTH):
    """Tekst die een bank zeker accepteert, afgekapt op de toegestane lengte."""
    text = "".join(REPLACEMENTS.get(character, character) for character in value or "")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(
        character for character in text if not unicodedata.combining(character)
    )
    text = "".join(character if character in ALLOWED else " " for character in text)
    return " ".join(text.split())[:max_length]


def _amount(value):
    return f"{Decimal(value).quantize(Decimal('0.01')):f}"


def _element(parent, tag, text=None, **attributes):
    node = ElementTree.SubElement(parent, tag, attributes)
    if text is not None:
        node.text = text
    return node


def build_credit_transfer(batch, lines, *, created_at):
    """Het complete XML-bestand voor deze ronde, als bytes."""
    namespace = f"urn:iso:std:iso:20022:tech:xsd:{batch.sepa_format}"
    ElementTree.register_namespace("", namespace)
    document = ElementTree.Element(f"{{{namespace}}}Document")
    initiation = _element(document, "CstmrCdtTrfInitn")

    total = sum((Decimal(line.amount) for line in lines), start=Decimal("0.00"))
    count = str(len(lines))

    header = _element(initiation, "GrpHdr")
    _element(header, "MsgId", sepa_text(batch.message_id, IDENTIFIER_LENGTH))
    _element(header, "CreDtTm", created_at.strftime("%Y-%m-%dT%H:%M:%S"))
    _element(header, "NbOfTxs", count)
    _element(header, "CtrlSum", _amount(total))
    _element(_element(header, "InitgPty"), "Nm", sepa_text(batch.debtor_name))

    payment = _element(initiation, "PmtInf")
    _element(payment, "PmtInfId", sepa_text(batch.reference, IDENTIFIER_LENGTH))
    _element(payment, "PmtMtd", "TRF")
    _element(payment, "BtchBookg", "true")
    _element(payment, "NbOfTxs", count)
    _element(payment, "CtrlSum", _amount(total))
    service = _element(_element(payment, "PmtTpInf"), "SvcLvl")
    _element(service, "Cd", "SEPA")
    _element(payment, "ReqdExctnDt", batch.execution_date.strftime("%Y-%m-%d"))
    _element(_element(payment, "Dbtr"), "Nm", sepa_text(batch.debtor_name))
    debtor_account = _element(_element(payment, "DbtrAcct"), "Id")
    _element(debtor_account, "IBAN", batch.debtor_iban)
    debtor_agent = _element(_element(payment, "DbtrAgt"), "FinInstnId")
    if batch.debtor_bic:
        _element(debtor_agent, "BIC", batch.debtor_bic)
    else:
        # Zonder BIC eist het schema toch een instelling; NOTPROVIDED is de
        # afgesproken invulling en laat de bank hem zelf afleiden uit de IBAN.
        _element(_element(debtor_agent, "Othr"), "Id", "NOTPROVIDED")
    _element(payment, "ChrgBr", "SLEV")

    for line in lines:
        transfer = _element(payment, "CdtTrfTxInf")
        _element(
            _element(transfer, "PmtId"),
            "EndToEndId",
            sepa_text(line.end_to_end_id, IDENTIFIER_LENGTH),
        )
        _element(
            _element(transfer, "Amt"),
            "InstdAmt",
            _amount(line.amount),
            Ccy="EUR",
        )
        _element(_element(transfer, "Cdtr"), "Nm", sepa_text(line.holder_name))
        creditor_account = _element(_element(transfer, "CdtrAcct"), "Id")
        _element(creditor_account, "IBAN", line.iban)
        _element(
            _element(transfer, "RmtInf"),
            "Ustrd",
            sepa_text(line.remittance_info, REMITTANCE_LENGTH),
        )

    ElementTree.indent(document)
    return ElementTree.tostring(
        document,
        encoding="UTF-8",
        xml_declaration=True,
    )
