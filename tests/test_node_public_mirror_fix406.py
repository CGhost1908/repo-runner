"""Fix #406: acik npm aynasinin 401'i -> kurulum bir kez asil npm deposundan, kilitsiz denenir."""
import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager
from backend.services.node_public_mirror import public_mirror_retry

# Crossmint__crossmint-sdk__6c868ad.log satir 16-20 (aynen)
LOG = """Progress: resolved 2513, reused 0, downloaded 0, added 0
 ERR_PNPM_FETCH_401  GET https://libraries.cgr.dev/javascript-upstream/next/-/next-15.5.27.tgz: Unauthorized - 401
No authorization header was set for the request.
These authorization settings were found:
@crossmint:registry=https://registry.npmjs.org/"""
RETRY = ["pnpm", "install", "--no-lockfile", "--registry=https://registry.npmjs.org/"]


def _install(monkeypatch, tmp_path, codes):
    mgr, calls, logs = EnvManager.__new__(EnvManager), [], []
    mgr._active_procs = {}
    monkeypatch.setattr(em, "resolve_node_cmd", lambda t: list(t))

    def run(cmd, repo_dir, log_cb=None, run_id=""):
        calls.append(list(cmd))
        for line in LOG.splitlines():
            log_cb and log_cb(line)
        return codes[len(calls) - 1]

    monkeypatch.setattr(mgr, "_run_pip_cmd", run)
    return mgr.install_dependencies(tmp_path, "pnpm install", logs.append), calls, logs


def test_install_flow_retries_once_from_npm_and_warns(monkeypatch, tmp_path):
    ok, calls, logs = _install(monkeypatch, tmp_path, [1, 0])
    assert ok and calls == [["pnpm", "install"], RETRY]
    assert any(l.startswith("[WARN]") and "KILITSIZ" in l for l in logs)


def test_second_401_is_not_retried(monkeypatch, tmp_path):
    ok, calls, _ = _install(monkeypatch, tmp_path, [1, 1])
    assert not ok and len(calls) == 2


@pytest.mark.parametrize("output", [
    LOG.replace("libraries.cgr.dev/javascript-upstream", "npm.sirket.example/ozel"),  # bilinmeyen ozel depo
    LOG.replace("https://libraries.cgr.dev/", "https://libraries.cgr.dev.kotu.example/"),
    LOG.replace("No authorization header was set for the request.", ""),  # kimlik verilmis ama reddedilmis
])
def test_unknown_registry_or_rejected_login_is_left_alone(output):
    assert public_mirror_retry(["pnpm", "install"], output) is None


def test_other_commands_are_left_alone():
    assert public_mirror_retry(["pnpm", "run", "build"], LOG) is None
    assert public_mirror_retry(["npm", "install"], LOG) is None
