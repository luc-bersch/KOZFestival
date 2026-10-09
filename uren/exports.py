import csv
import re
from io import BytesIO
from django.http import HttpResponse
from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from .audit import record_event
from .credits_engine import build_context, summarise
from .models import AttendanceObservation, TimeEntry


HEADERS = [
    "Naam",
    "Gebruikersnaam",
    "Urenperiode",
    "Begintijd",
    "Eindtijd",
    "Bruto (minuten)",
    "Pauze (minuten)",
    "Duur (minuten)",
    "Bron",
    "Inkloklocatie",
    "Uitkloklocatie",
    "Inklokpunt",
    "Uitklokpunt",
    "Bevestigingsniveau",
    "Status",
    "Risico's",
    "Controles",
    "Opmerking",
    "Gewijzigd",
]


# Tekens waarmee een spreadsheet een cel als formule kan lezen. Naast de vier
# bekende ook tab en carriage return (OWASP: sommige importinstellingen slaan
# die over en evalueren wat erna komt) en de volle-breedtevarianten, die een
# spreadsheet met Aziatische invoerinstellingen als gewone operator leest
# (FB-007).
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\uff1d", "\uff0b", "\uff0d", "\uff20")


# Een kaal getal, zoals _credit_number het voor CSV maakt ("-5,00"). Dat kan
# geen formule dragen: na het minteken staan alleen cijfers en hooguit één
# decimaalteken. Zonder deze uitzondering kreeg een negatief bedrag een
# apostrof en las Excel het niet meer als getal.
PLAIN_NUMBER = re.compile(r"-?[0-9]+(?:,[0-9]+)?", re.ASCII)


class ExportSpaceError(Exception):
    """Het Excel-bestand kon niet worden gemaakt door een volle tijdelijke opslag."""


def workbook_bytes(workbook):
    """Het werkboek als bytes.

    openpyxl schrijft elk werkblad eerst naar een tijdelijk bestand in /tmp, de
    kleine tmpfs van de webcontainer. Bij een volle /tmp gaf dat een kale 500
    (W-FB-13); nu een nette melding die naar CSV verwijst.
    """
    output = BytesIO()
    try:
        workbook.save(output)
    except OSError as exc:
        raise ExportSpaceError(str(exc)) from exc
    return output.getvalue()


def safe_spreadsheet_value(value):
    """Zet een apostrof voor tekst die een spreadsheet als formule kan lezen.

    Ook als er spaties voor staan: een import die spaties wegknipt, houdt
    anders alsnog een formule over. Een kaal (negatief) getal blijft een getal.
    """
    if not isinstance(value, str) or PLAIN_NUMBER.fullmatch(value):
        return value
    if value.lstrip(" ").startswith(FORMULA_PREFIXES):
        return "'" + value
    return value


def entry_row(entry):
    def device_name(proof):
        if not proof:
            return ""
        if proof.tag_id:
            return proof.tag.name
        if proof.kiosk_id:
            return proof.kiosk.name
        return ""

    controls = AttendanceObservation.objects.filter(entry=entry).select_related(
        "round__controller", "round__location"
    )
    control_text = "; ".join(
        (
            f"{o.get_outcome_display()} door "
            f"{o.round.controller.get_full_name()} op "
            f"{timezone.localtime(o.checked_at).strftime('%d-%m-%Y %H:%M')} "
            f"bij {o.round.location.name}"
            + (f" ({o.note})" if o.note else "")
        )
        for o in controls
    )
    local_start = timezone.localtime(entry.started_at)
    local_end = timezone.localtime(entry.ended_at) if entry.ended_at else None
    values = [
        entry.volunteer.get_full_name(),
        entry.volunteer.username,
        (
            "Huidig"
            if entry.hours_cycle == entry.volunteer.current_hours_cycle
            else f"Eerder (periode {entry.hours_cycle})"
        ),
        local_start.strftime("%d-%m-%Y %H:%M"),
        local_end.strftime("%d-%m-%Y %H:%M") if local_end else "",
        entry.gross_duration_minutes,
        entry.break_minutes,
        entry.duration_minutes,
        entry.source_label,
        entry.start_location.name if entry.start_location else "",
        entry.end_location.name if entry.end_location else "",
        device_name(entry.start_proof),
        device_name(entry.end_proof),
        entry.get_assurance_display(),
        entry.get_status_display(),
        ", ".join(entry.risk_labels),
        control_text,
        entry.note,
        timezone.localtime(entry.updated_at).strftime("%d-%m-%Y %H:%M"),
    ]
    return [safe_spreadsheet_value(value) for value in values]


CREDIT_HEADERS = [
    "Naam",
    "Gebruikersnaam",
    "Tegoedsoort",
    "Eenheid",
    "Verdiend",
    "Correcties",
    "Uitgekeerd",
    "Saldo",
    "Uitleg",
    "Tenaamstelling",
    "IBAN",
    "IBAN-status",
]


def _credit_number(value, credit_type, file_type):
    """Een bedrag zoals het in dit bestandsformaat het beste leest.

    In een werkblad een getal, zodat er mee gerekend kan worden. In CSV de
    Nederlandse notatie met een komma: Excel leest die op een Nederlandse
    installatie als getal, en een punt juist niet.
    """
    if file_type == "csv":
        return credit_type.format_number(value)
    return float(credit_type.quantize(value))


def credit_rows(users, file_type, credit_types=None):
    """Eén regel per vrijwilliger per tegoedsoort waar iets voor staat."""
    context = build_context(credit_types=credit_types)
    for account in users:
        summary = summarise(account, context=context, with_pending=False)
        payout = getattr(account, "payout_account", None)
        for result in summary.results:
            if not result.has_history and not result.balance:
                continue
            credit_type = result.credit_type
            values = [
                account.get_full_name(),
                account.username,
                credit_type.name,
                credit_type.unit_plural or credit_type.get_unit_display(),
                _credit_number(result.total_earned, credit_type, file_type),
                _credit_number(result.adjustments, credit_type, file_type),
                _credit_number(result.paid, credit_type, file_type),
                _credit_number(result.balance, credit_type, file_type),
                "; ".join(outcome.explanation for outcome in result.outcomes),
                payout.holder_name if payout else "",
                payout.iban_formatted if payout else "",
                payout.status_label if payout else "niet ingevuld",
            ]
            yield [safe_spreadsheet_value(value) for value in values]


def _credit_users(entries, extra_users=()):
    """De vrijwilligers uit deze selectie, elk één keer, op naam gesorteerd."""
    accounts = {entry.volunteer_id: entry.volunteer for entry in entries}
    for account in extra_users:
        accounts[account.pk] = account
    return sorted(
        accounts.values(), key=lambda item: (item.get_full_name(), item.username)
    )


def _write_credit_sheet(workbook, users, credit_types=None):
    sheet = workbook.create_sheet("Tegoeden")
    sheet.append(CREDIT_HEADERS)
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="13243A")
    for row in credit_rows(users, "xlsx", credit_types):
        sheet.append(row)
    sheet.freeze_panes = "A2"
    return sheet


def export_credits(request, users, file_type, credit_types=None):
    """Alleen de tegoeden, als los bestand.

    Een CSV kent geen tweede tabblad, dus daar is een eigen bestand de enige
    manier om deze kolommen mee te geven.
    """
    accounts = list(users)
    if file_type == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="tegoeden-export.csv"'
        response.write("\ufeff")
        writer = csv.writer(response, dialect="excel", delimiter=";")
        writer.writerow(CREDIT_HEADERS)
        rows = 0
        for row in credit_rows(accounts, "csv", credit_types):
            writer.writerow(row)
            rows += 1
    else:
        workbook = Workbook()
        workbook.remove(workbook.active)
        sheet = _write_credit_sheet(workbook, accounts, credit_types)
        rows = sheet.max_row - 1
        response = HttpResponse(
            workbook_bytes(workbook),
            content_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
        )
        response["Content-Disposition"] = (
            'attachment; filename="tegoeden-export.xlsx"'
        )
    record_event(
        "export.created",
        details={
            "type": file_type,
            "rows": rows,
            "credits": True,
            "accounts": len(accounts),
            "filters": dict(request.GET),
        },
    )
    return response


def export_queryset(
    request,
    queryset,
    file_type,
    include_credits=False,
    credit_types=None,
    credit_users=(),
):
    entries = list(
        queryset.select_related(
            "volunteer",
            "start_location",
            "end_location",
            "start_proof__tag",
            "start_proof__kiosk",
            "end_proof__tag",
            "end_proof__kiosk",
        )
    )
    if file_type == "csv":
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="uren-export.csv"'
        response.write("\ufeff")
        writer = csv.writer(response, dialect="excel", delimiter=";")
        writer.writerow(HEADERS)
        for entry in entries:
            writer.writerow(entry_row(entry))
    else:
        workbook = Workbook()
        details = workbook.active
        details.title = "Detail"
        details.append(HEADERS)
        for cell in details[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="13243A")
        for entry in entries:
            details.append(entry_row(entry))
        details.freeze_panes = "A2"
        totals = workbook.create_sheet("Totalen")
        totals.append(
            ["Naam", "Gebruikersnaam", "Goedgekeurde minuten", "Goedgekeurde uren"]
        )
        per_user = {}
        for entry in entries:
            if entry.status == TimeEntry.Status.APPROVED:
                user_key = (
                    entry.volunteer_id,
                    entry.volunteer.get_full_name(),
                    entry.volunteer.username,
                )
                per_user.setdefault(user_key, 0)
                per_user[user_key] += entry.duration_minutes
        for (_, name, username), minutes in sorted(
            per_user.items(), key=lambda item: (item[0][1], item[0][2])
        ):
            totals.append([safe_spreadsheet_value(name), safe_spreadsheet_value(username), minutes, round(minutes / 60, 2)])
        if include_credits:
            _write_credit_sheet(
                workbook,
                _credit_users(entries, credit_users),
                credit_types,
            )
        response = HttpResponse(
            workbook_bytes(workbook),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        response["Content-Disposition"] = 'attachment; filename="uren-export.xlsx"'
    record_event(
        "export.created",
        details={
            "type": file_type,
            "rows": len(entries),
            "credits": bool(include_credits and file_type != "csv"),
            "filters": dict(request.GET),
        },
    )
    return response
