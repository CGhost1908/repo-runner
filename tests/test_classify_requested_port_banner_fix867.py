"""Fix #867: Docker olmayan kosuda uygulamanin istenen portu bildiren banner'i (Nuxt/Vite `Local: http://localhost:N/`)
'baska yerde dinliyor' kaniti degildir. besidka 40b11cf (kayit 1995): istenen :8308, `nuxt dev --port 8308` banner'i
`Local: http://localhost:8308/`, surec bellek sinirinda kesildi (cikis 127). Gercek gunluk satirlari, aga ve sureci gerekmez."""
from tools.trials.classify import classify_log

_LAUNCH = "--> Step 4: Launching application (Port: 8308)..."
_CMD = "$ pnpm --filter @besidka/nuxt-cookie-consent run dev:prepare && pnpm run dev --port 8308"
_AWAIT = "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8308"
_EXIT = "[ELIFECYCLE] Command failed with exit code 127."


def _banner(port: int) -> list[str]:
    return ["$ nuxt dev --dotenv .dev.vars --port 8308", "● Starting Nuxt...", "",
            f"  ➜ Local:    http://localhost:{port}/", "  ➜ Network:  use --host to expose"]


def test_banner_on_requested_port_is_not_elsewhere():
    lines = [_LAUNCH, _CMD, *_banner(8308), _AWAIT, "● Building server", _EXIT]
    assert classify_log(lines, "start") != "listens_elsewhere"


def test_banner_on_requested_port_without_await_line_uses_launch_line():
    lines = [_LAUNCH, *_banner(8308), _EXIT]
    assert classify_log(lines, "start") != "listens_elsewhere"


def test_banner_on_other_port_is_still_elsewhere():
    """Nuxt istenen portu bulamayip :3001'e dustuyse hala gercek 'baska yerde' kaniti."""
    lines = [_LAUNCH, *_banner(3001), _AWAIT, _EXIT]
    assert classify_log(lines, "start") == "listens_elsewhere"


def test_no_requested_port_line_keeps_old_behaviour():
    """Istenen port satiri yoksa (eski kayit bicimi) davranis birebir ayni: banner listens_elsewhere."""
    assert classify_log([*_banner(8308), _EXIT], "start") == "listens_elsewhere"


def test_docker_mapping_still_wins_over_launch_line():
    docker = "$ docker run --rm --name rr_x_8308 -p 8308:3000 -e PORT=3000 -v C:/ws/x:/app -w /app node:22 sh -c (npm start)"
    lines = [_LAUNCH, docker, "Server running at http://0.0.0.0:3000", _EXIT]
    assert classify_log(lines, "start") != "listens_elsewhere"
