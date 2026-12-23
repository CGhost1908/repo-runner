"""Fix #211: deneme dongusunun sure siniri gunluk ilerlemesine baglanir (sahte saat/gunluk)."""
from backend.api import routes
from tools.trials import loop
from tools.trials.loop import PROGRESS_WINDOW_S, RUN_HARD_CAP_S, RUN_TIMEOUT_S, timeout_step, wait_for_run


class Fake:
    """Sahte saat + durum kaynagi. growth(t) -> o ana kadar gunluk satir sayisi."""

    def __init__(self, growth, final=None):
        self.t = 0.0
        self.growth = growth
        self.final = final  # (zaman, durum) cifti

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def status(self):
        st = {"status": "running", "logs": ["x"] * self.growth(self.t)}
        if self.final and self.t >= self.final[0]:
            st.update(self.final[1])
        return st


def run(fake):
    return wait_for_run(fake.status, fake.clock, fake.sleep, poll=3)


def test_cap_derives_from_product_constant():
    assert RUN_HARD_CAP_S <= routes.CONTAINER_HEALTH_TIMEOUT_S
    assert routes._health_timeout("rust_docker") == routes.CONTAINER_HEALTH_TIMEOUT_S
    assert RUN_TIMEOUT_S == 720 and PROGRESS_WINDOW_S == 60
    assert loop.CONTAINER_HEALTH_TIMEOUT_S == routes.CONTAINER_HEALTH_TIMEOUT_S


def test_progress_extends_past_base():
    f = Fake(lambda t: int(t // 3), final=(760, {"is_healthy": True}))
    st, statuses, timed_out, reason = run(f)
    assert not timed_out and reason is None and st["is_healthy"]
    assert f.t > RUN_TIMEOUT_S


def test_silent_at_base_cut_is_base():
    f = Fake(lambda t: 5 if t > 10 else 0)
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "base"
    assert RUN_TIMEOUT_S <= f.t < RUN_TIMEOUT_S + 10


def test_silent_after_extension_is_silent():
    # 750 sn'ye kadar buyur, sonra susar
    f = Fake(lambda t: int(min(t, 750) // 3))
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "silent"
    assert RUN_TIMEOUT_S < f.t < RUN_HARD_CAP_S


def test_continuous_progress_cut_at_cap():
    f = Fake(lambda t: int(t // 3))
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "cap"
    assert RUN_HARD_CAP_S <= f.t < RUN_HARD_CAP_S + 3


def test_healthy_and_failed_exit_early_without_reason():
    for final in ({"is_healthy": True}, {"status": "failed"}):
        f = Fake(lambda t: 1, final=(30, final))
        _, _, timed_out, reason = run(f)
        assert not timed_out and reason is None and f.t < 60


def test_status_errors_are_skipped():
    calls = iter([None, None, {"status": "running", "is_healthy": True, "logs": []}])
    f = Fake(lambda t: 0)
    _, _, timed_out, _ = wait_for_run(lambda: next(calls), f.clock, f.sleep, poll=3)
    assert not timed_out


def test_timeout_step_pure():
    assert timeout_step(100, 720, 0, False) == ("wait", 720, None)
    assert timeout_step(720, 720, 700, False) == ("extend", 780, None)
    assert timeout_step(895, 895, 890, True)[0] == "extend" and timeout_step(895, 895, 890, True)[1] == 900
    assert timeout_step(720, 720, 0, False) == ("cut", 720, "base")
    assert timeout_step(900, 900, 899, True) == ("cut", 900, "cap")
