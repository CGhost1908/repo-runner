"""Fix #919: ayni repo+commit tekrarinda gunluk ezilmez; `log_path` once, alan yoksa eski yol (ag yok)."""
from types import SimpleNamespace

import pytest

from tools.trials import loop
from tools.trials.classify import log_stem, record_log_file, unique_log_name
from tools.trials.phases import record_phase_table
from tools.trials.report import record_log_text

MARK = "[PHASE] health start t=+1.0\n[PHASE] health end t=+3.0"


def _rec(at):
    return {"repo": "own/repo", "commit": "abc1234", "at": at}


def _save(rec, text):
    object.__new__(loop.Trial)._save_log(rec, text.split("\n"))


def test_two_runs_same_repo_commit_keep_both_logs(tmp_path):
    a, b = _rec(1000.4), _rec(2000.9)
    _save(a, "birinci kosu")
    _save(b, "ikinci kosu")
    assert a["log_path"] != b["log_path"]
    assert (tmp_path / "own__repo__abc1234__1000.log").read_text() == "birinci kosu"
    assert (tmp_path / "own__repo__abc1234__2000.log").read_text() == "ikinci kosu"
    assert unique_log_name(a).startswith(log_stem(a) + "__")


def test_record_with_log_path_reads_that_file(tmp_path):
    rec = _rec(5.0)
    _save(rec, MARK)
    (tmp_path / "own__repo__abc1234.log").write_text("eski dosya", encoding="utf-8")
    assert record_log_file(rec, tmp_path) == tmp_path / "own__repo__abc1234__5.log"
    assert record_log_text(rec, tmp_path) == MARK
    assert record_phase_table(rec, tmp_path)["phases"][0]["seconds"] == 2.0


def test_legacy_record_without_log_path_uses_old_path(tmp_path):
    rec = _rec(5.0)
    (tmp_path / "own__repo__abc1234.log").write_text(MARK, encoding="utf-8")
    assert "log_path" not in rec
    assert record_log_file(rec, tmp_path) == tmp_path / "own__repo__abc1234.log"
    assert record_log_text(rec, tmp_path) == MARK
    assert record_phase_table(rec, tmp_path)["last_t"] == 3.0
    assert record_log_text({"repo": "x/y", "commit": "z", "at": 1}, tmp_path) is None


class _Client:
    def __init__(self, st):
        self.st = st

    def post(self, path, **kw):
        return SimpleNamespace(json=lambda: {"run_id": "x"})

    def get(self, path, **kw):
        return SimpleNamespace(json=lambda: self.st)


@pytest.mark.parametrize("healthy,verdict", [(True, "success"), (False, "fail")])
def test_success_and_fail_branches_write_log_and_log_path(tmp_path, monkeypatch, healthy, verdict):
    monkeypatch.setattr(loop, "POLL_S", 0)
    monkeypatch.setattr(loop, "root_statuses", lambda s, p: {})
    st = {"is_healthy": healthy, "status": "running" if healthy else "failed", "framework": "rails",
          "port": 8308, "ports": [8308], "services": [{"role": "web", "port": 8308}],
          "logs": ["[SUCCESS] Application is live"] if healthy else ["[ERROR] Application process exited unexpectedly"]}
    trial = object.__new__(loop.Trial)
    trial.c, trial.port = _Client(st), 8308
    rec = trial._run({"repo": "a/b", "commit": "c", "at": 42.7}, "https://github.com/a/b", {})
    assert rec["verdict"] == verdict
    assert rec["log_path"] == str(tmp_path / "a__b__c__42.log")
    assert (tmp_path / "a__b__c__42.log").is_file()
