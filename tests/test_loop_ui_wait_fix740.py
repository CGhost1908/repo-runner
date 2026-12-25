"""Fix #740: arka uc acildiktan sonra arayuz beklenirken deneme dongusu kosuyu kesmez.

Kanit (usetrmnl/kuroshiro d97ca43): `Nest application successfully started`, urun arayuzu 180 sn daha bekledi; dongu son
uzatma satirindan 120 sn sonra kesti ve kaydi basarisiz yazdi, urun birkac saniye sonra [SUCCESS] yazmisti.
"""
from backend.services.build_progress import EXTEND_MARKER
from backend.services.companion_frontend import UI_HEALTH_S, UI_WAIT_MARKER
from tools.trials.loop import PROGRESS_WINDOW_S, wait_for_run

DOCKER = "$ docker run --rm --name rr_kuroshiro_8308 -p 8308:8308 node:26 sh -c y"


class Fake:
    def __init__(self, events, healthy_at):
        self.t, self.events, self.healthy_at = 0.0, events, healthy_at

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def status(self):
        return {"status": "running", "is_healthy": self.t >= self.healthy_at,
                "logs": [line for at, line in self.events if at <= self.t]}


def _run(fake):
    return wait_for_run(fake.status, fake.clock, fake.sleep, poll=3)


def _slow_build():
    return [(0, DOCKER)] + [(t, f"{EXTEND_MARKER}: {t} sn geçti") for t in range(900, 1564, 60)]


def test_ui_wait_after_a_slow_build_is_not_cut():
    st, _, timed_out, _ = _run(Fake(_slow_build() + [(1630, f"{UI_WAIT_MARKER} (en çok 180 sn).")], healthy_at=1810))
    assert not timed_out and st["is_healthy"]


def test_ui_that_never_reports_is_still_cut():
    fake = Fake(_slow_build() + [(1630, f"{UI_WAIT_MARKER} (en çok 180 sn).")], healthy_at=10**9)
    _, _, timed_out, _ = _run(fake)
    assert timed_out and fake.t <= 1630 + UI_HEALTH_S + PROGRESS_WINDOW_S + 6


def test_multi_service_container_line_opens_the_container_budget_fix741():
    """Breeze/temphire.angular dd2d515: arayuz konteyneri sessizce kurulum yaparken 802,7 sn'de kesildi (`silent`)."""
    line = "--> Step 4 [FRONTEND :5173]: Launching $ docker run --rm --name rr_x_5173 -p 5173:5173 node:26 sh -c y"
    _, _, timed_out, _ = _run(Fake([(0, "x"), (200, line)], healthy_at=1000))
    assert not timed_out


def test_long_install_is_followed_by_the_launch_fix742():
    """Monamoxie/metton-app dd2d515: kurulum 900. saniyeyi asti, durum `running` olur olmaz kosu 901,0 sn'de kesildi."""
    class Installing(Fake):
        def status(self):
            return {**super().status(), "status": "installing" if self.t < 950 else "running"}

    events = [(t, f"paket {t}") for t in range(0, 950, 20)] + [(1000, "--> Step 4: Launching application (Port: 8308)...")]
    _, statuses, timed_out, _ = _run(Installing(events, healthy_at=1100))
    assert statuses == ["installing", "running"] and not timed_out
