"""Uzun ama ilerleyen kurulum kesilmez ve uygulamanin acilma suresinden yemez."""
from tools.trials.loop import wait_for_run

LAUNCH = "--> Step 4: Launching application (Port: 8301)..."


def _run(script, **kw):
    """script(t) -> durum; sahte saat poll kadar ilerler."""
    now = [0.0]
    out = wait_for_run(lambda: script(now[0]), clock=lambda: now[0],
                       sleep=lambda s: now.__setitem__(0, now[0] + s), base=720, poll=3, window=60, cap=900, **kw)
    return out, now[0]


def _installing(t, step=30):
    return {"status": "installing", "logs": ["[WAIT] kurulum"] * (1 + int(t // step))}


def test_progressing_install_survives_the_run_cap_and_app_gets_its_launch_budget():
    def script(t):
        if t < 1000:
            return _installing(t)
        logs = _installing(1000)["logs"] + [LAUNCH]
        return {"status": "running", "logs": logs, "is_healthy": t >= 1300}

    (st, _, timed_out, reason), end = _run(script)
    assert st["is_healthy"] and not timed_out and reason is None and 1300 <= end < 1310


def test_install_is_still_cut_at_its_own_cap():
    (_, _, timed_out, reason), end = _run(_installing)
    assert timed_out and reason == "cap" and 1800 <= end < 1870


def test_silent_install_is_cut_at_the_base_limit():
    (_, _, timed_out, reason), end = _run(lambda t: {"status": "installing", "logs": ["pip"]})
    assert timed_out and reason == "base" and end < 730


def test_app_that_never_answers_is_cut_after_the_launch_budget():
    def script(t):
        if t < 1000:
            return _installing(t)
        return {"status": "running", "logs": _installing(1000)["logs"] + [LAUNCH]}

    (_, _, timed_out, _), end = _run(script)
    assert timed_out and 1600 <= end < 1670


def test_short_install_keeps_the_old_base_limit():
    def script(t):
        if t < 30:
            return _installing(t)
        return {"status": "running", "logs": ["[WAIT] kurulum", "x", LAUNCH]}

    (_, _, timed_out, reason), end = _run(script)
    assert timed_out and reason == "base" and end < 730


def test_multi_service_launch_line_also_opens_the_launch_budget():
    """TruePPM/trueppm 3d901e0: iki kurulum 761 sn surdu, arka uc yeni baslamisken 903 sn'de kesildi."""
    def script(t):
        if t < 850:
            return _installing(t)
        logs = _installing(850)["logs"] + ["--> Step 4 [BACKEND :8308]: Launching $ python.exe manage.py runserver 0.0.0.0:8308"]
        return {"status": "running", "logs": logs, "is_healthy": t >= 1200}

    (st, _, timed_out, _), end = _run(script)
    assert st["is_healthy"] and not timed_out and 1200 <= end < 1210
