"""Fix #470: kok betigin zorunlu ice aktardigi gradio/streamlit kurulmamissa kurulur (PVI-DPO, Fine-Tuning-QWEN2vl)."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services import env_manager as em
from backend.services.ui_framework_deps import required_packages

PVI = ('import torch\n\ntry:\n    import gradio as gr\nexcept ImportError as e:  # pragma: no cover\n'
       '    raise SystemExit(\'The web demo needs Gradio: pip install -e ".[app]"\') from e\n')
PYPROJECT = '[project]\nname = "pvi-dpo"\n[project.optional-dependencies]\napp = ["gradio>=5.0,<6"]\nsam = ["gradio>=5.0,<6", "sam2>=1.1"]\n'


def test_abort_on_missing_import_uses_the_declared_range(tmp_path):
    (tmp_path / "app.py").write_text(PVI, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    assert required_packages(tmp_path) == {"gradio": ["gradio>=5.0,<6"]}


@pytest.mark.parametrize("name,code,expected", [
    ("app.py", "import gradio as gr\n", {"gradio": ["gradio"]}),
    ("app.py", "try:\n    import gradio\nexcept ImportError:\n    gradio = None\n", {}),     # istege bagli
    ("app.py", "def ui():\n    import gradio\n", {}),
    ("gradio.py", "import gradio\n", {}),                                                     # yerel modul
    ("app.py", "import sys\ntry:\n    import streamlit\nexcept ImportError:\n    print('x')\n    sys.exit(1)\n",
     {"streamlit": ["streamlit"]})])
def test_only_mandatory_root_imports(tmp_path, name, code, expected):
    (tmp_path / name).write_text(code, encoding="utf-8")
    assert required_packages(tmp_path) == expected


@pytest.mark.parametrize("present", [False, True])
def test_install_step_installs_only_when_missing(tmp_path, monkeypatch, present):
    (tmp_path / "app.py").write_text(PVI, encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    mgr, cmds = em.EnvManager(), []
    monkeypatch.setattr(em.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0 if present else 1))
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, *a, **k: cmds.append(cmd) or 0)
    mgr._install_undeclared_imports(tmp_path, Path("python"))
    # Fix #905: bildirilmemis modul duzeyi `import torch` da ayni adli dagitim olarak ek tek cagriyla kurulur
    assert [c[-1] for c in cmds] == ([] if present else ["gradio>=5.0,<6", "torch"])
