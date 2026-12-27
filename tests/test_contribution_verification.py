"""PR'dan once dogrulama: proje son degisiklikten sonra Repo Runner'da saglik kontrolunu gecti mi?"""
import json
import os
import time

import pytest

from backend.services import contribution as c, discovery
from backend.services.project_meta import META_FILENAME, ProjectMetaManager


def write_meta(path, **fields):
    (path / META_FILENAME).write_text(json.dumps({"repo_name": "r", "repo_owner": "o", **fields}),
                                      encoding="utf-8")


def touch(path, name, at):
    f = path / name
    f.write_text("x", encoding="utf-8")
    os.utime(f, (at, at))
    return {"status": "M", "path": name}


# --- ProjectMetaManager: son basarili calistirma zamani ------------------------------------

def test_success_records_last_success_at(tmp_path):
    (tmp_path / "a.py").write_text("x")
    before = time.time()
    meta = ProjectMetaManager.record_run_result(tmp_path, "SUCCESS")
    assert meta["last_success_at"] >= before


def test_stop_keeps_last_success_at(tmp_path):
    (tmp_path / "a.py").write_text("x")
    ok = ProjectMetaManager.record_run_result(tmp_path, "SUCCESS")["last_success_at"]
    stopped = ProjectMetaManager.record_run_result(tmp_path, "STOPPED")
    assert stopped["last_run_status"] == "STOPPED" and stopped["last_success_at"] == ok


# --- run_verification ----------------------------------------------------------------------

def test_never_run(tmp_path):
    changed = [touch(tmp_path, "a.py", 1000)]
    assert c.run_verification(tmp_path, changed)["status"] == "never"


def test_passed_when_success_after_changes(tmp_path):
    changed = [touch(tmp_path, "a.py", 1000)]
    write_meta(tmp_path, last_run_status="STOPPED", last_run_at=3000, last_success_at=2000)
    out = c.run_verification(tmp_path, changed)
    assert out["status"] == "passed" and out["last_success_at"] == 2000


def test_stale_when_changed_after_success(tmp_path):
    changed = [touch(tmp_path, "a.py", 3000)]
    write_meta(tmp_path, last_run_status="STOPPED", last_run_at=2500, last_success_at=2000)
    assert c.run_verification(tmp_path, changed)["status"] == "stale"


def test_failed_when_latest_run_failed(tmp_path):
    changed = [touch(tmp_path, "a.py", 1000)]
    write_meta(tmp_path, last_run_status="FAILED", last_run_at=3000, last_success_at=2000)
    assert c.run_verification(tmp_path, changed)["status"] == "failed"


def test_failed_without_any_success(tmp_path):
    changed = [touch(tmp_path, "a.py", 1000)]
    write_meta(tmp_path, last_run_status="FAILED", last_run_at=3000)
    assert c.run_verification(tmp_path, changed)["status"] == "failed"


def test_deleted_file_counts_as_change_now(tmp_path):
    write_meta(tmp_path, last_run_status="SUCCESS", last_run_at=2000, last_success_at=2000)
    out = c.run_verification(tmp_path, [{"status": "D", "path": "gone.py"}])
    assert out["status"] == "stale"


def test_synthesized_meta_is_not_trusted(tmp_path):
    """get_meta, .venv gorurse SUCCESS uydurur; dogrulama yalniz gercek kayda bakar."""
    (tmp_path / ".venv").mkdir()
    changed = [touch(tmp_path, "a.py", 1000)]
    assert c.run_verification(tmp_path, changed)["status"] == "never"


def test_corrupt_meta_is_never(tmp_path):
    (tmp_path / META_FILENAME).write_text("{bad", encoding="utf-8")
    changed = [touch(tmp_path, "a.py", 1000)]
    assert c.run_verification(tmp_path, changed)["status"] == "never"


# --- preview ve PR ---------------------------------------------------------------------------

@pytest.fixture
def started(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "fork_repo", lambda o, r: {
        "full_name": "me/repo", "clone_url": "https://x/me/repo.git", "default_branch": "dev"})

    def prep(*a):
        a[5].mkdir(parents=True, exist_ok=True)
        return {"path": str(a[5]), "branch": "issue-7-fix"}

    monkeypatch.setattr(c, "prepare_workspace", prep)
    monkeypatch.setattr(c, "changed_files", lambda p: [{"status": "M", "path": "a.py"}])
    monkeypatch.setattr(c, "diff_summary", lambda p: "1 file changed")
    pushes = []
    monkeypatch.setattr(c, "commit_changes", lambda p, m: "sha")
    monkeypatch.setattr(c, "push_branch", lambda p, b, token=None: pushes.append(b))
    monkeypatch.setattr(c, "create_pull_request",
                        lambda *a, **k: {"html_url": "https://gh/pr/1", "number": 1})
    monkeypatch.setattr(discovery, "_token", lambda: "tok")
    rec = c.start_contribution("owner", "repo", 7, "Fix", tmp_path)
    return rec, pushes


def test_preview_includes_verification(started):
    rec, _ = started
    assert c.build_pr_preview(rec["id"])["verification"]["status"] == "never"


def test_unverified_pr_needs_extra_confirmation(started):
    rec, pushes = started
    with pytest.raises(c.ContributionValidationError, match="çalıştır"):
        c.submit_pull_request(rec["id"], "T", "B", True)
    assert pushes == []


def test_unverified_pr_allowed_when_user_accepts(started):
    rec, pushes = started
    out = c.submit_pull_request(rec["id"], "T", "B", True, confirmed_unverified=True)
    assert out["status"] == "pr_opened" and pushes == ["issue-7-fix"]


def test_verified_pr_needs_no_extra_confirmation(started, monkeypatch):
    rec, pushes = started
    monkeypatch.setattr(c, "run_verification", lambda p, ch: {"status": "passed", "last_success_at": 1})
    assert c.submit_pull_request(rec["id"], "T", "B", True)["status"] == "pr_opened"
