"""Katki kayitlari sunucu yeniden baslasa da kaybolmaz; ayni issue ikinci kez ayni kaydi kullanir;
klasor yalniz calisma alani icindeyse acilir."""
import json

import pytest

from backend.services import contribution as c, discovery


@pytest.fixture
def fake(monkeypatch, tmp_path):
    calls = {"opened": []}
    monkeypatch.setattr(c, "fork_repo", lambda o, r: {
        "full_name": "me/repo", "clone_url": "https://x/me/repo.git", "default_branch": "dev"})
    monkeypatch.setattr(c, "prepare_workspace",
                        lambda *a: {"path": str(a[5]), "branch": f"issue-{a[3]}-fix"})
    monkeypatch.setattr(c, "changed_files", lambda p: [{"status": "M", "path": "a.py"}])
    monkeypatch.setattr(c, "commit_changes", lambda p, m: "sha")
    monkeypatch.setattr(c, "push_branch", lambda p, b, token=None: None)
    monkeypatch.setattr(c, "create_pull_request",
                        lambda *a, **k: {"html_url": "https://gh/pr/1", "number": 1})
    monkeypatch.setattr(discovery, "_token", lambda: "tok")
    monkeypatch.setattr(c, "run_verification", lambda p, ch: {"status": "passed", "last_success_at": 1})
    calls["ws"] = tmp_path
    calls["store"] = tmp_path / "contributions.json"
    return calls


def _forget_memory():
    """Sunucunun yeniden baslamasini taklit eder: bellekteki kayitlar gider, disk kalir."""
    c._REGISTRY.clear()


def test_start_writes_record_to_store_file(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    saved = json.loads(fake["store"].read_text(encoding="utf-8"))
    assert [r["id"] for r in saved] == [rec["id"]]
    assert saved[0]["branch"] == "issue-7-fix" and saved[0]["status"] == "prepared"


def test_record_survives_restart(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    _forget_memory()
    assert c.get_contribution(rec["id"])["path"] == rec["path"]


def test_preview_works_after_restart(fake, monkeypatch):
    monkeypatch.setattr(c, "diff_summary", lambda p: "1 file changed")
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    _forget_memory()
    assert c.build_pr_preview(rec["id"])["branch"] == "issue-7-fix"


def test_same_issue_reuses_record(fake):
    first = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    _forget_memory()
    second = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    assert second["id"] == first["id"]
    assert len(c.list_contributions()) == 1


def test_different_issues_are_separate(fake):
    c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    c.start_contribution("owner", "repo", 8, "Other", fake["ws"])
    assert sorted(r["issue_number"] for r in c.list_contributions()) == [7, 8]


def test_pr_status_persisted(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    c.submit_pull_request(rec["id"], "T", "B", True)
    _forget_memory()
    after = c.get_contribution(rec["id"])
    assert after["status"] == "pr_opened" and after["pr_url"] == "https://gh/pr/1"


def test_restart_after_pr_keeps_pr_link(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    c.submit_pull_request(rec["id"], "T", "B", True)
    again = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    assert again["status"] == "pr_opened" and again["pr_url"] == "https://gh/pr/1"


@pytest.mark.parametrize("content", ["{broken", '{"not": "a list"}', '[1, "x", null]'])
def test_corrupt_store_is_ignored(fake, content):
    fake["store"].write_text(content, encoding="utf-8")
    assert c.list_contributions() == []
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    assert c.get_contribution(rec["id"])["issue_number"] == 7


def test_unknown_id_still_not_found(fake):
    with pytest.raises(c.ContributionNotFound):
        c.get_contribution("nope")


def test_open_folder_uses_opener(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    (fake["ws"] / "contrib-owner-repo-7").mkdir()
    opened = []
    out = c.open_contribution_folder(rec["id"], fake["ws"], opener=opened.append)
    assert opened == [rec["path"]] and out == {"path": rec["path"]}


def test_open_folder_refuses_path_outside_workspace(fake, tmp_path_factory):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    rec["path"] = str(tmp_path_factory.mktemp("elsewhere"))
    opened = []
    with pytest.raises(c.ContributionValidationError):
        c.open_contribution_folder(rec["id"], fake["ws"], opener=opened.append)
    assert opened == []


def test_open_folder_missing_on_disk(fake):
    rec = c.start_contribution("owner", "repo", 7, "Fix", fake["ws"])
    opened = []
    with pytest.raises(c.ContributionNotFound):
        c.open_contribution_folder(rec["id"], fake["ws"], opener=opened.append)
    assert opened == []
