from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from uren.audit import (
    AuditChainError,
    checkpoint_path,
    compare_with_checkpoint,
    database_role_is_privileged,
    load_checkpoint,
    record_event,
    verify_chain,
    write_checkpoint,
)


class Command(BaseCommand):
    help = (
        "Controleert de cryptografische hashketen van het auditlog, en het "
        "ketenhoofd tegen het externe ankerpunt (AUDIT_CHECKPOINT_PATH)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--checkpoint",
            help="Pad naar het ankerpunt; standaard AUDIT_CHECKPOINT_PATH.",
        )
        parser.add_argument(
            "--write-checkpoint",
            action="store_true",
            help="Leg na een geslaagde controle het huidige ketenhoofd vast.",
        )
        parser.add_argument(
            "--reset-checkpoint",
            action="store_true",
            help=(
                "Negeer het bestaande ankerpunt en leg het huidige hoofd vast. "
                "Alleen na een bewust herstel uit een back-up; komt in het auditlog."
            ),
        )

    def handle(self, *args, **options):
        path = Path(options["checkpoint"]) if options["checkpoint"] else checkpoint_path()
        try:
            head = verify_chain()
            if not options["reset_checkpoint"]:
                compare_with_checkpoint(head, load_checkpoint(path))
        except AuditChainError as exc:
            raise CommandError(str(exc)) from exc

        if options["reset_checkpoint"]:
            if path is None:
                raise CommandError("Er is geen ankerpunt ingesteld (AUDIT_CHECKPOINT_PATH).")
            previous = None
            try:
                previous = load_checkpoint(path)
            except AuditChainError:
                previous = {"onleesbaar": True}
            record_event(
                "audit.checkpoint_reset",
                details={"previous": previous, "head_sequence": head.sequence},
            )
            head = verify_chain()
        if (options["write_checkpoint"] or options["reset_checkpoint"]) and path is not None:
            write_checkpoint(head, path)

        message = f"Auditketen geldig: {head.stored} bewaarde gebeurtenis(s)"
        if head.pruned:
            message += f", {head.pruned} volgens bewaarbeleid verwijderd"
        self.stdout.write(self.style.SUCCESS(f"{message}."))
        if head.unsealed_v1:
            self.stdout.write(
                f"Let op: van {head.unsealed_v1} regel(s) van vóór hashversie 2 is het "
                "tijdstip niet (meer) te controleren."
            )
        if path is None:
            self.stdout.write(
                "Let op: er is geen extern ankerpunt ingesteld; het weghalen van de "
                "laatste gebeurtenissen valt zo niet op."
            )
        if database_role_is_privileged():
            self.stdout.write(
                "Let op: de app verbindt als superuser of als eigenaar van de "
                "audittabel. Dan kunnen de triggers worden uitgeschakeld; zie "
                "docs/DEPLOY.md, 'Databaserollen'."
            )
