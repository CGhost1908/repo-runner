import json

import httpx
import pytest

from backend.services import contribution, discovery

FORK = {"full_name": "me/proj", "clone_url": "https://github.com/me/proj.git", "default_branch": "main"}


@pytest.fixture(autouse=True)
def fake_token(monkeypatch):
    monkeypatch.setattr(discovery, "_token", lambda: "fake-token")


def make_client(handler):
    return httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(handler))


def test_get_authenticated_user():
    def handler(req):
        if req.method == "GET" and req.url.path == "/user":
            return httpx.Response(200, json={"login": "me"})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    assert contribution.get_authenticated_user(make_client(handler)) == "me"


def test_fork_202_then_polls_until_ready():
    gets = iter([404, 404, 200])
    calls = []

    def handler(req):
        if req.method == "POST" and req.url.path == "/repos/up/proj/forks":
            return httpx.Response(202, json={"owner": {"login": "me"}})
        if req.method == "GET" and req.url.path == "/repos/me/proj":
            code = next(gets)
            return httpx.Response(code, json=FORK if code == 200 else {"message": "Not Found"})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    waits = []
    result = contribution.fork_repo("up", "proj", make_client(handler), wait=waits.append)
    assert result == FORK
    assert len(waits) == 3
    assert calls == []


def test_fork_existing_returns_immediately():
    def handler(req):
        if req.method == "POST" and req.url.path == "/repos/up/proj/forks":
            return httpx.Response(200, json=FORK)
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    waits = []
    assert contribution.fork_repo("up", "proj", make_client(handler), wait=waits.append) == FORK
    assert waits == []


def test_fork_poll_limit_exceeded():
    def handler(req):
        if req.method == "POST" and req.url.path == "/repos/up/proj/forks":
            return httpx.Response(202, json={"owner": {"login": "me"}})
        if req.method == "GET" and req.url.path == "/repos/me/proj":
            return httpx.Response(404, json={"message": "Not Found"})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    waits = []
    with pytest.raises(contribution.ContributionError):
        contribution.fork_repo("up", "proj", make_client(handler), wait=waits.append, max_polls=3)
    assert len(waits) == 3


def test_missing_token_raises_auth_error(monkeypatch):
    monkeypatch.setattr(discovery, "_token", lambda: None)

    def handler(req):
        raise AssertionError("no request expected")

    with pytest.raises(contribution.ContributionAuthError) as exc:
        contribution.get_authenticated_user(make_client(handler))
    assert "GITHUB_TOKEN ayarlayın ya da gh auth login çalıştırın" in str(exc.value)


def test_create_pull_request_body_and_result():
    seen = {}

    def handler(req):
        if req.method == "POST" and req.url.path == "/repos/up/proj/pulls":
            seen.update(json.loads(req.content))
            return httpx.Response(201, json={"html_url": "https://github.com/up/proj/pull/7", "number": 7})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    result = contribution.create_pull_request("up", "proj", "me:fix", "main", "Fix", "Body", make_client(handler))
    assert seen == {"head": "me:fix", "base": "main", "title": "Fix", "body": "Body"}
    assert result == {"html_url": "https://github.com/up/proj/pull/7", "number": 7}


def test_pull_request_422_includes_github_message():
    def handler(req):
        if req.method == "POST" and req.url.path == "/repos/up/proj/pulls":
            return httpx.Response(422, json={"message": "A pull request already exists"})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    with pytest.raises(contribution.ContributionError, match="A pull request already exists"):
        contribution.create_pull_request("up", "proj", "me:fix", "main", "t", "b", make_client(handler))


def test_401_raises_contribution_error():
    def handler(req):
        if req.method == "GET" and req.url.path == "/user":
            return httpx.Response(401, json={"message": "Bad credentials"})
        raise AssertionError(f"unexpected {req.method} {req.url.path}")

    with pytest.raises(contribution.ContributionError, match="401"):
        contribution.get_authenticated_user(make_client(handler))
