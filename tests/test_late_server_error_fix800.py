"""Fix #800: Django ilk 40 sn'lik saglik penceresinden SONRA acilirsa 5xx'e gec izleyicide de `migrate` denenir.

openstax/openstax-cms cbbe641: ilk pencere sunucu acilmadan bitti (`Process spawned` satiri Django ciktisindan once),
`app_error` hic yazilmadi; 825 goc + `relation "wagtailcore_site" does not exist` 300 sn boyunca HTTP 500 dondu ve
`migrate` hic calismadi. Ag yok: sahte saat ve sahte calistirici.
"""
import asyncio

from backend.services import django_migrate_retry, late_health

PG_LOG = ["[SIDECAR] postgres (postgres:16-alpine) started",
          "You have 825 unapplied migration(s). Your project may not work properly until you apply the migrations",
          'django.db.utils.ProgrammingError: relation "wagtailcore_site" does not exist']


class Proc:
    def poll(self):
        return None


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _watch(run, statuses, hook, budget=300.0):
    clock, calls, last = Clock(), {"hook": 0}, {"code": None}
    answers = list(statuses)

    async def check(port, timeout_seconds, run_id):
        clock.t += timeout_seconds
        last["code"] = answers.pop(0) if len(answers) > 1 else answers[0]
        return bool(last["code"] and last["code"] < 500)

    async def repair():
        calls["hook"] += 1
        return await hook(run)

    async def go():
        return await late_health.watch(run, "r1", Proc(), 8000, check, lambda m: None, on_healthy=lambda: None,
                                       on_failed=lambda m: None, budget_s=budget, clock=clock,
                                       last_status=lambda: last["code"],
                                       on_server_error=repair if hook else None)

    return asyncio.run(go()), calls


def test_server_error_runs_repair_once_and_reports_healthy(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)

    async def migrate(run):
        run["is_healthy"] = True  # `_django_migrate_in_place` basarida bunu yazar
        return True

    out, calls = _watch({"status": "running", "logs": []}, [500], migrate)
    assert out == "healthy" and calls["hook"] == 1


def test_failed_repair_is_not_repeated_and_run_times_out_as_before(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)

    async def nothing(run):
        return False

    out, calls = _watch({"status": "running", "logs": []}, [500], nothing, budget=60.0)
    assert out == "timeout" and calls["hook"] == 1


def test_without_hook_or_with_healthy_page_behaviour_is_unchanged(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, calls = _watch({"status": "running", "logs": []}, [500], None, budget=60.0)
    assert out == "timeout" and calls["hook"] == 0

    async def boom(run):
        raise AssertionError("saglikli sayfada onarim cagrilmaz")  # basarili Django bicimi (brightbean, reminiscence)

    out, calls = _watch({"status": "running", "logs": []}, [200], boom)
    assert out == "healthy" and calls["hook"] == 0


def test_signature_needs_runner_sidecar_unapplied_and_missing_table():
    run = {}
    cmd = django_migrate_retry.plan(run, PG_LOG, "python manage.py runserver 0.0.0.0:8308")
    assert cmd == "python manage.py migrate --noinput"
    assert django_migrate_retry.plan({}, PG_LOG[1:], "python manage.py runserver 0.0.0.0:8308") is None  # yan servis yok
    assert django_migrate_retry.plan({}, PG_LOG[:2], "python manage.py runserver 0.0.0.0:8308") is None  # tablo hatasi yok
    assert django_migrate_retry.plan({"django_migrate_retry": "x"}, PG_LOG, "python manage.py runserver 0.0.0.0:8308") is None
