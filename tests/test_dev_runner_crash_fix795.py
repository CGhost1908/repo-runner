"""Fix #795: deponun kendi gelistirme kosucusu cokmus sunucunun ardindan dosya degisikligi bekliyor (mx-space/core)."""
import pytest

from backend.services import early_verdict as ev

LOG = [  # c49e348.log:630-647
    "--> Step 4: Launching application (Port: 8308)...",
    "[dev] pre-bundled 95 vendor entries in 10327ms",
    "[dev] built in 8210ms -> starting server (boot+migrate)",
    "[dev] fatal: Error: connect ECONNREFUSED 127.0.0.1:5432",
    "[dev] server exited (code=1, signal=null); waiting for file changes...",
]


def test_the_wait_ends_after_the_grace_period():
    now = [0.0]
    settled = ev.watcher({"logs": LOG}, lambda: now[0])
    assert settled() is False
    now[0] = ev.RELOADER_GRACE_S
    assert settled() is True


def test_a_restarted_server_is_not_dead():
    assert ev.crashed_reloader([*LOG, LOG[2]]) is None


@pytest.mark.parametrize("line", [
    "[dev] server exited (code=0, signal=null); waiting for file changes...",
    "[api] [dev] server exited (code=1, signal=null); waiting for file changes...",  # birlikte calisan sureclerden biri
    "worker exited (code=1); retrying",
])
def test_other_exits_do_not_end_the_wait(line):
    assert ev.crashed_reloader([LOG[0], line]) is None
