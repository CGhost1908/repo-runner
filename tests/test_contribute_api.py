import pytest
from fastapi.testclient import TestClient

from backend.api import contribute as api
from backend.main import app
from backend.services.contribution import (
    ContributionAuthError, ContributionError, ContributionNotFound, ContributionValidationError)

client = TestClient(app)
START = {"owner": "o", "repo": "r", "issue_number": 1, "issue_title": "T"}


def _raiser(exc):
    def f(*a, **k):
        raise exc
    return f


def test_happy_flow(monkeypatch):
    monkeypatch.setattr(api, "start_contribution", lambda *a: {"id": "abc", "status": "prepared"})
    monkeypatch.setattr(api, "build_pr_preview", lambda i: {"title": "T", "body": "Fixes o/r#1"})
    monkeypatch.setattr(api, "submit_pull_request",
                        lambda i, t, b, c, confirmed_unverified=False: {"id": i, "status": "pr_opened", "pr_url": "u"})
    assert client.post("/api/contribute/start", json=START).json()["id"] == "abc"
    assert client.get("/api/contribute/abc/preview").json()["body"].startswith("Fixes")
    res = client.post("/api/contribute/abc/pr", json={"title": "T", "body": "B", "confirmed": True})
    assert res.status_code == 200 and res.json()["status"] == "pr_opened"


def test_invalid_owner():
    assert client.post("/api/contribute/start", json={**START, "owner": "a/b"}).status_code == 400


@pytest.mark.parametrize("exc,code", [
    (ContributionAuthError("auth"), 401),
    (ContributionNotFound("nf"), 404),
    (ContributionValidationError("Onay gerekli"), 400),
    (ContributionError("boom"), 502),
])
def test_error_mapping(monkeypatch, exc, code):
    monkeypatch.setattr(api, "submit_pull_request", _raiser(exc))
    res = client.post("/api/contribute/x/pr", json={"title": "T", "body": "B", "confirmed": False})
    assert res.status_code == code and res.json()["detail"] == str(exc)


def test_preview_unknown_id(monkeypatch):
    monkeypatch.setattr(api, "build_pr_preview", _raiser(ContributionNotFound("yok")))
    assert client.get("/api/contribute/zzz/preview").status_code == 404


# --- Katki kayitlarinin listesi ve klasor acma ---------------------------------------------

def test_list_contributions(monkeypatch):
    monkeypatch.setattr(api, "list_contributions", lambda: [{"id": "abc", "issue_number": 1}])
    res = client.get("/api/contribute")
    assert res.status_code == 200 and res.json() == [{"id": "abc", "issue_number": 1}]


def test_open_folder(monkeypatch):
    seen = []
    monkeypatch.setattr(api, "open_contribution_folder",
                        lambda i, ws: seen.append(i) or {"path": "/w/contrib-o-r-1"})
    res = client.post("/api/contribute/abc/open")
    assert res.status_code == 200 and res.json() == {"path": "/w/contrib-o-r-1"} and seen == ["abc"]


@pytest.mark.parametrize("exc,code", [
    (ContributionNotFound("yok"), 404),
    (ContributionValidationError("disarida"), 400),
])
def test_open_folder_errors(monkeypatch, exc, code):
    monkeypatch.setattr(api, "open_contribution_folder", _raiser(exc))
    assert client.post("/api/contribute/abc/open").status_code == code


def test_pr_passes_unverified_confirmation(monkeypatch):
    seen = []
    monkeypatch.setattr(api, "submit_pull_request",
                        lambda i, t, b, c, confirmed_unverified=False: seen.append(confirmed_unverified) or {"id": i})
    client.post("/api/contribute/x/pr", json={"title": "T", "body": "B", "confirmed": True,
                                              "confirmed_unverified": True})
    client.post("/api/contribute/x/pr", json={"title": "T", "body": "B", "confirmed": True})
    assert seen == [True, False]
