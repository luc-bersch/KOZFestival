"""De startstappen (koz_eenmalig): één mislukte stap houdt de rest niet tegen."""

import io

from django.core.management import call_command

from festival.management.commands import koz_eenmalig


def test_every_step_runs_even_when_one_fails(monkeypatch):
    ran = []

    def fake(name, **kwargs):
        ran.append(name)
        if name == "koz_bezoekersapp_podia":
            raise RuntimeError("stuk")

    monkeypatch.setattr(koz_eenmalig, "call_command", fake)
    err = io.StringIO()
    call_command("koz_eenmalig", stderr=err)
    assert ran == koz_eenmalig.STEPS
    assert "koz_bezoekersapp_podia" in err.getvalue()


def test_every_step_is_a_real_command():
    from django.core.management import get_commands

    assert set(koz_eenmalig.STEPS) <= set(get_commands())
