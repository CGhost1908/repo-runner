"""Fix #932: yan servis pod'una katilan uygulama (--network container:<pod>) loopback'te dinliyorsa pod ag alaninda
socat yonlendirmesi; once yedek ic port, sonra kesin konteyner portu gelince yonlendirme kesin porta yukseltilir. Agsiz."""
from pathlib import Path

from backend.services import loopback_forward as lf
from backend.services import sidecars


class _Join:
    def __init__(self):
        self.calls, self.removed = [], []

    def run(self, cmd):
        self.calls.append(cmd)
        return True

    def feed_all(self, fwd, *lines):
        for line in lines:
            fwd.feed(line)
        import time
        time.sleep(0.2)



def test_join_pod_remembers_app_ports_only():
    cmd = ["docker", "run", "--rm", "--name", "rr_app", "-p", "5100:5100", "img"]
    out = sidecars.join_pod(cmd, Path("/x/proj"), [{"name": "db", "aliases": []}])
    pod = sidecars.pod_name(Path("/x/proj"))
    assert "-p" not in out and ["--network", f"container:{pod}"] == out[2:4]
    assert sidecars.joined_app_ports(out) == (pod, [5100])  # yan servis portu (5432) yok
    assert sidecars.joined_app_ports(["docker", "run", "img"]) == ("", [])


def test_pod_forwarder_targets_pod_network_with_app_ports_only():
    j = _Join()
    fwd = lf.LoopbackForwarder("rr_app", [5100], lambda n: None, None, run=j.run, net="rr_pod_x")
    j.feed_all(fwd, "FLINTTRADE_HOST_READY listen=127.0.0.1:5100")
    assert len(j.calls) == 1
    cmd = j.calls[0]
    assert cmd[cmd.index("--network") + 1] == "container:rr_pod_x"
    assert cmd[cmd.index("--name") + 1] == "rr_pod_x_fwd5100"
    assert "TCP-LISTEN:5100" in cmd[-1] and "TCP:127.0.0.1:5100" in cmd[-1]
    assert "5432" not in cmd[-1]


def test_precise_port_upgrades_fallback_forward():
    j, rm = _Join(), []
    fwd = lf.LoopbackForwarder("rr_app", [5100], lambda n: None, None, run=j.run, net="rr_pod_x", remove=rm.append)
    j.feed_all(fwd, "API server started on http://127.0.0.1:41413")
    assert "TCP:127.0.0.1:41413" in j.calls[0][-1] and "TCP-LISTEN:5100" in j.calls[0][-1] and rm == []
    j.feed_all(fwd, "FLINTTRADE_HOST_READY listen=127.0.0.1:5100")
    assert rm == ["rr_pod_x_fwd5100"]  # eski yonlendirici once kapatildi
    assert len(j.calls) == 2 and "TCP:127.0.0.1:5100" in j.calls[1][-1]
    assert fwd._done == {5100: 5100}
    j.feed_all(fwd, "listening on 127.0.0.1:5100 again")  # kesin porttan sonra yeniden kurulmaz
    assert len(j.calls) == 2 and len(rm) == 1


def test_non_pod_and_wildcard_behaviour_unchanged():
    cmd = ["docker", "run", "--name", "rr_a", "-p", "8308:8308", "img"]
    assert sidecars.joined_app_ports(cmd) == ("", [])
    j = _Join()
    fwd = lf.LoopbackForwarder("rr_a", [8308], lambda n: None, None, run=j.run)
    j.feed_all(fwd, "Listening on 0.0.0.0:8308")
    assert j.calls == []  # 0.0.0.0 dinleyen uygulamada yonlendirme yok
    j.feed_all(fwd, "Listening on http://127.0.0.1:8308")
    assert len(j.calls) == 1 and j.calls[0][j.calls[0].index("--network") + 1] == "container:rr_a"
    assert j.calls[0][j.calls[0].index("--name") + 1] == "rr_a_fwd8308"
    j.feed_all(fwd, "Listening on http://127.0.0.1:8308")
    assert len(j.calls) == 1  # tek seferlik


def test_slow_first_start_never_outlives_the_precise_port_fix933():
    import time
    running, seen = {}, []

    def run(cmd):  # docker gibi: ad doluysa baslamaz; iki baslatma da once imaji indirir, ilk isteyen once biter
        name = cmd[cmd.index("--name") + 1]
        seen.append(cmd[-1])
        time.sleep(0.4 if len(seen) == 1 else 0.6)
        if name in running:
            return False
        running[name] = cmd[-1]
        return True

    fwd = lf.LoopbackForwarder("rr_app", [5100], lambda n: None, None, run=run, net="rr_pod_x",
                               remove=lambda name: running.pop(name, None))
    fwd.feed("API server started on http://127.0.0.1:41413")
    time.sleep(0.1)
    fwd.feed("FLINTTRADE_HOST_READY listen=127.0.0.1:5100")
    time.sleep(1.5)
    assert running["rr_pod_x_fwd5100"].endswith("TCP:127.0.0.1:5100")
