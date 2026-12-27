"""Fix #905: sabit eslemede olmayan, bildirilmemis dogrudan ust duzey ice aktarim ayni adli dagitim olarak kurulur.

shlokchorge/Fine-Tuning-QWEN2vl: app.py:7 `import editdistance`, requirements'ta yok -> ModuleNotFoundError.
Agsiz: pip ve `import X` denetimi sahte.
"""
import logging

from backend.services import undeclared_same_name as usn
from backend.services.env_manager import EnvManager


class _Fail:
    returncode = 1


def _run(tmp_path, monkeypatch, files, installed=()):
    repo = tmp_path / "repo"
    repo.mkdir()
    for name, text in files.items():
        p = repo / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    class _R:
        def __init__(self, rc):
            self.returncode = rc

    def fake_run(cmd, *a, **kw):
        mod = cmd[-1].replace("import ", "")
        return _R(0 if mod in installed else 1)

    monkeypatch.setattr("backend.services.env_manager.subprocess.run", fake_run)
    mgr = EnvManager()
    cmds, logs = [], []
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": cmds.append(cmd) or 0)
    mgr._install_undeclared_imports(repo, tmp_path / "python.exe", logs.append)
    return cmds, logs


def test_qwen2vl_pattern_installs_same_name(tmp_path, monkeypatch):
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\n", "requirements.txt": "torch\n"})
    assert len(cmds) == 1 and cmds[0][-1] == "editdistance"
    assert "[DEPS] bildirilmemiş içe aktarım: editdistance -> pip editdistance (#905)" in logs


def test_direct_local_import_one_hop(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "from helper import f\n", "helper.py": "import rapidfuzz\n"})
    assert cmds[0][-1] == "rapidfuzz"


def test_stdlib_local_optional_declared_not_installed(tmp_path, monkeypatch):
    files = {
        "app.py": "import os, json\nimport utils\nimport pkg\ntry:\n    import optionalx\nexcept ImportError:\n    optionalx = None\n"
                  "def f():\n    import lazyx\nimport declaredx\n",
        "utils.py": "x = 1\n",
        "pkg/__init__.py": "",
        "requirements.txt": "declaredx==1.0\n",
    }
    cmds, logs = _run(tmp_path, monkeypatch, files)
    assert cmds == [] and not [l for l in logs if "#905" in l]


def test_declared_dash_underscore_normalised(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import my_pkg\n", "requirements.txt": "My-Pkg>=1\n"})
    assert cmds == []


def test_already_importable_not_installed(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\n"}, installed={"editdistance"})
    assert cmds == []


def test_known_mapping_keeps_behaviour(tmp_path, monkeypatch):
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": "import cv2\nimport sklearn\n"})
    assert len(cmds) == 1 and "opencv-python-headless" in cmds[0]
    assert "sklearn" not in cmds[0] and not [l for l in logs if "#905" in l]


def test_no_signal_no_extra_command(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import yaml\nimport os\n"})
    assert len(cmds) == 1 and cmds[0][-1] == "PyYAML"


def test_cap_of_five_logged(tmp_path, monkeypatch):
    src = "".join(f"import mod{c}\n" for c in "abcdefg")
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": src})
    assert cmds[0][-5:] == [f"mod{c}" for c in "abcde"] and len(cmds) == 1
    assert sum("(#905)" in l and "->" in l for l in logs) == 5
    assert any("en çok 5" in l and "modf" in l and "modg" in l for l in logs)


def test_invalid_name_rejected():
    assert not usn.valid_name("_private_") and usn.valid_name("editdistance")
