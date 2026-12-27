"""Fix #315: Runner'in kurdugu atilabilir PostgreSQL yan servisinde `relation ... does not exist` -> migrate --noinput (bir kez)."""
from backend.services import django_migrate_retry as dmr

RUN = "python manage.py runserver 0.0.0.0:8301"
UNAPPLIED = "You have 824 unapplied migration(s). Your project may not work properly until you apply the migrations"
PG_ERR = 'psycopg2.errors.UndefinedTable: relation "wagtailcore_site" does not exist'
DJ_ERR = 'django.db.utils.ProgrammingError: relation "wagtailcore_site" does not exist'
SIDECAR = "[SIDECAR] postgres (postgres:16-alpine) started"


def test_sidecar_postgres_missing_relation_triggers_migrate_once():
    run = {}
    logs = [SIDECAR, UNAPPLIED, PG_ERR, DJ_ERR]
    assert dmr.signature(logs)
    assert dmr.plan(run, logs, RUN) == "python manage.py migrate --noinput"
    assert dmr.plan(run, logs, RUN) is None  # ust sinir 1


def test_compose_named_service_with_postgis_image_counts_as_sidecar():
    assert dmr.signature(["[SIDECAR] db (postgis/postgis:16-3.4) started", UNAPPLIED, DJ_ERR])


def test_external_postgres_without_sidecar_is_unchanged():
    assert not dmr.signature([UNAPPLIED, PG_ERR, DJ_ERR])
    assert dmr.plan({}, [UNAPPLIED, PG_ERR], RUN) is None


def test_non_postgres_sidecar_does_not_enable_pg_signature():
    assert not dmr.signature(["[SIDECAR] redis (redis:alpine) started", UNAPPLIED, PG_ERR])
    assert not dmr.signature(["[SIDECAR] postgres (postgres:16-alpine) FAILED: x", UNAPPLIED, PG_ERR])


def test_needs_unapplied_line_and_sqlite_path_still_works():
    assert not dmr.signature([SIDECAR, PG_ERR])
    assert dmr.signature([UNAPPLIED, "django.db.utils.OperationalError: no such table: django_site"])
