"""Fix #280: konteyner (yeniden deneme) baslayinca dongu siniri urunun saglik butcesinden hesaplanir (sahte saat/akis)."""
from backend.api import routes
from tools.trials import loop
from tools.trials.loop import PROGRESS_WINDOW_S, RUN_TIMEOUT_S, wait_for_run

BUDGET = routes.CONTAINER_HEALTH_TIMEOUT_S


class Fake:
    """Sahte saat + akis. events: (zaman, satir) -> o andan sonra gunluge eklenir; final: (zaman, durum)."""

    def __init__(self, events, final=None):
        self.t, self.events, self.final = 0.0, events, final

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def status(self):
        st = {"status": "running", "logs": [l for (ts, l) in self.events if ts <= self.t]}
        if self.final and self.t >= self.final[0]:
            st.update(self.final[1])
        return st


def run(f):
    return wait_for_run(f.status, f.clock, f.sleep, poll=3)


def test_marker_and_budget_derive_from_product():
    assert loop.CONTAINER_HEALTH_TIMEOUT_S == BUDGET
    assert loop.CONTAINER_START_MARKER.match("$ docker run")


def noisy(until, step=3):
    return [(t, "x") for t in range(0, until, step)]


def test_quiet_container_install_not_cut_at_base_after_retry():
    # kroma/openwaka: log 400 sn'de konteyner baslatir, sonra susar; eskiden 720'de 'base' ile kesilirdi
    ev = noisy(400) + [(400, "$ docker run --rm node:24 sh -c x")]
    f = Fake(ev, final=(1000, {"is_healthy": True}))
    st, _, timed_out, reason = run(f)
    assert not timed_out and reason is None and st["is_healthy"]


def test_cut_at_cap_measured_from_container_start():
    ev = noisy(400) + [(400, "$ docker run --rm node:24 sh -c x")]
    f = Fake(ev)
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "cap"
    assert 400 + BUDGET <= f.t <= 400 + BUDGET + PROGRESS_WINDOW_S + 6


def test_no_container_silent_log_still_cut_at_base():
    f = Fake(noisy(400))
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "base" and RUN_TIMEOUT_S <= f.t < RUN_TIMEOUT_S + 6


def test_no_container_progress_cap_unchanged():
    f = Fake(noisy(5000))
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "cap" and f.t <= loop.RUN_HARD_CAP_S + 6
