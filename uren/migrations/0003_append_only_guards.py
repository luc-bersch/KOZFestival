from django.db import migrations


def create_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        CREATE OR REPLACE FUNCTION uren_prevent_immutable_change()
        RETURNS trigger AS $$
        BEGIN
            RAISE EXCEPTION 'append-only record cannot be changed';
        END;
        $$ LANGUAGE plpgsql;

        CREATE TRIGGER uren_audit_append_only
        BEFORE UPDATE OR DELETE ON uren_auditevent
        FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();

        CREATE TRIGGER uren_observation_append_only
        BEFORE UPDATE OR DELETE ON uren_attendanceobservation
        FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();

        CREATE TRIGGER uren_revision_append_only
        BEFORE UPDATE OR DELETE ON uren_timeentryrevision
        FOR EACH ROW EXECUTE FUNCTION uren_prevent_immutable_change();
        """
    )


def drop_guards(apps, schema_editor):
    if schema_editor.connection.vendor != "postgresql":
        return
    schema_editor.execute(
        """
        DROP TRIGGER IF EXISTS uren_audit_append_only ON uren_auditevent;
        DROP TRIGGER IF EXISTS uren_observation_append_only ON uren_attendanceobservation;
        DROP TRIGGER IF EXISTS uren_revision_append_only ON uren_timeentryrevision;
        DROP FUNCTION IF EXISTS uren_prevent_immutable_change();
        """
    )


class Migration(migrations.Migration):
    dependencies = [("uren", "0002_alter_user_managers_alter_nfctag_encrypted_key_and_more")]
    operations = [migrations.RunPython(create_guards, reverse_code=drop_guards)]
