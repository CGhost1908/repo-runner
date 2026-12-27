"""Fix #923: donan pnpm indirmesi kesilip yinelenir; durdurulan kurulum yeniden denenmez (Crossmint/crossmint-sdk)."""
import sys
import threading
import time

import pytest

from backend.services import env_manager as em
from backend.services import node_network_retry, pnpm_stall
from backend.services.env_manager import EnvManager
from tests.test_public_mirror_keeps_lock_fix920 import LOCK, _install

STUCK = ["Packages: +2513", "Progress: resolved 2513, reused 1002, downloaded 1449, added 2511"]


@pytest.mark.parametrize("command,lines,stalled", [
    (["cmd.exe", "/c", "corepack.cmd", "pnpm", "install"], STUCK, True),
    (["pnpm", "install"], [*STUCK, "Progress: resolved 2513, reused 1002, downloaded 1451, added 2513, done"], False),
    (["pnpm", "install"], [*STUCK, "Progress: resolved 2513, reused 1002, downloaded 1451, added 2513"], False),
    (["pnpm", "install"], ["Progress: resolved 40, reused 0, downloaded 0, added 0"], False),
    (["npm", "install"], STUCK, False)])
def test_only_an_unfinished_pnpm_download_counts(command, lines, stalled):
    watch = pnpm_stall.Watch(command, 0.0)
    for line in lines:
        watch.feed(line, 10.0)
    assert watch.stalled(10.0 + pnpm_stall.STALL_S) is stalled
    assert not watch.stalled(9.0 + pnpm_stall.STALL_S)


def _child_tree(marker, lines=()):
    """Ust surec, asil isi yapan bir cocuk acar (corepack.cmd -> node gibi); cocuk yasadikca dosyayi yazar."""
    child = (f"import time,pathlib\nfor l in {list(lines)!r}: print(l, flush=True)\n"
             f"for i in range(200): pathlib.Path({str(marker)!r}).write_text(str(i)); time.sleep(0.1)")
    return [sys.executable, "-c", f"import subprocess,sys; sys.exit(subprocess.call([sys.executable,'-c',{child!r}]))", "pnpm"]


def _still_writing(marker):
    before = marker.read_text()
    time.sleep(1.0)
    return marker.read_text() != before


@pytest.mark.skipif(sys.platform != "win32", reason="surec agaci taskkill ile kapanir")
def test_stalled_download_is_killed_and_reads_as_a_network_cut(tmp_path, monkeypatch):
    monkeypatch.setattr(pnpm_stall, "STALL_S", 2.0)
    out, marker = [], tmp_path / "m"
    code = EnvManager()._run_pip_cmd(_child_tree(marker, STUCK), tmp_path, out.append)
    assert code == 1 and not _still_writing(marker)
    assert node_network_retry.retry_tokens(["pnpm", "install"], "\n".join(out)) == ["pnpm", "install"]


@pytest.mark.skipif(sys.platform != "win32", reason="surec agaci taskkill ile kapanir")
def test_stop_kills_the_tree_and_no_second_install_starts(tmp_path, monkeypatch):
    manager, marker, commands = EnvManager(), tmp_path / "m", []

    def resolve(tokens):
        commands.append(tokens)
        return _child_tree(marker, ["ERR_PNPM_FETCH  ECONNRESET"])

    monkeypatch.setattr(em, "resolve_node_cmd", resolve)

    def stop():
        while not marker.exists():
            time.sleep(0.1)
        time.sleep(0.5)
        manager.stop("r")

    threading.Thread(target=stop, daemon=True).start()
    assert not manager.install_dependencies(tmp_path, "pnpm install", lambda _l: None, run_id="r")
    assert len(commands) == 1 and not _still_writing(marker)


def test_locked_install_is_repeated_after_a_network_cut(monkeypatch, tmp_path):
    cut = pnpm_stall.MESSAGE.format(idle=300)
    monkeypatch.setattr("tests.test_public_mirror_keeps_lock_fix920.LOG",
                        __import__("tests.test_node_public_mirror_fix406", fromlist=["LOG"]).LOG + "\n" + cut)
    ok, calls = _install(monkeypatch, tmp_path, [1, 1, 0], LOCK)
    assert ok and calls[1] == calls[2] and "--registry=https://registry.npmjs.org/" in calls[2][0]
