import base64
import subprocess
from types import SimpleNamespace

import pytest

from backend.services import contribution as c


def run(args, cwd=None):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True, encoding="utf-8").stdout


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in ("GIT_AUTHOR", "GIT_COMMITTER"):
        monkeypatch.setenv(f"{k}_NAME", "Test")
        monkeypatch.setenv(f"{k}_EMAIL", "test@example.com")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    up, fork = tmp_path / "upstream.git", tmp_path / "fork.git"
    for r in (up, fork):
        run(["-c", "init.defaultBranch=main", "init", "--bare", str(r)])
    seed = tmp_path / "seed"
    run(["-c", "init.defaultBranch=main", "init", str(seed)])
    (seed / "README.md").write_text("hi\n")
    run(["add", "-A"], str(seed))
    run(["commit", "-m", "init"], str(seed))
    run(["push", str(up), "main"], str(seed))
    run(["push", str(fork), "main"], str(seed))
    return SimpleNamespace(up=up, fork=fork, dest=tmp_path / "work")


def prep(env):
    return c.prepare_workspace(str(env.fork), str(env.up), "main", 7, "Fix Bug", env.dest)


def test_slug_turkish():
    assert c.branch_name(1, "Çok ĞÜZEL İşlem ıspanak Öğrenci Şeker") == \
        "issue-1-cok-guzel-islem-ispanak-ogrenci-seker"


def test_slug_special_chars_and_accents():
    assert c.branch_name(2, "  Fix: crash!! (v2.0) café ") == "issue-2-fix-crash-v2-0-cafe"


def test_slug_limit_40_and_trailing_dash():
    s = c.branch_name(3, "a" * 39 + " bbbb")
    assert s == "issue-3-" + "a" * 39
    assert len(c.branch_name(3, "x" * 100)) == len("issue-3-") + 40


def test_slug_empty_and_symbols():
    assert c.branch_name(4, "") == "issue-4"
    assert c.branch_name(5, "!!! ??? ***") == "issue-5"


def test_prepare_workspace(env):
    res = prep(env)
    assert res == {"path": str(env.dest), "branch": "issue-7-fix-bug"}
    d = str(env.dest)
    assert run(["remote", "get-url", "upstream"], d).strip() == str(env.up)
    assert run(["branch", "--show-current"], d).strip() == "issue-7-fix-bug"


def test_second_call_does_not_reclone(env):
    prep(env)
    (env.dest / "marker.txt").write_text("x")
    assert prep(env)["branch"] == "issue-7-fix-bug"
    assert (env.dest / "marker.txt").exists()


def test_changed_files_and_diff(env):
    prep(env)
    (env.dest / "README.md").write_text("changed\n")
    (env.dest / "sub").mkdir()
    (env.dest / "sub" / "new.txt").write_text("n")
    files = c.changed_files(env.dest)
    assert {"status": "M", "path": "README.md"} in files
    assert {"status": "??", "path": "sub/new.txt"} in files
    assert "README.md" in c.diff_summary(env.dest)


def test_empty_commit_rejected(env):
    prep(env)
    with pytest.raises(c.ContributionError):
        c.commit_changes(env.dest, "nothing")


def test_commit_and_real_push(env):
    prep(env)
    (env.dest / "a.txt").write_text("a")
    sha = c.commit_changes(env.dest, "add a")
    assert len(sha) == 40
    c.push_branch(env.dest, "issue-7-fix-bug")
    out = run(["--git-dir", str(env.fork), "branch", "--list"])
    assert "issue-7-fix-bug" in out


def fake(returncode=0, stderr=""):
    calls = []

    envs = []

    def runner(cmd, **kw):
        calls.append(cmd)
        envs.append(kw.get("env"))
        return SimpleNamespace(returncode=returncode, stdout="", stderr=stderr)

    runner.calls = calls
    runner.envs = envs
    return runner


def test_push_with_token_header_and_no_leak(env):
    prep(env)
    token = "ghp_SECRETTOKEN123"
    b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    r = fake()
    c.push_branch(env.dest, "issue-7-fix-bug", token=token, runner=r)
    assert r.calls[0] == ["git", "push", "-u", "origin", "issue-7-fix-bug"]
    git_env = r.envs[0]
    assert git_env["GIT_CONFIG_KEY_0"] == "http.extraheader"
    assert git_env["GIT_CONFIG_VALUE_0"] == f"AUTHORIZATION: basic {b64}"
    url = run(["remote", "get-url", "origin"], str(env.dest))
    cfg = (env.dest / ".git" / "config").read_text()
    for blob in (url, cfg):
        assert token not in blob and b64 not in blob


def test_push_error_masks_token(env):
    token = "ghp_SECRETTOKEN123"
    b64 = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    r = fake(1, f"fatal: auth failed {token} {b64}")
    with pytest.raises(c.ContributionError) as ei:
        c.push_branch(env.dest, "b", token=token, runner=r)
    assert token not in str(ei.value) and b64 not in str(ei.value)


# --- Repo Runner'in kendi dosyalari katkiya (PR'a) girmez ---------------------------------

def test_meta_file_not_listed_as_change(env):
    prep(env)
    (env.dest / ".repo-runner-meta.json").write_text("{}")
    assert c.changed_files(env.dest) == []


def test_meta_file_alone_is_not_committable(env):
    prep(env)
    (env.dest / ".repo-runner-meta.json").write_text("{}")
    with pytest.raises(c.ContributionError):
        c.commit_changes(env.dest, "nothing real")


def test_commit_excludes_meta_file(env):
    prep(env)
    (env.dest / ".repo-runner-meta.json").write_text("{}")
    (env.dest / "a.txt").write_text("a")
    c.commit_changes(env.dest, "add a")
    committed = run(["show", "--name-only", "--format=", "HEAD"], str(env.dest)).split()
    assert committed == ["a.txt"]


def test_meta_file_excluded_in_existing_clone(env):
    """Bu duzeltmeden once hazirlanmis klonlarda da (info/exclude yok) dosya disarida kalir."""
    prep(env)
    exclude = env.dest / ".git" / "info" / "exclude"
    exclude.write_text("")
    (env.dest / ".repo-runner-meta.json").write_text("{}")
    assert c.changed_files(env.dest) == []


def test_runner_artifacts_ignored_in_contribution_clone(env):
    """Katki klasoru Runner'da calistirilinca olusan .venv, node_modules ve .env PR'a girmez."""
    prep(env)
    (env.dest / ".venv").mkdir()
    (env.dest / ".venv" / "pyvenv.cfg").write_text("x")
    (env.dest / "node_modules").mkdir()
    (env.dest / "node_modules" / "m.js").write_text("x")
    (env.dest / ".env").write_text("API_KEY=secret")
    assert c.changed_files(env.dest) == []


def test_exclude_entries_written_once(env):
    prep(env)
    prep(env)
    lines = (env.dest / ".git" / "info" / "exclude").read_text().splitlines()
    assert lines.count(".venv/") == 1 and lines.count(".env") == 1
