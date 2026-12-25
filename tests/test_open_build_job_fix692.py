"""Fix #692: basladigi yazilip bittigi yazilmayan JS derlemesi acik is sayilir (sahte saat).

OpenLightingProject/open-fixture-library 4866749: `[webpackbar] ℹ Compiling Client` sonrasi sessizlikte 1532 sn'de kesildi."""
import pytest

from backend.services import build_progress as bp
from tests.test_build_progress import World

WEBPACK = "\x1b[90m[\x1b[90mwebpackbar\x1b[90m]\x1b[39m \x1b[36mℹ\x1b[39m Compiling Client"
WEBPACK_END = "\x1b[90m[\x1b[90mwebpackbar\x1b[90m]\x1b[39m \x1b[32m✔\x1b[39m Client: Compiled successfully in 25.20s"
VITE = "vite v7.1.2 building client environment for production..."
PAIRS = [
    ([WEBPACK], [WEBPACK_END]),
    (["[webpackbar] ℹ Compiling Client"], ["[webpackbar] ✖ Client: Compiled with some errors in 9s"]),
    ([VITE, "transforming..."], ["✓ built in 34.41s"]),
    (["vite v5.4.0 building for production..."], ["error during build:"]),
    (["packages/ui build: " + VITE], ["packages/ui build: ✓ built in 2.10s"]),
    (["   Creating an optimized production build ..."], [" ✓ Compiled successfully in 41s"]),
    (["Creating an optimized production build..."], ["Compiled with warnings."]),
    (["   Creating an optimized production build ...", " ✓ Compiled successfully", "   Collecting page data ..."], ["Route (app)      Size  First Load JS"]),
    (["● Building server", "● Building server (2.51s · 15.5s)"], ["[nitro] ✔ Nuxt Nitro server built in 5226ms"]),
    (["ℹ Building client..."], ["✔ Client built in 3210ms"]),
    (["Building Nuxt for production..."], ["✔ Build complete in 153ms"]),
    ([VITE], ["npm error Lifecycle script `build` failed with error:"]),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("start,end", PAIRS)
async def test_build_is_open_until_its_end_is_written(start, end):
    assert await World([(500, x) for x in start], healthy_at=2000).wait()
    done = World([(500, x) for x in start] + [(560, x) for x in end])
    assert not await done.wait() and done.t <= 903 and done.log == []


@pytest.mark.asyncio
async def test_another_build_ending_does_not_close_this_one():
    w = World([(500, "a build: " + VITE), (501, "b build: " + VITE), (560, "b build: ✓ built in 2s")], healthy_at=2000)
    assert await w.wait()


@pytest.mark.asyncio
async def test_a_build_that_never_ends_stops_at_the_cap():
    w = World([(500, WEBPACK)])
    assert not await w.wait() and bp.BUILD_CAP_S - bp.STEP_S <= w.t <= bp.BUILD_CAP_S + 3


@pytest.mark.asyncio
@pytest.mark.parametrize("line", [" ○ Compiling / ...", "○ Compiling /page ...", " ○ Compiling middleware ...", "ℹ Bundling for server and client side"])
async def test_on_demand_dev_compile_does_not_extend(line):
    w = World([(500, line)])
    assert not await w.wait() and w.t <= 903 and w.log == []


@pytest.mark.asyncio
async def test_open_port_ends_the_wait_even_with_an_open_job():
    w = World([(10, WEBPACK)], healthy_at=30)
    assert await w.wait() and w.t <= 33 and w.log == []
