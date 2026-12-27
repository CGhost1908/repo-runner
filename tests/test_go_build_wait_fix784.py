"""Fix #784: kapsayicida sessiz suren Go indirme/derlemesi beklemeyi uzatir (euanwm/OpenWeightlifting 658a627). Docker calismaz."""
import pytest

from backend.services import build_progress, container_install as ci, late_health
from tools.trials import loop

SHELL = "sh -c go mod download && go run ."
HEAD = "UID   PID   PPID   C   STIME   TTY   TIME   CMD\n"
TOOL = "/usr/local/go/pkg/tool/linux_amd64/"


def _top(*rows):
    return HEAD + "".join(f"root  {pid}  {ppid}  0  07:36  ?  00:00:01  {cmd}\n" for pid, ppid, cmd in rows)


@pytest.mark.parametrize("rows, expected", [
    ([(20, 10, "go mod download")], True),
    ([(20, 10, "go run ."), (30, 20, f"{TOOL}compile -o /tmp/go-build123/b045/_pkg_.a -trimpath x")], True),
    ([(20, 10, "/usr/local/go/bin/go build -o /tmp/app ./cmd/server"), (30, 20, f"{TOOL}link -o /tmp/go-build1/b001/exe/a.out")], True),
    ([(20, 10, "go run ."), (30, 20, "/tmp/go-build2345/b001/exe/backend")], False),   # derleme bitti, uygulama kosuyor
    ([(20, 10, "go run ./cmd/api --port 8080"), (30, 20, "/tmp/go-build2345/b001/exe/api --port 8080")], False),
    ([(20, 10, "/tmp/app")], False),
    ([(20, 10, "go tool pprof x")], False),
], ids=["indirme", "derleme", "baglama", "uygulama", "bagimsiz-degisken", "ikili", "baska-komut"])
def test_go_build_is_told_from_the_running_app(rows, expected):
    assert ci.installing(_top((10, 1, SHELL), *rows)) is expected


def _loop(lines, ends_at):
    """Gercek dongu bekleyisi, sahte saatle: {saniye: satir}; (saglikli mi, kesilme ani)."""
    now, logs = [0.0], []

    def status():
        for at in [t for t in lines if t <= now[0]]:
            logs.append(lines.pop(at))
        return {"status": "running", "logs": list(logs), "is_healthy": now[0] >= ends_at}

    st, _s, timed_out, _r = loop.wait_for_run(status, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    return bool(st.get("is_healthy")) and not timed_out, now[0]


LAUNCH = "--> Step 4 [BACKEND :8080]: Launching $ docker run --rm --name rr_backend_8080 golang:1.26 sh -c go mod download && go run ."


def test_loop_waits_as_long_as_the_product_announced():
    """Gercek zamanlar: baslatma 230. sn, urunun `286 sn daha` satiri 1144. sn; dongu 1205. sn'de kesmisti."""
    late = late_health.late_wait_line("backend", 8080, 286.4)  # urunun yazdigi satir (routes._service_late_watch)
    assert _loop({230.0: LAUNCH, 1144.0: late}, 1400)[0]
    healthy, at = _loop({230.0: LAUNCH, 1144.0: late}, 9999)
    assert not healthy and at <= 1144 + 286 + loop.PROGRESS_WINDOW_S + 3 * loop.POLL_S


def test_upper_limit_is_unchanged():
    assert build_progress.BUILD_CAP_S == 2700
