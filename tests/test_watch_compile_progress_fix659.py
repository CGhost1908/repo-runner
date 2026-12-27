"""Fix #659: izleme kipindeki ilk TypeScript derlemesi ilerleme sayilir (usetrmnl/kuroshiro e7d2f80.log:344-353)."""
import pytest

from backend.services import build_progress as bp
from tests.test_build_progress import World

START = "[BACKEND] [\x1b[90m8:49:13 PM\x1b[0m] Starting compilation in watch mode..."
DONE = "[BACKEND] [\x1b[90m8:52:57 PM\x1b[0m] Found 0 errors. Watching for file changes."


@pytest.mark.asyncio
async def test_real_order_keeps_waiting_until_the_app_starts():
    """Kurulum 590. sn'de bitti, derleme 224 sn surdu, uygulama 23bd316'daki gibi ~2 dk sonra acildi."""
    w = World([(590, "Done in 6m 41.9s using pnpm v12.18.0"), (595, START), (596, "[BACKEND]"), (819, DONE),
               (820, "[BACKEND]")], healthy_at=950)
    assert await w.wait() and w.log[0].startswith(bp.EXTEND_MARKER)


@pytest.mark.asyncio
@pytest.mark.parametrize("line", [START, "8:49:13 PM - Starting compilation in watch mode...", f"[BACKEND :8308] {START}"])
async def test_first_compile_is_a_silent_step(line):
    assert await World([(100, line)], healthy_at=1500).wait()


@pytest.mark.asyncio
@pytest.mark.parametrize("events", [
    [(10, START), (200, DONE)],                                       # derleme bitti, uygulama 5 dk icinde acilmadi
    [(10, START), (200, "[BACKEND] error TS2307: Cannot find module"), (201, DONE.replace("0 errors", "3 errors"))],
    [(t, "[8:49:13 PM] File change detected. Starting incremental compilation...") for t in range(0, 3000, 60)],
], ids=["bitti", "hatali", "yeniden-derleme-dongusu"])
async def test_finished_or_looping_watcher_does_not_extend(events):
    w = World(events, healthy_at=1400)
    assert not await w.wait() and w.log == []
