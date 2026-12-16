"""HTTP-layer tests for backend/api/discover.py and backend/api/contribute.py."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.api import contribute as contribute_api
from backend.api import discover as discover_api
from backend.main import app
from backend.services.contribution import (
    ContributionAuthError,
    ContributionError,
    ContributionNotFound,
    ContributionValidationError,
)
from backend.services.discovery import DiscoveryError, RateLimitedError

client = TestClient(app)

VALID_START = {
    "owner": "octocat",
    "repo": "hello-world",
    "issue_number": 42,
    "issue_title": "Fix typo in README",
}


def _raiser(exc: Exception):
    def _raise(*_args, **_kwargs):
        raise exc

    return _raise


@pytest.fixture
def isolated_workspace(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    fake_settings = lambda: SimpleNamespace(workspace_dir=ws)
    monkeypatch.setattr(discover_api, "get_settings", fake_settings)
    monkeypatch.setattr(contribute_api, "get_settings", fake_settings)
    return ws


# ---------------------------------------------------------------------------
# GET /api/discover/issues
# ---------------------------------------------------------------------------


def test_discover_issues_defaults(isolated_workspace, monkeypatch):
    captured = {}

    def fake_search(workspace_dir, label, language, q, page):
        captured["args"] = (workspace_dir, label, language, q, page)
        return {"repos": [], "total_issues": 0, "cached": False, "rate_limited": False}

    monkeypatch.setattr(discover_api, "search_good_first_issues", fake_search)

    res = client.get("/api/discover/issues")

    assert res.status_code == 200
    assert res.json()["total_issues"] == 0
    assert captured["args"] == (isolated_workspace, "good first issue", None, None, 1)


def test_discover_issues_custom_params(isolated_workspace, monkeypatch):
    captured = {}

    def fake_search(workspace_dir, label, language, q, page):
        captured["args"] = (workspace_dir, label, language, q, page)
        return {"repos": [{"full_name": "octocat/hello-world"}], "total_issues": 1}

    monkeypatch.setattr(discover_api, "search_good_first_issues", fake_search)

    res = client.get(
        "/api/discover/issues",
        params={"label": "help wanted", "language": "python", "q": "fastapi", "page": 3},
    )

    assert res.status_code == 200
    assert res.json()["repos"][0]["full_name"] == "octocat/hello-world"
    assert captured["args"] == (isolated_workspace, "help wanted", "python", "fastapi", 3)


@pytest.mark.parametrize("raw_page,expected_page", [(0, 1), (-5, 1), (99, 10)])
def test_discover_issues_page_clamping(isolated_workspace, monkeypatch, raw_page, expected_page):
    captured = {}

    def fake_search(_workspace_dir, _label, _language, _q, page):
        captured["page"] = page
        return {"repos": [], "total_issues": 0}

    monkeypatch.setattr(discover_api, "search_good_first_issues", fake_search)

    res = client.get("/api/discover/issues", params={"page": raw_page})

    assert res.status_code == 200
    assert captured["page"] == expected_page


def test_discover_issues_rate_limited(isolated_workspace, monkeypatch):
    err = RateLimitedError(42)
    monkeypatch.setattr(discover_api, "search_good_first_issues", _raiser(err))

    res = client.get("/api/discover/issues")

    assert res.status_code == 429
    assert res.headers.get("Retry-After") == "42"
    detail = res.json()["detail"]
    assert detail["retry_after"] == 42
    assert detail["message"] == str(err)


def test_discover_issues_discovery_error(isolated_workspace, monkeypatch):
    monkeypatch.setattr(
        discover_api,
        "search_good_first_issues",
        _raiser(DiscoveryError("GitHub arama hatası")),
    )

    res = client.get("/api/discover/issues")

    assert res.status_code == 502
    assert res.json()["detail"] == "GitHub arama hatası"


# ---------------------------------------------------------------------------
# POST /api/contribute/start
# ---------------------------------------------------------------------------


def test_contribute_start_valid_passes_workspace_dir(isolated_workspace, monkeypatch):
    captured = {}

    def fake_start(owner, repo, issue_number, issue_title, workspace_dir):
        captured["args"] = (owner, repo, issue_number, issue_title, workspace_dir)
        return {"id": "c-1", "status": "prepared", "branch": "fix/issue-42"}

    monkeypatch.setattr(contribute_api, "start_contribution", fake_start)

    res = client.post("/api/contribute/start", json=VALID_START)

    assert res.status_code == 200
    assert res.json()["id"] == "c-1"
    assert captured["args"] == (
        "octocat",
        "hello-world",
        42,
        "Fix typo in README",
        isolated_workspace,
    )


@pytest.mark.parametrize("field", ["owner", "repo"])
@pytest.mark.parametrize("bad_value", ["a/b", "bad name", "", "x" * 101])
def test_contribute_start_rejects_invalid_owner_or_repo(
    isolated_workspace, monkeypatch, field, bad_value
):
    called = False

    def fake_start(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"id": "unexpected"}

    monkeypatch.setattr(contribute_api, "start_contribution", fake_start)

    res = client.post("/api/contribute/start", json={**VALID_START, field: bad_value})

    assert res.status_code == 400
    assert called is False


@pytest.mark.parametrize(
    "field,bad_value",
    [("owner", "."), ("owner", ".."), ("repo", "."), ("repo", "..")],
)
def test_contribute_start_rejects_dot_traversal_names(
    isolated_workspace, monkeypatch, field, bad_value
):
    called = False

    def fake_start(*_args, **_kwargs):
        nonlocal called
        called = True
        return {"id": "unexpected"}

    monkeypatch.setattr(contribute_api, "start_contribution", fake_start)

    res = client.post("/api/contribute/start", json={**VALID_START, field: bad_value})

    assert res.status_code == 400
    assert called is False


@pytest.mark.parametrize(
    "field,valid_value",
    [
        ("owner", ".github"),
        ("repo", ".github"),
        ("repo", "next.js"),
        ("repo", "my_repo-1.0"),
    ],
)
def test_contribute_start_accepts_valid_dotted_names(
    isolated_workspace, monkeypatch, field, valid_value
):
    captured = {}

    def fake_start(owner, repo, issue_number, issue_title, workspace_dir):
        captured["args"] = (owner, repo, issue_number, issue_title, workspace_dir)
        return {"id": "c-valid", "status": "prepared"}

    monkeypatch.setattr(contribute_api, "start_contribution", fake_start)

    payload = {**VALID_START, field: valid_value}
    res = client.post("/api/contribute/start", json=payload)

    assert res.status_code == 200
    assert res.json()["id"] == "c-valid"
    assert captured["args"] == (
        payload["owner"],
        payload["repo"],
        VALID_START["issue_number"],
        VALID_START["issue_title"],
        isolated_workspace,
    )


@pytest.mark.parametrize(
    "exc,expected_code",
    [
        (ContributionAuthError("Yetkisiz"), 401),
        (ContributionNotFound("Bulunamadı"), 404),
        (ContributionValidationError("Geçersiz doğrulama"), 400),
        (ContributionError("Genel hata"), 502),
    ],
)
def test_contribute_start_error_mapping(isolated_workspace, monkeypatch, exc, expected_code):
    monkeypatch.setattr(contribute_api, "start_contribution", _raiser(exc))

    res = client.post("/api/contribute/start", json=VALID_START)

    assert res.status_code == expected_code
    assert res.json()["detail"] == str(exc)


# ---------------------------------------------------------------------------
# GET /api/contribute/{id}/preview
# ---------------------------------------------------------------------------


def test_contribute_preview_success(monkeypatch):
    captured = {}

    def fake_preview(contrib_id):
        captured["id"] = contrib_id
        return {"title": "Fix typo", "body": "Fixes octocat/hello-world#42", "diff_stat": "1 file"}

    monkeypatch.setattr(contribute_api, "build_pr_preview", fake_preview)

    res = client.get("/api/contribute/contrib-123/preview")

    assert res.status_code == 200
    assert res.json()["title"] == "Fix typo"
    assert captured["id"] == "contrib-123"


@pytest.mark.parametrize(
    "exc,expected_code",
    [
        (ContributionAuthError("Token eksik"), 401),
        (ContributionNotFound("Kayıt yok"), 404),
        (ContributionError("Git diff hatası"), 502),
    ],
)
def test_contribute_preview_error_mapping(monkeypatch, exc, expected_code):
    monkeypatch.setattr(contribute_api, "build_pr_preview", _raiser(exc))

    res = client.get("/api/contribute/contrib-123/preview")

    assert res.status_code == expected_code
    assert res.json()["detail"] == str(exc)


# ---------------------------------------------------------------------------
# POST /api/contribute/{id}/pr
# ---------------------------------------------------------------------------


def test_contribute_pr_default_confirmed_false(monkeypatch):
    captured = {}

    def fake_submit(contrib_id, title, body, confirmed, confirmed_unverified=False):
        captured["args"] = (contrib_id, title, body, confirmed)
        return {"id": contrib_id, "status": "needs_confirmation"}

    monkeypatch.setattr(contribute_api, "submit_pull_request", fake_submit)

    res = client.post(
        "/api/contribute/contrib-1/pr",
        json={"title": "Fix bug", "body": "Details"},
    )

    assert res.status_code == 200
    assert res.json()["status"] == "needs_confirmation"
    assert captured["args"] == ("contrib-1", "Fix bug", "Details", False)


def test_contribute_pr_confirmed_true(monkeypatch):
    captured = {}

    def fake_submit(contrib_id, title, body, confirmed, confirmed_unverified=False):
        captured["args"] = (contrib_id, title, body, confirmed)
        return {"id": contrib_id, "status": "pr_opened", "pr_url": "https://github.com/o/r/pull/1"}

    monkeypatch.setattr(contribute_api, "submit_pull_request", fake_submit)

    res = client.post(
        "/api/contribute/contrib-2/pr",
        json={"title": "Fix bug", "body": "Details", "confirmed": True},
    )

    assert res.status_code == 200
    assert res.json()["status"] == "pr_opened"
    assert captured["args"] == ("contrib-2", "Fix bug", "Details", True)


@pytest.mark.parametrize(
    "exc,expected_code",
    [
        (ContributionValidationError("Onay gerekli"), 400),
        (ContributionAuthError("Token geçersiz"), 401),
        (ContributionNotFound("Çalışma alanı yok"), 404),
        (ContributionError("PR açılamadı"), 502),
    ],
)
def test_contribute_pr_error_mapping(monkeypatch, exc, expected_code):
    monkeypatch.setattr(contribute_api, "submit_pull_request", _raiser(exc))

    res = client.post(
        "/api/contribute/contrib-3/pr",
        json={"title": "Fix bug", "body": "Details", "confirmed": True},
    )

    assert res.status_code == expected_code
    assert res.json()["detail"] == str(exc)


# --- POST /api/discover/check ---------------------------------------------------------------

def test_check_endpoint_runs_check(monkeypatch):
    from backend.api import discover as discover_api
    seen = []
    monkeypatch.setattr(discover_api, "check_repo",
                        lambda ws, name, pushed, size: seen.append((name, pushed, size)) or {"verdict": "runnable"})
    res = client.post("/api/discover/check", json={"full_name": "o/r", "pushed_at": "p", "size_kb": 10})
    assert res.status_code == 200 and res.json() == {"verdict": "runnable"}
    assert seen == [("o/r", "p", 10)]


def test_check_endpoint_rejects_bad_name(monkeypatch):
    from backend.api import discover as discover_api

    def bad(*a):
        raise ValueError("Geçersiz repo adı")
    monkeypatch.setattr(discover_api, "check_repo", bad)
    res = client.post("/api/discover/check", json={"full_name": "../x", "pushed_at": "p", "size_kb": 1})
    assert res.status_code == 400
