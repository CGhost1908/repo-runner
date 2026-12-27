"""Fix #233: konteynerde yalniz loopback dinleyen uygulama (dinotty, agentum) icin ayni agda socat yonlendirmesi;
ana makine portu yalniz 127.0.0.1'e yayimlanir; baska komutlar birebir ayni kalir."""
import time

from backend.services import loopback_forward as lf
from backend.services import process_runner as pr

# gercek run log'lari (results.jsonl log_tail); dinotty/aiwatchdogs satirlarinda ANSI renk kodlari var
DINOTTY = "\x1b[2m2026-12-22T04:08:13.412790Z\x1b[0m \x1b[32m INFO\x1b[0m \x1b[2mdinotty_server\x1b[0m\x1b[2m:\x1b[0m Listening on http://127.0.0.1:8308 (local access, no token required)"
AGENTUM = "\x1b[2m2026-12-22T04:09:10.771474Z\x1b[0m \x1b[32m INFO\x1b[0m Agentum listening on 127.0.0.1:7100"
AIWD = "\x1b[32m INFO\x1b[0m \x1b[2maiwatchdogs_hub\x1b[0m\x1b[2m:\x1b[0m AI Watchdogs India Hub listening \x1b[3maddr\x1b[0m\x1b[2m=\x1b[0m127.0.0.1:8000 \x1b[3mbackend\x1b[0m"


def test_real_log_lines_yield_loopback_ports():
    assert lf.loopback_ports_from_log_line(DINOTTY) == {8308}
    assert lf.loopback_ports_from_log_line(AGENTUM) == {7100}
    assert lf.loopback_ports_from_log_line(AIWD) == {8000}


def test_non_loopback_or_unrelated_lines_are_ignored():
    for line in ("Server running on [http://0.0.0.0:8315].", "  Local:   http://localhost:5173/", "Listening on 0.0.0.0:3000",
                 "GET http://127.0.0.1:8000/health 200", "listening on port 8080"):
        assert lf.loopback_ports_from_log_line(line) == set(), line


def test_publish_becomes_loopback_only_and_other_tokens_unchanged():
    cmd = ["docker", "run", "--rm", "--name", "rr_x_8308", "-p", "8308:8308", "-e", "PORT=8308", "img", "sh", "-c", "echo -p 1:2"]
    out = lf.loopback_publish(cmd)
    assert out[out.index("-p") + 1] == "127.0.0.1:8308:8308"
    assert [t for i, t in enumerate(out) if t != cmd[i]] == ["127.0.0.1:8308:8308"]
    assert lf.loopback_publish(["docker", "run", "-p", "127.0.0.1:1:2", "i"]) == ["docker", "run", "-p", "127.0.0.1:1:2", "i"]
    assert lf.loopback_publish(["npm", "run", "dev", "-p", "3000:3000"]) == ["npm", "run", "dev", "-p", "3000:3000"]
    assert lf.container_ports(cmd) == [8308]


def test_forward_command_joins_app_network_and_targets_loopback():
    cmd = lf.forward_command("rr_agentum_8315", 1024, 7100)
    assert cmd[:2] == ["docker", "run"] and "container:rr_agentum_8315" in cmd
    assert "TCP-LISTEN:1024,bind=$IP,fork,reuseaddr TCP:127.0.0.1:7100" in cmd[-1]
    assert not any(t.startswith("-p") for t in cmd)  # yayim yalniz uygulama konteynerinde (127.0.0.1)


def _wait(cond, t=2.0):
    end = time.time() + t
    while time.time() < end and not cond():
        time.sleep(0.01)
    return cond()


def test_forwarder_starts_once_per_container_port_and_tracks_container():
    ran, tracked, logs = [], [], []
    fwd = lf.LoopbackForwarder("rr_dinotty_8308", [8308], tracked.append, logs.append, run=lambda c: ran.append(c) or True)
    fwd.feed("starting up")
    fwd.feed(DINOTTY)
    fwd.feed(DINOTTY)
    assert _wait(lambda: tracked)
    assert len(ran) == 1 and tracked == ["rr_dinotty_8308_fwd8308"]
    assert "TCP:127.0.0.1:8308" in ran[0][-1]


def test_different_loopback_port_is_forwarded_to_published_port():
    ran, tracked = [], []
    fwd = lf.LoopbackForwarder("rr_agentum_8315", [1024], tracked.append, None, run=lambda c: ran.append(c) or True)
    fwd.feed(AGENTUM)
    assert _wait(lambda: tracked)
    assert "TCP-LISTEN:1024" in ran[0][-1] and "TCP:127.0.0.1:7100" in ran[0][-1]


def test_failed_forwarder_is_not_tracked():
    tracked, logs = [], []
    fwd = lf.LoopbackForwarder("rr_a_1", [8000], tracked.append, logs.append, run=lambda c: False)
    fwd.feed(AIWD)
    assert _wait(lambda: logs)
    assert tracked == []


def test_start_publishes_on_loopback_and_native_commands_are_untouched(tmp_path, monkeypatch):
    seen = []

    class _P:
        stdout = None
        def poll(self): return None

    monkeypatch.setattr(pr.subprocess, "Popen", lambda cmd, **kw: seen.append(cmd) or _P())
    monkeypatch.setattr(pr.subprocess, "run", lambda *a, **k: None)
    runner = pr.ProcessRunner()
    runner.start("d1", ["docker", "run", "--rm", "--name", "rr_t_8301", "-p", "8301:8301", "img", "sh", "-c", "x"], tmp_path)
    assert seen[-1][seen[-1].index("-p") + 1] == "127.0.0.1:8301:8301"
    runner.start("n1", ["python", "app.py", "-p", "8301:8301"], tmp_path)
    assert seen[-1][-3:] == ["app.py", "-p", "8301:8301"]
