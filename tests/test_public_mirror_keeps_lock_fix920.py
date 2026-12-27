"""Fix #920: kimlik isteyen npm aynasinda kilit birakilmaz, ayni surumler npm'den kurulur (Crossmint/crossmint-sdk)."""
import pytest

from backend.services import env_manager as em
from backend.services.env_manager import EnvManager
from tests.test_node_public_mirror_fix406 import LOG

LOCK = """packages:
  '@hpke/common@1.8.1':
    resolution: {integrity: sha512-AAA==, tarball: https://libraries.cgr.dev/javascript-upstream/@hpke/common/-/common-1.8.1.tgz}
  2g@1.0.1:
    resolution: {integrity: sha512-BBB==, tarball: https://libraries.cgr.dev/javascript/2g/-/2g-1.0.1.tgz}
"""
PUBLIC = """packages:
  '@hpke/common@1.8.1':
    resolution: {integrity: sha512-AAA==, tarball: https://registry.npmjs.org/@hpke/common/-/common-1.8.1.tgz}
  2g@1.0.1:
    resolution: {tarball: https://registry.npmjs.org/2g/-/2g-1.0.1.tgz}
"""


def _install(monkeypatch, tmp_path, codes, lock):
    (tmp_path / "pnpm-lock.yaml").write_bytes(lock.encode())
    manager, calls = EnvManager(), []
    monkeypatch.setattr(em, "resolve_node_cmd", lambda t: list(t))

    def run(cmd, repo_dir, log_cb=None, run_id=""):
        calls.append((cmd[2:], (tmp_path / "pnpm-lock.yaml").read_text(encoding="utf-8")))
        for line in LOG.splitlines():
            log_cb and log_cb(line)
        return codes[len(calls) - 1]

    monkeypatch.setattr(manager, "_run_pip_cmd", run)
    ok = manager.install_dependencies(tmp_path, "pnpm install", lambda _line: None)
    assert (tmp_path / "pnpm-lock.yaml").read_bytes() == lock.encode()
    return ok, calls


def test_locked_versions_come_from_npm_and_the_file_is_restored(monkeypatch, tmp_path):
    ok, calls = _install(monkeypatch, tmp_path, [1, 0], LOCK)
    assert ok and calls == [([], LOCK), (["--registry=https://registry.npmjs.org/"], PUBLIC)]


@pytest.mark.parametrize("lock,codes", [(LOCK, [1, 1, 0]), ("packages:\n", [1, 0])])
def test_unlocked_install_stays_as_the_last_resort(monkeypatch, tmp_path, lock, codes):
    ok, calls = _install(monkeypatch, tmp_path, codes, lock)
    assert ok and len(calls) == len(codes) and "--no-lockfile" in calls[-1][0] and calls[-1][1] == lock
