"""Fix #105 (Acik is 31): scan_ai_requirements YAML taramasi sinirli ve SKIP_DIRS budamali."""
import os
from pathlib import Path

import pytest

import backend.services.detector_ai as dai
from backend.services.detector import StackDetector
from backend.services.detector_ai import AiScanMixin, MAX_YAML_BYTES, MAX_YAML_FILES, YAML_SKIP_DIRS


@pytest.fixture(autouse=True)
def _no_local_ollama(monkeypatch):
    monkeypatch.setattr(AiScanMixin, "_get_local_ollama_state", lambda self: (False, False, set()))


class _ReadSpy:
    """Modul icindeki open() ve Path.read_text cagrilarini YAML icin sayar; okunan karakteri kaydeder."""

    def __init__(self, monkeypatch, deny=()):
        self.opened: list[str] = []
        self.read_chars: dict[str, int] = {}
        self.deny = set(deny)
        real_open = open
        real_read_text = Path.read_text
        spy = self

        class _FH:
            def __init__(self, fh, key):
                self._fh, self._key = fh, key

            def read(self, *a):
                data = self._fh.read(*a)
                spy.read_chars[self._key] = spy.read_chars.get(self._key, 0) + len(data)
                return data

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self._fh.close()
                return False

        def fake_open(path, *a, **kw):
            key = Path(path).as_posix()
            if dai._is_yaml_name(key):
                spy.opened.append(key)
                if Path(path).name in spy.deny:
                    raise PermissionError(13, "denied", str(path))
                return _FH(real_open(path, *a, **kw), key)
            return real_open(path, *a, **kw)

        def fake_read_text(self_path, *a, **kw):
            if dai._is_yaml_name(self_path.name):
                spy.opened.append(self_path.as_posix())
            return real_read_text(self_path, *a, **kw)

        monkeypatch.setattr(dai, "open", fake_open, raising=False)
        monkeypatch.setattr(Path, "read_text", fake_read_text)


def _noise(repo: Path, n: int = 500) -> None:
    res = repo / "Resources"
    res.mkdir(parents=True)
    for i in range(n):
        (res / f"p{i}.yml").write_text(f"- type: entity\n  id: P{i}\n", encoding="utf-8")


def _compose_and_litellm(repo: Path) -> None:
    (repo / "docker-compose.yml").write_text(
        "services:\n  ollama:\n    image: ollama/ollama:latest\n    ports:\n      - \"11434:11434\"\n",
        encoding="utf-8",
    )
    (repo / "litellm_config.yaml").write_text(
        "model_list:\n  - model_name: phi4-local\n    litellm_params:\n      model: ollama_chat/phi4:14b\n",
        encoding="utf-8",
    )


def test_yaml_reads_capped_with_500_noise_files(tmp_path, monkeypatch):
    _noise(tmp_path)
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert MAX_YAML_FILES == 60
    assert 0 < len(spy.opened) <= MAX_YAML_FILES
    assert res["uses_ollama"] is False


def test_priority_compose_and_litellm_found_despite_noise(tmp_path, monkeypatch):
    _noise(tmp_path)
    _compose_and_litellm(tmp_path)
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert len(spy.opened) <= MAX_YAML_FILES
    # Oncelikli adaylar gurultuden once okunur.
    assert {Path(p).name for p in spy.opened[:2]} == {"docker-compose.yml", "litellm_config.yaml"}
    assert res["uses_ollama"] is True
    models = {m["name"]: m for m in res["ollama_models"]}
    assert list(models) == ["phi4:14b"]
    assert models["phi4:14b"]["is_primary"] is False
    assert models["phi4:14b"]["source"] == "litellm_config.yaml"
    assert models["phi4:14b"]["pull_command"] == "ollama pull phi4:14b"


def test_node_modules_never_entered_and_model_ignored(tmp_path, monkeypatch):
    nm = tmp_path / "node_modules" / "x"
    nm.mkdir(parents=True)
    (nm / "a.yml").write_text("model: ollama/should-not-appear\n", encoding="utf-8")
    for skip in ("vendor", "bin", "obj", "target", ".tox"):
        d = tmp_path / skip / "deep"
        d.mkdir(parents=True)
        (d / "a.yml").write_text(f"model: ollama/skip-{skip.strip('.')}\n", encoding="utf-8")
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / "k8s.yml").write_text("model: ollama/qwen2.5\n", encoding="utf-8")

    walked: list[str] = []
    real_walk = os.walk

    def spy_walk(top, *a, **kw):
        for dirpath, dirnames, filenames in real_walk(top, *a, **kw):
            walked.append(Path(dirpath).as_posix())
            yield dirpath, dirnames, filenames

    monkeypatch.setattr(os, "walk", spy_walk)
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert [m["name"] for m in res["ollama_models"]] == ["qwen2.5"]
    assert walked, "os.walk kullanilmali"
    for skip in ("node_modules", "vendor", "bin", "obj", "target", ".tox"):
        assert not any(f"/{skip}" in w[len(tmp_path.as_posix()):] for w in walked), skip
        assert not any(f"/{skip}/" in p for p in spy.opened), skip
    assert {"node_modules", "vendor", "bin", "obj", "target", ".tox", ".mypy_cache", ".idea", ".vs"} <= YAML_SKIP_DIRS


def test_large_yaml_read_partially_but_first_line_detected(tmp_path, monkeypatch):
    big = tmp_path / "big.yml"
    head = "# ollama pull llama3.2\n"
    big.write_text(head + ("x: " + "a" * 60 + "\n") * ((1024 * 1024) // 64), encoding="utf-8")
    assert big.stat().st_size >= 1024 * 1024
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    key = big.as_posix()
    assert spy.read_chars[key] <= MAX_YAML_BYTES < big.stat().st_size
    assert [m["name"] for m in res["ollama_models"]] == ["llama3.2"]
    assert res["ollama_models"][0]["pull_command"] == "ollama pull llama3.2"


def test_empty_repo_does_not_crash(tmp_path, monkeypatch):
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert spy.opened == []
    assert res["is_ai_project"] is False
    assert res["ollama_models"] == []


def test_permission_error_file_skipped_and_others_scanned(tmp_path, monkeypatch):
    (tmp_path / "compose.yml").write_text("model: ollama/secret-model\n", encoding="utf-8")
    (tmp_path / "litellm.yaml").write_text("model: ollama/phi4\n", encoding="utf-8")
    spy = _ReadSpy(monkeypatch, deny={"compose.yml"})

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert any(p.endswith("compose.yml") for p in spy.opened)
    assert [m["name"] for m in res["ollama_models"]] == ["phi4"]


def test_priority_counts_toward_limit_and_no_double_read(tmp_path, monkeypatch):
    for i in range(MAX_YAML_FILES + 10):
        (tmp_path / f"config{i:03d}.yml").write_text("a: 1\n", encoding="utf-8")
    (tmp_path / "zz_ollama.yml").write_text("model: ollama/mistral\n", encoding="utf-8")
    gh = tmp_path / ".github"
    gh.mkdir()
    (gh / "ollama-ci.yml").write_text("x: 1\n", encoding="utf-8")
    spy = _ReadSpy(monkeypatch)

    StackDetector().scan_ai_requirements(tmp_path)

    assert len(spy.opened) == MAX_YAML_FILES
    assert len(set(spy.opened)) == len(spy.opened)


def test_ollama_yaml_one_level_down_is_priority(tmp_path, monkeypatch):
    _noise(tmp_path)
    (tmp_path / "zdeploy").mkdir()
    (tmp_path / "zdeploy" / "ollama-models.yaml").write_text("models:\n  - ollama/gemma2:2b\n", encoding="utf-8")
    spy = _ReadSpy(monkeypatch)

    res = StackDetector().scan_ai_requirements(tmp_path)

    assert Path(spy.opened[0]).name == "ollama-models.yaml"
    assert [m["name"] for m in res["ollama_models"]] == ["gemma2:2b"]
