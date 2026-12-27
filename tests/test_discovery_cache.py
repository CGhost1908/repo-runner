import pytest

from backend.services import discovery


@pytest.fixture
def fake_discovery(monkeypatch):
    discovery._cache.clear()
    discovery._cooldown_until = 0.0
    monkeypatch.delenv("REPO_RUNNER_DISCOVER_CACHE_TTL", raising=False)

    state = {"t": 1000.0, "calls": 0}
    monkeypatch.setattr(discovery, "_now", lambda: state["t"])

    def fake_fetch(_workspace_dir, query, page):
        state["calls"] += 1
        return [{"full_name": "a/b", "query": query, "page": page}]

    monkeypatch.setattr(discovery, "_fetch_repos", fake_fetch)
    # Guard: cache tests must never reach the real `gh auth token` subprocess.
    monkeypatch.setattr(discovery, "_token", lambda: pytest.fail("_token called in cache test"))
    yield state
    discovery._cache.clear()


def test_same_query_cached_single_fetch(tmp_path, fake_discovery):
    first = discovery.search_good_first_issues(tmp_path, language="Python")
    second = discovery.search_good_first_issues(tmp_path, language="Python")
    assert first == second
    assert fake_discovery["calls"] == 1


def test_cache_expires_after_default_ttl(tmp_path, fake_discovery):
    discovery.search_good_first_issues(tmp_path, language="Python")
    assert fake_discovery["calls"] == 1

    fake_discovery["t"] += discovery.DEFAULT_CACHE_TTL_S + 1
    discovery.search_good_first_issues(tmp_path, language="Python")
    assert fake_discovery["calls"] == 2


def test_env_ttl_overrides_default(tmp_path, monkeypatch, fake_discovery):
    monkeypatch.setenv("REPO_RUNNER_DISCOVER_CACHE_TTL", "60")
    discovery.search_good_first_issues(tmp_path, language="Rust")
    assert fake_discovery["calls"] == 1

    fake_discovery["t"] += 59
    discovery.search_good_first_issues(tmp_path, language="Rust")
    assert fake_discovery["calls"] == 1

    fake_discovery["t"] += 2  # total +61s
    discovery.search_good_first_issues(tmp_path, language="Rust")
    assert fake_discovery["calls"] == 2


@pytest.mark.parametrize("bad_value", ["abc", "-5"])
def test_invalid_or_negative_env_ttl_falls_back_to_default(tmp_path, monkeypatch, fake_discovery, bad_value):
    monkeypatch.setenv("REPO_RUNNER_DISCOVER_CACHE_TTL", bad_value)
    assert discovery._cache_ttl() == 1800

    discovery.search_good_first_issues(tmp_path, language="Go")
    assert fake_discovery["calls"] == 1

    fake_discovery["t"] += 1799
    discovery.search_good_first_issues(tmp_path, language="Go")
    assert fake_discovery["calls"] == 1

    fake_discovery["t"] += 2  # total +1801s
    discovery.search_good_first_issues(tmp_path, language="Go")
    assert fake_discovery["calls"] == 2
