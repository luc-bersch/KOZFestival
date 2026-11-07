"""De SEPA-schema's staan in de repo en worden alleen gecontroleerd (O-13)."""
import hashlib
import importlib.util
from pathlib import Path

import pytest
from django.conf import settings

SCRIPT = Path(settings.BASE_DIR) / "scripts" / "fetch_sepa_schemas.py"


def _script():
    spec = importlib.util.spec_from_file_location("fetch_sepa_schemas", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_shipped_schemas_match_the_pinned_checksums():
    module = _script()
    for name, digest in module.SCHEMAS.items():
        content = (module.SHIPPED / f"{name}.xsd").read_bytes()
        assert hashlib.sha256(content).hexdigest() == digest


def test_checking_needs_no_network_and_copies_to_another_directory(tmp_path, monkeypatch):
    module = _script()
    monkeypatch.setattr(module, "_download", lambda name: pytest.fail("geen netwerk"))
    module.main([str(tmp_path)])
    assert sorted(p.name for p in tmp_path.iterdir()) == ["pain.001.001.03.xsd", "pain.001.001.09.xsd"]


def test_a_changed_schema_is_refused(tmp_path, monkeypatch):
    module = _script()
    for name in module.SCHEMAS:
        (tmp_path / f"{name}.xsd").write_bytes(b"<xs:schema/>")
    monkeypatch.setattr(module, "SHIPPED", tmp_path)
    with pytest.raises(SystemExit, match="checksum mismatch"):
        module.main([])
