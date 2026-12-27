"""Fix #792: PHP kapsayicisinin hazirligi surerken kosu kesilmez (liberusoftware/project-real-estate 658a627). Docker calismaz."""
import pytest

from backend.services import build_progress as bp, container_install as ci
from tools.trials import loop

HEAD = "UID   PID   PPID   C   STIME   TTY   TIME   CMD\n"
SHELL = "sh -c (apt-get update) && composer install && php artisan migrate --force && php artisan serve --port=8301"


def _top(*commands):
    rows = [(1, 0, SHELL), *((10 + i, 1 if i == 0 else 9 + i, c) for i, c in enumerate(commands))]
    return HEAD + "".join(f"root  {pid}  {ppid}  0  07:36  ?  00:00:01  {cmd}\n" for pid, ppid, cmd in rows)


@pytest.mark.parametrize("commands, expected", [
    (("php artisan migrate --force",), True),
    (("php artisan config:clear",), True),
    (("php artisan package:discover --ansi",), True),
    (("/bin/sh /usr/local/bin/install-php-extensions bcmath intl", "make -j4", "cc -I. -c x.c"), True),
    (("apt-get install -y git unzip", "/usr/bin/dpkg --unpack x.deb"), True),
    (("php artisan serve --host=0.0.0.0 --port=8301", "/usr/local/bin/php -S 0.0.0.0:8301 server.php"), False),
    (("php artisan octane:start",), False),
    (("php artisan queue:work",), False),
    (("php artisan bot:run",), False),
], ids=["migrate", "config", "discover", "eklenti", "apt", "serve", "octane", "queue", "bilinmeyen"])
def test_one_off_preparation_is_told_from_the_server(commands, expected):
    assert ci.installing(_top(*commands)) is expected


def test_seed_in_the_background_of_a_running_server_does_not_extend():
    """#744: tohum arka planda, sunucu ayakta."""
    top = _top("php artisan serve --port=8301") + "root  30  1  0  07:36  ?  00:00:01  php artisan db:seed --force\n"
    assert ci.installing(top) is False


@pytest.mark.parametrize("line", [
    "  - Installing liberusoftware/activity-comments (1.5.1): Extracting archive",
    "  - Downloading voku/portable-ascii (2.1.1)", " 324/461 [===================>--------]  70%", "Generating optimized autoload files",
    "/bin/bash /usr/src/php/ext/intl/libtool --tag=CXX --mode=compile g++ -I. -c x.cpp",
])
def test_composer_and_extension_lines_are_build_traces(line):
    clock = [0.0]
    progress = bp.BuildProgress(lambda: ["--> Performing port health check...", line], 8301, lambda: clock[0])
    assert progress.active()


@pytest.mark.parametrize("line", ["   INFO  Server running on [http://0.0.0.0:8301].", "  - Installing", "GET /a/libtool 200"])
def test_other_lines_are_not(line):
    assert not bp.BuildProgress(lambda: [line], 8301, lambda: 0.0).active()


DOCKER = "$ docker run --rm --name rr_x_8301 -p 8301:8301 php:8.5-cli sh -c composer install"
HEALTH = "--> Performing port health check..."


def _loop(lines, ends_at):
    now, logs = [0.0], []

    def status():
        for at in [t for t in lines if t <= now[0]]:
            logs.append(lines.pop(at))
        return {"status": "running", "logs": list(logs), "is_healthy": now[0] >= ends_at}

    st, _s, timed_out, _r = loop.wait_for_run(status, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    return bool(st.get("is_healthy")) and not timed_out, now[0]


def test_loop_counts_the_container_budget_from_the_health_check():
    """Yan servisler 80 sn surdu: urunun 900 sn'lik beklemesi dolmadan (ve uzatma satiri yazilamadan) dongu kesmisti."""
    extended = bp.EXTEND_MARKER + ": 900 sn geçti"
    assert _loop({70.0: DOCKER, 150.0: HEALTH, 1052.0: extended}, 1100)[0]
    healthy, at = _loop({70.0: DOCKER, 150.0: HEALTH}, 9999)
    assert not healthy and at <= 150 + loop.CONTAINER_HEALTH_TIMEOUT_S + loop.PROGRESS_WINDOW_S + 3 * loop.POLL_S


def test_health_line_of_a_native_run_changes_nothing():
    at = _loop({70.0: "$ php artisan serve"}, 9999)[1]
    assert _loop({70.0: "$ php artisan serve", 150.0: HEALTH}, 9999)[1] == at


def test_loop_marker_is_the_line_the_product_writes():
    from pathlib import Path
    from backend.api import routes
    assert f'log("{HEALTH}")' in Path(routes.__file__).read_text(encoding="utf-8") and loop.HEALTH_START_MARKER in HEALTH
