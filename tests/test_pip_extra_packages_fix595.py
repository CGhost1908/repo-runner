"""Fix #595: siki surum sabitleri derlenemeyip esnek yeniden denemeye dusulunce komutun kendi ek paketi (uvicorn) kalir.

Kanit: davidefiocco/streamlit-fastapi-model-serving 63cc551.log:109-122 (pillow derlenemedi, yeniden deneme
`fastapi numpy pillow torch ... aiofiles`, uvicorn yok) -> :403 `No module named uvicorn`; mason369/AI-RVC f341548.log:7
(`pip install -r requirements.txt uvicorn`) -> :209 ayni yeniden deneme uvicorn'suz. Ag ve gercek pip yok (tmp_path, sahte pip).
"""
import pytest

from backend.services.env_manager import EnvManager, extra_pip_packages


@pytest.mark.parametrize(("command", "expected"), [
    ("pip install -r requirements.txt uvicorn", ["uvicorn"]),
    ("pip install -r requirements.txt", []),  # ek paket yok: davranis ayni
    ("pip install -r requirements.txt uvicorn[standard]>=0.30 python-multipart", ["uvicorn[standard]", "python-multipart"]),
    ("python -m pip install -r requirements/base.txt -c constraints.txt gunicorn", ["gunicorn"]),
    ("pip install --upgrade -r requirements.txt --index-url https://example.invalid/simple uvicorn", ["uvicorn"]),
    ("pip install -e . -r requirements.txt", []),  # yol paket degildir
    ("pip install -r requirements.txt git+https://example.invalid/x.git", []),  # URL paket adi degildir
    ("uv pip install -r requirements.txt fastapi", ["fastapi"]),
    ("npm install", []),  # pip komutu degil
])
def test_extra_pip_packages_reads_only_plain_names(command, expected):
    assert extra_pip_packages(command.split()) == expected


def _manager(tmp_path, monkeypatch, rcs):
    mgr = EnvManager()
    py_bin = tmp_path / "python.exe"
    py_bin.write_text("", encoding="utf-8")
    monkeypatch.setattr(mgr, "get_python_bin", lambda _d: py_bin)
    monkeypatch.setattr(mgr, "_try_temporal_install", lambda *a, **k: False)
    monkeypatch.setattr(mgr, "_install_undeclared_imports", lambda *a, **k: None)
    monkeypatch.setattr(mgr, "ensure_ollama_service", lambda *a, **k: None)
    captured: list[list[str]] = []
    it = iter(rcs)
    monkeypatch.setattr(mgr, "_run_pip_cmd", lambda cmd, repo_dir, log_cb, run_id="": captured.append(cmd) or next(it))
    return mgr, captured


def test_flexible_retry_keeps_the_extra_package_of_the_command(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("fastapi==0.1\npillow==9.5.0\ntorch==1.11.0\n", encoding="utf-8")
    mgr, captured = _manager(tmp_path, monkeypatch, [1, 0])
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt uvicorn") is True
    assert captured[1][-4:] == ["fastapi", "pillow", "torch", "uvicorn"]
    assert "--prefer-binary" in captured[1]


def test_flexible_retry_does_not_duplicate_a_package_the_file_already_lists(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("Uvicorn==0.20\nflask==2.0\n", encoding="utf-8")
    mgr, captured = _manager(tmp_path, monkeypatch, [1, 0])
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt uvicorn") is True
    assert captured[1][-2:] == ["Uvicorn", "flask"]


def test_stage3_single_installs_also_include_the_extra_package(tmp_path, monkeypatch):
    (tmp_path / "requirements.txt").write_text("flask==2.0.0\n", encoding="utf-8")
    mgr, captured = _manager(tmp_path, monkeypatch, [1, 1, 0, 0])
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt uvicorn") is True
    assert [c[-1] for c in captured[2:]] == ["flask", "uvicorn"]


def test_successful_gradio_style_repo_keeps_the_exact_first_command(tmp_path, monkeypatch):
    """Basarili bicim (gradio/streamlit deposu, ek paket yok): ilk komut ve yeniden denemenin paket listesi degismez."""
    (tmp_path / "requirements.txt").write_text("gradio==4.44.0\nnumpy>=1.26\n# not\n", encoding="utf-8")
    mgr, captured = _manager(tmp_path, monkeypatch, [0])
    assert mgr.install_dependencies(tmp_path, "pip install -r requirements.txt") is True
    assert len(captured) == 1 and captured[0][-2:] == ["-r", "requirements.txt"]
    mgr2, captured2 = _manager(tmp_path, monkeypatch, [1, 0])
    assert mgr2.install_dependencies(tmp_path, "pip install -r requirements.txt") is True
    assert captured2[1][-2:] == ["gradio", "numpy"]  # eskisi gibi: yalniz dosyadaki adlar
