"""Fix #905/#906: bildirilmemis ice aktarim YALNIZ elle dogrulanmis tablodan, tek ek turda kurulur; tablo disi ad asla pip'e verilmez.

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


MSG = "depo bu paketi bildirmemiş, eklendi"


def test_table_names_installed_in_one_round_with_log(tmp_path, monkeypatch):
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\nimport cv2\nfrom PIL import Image\n", "requirements.txt": "torch\n"})
    assert len(cmds) == 1
    assert {"editdistance", "opencv-python-headless", "Pillow"} <= set(cmds[0])
    for pkg in ("editdistance", "opencv-python-headless", "Pillow"):
        assert any(MSG in l and pkg in l for l in logs)


def test_unknown_and_typosquat_names_never_given_to_pip(tmp_path, monkeypatch):
    src = "import rapidfuzz\nimport reqeusts\nimport zzz_random_pkg\n"
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": src, "helper.py": "import numpyy\n"})
    flat = [a for c in cmds for a in c]
    assert cmds == [] and not any(n in flat for n in ("rapidfuzz", "reqeusts", "zzz_random_pkg", "numpyy"))
    assert not [l for l in logs if MSG in l]
    sug = [l for l in logs if "öneri" in l]
    assert any("reqeusts" in l for l in sug) and any("zzz_random_pkg" in l for l in sug)


def test_unknown_next_to_table_name_only_table_installed(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\nimport evilpkg\n"})
    assert len(cmds) == 1 and cmds[0][-1] == "editdistance" and "evilpkg" not in cmds[0]


def test_skipped_cases(tmp_path, monkeypatch):
    files = {
        "app.py": "import os, json\nimport utils\nimport pkg\ntry:\n    import optionalx\nexcept ImportError:\n    optionalx = None\n"
                  "def f():\n    import lazyx\nimport declaredx\n",
        "utils.py": "x = 1\n",
        "pkg/__init__.py": "",
        "requirements.txt": "declaredx==1.0\n",
    }
    cmds, logs = _run(tmp_path, monkeypatch, files)
    assert cmds == [] and not [l for l in logs if "öneri" in l or MSG in l]


def test_table_name_that_is_local_module_skipped(tmp_path, monkeypatch):
    cmds, logs = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\n", "editdistance.py": "x = 1\n"})
    assert cmds == [] and not [l for l in logs if MSG in l]


def test_already_importable_not_installed(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import editdistance\n"}, installed={"editdistance"})
    assert cmds == []


def test_known_mapping_keeps_behaviour(tmp_path, monkeypatch):
    cmds, _ = _run(tmp_path, monkeypatch, {"app.py": "import yaml\nimport sklearn\n"})
    assert len(cmds) == 1 and cmds[0][-1] == "PyYAML" and "sklearn" not in cmds[0]


def test_invalid_name_rejected():
    assert not usn.valid_name("_private_") and usn.valid_name("editdistance")
