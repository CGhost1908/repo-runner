"""Fix #315: `.env.example` degeri baska anahtara basvuruyorsa (DB_PASSWORD="${DB_USERNAME}") yan servis parolasi dusmez."""
from backend.services import sidecars


def _env(tmp_path, text):
    (tmp_path / ".env.example").write_text(text, encoding="utf-8")
    return sidecars.compose_variables(tmp_path)


def test_nested_reference_is_expanded_and_resolves_for_compose_value(tmp_path):
    # RetroAchievements/RAWeb
    v = _env(tmp_path, 'DB_USERNAME=retroachievements\nDB_PASSWORD="${DB_USERNAME}"\nMAIL_PASSWORD="${DB_PASSWORD}"\n')
    assert v["DB_PASSWORD"] == "retroachievements" and v["MAIL_PASSWORD"] == "retroachievements"
    assert sidecars.resolve_vars("${DB_PASSWORD}", v) == "retroachievements"


def test_unresolvable_and_cyclic_references_stay_dropped(tmp_path):
    v = _env(tmp_path, 'A="${MISSING}"\nB="${C}"\nC="${B}"\n')
    assert sidecars.resolve_vars("${A}", v) is None
    assert sidecars.resolve_vars("${B}", v) is None


def test_plain_values_and_defaults_are_unchanged(tmp_path):
    v = _env(tmp_path, "POSTGRES_USER=aredl\nEMPTY=\n")
    assert v == {"POSTGRES_USER": "aredl"}
    assert sidecars.resolve_vars("${POSTGRES_USER}", v) == "aredl"
    assert sidecars.resolve_vars("${X:-secret}", v) == "secret"
    assert sidecars.resolve_vars("${X}", v) is None
