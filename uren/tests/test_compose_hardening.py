"""Containerhardening in compose.yaml (FB-011) en de rollen per service (FB-003).

Bewust zonder YAML-bibliotheek: die zit niet in de lock, en de vorm van
compose.yaml is vast genoeg om per service-blok op tekst te controleren.
"""

import re
from pathlib import Path

from django.conf import settings

COMPOSE = (Path(settings.BASE_DIR) / "compose.yaml").read_text(encoding="utf-8")


def service_blocks():
    body = COMPOSE.split("\nservices:\n", 1)[1]
    blocks = {}
    for match in re.finditer(r"^  ([a-z]+):\n(.*?)(?=^  [a-z]+:\n|\Z)", body, re.M | re.S):
        blocks[match.group(1)] = match.group(2)
    return blocks


def test_every_service_has_limits_and_no_new_privileges():
    blocks = service_blocks()
    assert {"db", "web", "worker", "migrate", "backup", "init"} <= set(blocks)
    for name, block in blocks.items():
        assert "no-new-privileges:true" in block, name
        assert "mem_limit:" in block, name
        assert "pids_limit:" in block, name


def test_application_containers_are_read_only_with_a_tmpfs():
    blocks = service_blocks()
    for name in ("web", "worker", "migrate", "init"):
        assert "read_only: true" in blocks[name], name
        assert "- /tmp:" in blocks[name], name


def test_every_container_except_postgres_drops_all_capabilities():
    blocks = service_blocks()
    for name in ("web", "worker", "migrate", "backup", "init"):
        assert re.search(r"cap_drop:\n\s+- ALL", blocks[name]), name


def test_web_and_worker_do_not_get_the_owner_password_or_bootstrap_secret():
    blocks = service_blocks()
    for name in ("web", "worker"):
        assert "POSTGRES_APP_PASSWORD_PATH" in blocks[name], name
        assert "POSTGRES_USER: ${POSTGRES_APP_USER" in blocks[name], name
        assert "initial_admin_password" not in blocks[name], name
        assert "migrate --noinput" not in blocks[name], name
    assert "migrate --noinput" in blocks["migrate"]


def test_the_dead_port_keys_are_gone_from_the_example():
    example = (Path(settings.BASE_DIR) / ".env.example").read_text(encoding="utf-8")
    assert not re.search(r"^#?\s*WEB_(BIND_IP|PORT)=", example, re.M)
