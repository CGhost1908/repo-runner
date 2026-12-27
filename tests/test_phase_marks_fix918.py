"""Fix #918: `[PHASE]` isaretleri (ag yok): sira, monotonluk, #211 uzatmasi ve siniflandirmanin degismemesi."""
import asyncio

from backend.api import routes
from backend.services.phase_marks import PHASE_RE, PhaseClock, is_phase_line, merge
from tools.trials.classify import classify_log
from tools.trials.loop import RUN_TIMEOUT_S, wait_for_run


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def fake_flow():
    """Sahte akis: kosu sozlugu + saat; gercek asama adlariyla bir kosu."""
    run, clk = {"logs": []}, Clock()
    ph = PhaseClock(run, "r1", clock=clk, echo=False)
    for name, dur in [("clone", 5), ("analyze", 2), ("install", 30), ("sidecar", 4), ("prepare", 3), ("launch", 1), ("health", 60)]:
        run["logs"].append(f"--> {name}")
        ph.start(name)
        clk.t += dur
        ph.end(name)
    return run


def test_start_end_pairs_in_order():
    run = fake_flow()
    seq = [(m.group(1), m.group(2)) for _, l in run["phase_marks"] if (m := PHASE_RE.match(l))]
    names = ["clone", "analyze", "install", "sidecar", "prepare", "launch", "health"]
    assert seq == [(n, k) for n in names for k in ("start", "end")]


def test_t_is_monotonic_and_relative_to_first_mark():
    run = fake_flow()
    ts = [float(PHASE_RE.match(l).group(3)) for _, l in run["phase_marks"]]
    assert ts == sorted(ts) and ts[0] == 0.0 and ts[-1] == 105.0


def test_marks_not_in_logs_and_merge_places_them():
    run = fake_flow()
    assert not any(is_phase_line(x) for x in run["logs"])
    merged = merge(run["logs"], run["phase_marks"])
    assert [x for x in merged if not is_phase_line(x)] == run["logs"]
    assert merged.index("--> clone") < merged.index("[PHASE] clone start t=+0.0") < merged.index("--> analyze")


def test_close_all_closes_only_own_open_phases():
    run, clk = {"logs": []}, Clock()
    ph = PhaseClock(run, "r1", clock=clk, echo=False)
    ph.start("install")
    clk.t += 2
    ph.close_all()
    assert run["phase_marks"][-1][1] == "[PHASE] install end t=+2.0"


def test_nested_retry_keeps_one_clock():
    run, clk = {"logs": []}, Clock()
    outer = PhaseClock(run, "r1", clock=clk, echo=False)
    outer.start("health")
    clk.t += 5
    inner = PhaseClock(run, "r1", clock=clk, echo=False)  # yeniden deneme ayni run_id ile ic ice
    inner.start("install")
    clk.t += 5
    inner.close_all()
    outer.close_all()
    ts = [float(PHASE_RE.match(l).group(3)) for _, l in run["phase_marks"]]
    assert ts == [0.0, 5.0, 10.0, 10.0]


def test_in_phase_wraps_result_and_exceptions():
    run = {"logs": []}
    ph = PhaseClock(run, "r1", echo=False)

    async def ok():
        return 7

    async def boom():
        raise ValueError("x")

    assert asyncio.run(routes._in_phase(ph, "retry", ok())) == 7
    try:
        asyncio.run(routes._in_phase(ph, "retry", boom()))
    except ValueError:
        pass
    kinds = [PHASE_RE.match(l).group(2) for _, l in run["phase_marks"]]
    assert kinds == ["start", "end", "start", "end"]


def test_install_phase_name():
    assert routes._install_phase("docker build -t x .") == "image_build"
    assert routes._install_phase("npm ci") == "install"
    assert routes._install_phase(None) == "install"


# ---- #211 uzatmasi: [PHASE] satiri ilerleme sayilmaz ----

def test_phase_lines_do_not_extend_fix211():
    """Gunluk yalniz [PHASE] satirlariyla buyurse sure uzamaz (taban sinirda kesilir); gercek satir buyurse uzar."""
    class F:
        t = 0.0
        def clock(self): return self.t
        def sleep(self, s): self.t += s
        def status(self, kind):
            n = int(self.t // 3)
            return {"status": "running", "logs": [kind] * n}

    f = F()
    st, _, timed_out, reason = wait_for_run(lambda: f.status("[PHASE] health start t=+1.0"), f.clock, f.sleep, poll=3)
    assert timed_out and reason == "base" and f.t <= RUN_TIMEOUT_S + 3
    g = F()
    _, _, timed_out2, _ = wait_for_run(lambda: g.status("gercek satir"), g.clock, g.sleep, poll=3, cap=RUN_TIMEOUT_S + 120)
    assert g.t > RUN_TIMEOUT_S + 3


def test_classify_unchanged_and_saved_log_not_used_for_it():
    """Siniflandirma ham gunluge bakar: isaretler gunluge girmez, yalniz dosya icin birlestirilir (loop.py:_save_log)."""
    log = ["--> Step 4: Launching", "GET / HTTP/1.1 500 Internal Server Error"]
    marks = [[1, "[PHASE] health start t=+1.0"], [2, "[PHASE] health end t=+2.0"]]
    assert classify_log(log, "start") == classify_log([x for x in merge(log, marks) if not is_phase_line(x)], "start")
