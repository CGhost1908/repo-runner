"""Discover kurulabilirlik kontrolu: repo cihaza sig klonlanir, algilanir, sonuc onbellege yazilir."""
import json
from types import SimpleNamespace

import pytest

from backend.services import runnability as rn

URL = "https://github.com/o/r"
PUSHED = "2026-12-16T05:00:00Z"


def info(framework, run_command="run", services=None):
    return SimpleNamespace(framework=framework, run_command=run_command, services=services or [])


@pytest.fixture
def deps(tmp_path):
    calls = {"prepare": [], "analyze": []}
    target = tmp_path / "r"
    target.mkdir()

    def prepare(url):
        calls["prepare"].append(url)
        return target

    def analyze(path):
        calls["analyze"].append(path)
        return calls.get("info", info("fastapi"))

    calls["kw"] = {"prepare": prepare, "analyze": analyze, "find_recipe": lambda url, ws: None}
    calls["ws"] = tmp_path
    return calls


def check(deps, size_kb=1000, pushed=PUSHED, **over):
    kw = {**deps["kw"], **over}
    return rn.check_repo(deps["ws"], "o/r", pushed, size_kb, **kw)


# --- classify ------------------------------------------------------------------------------

@pytest.mark.parametrize("fw", ["library", "cli", "desktop", "browser_extension", "gae_platform",
                                "native", "no_web_entry"])
def test_out_of_scope_frameworks(fw):
    out = rn.classify(info(fw))
    assert out["verdict"] == "out_of_scope" and out["framework"] == fw


@pytest.mark.parametrize("fw", ["unknown", "generic_http", "", None])
def test_unknown_frameworks(fw):
    assert rn.classify(info(fw))["verdict"] == "unknown"


def test_runnable_with_run_command():
    assert rn.classify(info("fastapi"))["verdict"] == "runnable"


def test_runnable_through_services_only():
    out = rn.classify(info("node", run_command=None, services=[{"run_command": "npm run dev"}]))
    assert out["verdict"] == "runnable"


def test_no_command_is_unknown():
    assert rn.classify(info("node", run_command=None))["verdict"] == "unknown"


# --- check_repo ----------------------------------------------------------------------------

def test_check_clones_and_detects(deps):
    out = check(deps)
    assert out["verdict"] == "runnable" and out["framework"] == "fastapi"
    assert deps["prepare"] == [URL] and len(deps["analyze"]) == 1
    assert out["url"] == URL and out["pushed_at"] == PUSHED


def test_verified_when_successful_run_recorded(deps):
    hit = (deps["ws"] / "r", {"framework": "flask"}, {})
    out = check(deps, find_recipe=lambda url, ws: hit)
    assert out["verdict"] == "verified" and out["framework"] == "flask"
    assert deps["prepare"] == []


def test_too_large_is_not_cloned(deps, monkeypatch):
    monkeypatch.setenv("REPO_RUNNER_CHECK_MAX_MB", "10")
    out = check(deps, size_kb=11 * 1024)
    assert out["verdict"] == "too_large" and deps["prepare"] == []


def test_clone_error_reported(deps):
    def boom(url):
        raise RuntimeError("Git clone failed: nope")
    out = check(deps, prepare=boom)
    assert out["verdict"] == "error" and "nope" in out["reason"]


def test_result_cached_for_same_push(deps):
    first = check(deps)
    second = check(deps)
    assert second == first and len(deps["prepare"]) == 1
    saved = json.loads((deps["ws"] / rn.CHECK_STORE).read_text(encoding="utf-8"))
    assert saved[URL]["verdict"] == "runnable"


def test_new_push_triggers_recheck(deps):
    check(deps)
    deps["info"] = info("library")
    out = check(deps, pushed="2026-12-17T00:00:00Z")
    assert out["verdict"] == "out_of_scope" and out["framework"] == "library"
    assert len(deps["prepare"]) == 2


def test_errors_are_not_cached(deps):
    def boom(url):
        raise RuntimeError("network down")
    check(deps, prepare=boom)
    assert check(deps)["verdict"] == "runnable"


def test_cached_check_lookup(deps):
    check(deps)
    assert rn.cached_check(deps["ws"], URL, PUSHED)["verdict"] == "runnable"
    assert rn.cached_check(deps["ws"], URL, "2027-01-01T00:00:00Z") is None
    assert rn.cached_check(deps["ws"], "https://github.com/x/y", PUSHED) is None


@pytest.mark.parametrize("content", ["{bad", "[]", '{"https://github.com/o/r": 5}'])
def test_corrupt_store_ignored(deps, content):
    (deps["ws"] / rn.CHECK_STORE).write_text(content, encoding="utf-8")
    assert rn.cached_check(deps["ws"], URL, PUSHED) is None
    assert check(deps)["verdict"] == "runnable"


@pytest.mark.parametrize("name", ["o", "o/r/x", "../r", "o/..", "o r/x", ""])
def test_invalid_full_name_rejected(deps, name):
    with pytest.raises(ValueError):
        rn.check_repo(deps["ws"], name, PUSHED, 1, **deps["kw"])
