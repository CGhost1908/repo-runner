"""Derleme surerken saglik suresi uzar; ilerleme kaniti yoksa eski sinir gecerlidir (sahte saat, gercek bekleme yok)."""
import pytest

from backend.services import build_progress as bp
from tests.test_loop_retry_budget_fix280 import BUDGET, Fake, noisy, run


class World:
    """Sahte saat: check(sure) saati ilerletir; events (zaman, satir), healthy_at aninda port acilir."""

    def __init__(self, events, healthy_at=None):
        self.t, self.events, self.healthy_at, self.log = 0.0, events, healthy_at, []

    def logs(self):
        return [line for ts, line in self.events if ts <= self.t]

    async def wait(self, alive=lambda: True, port=8308):
        progress = bp.BuildProgress(self.logs, port, lambda: self.t)

        async def check(seconds):
            end = self.t + seconds
            while self.t < end:
                self.t += 3
                progress.observe()  # gercekte arka plan ornekleyicisi yapar
                if self.healthy_at is not None and self.t >= self.healthy_at:
                    return True
            return False

        return await bp.wait_healthy(check, progress, 900.0, alive, self.log.append, lambda: self.t)


@pytest.mark.asyncio
async def test_compiling_past_the_base_limit_still_succeeds():
    w = World([(t, f"   Compiling crate{t} v1.0") for t in range(0, 1500, 30)], healthy_at=1600)
    assert await w.wait() and w.log and w.log[0].startswith(bp.EXTEND_MARKER)


@pytest.mark.asyncio
async def test_silent_dotnet_build_then_startup():
    # referee_hub: "Building..." 15 dakika sessiz, sonra uygulama veritabanini kurar
    w = World([(60, "[BACKEND :8308] Building..."), (950, "[BACKEND :8308] info: Executed DbCommand")], healthy_at=990)
    assert await w.wait()


@pytest.mark.asyncio
@pytest.mark.parametrize("last_line", ["   Compiling secrecy v0.10.3", "> Task :miru-persistence:build"])
async def test_long_silence_inside_one_compile_step_is_still_building(last_line):
    # qarax, WolfStack: cargo son buyuk paketi derlerken 5 dakikadan uzun susar; `Finished` gelmedi
    w = World([(500, last_line)], healthy_at=2000)
    assert await w.wait()


@pytest.mark.asyncio
@pytest.mark.parametrize("events", [
    [(10, "   Compiling a v1"), (20, "    Finished `dev` profile in 9m"), (21, "     Running `target/debug/a`")],
    [(10, "> Task :app:classes"), (20, "> Task :app:bootRun")],  # gradle uygulamayi baslatti
    [(10, "Compiling a v1"), (200, "Server failed to bind")],       # derleme coktan bitti
    [(t, "retrying database connection") for t in range(0, 3000, 5)],  # gevezelik ilerleme degildir
    [(t, "[WAIT] Downloading / installing packages...") for t in range(0, 3000, 5)],  # kendi satirimiz
])
async def test_no_progress_keeps_the_old_limit(events):
    w = World(events)
    assert not await w.wait() and w.t <= 903 and w.log == []


@pytest.mark.asyncio
async def test_never_exceeds_the_cap_and_stops_when_not_alive():
    forever = [(t, f"Compiling c{t} v1") for t in range(0, 9000, 30)]
    w = World(forever)
    assert not await w.wait() and w.t <= bp.BUILD_CAP_S + 3
    w = World(forever)
    assert not await w.wait(alive=lambda: False) and w.t <= 903


@pytest.mark.asyncio
async def test_other_services_output_does_not_count():
    w = World([(t, f"[FRONTEND :5173] Compiling page{t}") for t in range(0, 3000, 30)] + [(5, "[BACKEND :8308] started")])
    w.events.sort()
    assert not await w.wait() and w.t <= 903


def test_trial_loop_follows_the_products_extension():
    start = [(0, "$ docker run --rm rust:1 sh -c x")]
    extended = [(t, f"{bp.EXTEND_MARKER}: {t} sn") for t in range(900, 1500, 60)]
    st, _, timed_out, _ = run(Fake(start + extended, final=(1540, {"is_healthy": True})))
    assert not timed_out and st["is_healthy"]
    _, _, timed_out, _ = run(Fake(start + noisy(3000)))
    assert timed_out  # uzatma satiri yoksa eski sinir


# Fix #422: Maven satirlari `[INFO] ...` onekiyle Repo Runner'in kendi satiri sanilip hic sayilmiyordu
@pytest.mark.asyncio
async def test_maven_reactor_lines_are_progress():
    w = World([(t, f"[INFO] Building citrus-module{t} 5.0.0-SNAPSHOT                 [{t}/100]") for t in range(0, 1500, 30)], healthy_at=1600)
    assert await w.wait()


@pytest.mark.asyncio
@pytest.mark.parametrize("last_line", [
    "[INFO] Compiling 612 source files with javac [debug parameters release 25] to target/classes",
    "[INFO] --- compiler:3.14.0:compile (default-compile) @ api ---",
    "[INFO] --- maven-compiler-plugin:3.8.1:testCompile (default-testCompile) @ api ---",
])
async def test_silent_maven_goal_is_still_building(last_line):
    # terrakube: derleme [WARNING] satirlari disinda 5 dakikadan uzun susuyor
    w = World([(500, last_line), (501, "[WARNING] Generating equals/hashCode implementation but without a call to superclass")], healthy_at=2000)
    assert await w.wait()


@pytest.mark.asyncio
@pytest.mark.parametrize("events", [
    [(10, "[INFO] --- spring-boot:3.5.0:run (default-cli) @ api ---")],
    [(10, "[INFO] --- exec:3.1.0:java (default-cli) @ api ---")],
    [(10, "[INFO] Compiling 3 source files with javac to target/classes"), (20, "[INFO] BUILD SUCCESS")],
    [(t, "[INFO] Process spawned (PID active). Awaiting port response: http://localhost:8308") for t in range(0, 3000, 5)],
])
async def test_started_maven_app_and_own_info_lines_do_not_extend(events):
    w = World(events)
    assert not await w.wait() and w.t <= 903


def test_dioxus_compile_counter_is_build_progress_fix670():
    from backend.services import build_progress as bp
    assert bp._BUILD_LINE.match("862.16s  INFO Compiled [114/396]: utf_types")
    assert bp._BUILD_LINE.match("493.81s  INFO Compiled [  1/396]: unicode_ident")
    assert not bp._BUILD_LINE.match("870.02s  INFO Serving your app: ui!")


def test_unfinished_dioxus_counter_keeps_waiting_through_a_long_crate_fix671():
    """rust-ui/ui c8cf84f: 393 -> 394 arasi 339 sn surdu, bekleme 300 sn sessizlikte bitti."""
    from backend.services import build_progress as bp
    now, logs = [0.0], ["842.57s  INFO Compiled [393/396]: html_escape"]
    progress = bp.BuildProgress(lambda: logs, 8301, lambda: now[0])
    assert progress.active()
    now[0] = 900.0
    assert progress.active()
    logs.append("1900.10s  INFO Compiled [396/396]: ui")
    assert progress.active()
    now[0] = 1300.0
    assert not progress.active()
