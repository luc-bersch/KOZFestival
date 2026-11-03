"""Het bankbestand voor een uitbetaalronde: SEPA credit transfer, ISO 20022.

De twee ondersteunde ISO 20022-versies hebben ieder hun eigen datumkeuze en
BIC-element. Beide varianten worden offline tegen het officiële schema getest.

Het bestand wordt bij elke download opnieuw opgebouwd uit de vastgelegde
regels van de ronde. Het staat dus nergens op schijf: het bevat de
rekeningnummers van alle vrijwilligers tegelijk.
"""

import unicodedata
import re
from functools import lru_cache
from pathlib import Path
from django.conf import settings
from lxml import etree
from decimal import Decimal
from xml.etree import ElementTree
from .iban import IBANError, validate as validate_iban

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


def _line_person(line):
    """Wie bij deze bankregel hoort, voor een foutmelding."""
    user = getattr(line, "user", None) if getattr(line, "user_id", None) else None
    name = user.get_full_name() if user is not None else ""
    return name or line.holder_name or getattr(line, "end_to_end_id", "") or "onbekend"


def _amount(value):
    return f"{Decimal(value).quantize(Decimal('0.01')):f}"


def _element(parent, tag, text=None, **attributes):
    namespace = parent.tag.partition("}")[0] + "}"
    node = ElementTree.SubElement(parent, namespace + tag, attributes)
    if text is not None:
        node.text = text
    return node


def build_credit_transfer(batch, lines, *, created_at):
    """Het complete XML-bestand voor deze ronde, als bytes."""
    if batch.sepa_format not in {"pain.001.001.03", "pain.001.001.09"}:
        raise ValueError("Onbekend bankformaat.")
    modern = batch.sepa_format == "pain.001.001.09"
    if not lines or not sepa_text(batch.debtor_name):
        raise ValueError("Bankopdracht mist regels of een bruikbare betalersnaam.")
    validate_iban(batch.debtor_iban)
    if batch.debtor_bic and not re.fullmatch(r"[A-Z]{6}[A-Z2-9][A-NP-Z0-9](?:[A-Z0-9]{3})?", batch.debtor_bic):
        raise ValueError("Ongeldige BIC.")
    for line in lines:
        # Eén foute regel houdt de hele ronde tegen. Noem dan wie het is, zodat
        # een beheerder niet alle rekeningen hoeft na te lopen.
        try:
            validate_iban(line.iban)
        except ValueError as exc:
            raise IBANError(f"{_line_person(line)}: {exc}") from exc
        if not sepa_text(line.holder_name) or not sepa_text(line.remittance_info) or line.amount <= 0:
            raise ValueError(
                f"{_line_person(line)}: bankregel mist een bruikbare naam, "
                "omschrijving of positief bedrag."
            )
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
    execution = _element(payment, "ReqdExctnDt")
    if modern:
        _element(execution, "Dt", batch.execution_date.strftime("%Y-%m-%d"))
    else:
        execution.text = batch.execution_date.strftime("%Y-%m-%d")
    _element(_element(payment, "Dbtr"), "Nm", sepa_text(batch.debtor_name))
    debtor_account = _element(_element(payment, "DbtrAcct"), "Id")
    _element(debtor_account, "IBAN", batch.debtor_iban)
    debtor_agent = _element(_element(payment, "DbtrAgt"), "FinInstnId")
    if batch.debtor_bic:
        _element(debtor_agent, "BICFI" if modern else "BIC", batch.debtor_bic)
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
    payload = ElementTree.tostring(
        document,
        encoding="UTF-8",
        xml_declaration=True,
    )
    try:
        _schema(str(settings.SEPA_SCHEMA_DIR), batch.sepa_format).assertValid(
            etree.fromstring(payload, parser=etree.XMLParser(resolve_entities=False, no_network=True))
        )
    except etree.DocumentInvalid as exc:
        raise ValueError("De bankopdracht voldoet niet aan het ISO-schema.") from exc
    return payload


@lru_cache(maxsize=4)
def _schema(directory, version):
    path = Path(directory) / f"{version}.xsd"
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    return etree.XMLSchema(etree.parse(str(path), parser=parser))
