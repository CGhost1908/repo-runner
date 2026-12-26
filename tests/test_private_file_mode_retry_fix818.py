"""Fix #818: gizli dosyanin erisimi gercekten daraltilir, sonra izin denetimi gecer (shipkeepdev/shipkeep)."""
import inspect
import os
import shutil
import subprocess

import pytest

from backend.services import private_file_mode_retry as rule

windows = pytest.mark.skipif(os.name != "nt", reason="NTFS erisim listesi")
LINE = ("control plane failed to start: key-encryption key: ./deploy/dev/secrets/kek is readable by group or others; "
        "set its mode to 0400 (current 444)")
CMD = {"run_command": "pnpm dev", "install_command": "x"}


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.setattr(rule.Path, "home", staticmethod(lambda: tmp_path / "home"))
    kek = tmp_path / "repo" / "deploy" / "dev" / "secrets" / "kek"
    kek.parent.mkdir(parents=True)
    kek.write_bytes(b"k" * 32)
    return tmp_path / "repo"


@windows
def test_access_is_narrowed_for_real_and_node_sees_a_private_file(repo):
    kek = repo / "deploy" / "dev" / "secrets" / "kek"
    subprocess.run(["icacls", str(kek), "/grant", "*S-1-5-32-545:R"], capture_output=True, check=True)  # yerel Users grubu
    assert not rule.only_owner_can_read(kek)
    run = {}
    out = rule.plan_retry(run, [LINE], CMD, repo)
    assert out["run_command"] == "pnpm dev" and out["install_command"] is None
    assert rule.only_owner_can_read(kek) and kek.read_bytes() == b"k" * 32
    assert rule.plan_retry(run, [LINE], CMD, repo) is None
    if not shutil.which("node"):
        pytest.skip("node yok")
    (repo / "other").write_text("x", encoding="utf-8")
    code = ("import {stat} from 'node:fs/promises'; import {statSync} from 'node:fs'; const f='./deploy/dev/secrets/kek';"
            "console.log((await stat(f)).mode & 0o077, statSync(f).mode & 0o077, (statSync('other').mode & 0o077) !== 0, statSync(f).isFile())")
    seen = subprocess.run(["node", "--input-type=module", "-e", code], cwd=repo, capture_output=True, text=True, check=True,
                          env={**os.environ, **run["retry_env"]})
    assert seen.stdout.split() == ["0", "0", "true", "true"]


def test_only_files_inside_the_repo_are_considered(repo):
    outside = repo.parent / "id_rsa"
    outside.write_text("x", encoding="utf-8")
    assert rule.named_files(["../id_rsa is readable by group or others"], repo) == []
    assert rule.named_files(["./missing is readable by others"], repo) == []
    assert [p.name for p in rule.named_files([LINE], repo)] == ["kek"]


@windows
def test_not_applied_when_access_cannot_be_narrowed(repo, monkeypatch):
    monkeypatch.setattr(rule, "only_owner_can_read", lambda path: False)
    run = {}
    assert rule.plan_retry(run, [LINE], CMD, repo) is None and run == {}


def test_other_messages_and_containers_are_left_alone(repo):
    assert rule.plan_retry({}, ["the page is readable"], CMD, repo) is None
    assert rule.plan_retry({}, [LINE], {"run_command": "docker run x"}, repo) is None


def test_rule_is_wired_into_the_retry_chain():
    from backend.api import routes
    assert "_try_private_file_mode_retry,  # Fix #818" in inspect.getsource(routes)


def test_message_far_before_the_log_tail_is_still_found_fix819(repo):
    """shipkeep 6da2257: kek iletisi son satirlardan ~280 satir once; uzun yol dokumu iletiyi kuyruktan itiyordu."""
    lines = ["start"] + [LINE] + ['{"level":30,"msg":"Mapped route"}'] * 300 + ["[NX] Process exited with code 1"]
    assert [p.name for p in rule.named_files(lines, repo)] == ["kek"]
    assert rule.named_files(['{"level":30}'] * 300, repo) == []
