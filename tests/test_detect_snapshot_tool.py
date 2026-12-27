"""Tests for tools/detect_snapshot.py (read-only detection snapshot over local clones)."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from backend.services import detector as detector_mod
from backend.services.repo_manager import INCOMPLETE_CLONE_MARKER

_TOOL = Path(__file__).resolve().parent.parent / "tools" / "detect_snapshot.py"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("detect_snapshot_tool_under_test", _TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    yield mod
    sys.modules.pop(spec.name, None)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    r = tmp_path / "clones"
    flask = r / "flask-demo"
    (flask / ".git").mkdir(parents=True)
    (flask / "app.py").write_text(
        "from flask import Flask\napp = Flask(__name__)\n\n@app.route('/')\ndef index():\n    return 'hi'\n",
        encoding="utf-8")
    (flask / "requirements.txt").write_text("flask\n", encoding="utf-8")
    go = r / "go-demo"
    (go / ".git").mkdir(parents=True)
    (go / "go.mod").write_text("module example.com/godemo\n\ngo 1.22\n", encoding="utf-8")
    (go / "main.go").write_text(
        'package main\n\nimport "net/http"\n\nfunc main() {\n\thttp.ListenAndServe(":8080", nil)\n}\n',
        encoding="utf-8")
    (r / "not-a-repo").mkdir()
    return r


def _by_repo(data: dict) -> dict:
    return {r["repo"]: r for r in data["depolar"]}


def test_schema_fields_present_with_real_detector(tool, root, tmp_path):
    out = tmp_path / "snap.json"
    data = tool.run_snapshot([root], out, echo=False)
    assert out.exists() and json.loads(out.read_text(encoding="utf-8")) == data
    assert set(data) >= {"olusturma", "kokler", "ozet", "depolar"}
    recs = _by_repo(data)
    assert set(recs) == {"flask-demo", "go-demo"}  # folder without .git ignored
    for rec in recs.values():
        assert set(tool.RECORD_FIELDS) <= set(rec)
        assert rec["durum"] == "ok" and rec["hata"] is None
        assert rec["root"] == "clones"
        assert isinstance(rec["fix_notes"], list) and isinstance(rec["services_count"], int)
        assert rec["run_command"] is None or len(rec["run_command"]) <= tool.RUN_COMMAND_MAX
    assert recs["flask-demo"]["framework"] == "flask"
    assert recs["go-demo"]["framework"].startswith("go")
    assert data["ozet"]["toplam"] == 2 and data["ozet"]["ok"] == 2


def test_analyze_crash_records_error_without_aborting(tool, root, tmp_path, monkeypatch):
    real = detector_mod.StackDetector.analyze

    def boom(self, repo_dir, port=8000):
        if Path(repo_dir).name == "flask-demo":
            raise RuntimeError("sentetik çöküş")
        return real(self, repo_dir, port)

    monkeypatch.setattr(detector_mod.StackDetector, "analyze", boom)
    data = tool.run_snapshot([root], tmp_path / "snap.json", echo=False)
    recs = _by_repo(data)
    assert recs["flask-demo"]["durum"] == "hata"
    assert "RuntimeError" in recs["flask-demo"]["hata"] and "sentetik" in recs["flask-demo"]["hata"]
    assert recs["go-demo"]["durum"] == "ok"
    assert data["ozet"]["hata"] == 1 and data["ozet"]["ok"] == 1


def test_incomplete_clone_is_skipped_not_analyzed(tool, root, tmp_path, monkeypatch):
    (root / "go-demo" / INCOMPLETE_CLONE_MARKER).write_bytes(b"")
    seen = []
    real = detector_mod.StackDetector.analyze

    def spy(self, repo_dir, port=8000):
        seen.append(Path(repo_dir).name)
        return real(self, repo_dir, port)

    monkeypatch.setattr(detector_mod.StackDetector, "analyze", spy)
    data = tool.run_snapshot([root], tmp_path / "snap.json", echo=False)
    recs = _by_repo(data)
    assert recs["go-demo"]["durum"] == "atlandı" and recs["go-demo"]["framework"] is None
    assert "go-demo" not in seen and "flask-demo" in seen
    assert data["ozet"]["atlandı"] == 1


def test_timeout_records_timeout_status(tool, root, tmp_path, monkeypatch):
    import threading
    gate = threading.Event()

    def slow(self, repo_dir, port=8000):
        gate.wait(5)
        raise RuntimeError("late")

    monkeypatch.setattr(detector_mod.StackDetector, "analyze", slow)
    try:
        data = tool.run_snapshot([root / "go-demo"], tmp_path / "snap.json", timeout_s=0.2, echo=False)
    finally:
        gate.set()
    rec = data["depolar"][0]
    assert rec["durum"] == "zaman aşımı" and "timeout" in rec["hata"]


def test_output_has_no_absolute_home_or_tmp_path(tool, root, tmp_path, monkeypatch):
    def leaky(self, repo_dir, port=8000):
        raise RuntimeError(f"cannot read {Path(repo_dir) / 'x.txt'} under {Path.home()}")

    monkeypatch.setattr(detector_mod.StackDetector, "analyze", leaky)
    out = tmp_path / "snap.json"
    tool.run_snapshot([root], out, echo=False)
    text = out.read_text(encoding="utf-8").lower()
    unescaped = text.replace("\\\\", "\\")
    for p in (str(Path.home()), str(tmp_path), str(root)):
        for v in (p, p.replace("\\", "/")):
            assert v.lower() not in unescaped
    assert "<path>" in text or "<home>" in text
    assert json.loads(out.read_text(encoding="utf-8"))["ozet"]["hata"] == 2
