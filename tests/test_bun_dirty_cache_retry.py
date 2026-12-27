"""Kirli bun onbellegi: `patch-package` tutmazsa yalniz o paketler bos bir onbellekten BIR kez yeniden kurulur.

Fix #332 yeni kirlenmeyi onler; onceden bozulmus `~/.bun/install/cache` girdisini kurtarmaz (Saluana/or3-chat).
"""
from pathlib import Path

import pytest

from backend.services.env_manager import EnvManager
from backend.services.node_pm import failed_patch_dirs

PATCH_ERROR = """patch-package 8.0.1
\x1b[31m**ERROR**\x1b[39m Failed to apply patch for package \x1b[1m@nuxt/icon\x1b[22m at path
    node_modules/@nuxt/icon
**ERROR** Failed to apply patch for package streamdown-vue at path
    node_modules/streamdown-vue
patch-package finished with 2 error(s)."""


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "or3-chat"
    for name in ("@nuxt/icon", "streamdown-vue", "vue"):
        (root / "node_modules" / name).mkdir(parents=True)
    (root / "patches").mkdir()
    (root / "patches" / "@nuxt+icon+2.6.3.patch").write_text("diff", encoding="utf-8")
    return root


def _install(monkeypatch, repo, outcomes, command="bun install"):
    """outcomes: her kurulum cagrisi icin (cikis kodu, cikti). Cagrilar ve o anda duran paketler doner."""
    calls = []

    def fake_run(self, cmd, cwd, log_cb=None, run_id="", **kw):
        cache = next((t.split("=", 1)[1] for t in cmd if t.startswith("--cache-dir=")), None)
        calls.append({"cache": cache, "cache_exists": bool(cache) and Path(cache).is_dir(),
                      "left": sorted(p.name for p in (repo / "node_modules").iterdir() if any(p.iterdir()) or p.name[0] != "@")})
        code, out = outcomes[len(calls) - 1]
        for line in out.splitlines():
            log_cb(line)
        return code

    monkeypatch.setattr(EnvManager, "_run_pip_cmd", fake_run)
    return EnvManager().install_dependencies(repo, command, lambda m: None), calls


def test_failed_packages_are_reinstalled_from_an_empty_cache(monkeypatch, repo):
    ok, calls = _install(monkeypatch, repo, [(1, PATCH_ERROR), (0, "")])
    assert ok and len(calls) == 2
    assert calls[0]["cache"] is None
    assert calls[1]["cache_exists"] and calls[1]["left"] == ["vue"]
    assert not Path(calls[1]["cache"]).exists()  # gecici onbellek geride kalmaz


def test_only_one_retry(monkeypatch, repo):
    ok, calls = _install(monkeypatch, repo, [(1, PATCH_ERROR), (1, PATCH_ERROR)])
    assert not ok and len(calls) == 2


def test_other_errors_and_other_managers_do_not_retry(monkeypatch, repo):
    assert len(_install(monkeypatch, repo, [(1, "error: network")])[1]) == 1
    assert len(_install(monkeypatch, repo, [(1, PATCH_ERROR)], "npm install")[1]) == 1


def test_paths_outside_node_modules_are_ignored(repo):
    out = "Failed to apply patch for package x at path\n    node_modules/../../victim"
    assert failed_patch_dirs(out, repo) == []
    assert failed_patch_dirs("Failed to apply patch for package x at path\n    node_modules", repo) == []
