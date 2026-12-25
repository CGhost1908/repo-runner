"""Madde 10bk Kural B: pretalx c0d6ac7 (4826.6 sn) kesin ust sinirin asildigi anlamina gelmez; bu dosya hesabi sabitler.

Kosu: kurulum (~40 sn) -> konteyner 1 (~2050 sn, HTTP 500) -> urunun #609 migrate yeniden denemesi, konteyner 2
(~2740 sn, urun BUILD_CAP_S=2700'de keser). Saat yeniden deneme ya da durum gecisinde SIFIRLANMAZ (t0 tek); yalniz
sinir, her `$ docker run` satirindan itibaren urunun kendi butcesiyle (Fix #280) yeniden turetilir. Toplam tavan:
kurulum + 2 x (BUILD_CAP_S + PROGRESS_WINDOW_S). Sahte saat, ag yok; sinir degerleri degismedi.
"""
from backend.services.build_progress import BUILD_CAP_S, EXTEND_MARKER
from tools.trials.loop import PROGRESS_WINDOW_S, RUN_HARD_CAP_S, RUN_TIMEOUT_S, wait_for_run

DOCKER = "$ docker run --rm --name rr_x -p 8308:8308 python:3 sh -c y"
LAUNCH = "--> Step 4: Launching application (Port: 8308)..."


class Fake:
    def __init__(self, events, switch=None):
        self.t, self.events, self.switch = 0.0, events, switch or (lambda t: "running")

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s

    def status(self):
        return {"status": self.switch(self.t), "logs": [l for (ts, l) in self.events if ts <= self.t]}


def build_markers(start, until):
    return [(t, f"{EXTEND_MARKER}: {t - start} sn geçti") for t in range(start + 900, until, 60)]


def run(f):
    return wait_for_run(f.status, f.clock, f.sleep, poll=3)


def test_pretalx_two_container_windows_stay_under_total_ceiling():
    c1, c2 = 40, 2090
    ev = ([(0, "x"), (c1, LAUNCH), (c1 + 1, DOCKER)] + build_markers(c1, c1 + 2000)
          + [(c2, LAUNCH), (c2 + 1, DOCKER)] + build_markers(c2, c2 + int(BUILD_CAP_S)))
    f = Fake(ev, switch=lambda t: "installing" if t < c1 else "running")
    _, statuses, timed_out, reason = run(f)
    ceiling = c1 + 2 * (BUILD_CAP_S + PROGRESS_WINDOW_S)
    assert statuses == ["installing", "running"]
    assert timed_out and reason in ("silent", "cap")
    assert c2 + BUILD_CAP_S - 10 <= f.t <= ceiling  # gercek kosu 4826.6 sn bu pencerede
    assert f.t < c2 + BUILD_CAP_S + 2 * PROGRESS_WINDOW_S + 10  # ikinci pencere 2700+pay ile biter, sonsuz uzamaz


def test_status_change_does_not_reset_clock():
    # sessiz kosu: durum installing -> running -> installing gecisleri t0'i sifirlamaz, taban 720'de kesilir
    f = Fake([(0, "x")], switch=lambda t: ["installing", "running"][int(t // 100) % 2])
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "base" and RUN_TIMEOUT_S <= f.t < RUN_TIMEOUT_S + 10


def test_signalless_short_run_decisions_unchanged():
    assert RUN_HARD_CAP_S == max(float(RUN_TIMEOUT_S), 900.0)
    f = Fake([(0, "x")], switch=lambda t: "running")
    _, _, timed_out, reason = run(f)
    assert timed_out and reason == "base" and f.t < RUN_TIMEOUT_S + 10
