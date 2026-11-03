"""Uitbetalen: wie er klaarstaat, wat er wordt vastgelegd en de naamcontrole.

De naam bij een rekeningnummer is offline niet te controleren; alleen een
dienst als de IBAN-Naam Check weet het zeker, en die bestaat bovendien alleen
voor Nederlandse rekeningen. Wat hier staat is daarom geen bewijs maar een
signaal: wijkt de tenaamstelling zichtbaar af van de accountnaam, dan moet een
beheerder er even naar kijken.

De vergelijking is bewust ruim. "J. de Vries", "Jan de Vries" en "Vries, Jan de"
horen alle drie bij dezelfde persoon; een rekening op naam van een ouder hoort
juist wél op te vallen.
"""

import secrets
import re
import unicodedata
from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import DataError, IntegrityError, connection, transaction
from django.db.models import F, Sum
from django.utils import timezone

from .sepa import REMITTANCE_LENGTH, sepa_text
from . import iban as iban_tools
from .credits_engine import build_context, summarise
from .locking import serialised
from .models import (
    CreditEntry,
    CreditPayoutBatch,
    CreditPayoutBatchLine,
    CreditType,
    FinancialPeriod,
    PlatformSettings,
    REMITTANCE_DEFAULT,
    TimeEntry,
    User,
)


# Eén uitbetaalronde tegelijk; zie create_batch.
PAYOUT_LOCK = 734823

# Tussenvoegsels dragen geen onderscheidende betekenis en staan bij banken vaak
# ergens anders dan in de accountnaam.
INFIXES = {
    "van", "de", "der", "den", "het", "ten", "ter", "te", "op", "aan", "in",
    "uit", "bij", "voor", "tot", "vd", "vand", "d", "l", "la", "le", "du",
    "des", "von", "zu", "of", "the", "el", "al", "ben", "bin",
}


def _strip_accents(text):
    normalised = unicodedata.normalize("NFKD", text)
    return "".join(
        character for character in normalised if not unicodedata.combining(character)
    )


# Woorden die een tweede rekeninghouder aankondigen.
JOINT_MARKERS = {"en", "and", "und", "et", "eo"}

# "'t" en "'s" (van 't Hof, 's-Gravesande) zijn lidwoorden, geen voorletters.
_ARTICLE = re.compile(r"(?<![a-z0-9])['’`](t|s)(?![a-z0-9])")


def name_tokens(name):
    """De betekenisdragende delen van een naam, genormaliseerd en op volgorde."""
    cleaned = _strip_accents(name or "").casefold()
    cleaned = _ARTICLE.sub(" ", cleaned)
    cleaned = "".join(
        character if character.isalnum() else " " for character in cleaned
    )
    return [
        token
        for token in cleaned.split()
        if token and token not in INFIXES
    ]


def names_look_alike(holder_name, account_name):
    """Horen deze twee namen plausibel bij dezelfde persoon?

    De accountnaam staat in gewone volgorde (voornamen, dan achternaam); de
    tenaamstelling van een bank vaak niet ("STAL S", "Vries, Jan de") en
    meestal met voorletters ("S. Stal", "A.M. van 't Hof"). Daarom:

    - elk voluit geschreven woord van de tenaamstelling komt in de accountnaam
      voor: geen vreemde naam erbij ("en/of J.P. de Groot");
    - minstens één gedeeld woord is een achternaamdeel, dus niet alleen de
      eerste voornaam;
    - voorletters horen bij de voornamen: minstens één moet de beginletter zijn
      van een voornaam die nog niet voluit is genoemd. Extra voorletters mogen
      ("S.M. Stal" bij "Sanne Stal"); alleen voorletters van een ander niet
      ("M. Vrijwilliger" bij "Vera Vrijwilliger").

    Tot 1.12.0 gold het langste deel als achternaam. Was de voornaam langer
    ("Sanne" tegenover "Stal"), dan werd voornaam met achternaam vergeleken en
    kwam "S. Stal" als afwijkend in de wacht (W-FB-02).
    """
    holder = name_tokens(holder_name)
    account = name_tokens(account_name)
    if not holder or not account:
        return False
    if any(token in JOINT_MARKERS for token in holder):
        # "… en/of J.P. de Groot": een gezamenlijke of andere rekening.
        return False
    account_words = [token for token in account if len(token) > 1]
    holder_words, holder_initials = [], []
    for token in holder:
        if len(token) == 1:
            holder_initials.append(token)
        elif len(token) <= 3 and token not in account_words and token.isalpha():
            # Voorletters zonder punten: "HOF AM" is A.M. Hof.
            holder_initials.extend(token)
        else:
            holder_words.append(token)
    if not holder_words or not account_words:
        return False
    if any(word not in account_words for word in holder_words):
        return False
    surname_parts = account_words[1:] or account_words
    if not any(word in surname_parts for word in holder_words):
        return False
    if not holder_initials:
        return True
    given_names = [word for word in account_words[:-1] if word not in holder_words]
    if not given_names:
        # Geen voornaam om tegen te houden: te weinig om af te keuren.
        return True
    return any(initial == name[0] for initial in holder_initials for name in given_names)


def _euro(amount):
    return f"€ {Decimal(amount):.2f}".replace(".", ",")


@dataclass
class PayoutCandidate:
    user: object
    credit_type: object
    amount: Decimal
    payout_account: object
    remittance: str
    # Het volledige saldo, als het jaarmaximum het bedrag heeft verlaagd.
    balance: Decimal = None
    year: int = None

    @property
    def amount_label(self):
        return _euro(self.amount)

    @property
    def capped(self):
        return self.balance is not None and self.balance > self.amount

    @property
    def cap_note(self):
        """Uitleg bij een bedrag dat lager is dan het saldo, anders leeg."""
        if not self.capped:
            return ""
        return (
            f"begrensd op jaarmaximum {_euro(self.credit_type.annual_max)}"
            f" voor {self.year}; {_euro(self.balance - self.amount)} blijft staan"
        )


@dataclass
class PayoutBlocked:
    user: object
    credit_type: object
    amount: Decimal
    reason: str

    @property
    def amount_label(self):
        return _euro(self.amount)


@dataclass
class PayoutPreview:
    candidates: list
    blocked: list

    @property
    def total(self):
        return sum(
            (candidate.amount for candidate in self.candidates),
            start=Decimal("0.00"),
        )

    @property
    def total_label(self):
        return _euro(self.total)


def remittance_for(template, *, user, reference, year=None, platform_name=None):
    """De omschrijving op het afschrift van de ontvanger.

    ``{platform}`` en ``{jaar}`` (van de uitvoerdatum) zeggen de ontvanger
    waar het geld vandaan komt. ``{periode}`` leverde vroeger "periode 1" op;
    het betekent nu hetzelfde als "{platform} {jaar}", zodat een eigen
    omschrijving van vóór 2.0 iets zinnigs blijft tonen.

    Een SEPA-omschrijving is hoogstens 140 tekens. Wat langer wordt, wordt op
    een woordgrens ingekort in plaats van midden in een naam.
    """
    if year is None:
        year = timezone.localdate().year
    if platform_name is None:
        platform_name = PlatformSettings.current().name
    text = template or REMITTANCE_DEFAULT
    text = text.replace("{periode}", "{platform} {jaar}")
    text = text.replace("{naam}", user.get_full_name())
    text = text.replace("{platform}", platform_name or "")
    text = text.replace("{jaar}", str(year))
    text = text.replace("{kenmerk}", reference)
    text = " ".join(text.split())
    if len(text) > REMITTANCE_LENGTH:
        cut = text[:REMITTANCE_LENGTH + 1]
        text = cut.rsplit(" ", 1)[0] if " " in cut else cut[:REMITTANCE_LENGTH]
        text = text[:REMITTANCE_LENGTH].rstrip(" -,")
    return text


def paid_in_year(year, credit_types):
    """Wat er in dit kalenderjaar al is uitbetaald, per (account, soort).

    Een ronde telt in het jaar van haar uitvoerdatum: dan komt het geld bij de
    ontvanger binnen. Een teruggedraaide ronde telt niet mee. Een oude
    handmatig vastgelegde uitkering in geld telt in het jaar van vastleggen.
    """
    totals = {}
    lines = (
        CreditPayoutBatchLine.objects.filter(
            credit_type__in=credit_types,
            batch__execution_date__year=year,
        )
        .exclude(batch__status=CreditPayoutBatch.Status.REVERSED)
        .values("user_id", "credit_type_id")
        .annotate(total=Sum("amount"))
    )
    for row in lines:
        key = (row["user_id"], row["credit_type_id"])
        totals[key] = totals.get(key, Decimal(0)) + row["total"]
    manual = (
        CreditEntry.objects.filter(
            credit_type__in=credit_types,
            kind=CreditEntry.Kind.PAYOUT,
            batch_line__isnull=True,
            created_at__year=year,
        )
        .values("user_id", "credit_type_id")
        .annotate(total=Sum("amount"))
    )
    for row in manual:
        key = (row["user_id"], row["credit_type_id"])
        totals[key] = totals.get(key, Decimal(0)) - row["total"]
    return totals


def accounts_with_credits():
    """Iedereen die iets kan hebben openstaan.

    Uren of behouden financiële input in de huidige periode, óf een regel in het grootboek. Dat laatste is
    nodig voor wie na een urenreset alleen nog een bevroren tegoed heeft: die
    heeft deze periode geen uren en zou anders uit beeld verdwijnen.
    """
    with_hours = TimeEntry.objects.filter(
        status=TimeEntry.Status.APPROVED,
        ended_at__isnull=False,
        practice=False,
        hours_cycle=F("volunteer__current_hours_cycle"),
    ).values_list("volunteer_id", flat=True)
    with_ledger = CreditEntry.objects.values_list("user_id", flat=True)
    with_retained_hours = FinancialPeriod.objects.filter(
        hours_cycle=F("user__current_hours_cycle"),
        policy__isnull=False,
        retained_inputs__buckets__0__isnull=False,
    ).values_list("user_id", flat=True)
    return (
        User.objects.filter(pk__in=set(with_hours) | set(with_ledger) | set(with_retained_hours))
        .exclude(status=User.Status.DELETED)
        .select_related("payout_account")
        .order_by("full_name", "username")
    )


@serialised
def payout_preview(*, reference="", template="", execution_date=None, platform_name=None):
    """Wie er in een uitbetaalronde zou komen, en wie niet en waarom.

    Het jaarmaximum van een soort geldt per kalenderjaar van de uitvoerdatum:
    een ronde betaalt nooit meer dan het maximum min wat er dat jaar al is
    uitbetaald. Wat erboven uitkomt blijft op het saldo staan.
    """
    payable_types = list(CreditType.objects.filter(active=True, payable=True))
    candidates = []
    blocked = []
    if not payable_types:
        return PayoutPreview(candidates=candidates, blocked=blocked)
    year = (execution_date or timezone.localdate()).year
    if platform_name is None:
        platform_name = PlatformSettings.current().name
    capped_types = [item for item in payable_types if item.annual_max is not None]
    already_paid = paid_in_year(year, capped_types) if capped_types else {}
    context = build_context(credit_types=payable_types)
    for account in accounts_with_credits():
        summary = summarise(account, context=context, with_pending=False)
        payout_account = getattr(account, "payout_account", None)
        for result in summary.results:
            amount = result.balance
            if amount <= 0:
                continue
            balance = None
            annual_max = result.credit_type.annual_max
            if annual_max is not None:
                paid = already_paid.get((account.pk, result.credit_type.pk), Decimal(0))
                room = (annual_max - paid).quantize(Decimal("0.01"))
                if room <= 0:
                    blocked.append(PayoutBlocked(
                        user=account, credit_type=result.credit_type, amount=amount,
                        reason=(
                            f"jaarmaximum van {_euro(annual_max)} voor {year} is al "
                            "uitbetaald"
                        ),
                    ))
                    continue
                if amount > room:
                    balance = amount
                    amount = room
            if not account.is_active_operator:
                blocked.append(PayoutBlocked(
                    user=account, credit_type=result.credit_type, amount=amount,
                    reason="dit account is niet actief",
                ))
                continue
            if account.credits_excluded:
                blocked.append(
                    PayoutBlocked(
                        user=account,
                        credit_type=result.credit_type,
                        amount=amount,
                        reason="dit account is uitgesloten van tegoeden",
                    )
                )
                continue
            if payout_account is None:
                blocked.append(
                    PayoutBlocked(
                        user=account,
                        credit_type=result.credit_type,
                        amount=amount,
                        reason="geen uitbetaalgegevens ingevuld",
                    )
                )
                continue
            if not payout_account.payable:
                blocked.append(
                    PayoutBlocked(
                        user=account,
                        credit_type=result.credit_type,
                        amount=amount,
                        reason=payout_account.blocking_reason,
                    )
                )
                continue
            remittance = remittance_for(
                template, user=account, reference=reference, year=year,
                platform_name=platform_name,
            )
            # A name or description the bank file cannot carry (another
            # script, only punctuation) would make the whole batch fail for
            # everyone; block this one person instead and say why.
            if not sepa_text(payout_account.holder_name) or not sepa_text(remittance):
                blocked.append(
                    PayoutBlocked(
                        user=account,
                        credit_type=result.credit_type,
                        amount=amount,
                        reason="tenaamstelling of omschrijving bevat geen tekens die de bank accepteert",
                    )
                )
                continue
            candidates.append(
                PayoutCandidate(
                    user=account,
                    credit_type=result.credit_type,
                    amount=amount.quantize(Decimal("0.01")),
                    payout_account=payout_account,
                    remittance=remittance,
                    balance=balance,
                    year=year,
                )
            )
    return PayoutPreview(candidates=candidates, blocked=blocked)


def _person(user):
    return user.get_full_name() or user.username


def next_reference(now):
    number = CreditPayoutBatch.objects.filter(
        created_at__year=now.year
    ).count() + 1
    return f"UITB-{now.year}-{number:04d}"


@serialised
def create_batch(*, actor, execution_date, platform, now=None):
    """Leg de ronde vast en haal de bedragen van de saldi af.

    Alles in één transactie: regels vastleggen, per regel een uitkering in het
    grootboek en de ronde zelf. Zou het bestand kunnen bestaan zonder die
    boekingen, dan zou een volgende ronde dezelfde mensen opnieuw meenemen.
    """
    now = now or timezone.now()
    with transaction.atomic():
        if connection.vendor == "postgresql":
            # Twee beheerders die tegelijk op ‘vastleggen’ drukken zouden allebei
            # een saldo zien dat de ander net aan het uitbetalen is, en dus
            # allebei een overboeking aanmaken. Deze grendel serialiseert het
            # aanmaken; de tweede ziet daarna een saldo van nul.
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_xact_lock(%s)", [PAYOUT_LOCK])
        reference = next_reference(now)
        preview = payout_preview(
            reference=reference,
            template=platform.payout_remittance_template,
            execution_date=execution_date,
            platform_name=platform.name,
        )
        if not preview.candidates:
            return None, preview
        # De domeinlock houdt regels, uren en saldi stabiel tussen preview en
        # boeking. Alleen deelnemers krijgen een snapshot; een no-op en een
        # niet-uitbetaalbaar account houden hun actuele waardering.
        from .accounting import pin_period
        participants = {candidate.user.pk: candidate.user for candidate in preview.candidates}
        for account in participants.values():
            pin_period(account)
        batch = CreditPayoutBatch.objects.create(
            reference=reference,
            message_id=f"{reference}-{secrets.token_hex(4).upper()}",
            execution_date=execution_date,
            debtor_name=platform.payout_debtor_name,
            debtor_iban=iban_tools.normalise(platform.payout_debtor_iban),
            debtor_bic=platform.payout_debtor_bic,
            sepa_format=platform.sepa_format,
            created_by=actor,
        )
        for number, candidate in enumerate(preview.candidates, start=1):
            # Gaat er bij één persoon iets mis, dan noemt de melding die
            # persoon. "Ongeldig rekeningnummer" zonder naam laat een
            # beheerder honderd rekeningen nalopen.
            try:
                with transaction.atomic():
                    line = CreditPayoutBatchLine.objects.create(
                        batch=batch,
                        user=candidate.user,
                        credit_type=candidate.credit_type,
                        holder_name=candidate.payout_account.holder_name,
                        iban=candidate.payout_account.iban,
                        amount=candidate.amount,
                        end_to_end_id=f"{reference}-{number:04d}",
                        remittance_info=candidate.remittance,
                    )
                    CreditEntry.objects.create(
                        user=candidate.user,
                        credit_type=candidate.credit_type,
                        kind=CreditEntry.Kind.PAYOUT,
                        amount=-candidate.amount,
                        hours_cycle=candidate.user.current_hours_cycle,
                        reason=f"Uitbetaald in ronde {reference}",
                        batch_line=line,
                        created_by=actor,
                    )
            except (DataError, IntegrityError, ValidationError, ValueError) as exc:
                detail = "; ".join(getattr(exc, "messages", [])) or str(exc)
                raise ValueError(
                    f"de regel voor {_person(candidate.user)} kon niet worden "
                    f"vastgelegd ({detail})"
                ) from exc
        from .sepa import build_credit_transfer
        # Validate the complete instruction before debiting anyone permanently.
        build_credit_transfer(batch, list(batch.lines.all()), created_at=batch.created_at)
    return batch, preview


class BankRejectionRequired(ValueError):
    """Het bankbestand is al opgehaald; terugdraaien vraagt een bankbevestiging."""


@serialised
def reverse_batch(batch, *, actor, reason, bank_rejected=False):
    """Draai een ronde terug met tegenboekingen; verwijder niets.

    De bank kan een bestand weigeren of de opdracht kan zijn ingetrokken. Een
    teruggedraaide ronde levert daarna geen uitvoerbaar bankbestand meer op;
    alleen een overzicht dat niet bij een bank is in te dienen.

    Is het bestand al opgehaald, dan kan het bij de bank liggen. De bedragen
    komen dan pas terug als de beheerder bevestigt dat de bank het bestand
    aantoonbaar heeft geweigerd; anders staat hetzelfde geld twee keer uit
    zodra de volgende ronde het opnieuw opneemt.
    """
    with transaction.atomic():
        locked = CreditPayoutBatch.objects.select_for_update().get(pk=batch.pk)
        if locked.status != CreditPayoutBatch.Status.FINAL:
            return False
        if locked.file_downloaded_at is not None and not bank_rejected:
            raise BankRejectionRequired(
                "Het bankbestand van deze ronde is al opgehaald. Bevestig dat de "
                "bank het heeft geweigerd voordat de bedragen terugkomen."
            )
        for line in locked.lines.select_related("credit_type", "user"):
            CreditEntry.objects.create(
                user=line.user,
                credit_type=line.credit_type,
                kind=CreditEntry.Kind.ADJUSTMENT,
                amount=line.amount,
                hours_cycle=line.user.current_hours_cycle,
                reason=f"Ronde {locked.reference} teruggedraaid: {reason}",
                batch_line=line,
                created_by=actor,
            )
        locked.status = CreditPayoutBatch.Status.REVERSED
        locked.reversed_at = timezone.now()
        locked.reversed_by = actor
        locked.reversal_reason = reason
        locked.reversal_bank_rejected = bool(bank_rejected)
        locked.save(
            update_fields=(
                "status",
                "reversed_at",
                "reversed_by",
                "reversal_reason",
                "reversal_bank_rejected",
            )
        )
    return True


@serialised
def claim_bank_file(batch):
    """Leg vast dat het bankbestand de app verlaat, of weiger het.

    Onder dezelfde rijvergrendeling als ``reverse_batch``: een download en een
    terugdraaiing die tegelijk binnenkomen kunnen elkaar zo niet passeren.
    Geeft de vergrendelde ronde terug, of ``None`` als zij is teruggedraaid.
    """
    with transaction.atomic():
        locked = CreditPayoutBatch.objects.select_for_update().get(pk=batch.pk)
        if locked.status == CreditPayoutBatch.Status.REVERSED:
            return None
        if locked.file_downloaded_at is None:
            locked.file_downloaded_at = timezone.now()
            locked.save(update_fields=("file_downloaded_at",))
        return locked


def handout_refusal(credit_type):
    """Waarom dit uitreiken niet mag, of leeg als het wel mag."""
    if not credit_type.handout_allowed:
        return (
            f"{credit_type.name} is geld; dat gaat alleen via een uitbetaalronde "
            "(Tegoeden → Uitbetalen), niet via uitreiken."
        )
    return ""


def handout_limit_message(credit_type, balance):
    if balance > 0:
        return (
            f"Er staat nog {credit_type.format_amount(balance)} open; meer "
            "uitreiken kan niet. Boek eerst een correctie met reden als je "
            "iemand extra wilt geven."
        )
    return (
        f"Er staat niets open voor {credit_type.name}; uitreiken kan niet. "
        "Boek eerst een correctie met reden als je iemand extra wilt geven."
    )


@serialised
def record_handout(*, account, credit_type, amount, reason, actor, operation_id=None):
    """Leg vast dat een tegoed aan de balie is uitgereikt.

    Onder de domeinlock opnieuw berekend: het formulier zag een saldo, maar
    een goedkeuring of een tweede beheerder kan dat intussen hebben
    veranderd. Uitreiken boven het saldo zou een negatief saldo maken dat
    niemand bedoelde (999 munten bij 60 verdiend). Wie iemand extra
    wil geven, boekt een correctie met een reden; dat blijft zo zichtbaar.
    """
    refusal = handout_refusal(credit_type)
    if refusal:
        raise ValidationError(refusal)
    if amount <= 0:
        raise ValidationError("Vul een aantal groter dan nul in.")
    summary = summarise(account, credit_types=[credit_type], with_pending=False)
    result = summary.result_for(credit_type.key)
    balance = result.balance if result is not None else Decimal(0)
    if amount > balance:
        raise ValidationError(handout_limit_message(credit_type, balance))
    return CreditEntry.objects.create(
        operation_id=operation_id,
        user=account,
        credit_type=credit_type,
        kind=CreditEntry.Kind.PAYOUT,
        # Uitkeren haalt van het saldo af; het grootboek telt op.
        amount=-amount,
        hours_cycle=account.current_hours_cycle,
        reason=reason,
        created_by=actor,
    )
