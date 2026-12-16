import pytest

from backend.services import contribution as c, discovery


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls = {"push": [], "pr": [], "commit": [], "prepare": [], "changed": [{"status": "M", "path": "a.py"}]}
    monkeypatch.setattr(c, "fork_repo", lambda o, r: {
        "full_name": "me/repo", "clone_url": "https://x/me/repo.git", "default_branch": "dev"})

    def prep(*a):
        calls["prepare"].append(a)
        return {"path": str(a[5]), "branch": "issue-7-fix"}

    monkeypatch.setattr(c, "prepare_workspace", prep)
    monkeypatch.setattr(c, "changed_files", lambda p: calls["changed"])
    monkeypatch.setattr(c, "diff_summary", lambda p: "1 file changed")
    monkeypatch.setattr(c, "commit_changes", lambda p, m: calls["commit"].append(m) or "sha")
    monkeypatch.setattr(c, "push_branch", lambda p, b, token=None: calls["push"].append((b, token)))
    monkeypatch.setattr(c, "create_pull_request",
                        lambda *a, **k: calls["pr"].append(k) or {"html_url": "https://gh/pr/1", "number": 1})
    monkeypatch.setattr(discovery, "_token", lambda: "tok")
    # Dogrulama ayri dosyada test edilir; burada proje calistirilmis kabul edilir.
    monkeypatch.setattr(c, "run_verification", lambda p, ch: {"status": "passed", "last_success_at": 1})
    calls["ws"] = tmp_path
    return calls


def _start(fake):
    return c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])


def test_start_record(fake):
    r = _start(fake)
    assert len(r["id"]) == 32
    assert (r["owner"], r["repo"], r["issue_number"], r["issue_title"]) == ("owner", "repo", 7, "Fix")
    assert r["fork_full_name"] == "me/repo" and r["base"] == "dev"
    assert r["branch"] == "issue-7-fix" and r["status"] == "prepared" and r["pr_url"] is None
    assert r["path"].endswith("contrib-owner-repo-7")
    assert fake["prepare"][0][1] == "https://github.com/owner/repo.git"
    assert c.get_contribution(r["id"]) is r


def test_preview_body(fake):
    p = c.build_pr_preview(_start(fake)["id"])
    assert p["body"].startswith("Fixes owner/repo#7")
    assert p["title"] == "Fix" and p["base"] == "dev" and p["branch"] == "issue-7-fix"
    assert p["changed_files"] == fake["changed"] and p["diff_summary"] == "1 file changed"


def test_unconfirmed_rejected(fake):
    r = _start(fake)
    with pytest.raises(c.ContributionError, match="Onay gerekli"):
        c.submit_pull_request(r["id"], "t", "b", False)
    assert fake["push"] == [] and fake["pr"] == [] and fake["commit"] == []


def test_empty_changes_rejected(fake):
    r = _start(fake)
    fake["changed"] = []
    with pytest.raises(c.ContributionValidationError):
        c.submit_pull_request(r["id"], "t", "b", True)
    assert fake["push"] == [] and fake["pr"] == []


def test_submit_success(fake):
    r = _start(fake)
    out = c.submit_pull_request(r["id"], "T", "B", True)
    assert fake["commit"] == ["T"] and fake["push"] == [("issue-7-fix", "tok")]
    k = fake["pr"][0]
    assert k["head"] == "me:issue-7-fix" and k["base"] == "dev"
    assert out["status"] == "pr_opened" and out["pr_url"] == "https://gh/pr/1"


def test_unknown_id():
    with pytest.raises(c.ContributionNotFound):
        c.get_contribution("nope")
