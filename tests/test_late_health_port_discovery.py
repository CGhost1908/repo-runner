"""Fix #338: gec izleyici, istenen port yanit vermedikce surec agacinin baska portunu da benimser.

Neden: uygulama istenen portu yok sayip kendi varsayilanini acar (argparse --server-port 7860) ama ilk port aramasi
o anda portu goremez (yavas arac indirmesi); sonra devreye giren izleyici yalniz istenen porta bakiyordu."""
import asyncio

from backend.services import late_health


class Proc:
    def __init__(self, code=None):
        self.code = code

    def poll(self):
        return self.code


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def _run(healthy_ports, found, discover=True, budget=300.0, proc=None, requested=8308):
    clock, seen = Clock(), {"ok": 0, "log": [], "fail": [], "checked": [], "discovered": 0}

    async def check(port, timeout_seconds, run_id):
        seen["checked"].append(port)
        clock.t += timeout_seconds
        return port in healthy_ports

    async def disc():
        seen["discovered"] += 1
        return found

    async def go():
        return await late_health.watch(
            {"status": "running", "logs": []}, "r1", proc or Proc(), requested, check, seen["log"].append,
            on_healthy=lambda: seen.__setitem__("ok", seen["ok"] + 1), on_failed=seen["fail"].append,
            budget_s=budget, clock=clock, discover=disc if discover else None)

    return asyncio.run(go()), seen


def test_adopts_other_healthy_port_of_own_process_tree(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({7860}, [7860])
    assert out == "healthy" and seen["ok"] == 1
    assert any("[PORT]" in m and ":8308" in m and ":7860" in m for m in seen["log"])


def test_unhealthy_other_port_is_not_adopted(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run(set(), [7860], budget=60)
    assert out == "timeout" and seen["ok"] == 0


def test_requested_port_alone_in_discovery_is_ignored(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run(set(), [8308], budget=60)
    assert out == "timeout" and seen["checked"].count(8308) == len(seen["checked"])


def test_without_discover_behaviour_is_unchanged(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({7860}, [7860], discover=False, budget=60)
    assert out == "timeout" and 7860 not in seen["checked"] and seen["discovered"] == 0


def test_requested_port_healthy_never_discovers(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({8308}, [7860])
    assert out == "healthy" and seen["discovered"] == 0 and not seen["log"]


def test_discovery_is_rate_limited(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run(set(), [], budget=100)
    assert out == "timeout" and seen["discovered"] <= 100 / late_health.DISCOVER_EVERY_S


def test_exited_process_is_not_adopted(monkeypatch):
    monkeypatch.setattr(late_health, "POLL_S", 0)
    out, seen = _run({7860}, [7860], proc=Proc(2))
    assert out == "exited" and seen["ok"] == 0 and seen["discovered"] == 0
