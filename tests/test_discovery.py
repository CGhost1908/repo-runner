import types

import pytest

from backend.services import discovery


def test_build_query_filters_and_rejects_unknown_label():
    q = discovery.build_query("good first issue", "Python", None)
    assert 'label:"good first issue"' in q and "no:assignee" in q and "language:Python" in q
    with pytest.raises(discovery.DiscoveryError):
        discovery.build_query('x" OR label:"y', None, None)


def test_group_by_repo():
    items = [
        {"repository_url": "https://api.github.com/repos/a/b", "number": 1, "title": "t1", "html_url": "u1", "labels": []},
        {"repository_url": "https://api.github.com/repos/a/b", "number": 2, "title": "t2", "html_url": "u2", "labels": [{"name": "gfi"}]},
        {"repository_url": "https://api.github.com/repos/c/d", "number": 3, "title": "t3", "html_url": "u3", "labels": []},
    ]
    g = discovery._group_by_repo(items)
    assert list(g) == ["a/b", "c/d"] and [i["number"] for i in g["a/b"]] == [1, 2]
    assert g["a/b"][1]["labels"] == ["gfi"]


def test_repo_infos_batches_under_query_limit(monkeypatch):
    calls = []

    def fake_get(_client, path, params=None):
        calls.append(params["q"])
        assert len(params["q"]) <= discovery.SEARCH_QUERY_MAX
        return {"items": [{"full_name": tok[5:]} for tok in params["q"].split()]}

    monkeypatch.setattr(discovery, "_get", fake_get)
    names = [f"owner{i:02d}/some-repository-name" for i in range(20)]
    infos = discovery._repo_infos(None, names)
    assert len(infos) == 20 and 1 < len(calls) < 20


# --- cache + rate-limit cooldown -------------------------------------------------------------

class _Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._body


class _FakeClient:
    calls: list = []
    responder = None

    def __init__(self, *a, **kw):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get(self, url, params=None, headers=None):
        _FakeClient.calls.append(url)
        return _FakeClient.responder(url, params)


def _ok(url, params):
    if url.endswith("/search/issues"):
        return _Resp(200, {"items": [{"repository_url": "https://api.github.com/repos/a/b", "number": 1,
                                      "title": "t", "html_url": "u", "labels": []}]})
    return _Resp(200, {"items": [{"full_name": "a/b", "html_url": "https://github.com/a/b", "stargazers_count": 5}]})


@pytest.fixture(autouse=True)
def fake_github(monkeypatch, tmp_path):
    discovery._cache.clear()
    monkeypatch.setattr(discovery, "_cooldown_until", 0.0)
    _FakeClient.calls = []
    _FakeClient.responder = staticmethod(_ok)
    monkeypatch.setattr(discovery, "httpx", types.SimpleNamespace(Client=_FakeClient, Response=_Resp))
    monkeypatch.setattr(discovery.ProjectMetaManager, "find_cached_recipe", staticmethod(lambda *a: None))
    monkeypatch.setattr(discovery, "_headers", lambda: {})
    yield
    discovery._cache.clear()


def _limited(status=403, headers=None, message="API rate limit exceeded"):
    return lambda url, params: _Resp(status, {"message": message}, headers)


def test_same_query_served_from_cache(tmp_path):
    first = discovery.search_good_first_issues(tmp_path, language="Python")
    n = len(_FakeClient.calls)
    assert n >= 1 and first[0]["full_name"] == "a/b"
    assert discovery.search_good_first_issues(tmp_path, language="Python") == first
    assert len(_FakeClient.calls) == n


def test_secondary_403_with_retry_after(tmp_path):
    _FakeClient.responder = staticmethod(_limited(403, {"retry-after": "30"}))
    with pytest.raises(discovery.RateLimitedError) as e:
        discovery.search_good_first_issues(tmp_path)
    assert 29 <= e.value.retry_after <= 30 and "30 sn" in str(e.value)


def test_default_cooldown_without_retry_after(tmp_path):
    _FakeClient.responder = staticmethod(_limited(403))
    with pytest.raises(discovery.RateLimitedError) as e:
        discovery.search_good_first_issues(tmp_path)
    assert e.value.retry_after == 60


def test_no_github_calls_during_cooldown(tmp_path):
    _FakeClient.responder = staticmethod(_limited(403, {"retry-after": "30"}))
    with pytest.raises(discovery.RateLimitedError):
        discovery.search_good_first_issues(tmp_path)
    n = len(_FakeClient.calls)
    with pytest.raises(discovery.RateLimitedError) as e:
        discovery.search_good_first_issues(tmp_path, language="Go")
    assert len(_FakeClient.calls) == n and e.value.retry_after <= 30


def test_stale_cache_returned_during_cooldown(tmp_path, monkeypatch):
    first = discovery.search_good_first_issues(tmp_path)
    key = next(iter(discovery._cache))
    discovery._cache[key] = (discovery._now() - discovery.CACHE_TTL_S - 5, first)  # expired
    _FakeClient.responder = staticmethod(_limited(403, {"retry-after": "30"}))
    # rate limit hits mid-search -> stale entry returned
    assert discovery.search_good_first_issues(tmp_path) == first
    n = len(_FakeClient.calls)
    # still cooling down -> stale entry again, no call
    assert discovery.search_good_first_issues(tmp_path) == first
    assert len(_FakeClient.calls) == n


def test_429_handled_like_403(tmp_path):
    _FakeClient.responder = staticmethod(_limited(429, {"retry-after": "12"}))
    with pytest.raises(discovery.RateLimitedError) as e:
        discovery.search_good_first_issues(tmp_path)
    assert 11 <= e.value.retry_after <= 12
    n = len(_FakeClient.calls)
    with pytest.raises(discovery.RateLimitedError):
        discovery.search_good_first_issues(tmp_path, language="Rust")
    assert len(_FakeClient.calls) == n


def test_cooldown_expires(tmp_path, monkeypatch):
    _FakeClient.responder = staticmethod(_limited(403, {"retry-after": "30"}))
    with pytest.raises(discovery.RateLimitedError):
        discovery.search_good_first_issues(tmp_path)
    _FakeClient.responder = staticmethod(_ok)
    real = discovery._now()
    monkeypatch.setattr(discovery, "_now", lambda: real + 31)
    assert discovery.search_good_first_issues(tmp_path)[0]["full_name"] == "a/b"


def test_api_returns_429_with_retry_after(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.api import discover as api

    def boom(*a, **kw):
        raise discovery.RateLimitedError(30)

    monkeypatch.setattr(api, "search_good_first_issues", boom)
    app = FastAPI()
    app.include_router(api.router)
    res = TestClient(app).get("/api/discover/issues")
    assert res.status_code == 429 and res.headers["retry-after"] == "30"
    assert res.json()["detail"] == {"message": "GitHub hız sınırı: 30 sn sonra tekrar dene", "retry_after": 30}


def test_non_rate_limit_403_raises_discovery_error_without_cooldown(tmp_path):
    _FakeClient.responder = staticmethod(
        lambda url, params: _Resp(
            403,
            {"message": "Resource not accessible by integration"},
            {"x-ratelimit-remaining": "29"},
        )
    )
    with pytest.raises(discovery.DiscoveryError) as e:
        discovery.search_good_first_issues(tmp_path)
    assert not isinstance(e.value, discovery.RateLimitedError)
    assert "403" in str(e.value) and "Resource not accessible by integration" in str(e.value)
    assert discovery._cooldown_remaining() == 0
    # Next request is not blocked by cooldown
    _FakeClient.responder = staticmethod(_ok)
    assert discovery.search_good_first_issues(tmp_path)[0]["full_name"] == "a/b"


@pytest.mark.parametrize(
    "status,headers,message",
    [
        (403, {"x-ratelimit-remaining": "0"}, "Forbidden"),
        (403, {"retry-after": "15"}, "Forbidden"),
        (403, {}, "You have exceeded a secondary Rate Limit"),
        (429, {}, "Too many requests"),
    ],
)
def test_rate_limit_signals_raise_rate_limited_error(tmp_path, status, headers, message):
    _FakeClient.responder = staticmethod(lambda url, params: _Resp(status, {"message": message}, headers))
    with pytest.raises(discovery.RateLimitedError):
        discovery.search_good_first_issues(tmp_path)
    assert discovery._cooldown_remaining() > 0


# --- Kurulabilirlik: repo boyutu ve onbellekteki kontrol sonucu listeye eklenir --------------

def test_repo_carries_size_and_cached_check(tmp_path, monkeypatch):
    def ok_with_size(url, params):
        res = _ok(url, params)
        if not url.endswith("/search/issues"):
            res = _Resp(200, {"items": [{"full_name": "a/b", "html_url": "https://github.com/a/b",
                                         "stargazers_count": 5, "size": 2048,
                                         "pushed_at": "2026-12-16T00:00:00Z"}]})
        return res

    _FakeClient.responder = staticmethod(ok_with_size)
    seen = []
    monkeypatch.setattr(discovery, "cached_check",
                        lambda ws, url, pushed: seen.append((url, pushed)) or {"verdict": "runnable"})
    repo = discovery.search_good_first_issues(tmp_path)[0]
    assert repo["size_kb"] == 2048
    assert repo["check"] == {"verdict": "runnable"}
    assert seen == [("https://github.com/a/b", "2026-12-16T00:00:00Z")]


def test_check_is_fresh_even_when_list_is_cached(tmp_path, monkeypatch):
    """Liste onbellekten gelse de kurulabilirlik sonucu her istekte yeniden okunur."""
    state = {"check": None}
    monkeypatch.setattr(discovery, "cached_check", lambda ws, url, pushed: state["check"])
    assert discovery.search_good_first_issues(tmp_path)[0]["check"] is None
    calls = len(_FakeClient.calls)
    state["check"] = {"verdict": "runnable"}
    repo = discovery.search_good_first_issues(tmp_path)[0]
    assert repo["check"] == {"verdict": "runnable"} and len(_FakeClient.calls) == calls
