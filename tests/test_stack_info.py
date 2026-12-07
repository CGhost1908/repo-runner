"""backend/services/stack_info.py: BOM'lu okuma, requirements bulma ve Python servis dizini secimi (yalniz tmp_path)."""
from pathlib import Path

import pytest

from backend.services.stack_info import (PY_SERVICE_DIRS, StackInfo, find_python_service_dir, find_requirements,
                                         read_text_any)


# --- read_text_any -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("encoding,bom", [("utf-16-le", b"\xff\xfe"), ("utf-16-be", b"\xfe\xff")])
def test_read_text_any_decodes_utf16_with_bom(tmp_path, encoding, bom):
    # PowerShell `pip freeze > requirements.txt` UTF-16 yazar
    f = tmp_path / "requirements.txt"
    f.write_bytes(bom + "flask==2.0\nrequests\n".encode(encoding))
    assert read_text_any(f).strip("﻿") == "flask==2.0\nrequests\n"


def test_read_text_any_strips_utf8_bom_and_reads_plain(tmp_path):
    bom = tmp_path / "a.txt"
    bom.write_bytes(b"\xef\xbb\xbfdjango\n")
    plain = tmp_path / "b.txt"
    plain.write_bytes("fastapi # ç\n".encode("utf-8"))
    assert read_text_any(bom) == "django\n"
    assert read_text_any(plain) == "fastapi # ç\n"


def test_read_text_any_empty_and_broken_bytes(tmp_path):
    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    broken = tmp_path / "broken.txt"
    broken.write_bytes(b"flask\xff\xc3\n")  # gecersiz UTF-8 dizisi: hata yerine atlanir
    assert read_text_any(empty) == ""
    assert read_text_any(broken) == "flask\n"


def test_read_text_any_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        read_text_any(tmp_path / "yok.txt")


# --- find_requirements -------------------------------------------------------------------------------------------

def test_find_requirements_exact_name_wins_over_typo(tmp_path):
    (tmp_path / "requirements.txt").write_text("flask")
    (tmp_path / "reqiurements.txt").write_text("django")
    assert find_requirements(tmp_path) == "requirements.txt"


def test_find_requirements_accepts_close_typo_only(tmp_path):
    (tmp_path / "reqiurements.txt").write_text("flask")
    assert find_requirements(tmp_path) == "reqiurements.txt"
    other = tmp_path / "other"
    other.mkdir()
    (other / "README.txt").write_text("x")
    (other / "requirements-dev.md").write_text("x")
    assert find_requirements(other) is None


def test_find_requirements_subfolder_order(tmp_path):
    req = tmp_path / "requirements"
    req.mkdir()
    (req / "prod.txt").write_text("gunicorn")
    assert find_requirements(tmp_path) == "requirements/prod.txt"
    (req / "base.txt").write_text("flask")
    assert find_requirements(tmp_path) == "requirements/base.txt"


def test_find_requirements_empty_missing_and_file_input(tmp_path):
    assert find_requirements(tmp_path) is None
    assert find_requirements(tmp_path / "yok") is None
    f = tmp_path / "app.py"
    f.write_text("print(1)")
    assert find_requirements(f) is None


def test_find_requirements_never_escapes_given_dir(tmp_path):
    # Ust dizindeki requirements.txt alt dizin icin sayilmaz; donen ad hep goreli ve '..' icermez
    (tmp_path / "requirements.txt").write_text("flask")
    sub = tmp_path / "sub"
    sub.mkdir()
    assert find_requirements(sub) is None
    (sub / "requirments.txt").write_text("x")
    name = find_requirements(sub)
    assert name == "requirments.txt" and ".." not in name and not Path(name).is_absolute()


# --- find_python_service_dir -------------------------------------------------------------------------------------

def test_service_dirs_are_relative_and_inside_repo():
    for sub in PY_SERVICE_DIRS:
        assert not Path(sub).is_absolute() and ".." not in Path(sub).parts


def test_python_service_dir_root_first_then_listed_order(tmp_path):
    (tmp_path / "backend").mkdir()
    (tmp_path / "backend" / "requirements.txt").write_text("fastapi")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "pyproject.toml").write_text("[project]")
    assert find_python_service_dir(tmp_path) == "backend"
    (tmp_path / "setup.py").write_text("")
    assert find_python_service_dir(tmp_path) == "."


@pytest.mark.parametrize("marker", ["pyproject.toml", "setup.py", "Pipfile", "reqiurements.txt",
                                    "requirements/base.txt"])
def test_python_service_dir_markers(tmp_path, marker):
    target = tmp_path / "server" / marker
    target.parent.mkdir(parents=True)
    target.write_text("")
    assert find_python_service_dir(tmp_path) == "server"


def test_python_service_dir_none_cases(tmp_path):
    assert find_python_service_dir(tmp_path) is None
    assert find_python_service_dir(tmp_path / "yok") is None
    (tmp_path / "api").write_text("dosya, dizin degil")  # ayni adli dosya dizin sayilmaz
    (tmp_path / "services" / "worker").mkdir(parents=True)  # listede olmayan / derin dizin aranmaz
    (tmp_path / "services" / "worker" / "requirements.txt").write_text("celery")
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "main.py").write_text("")  # isaret dosyasi yok
    assert find_python_service_dir(tmp_path) is None


def test_python_service_dir_odd_repo_path(tmp_path):
    repo = tmp_path / "re po & ş;$(x)"
    (repo / "service").mkdir(parents=True)
    (repo / "service" / "Pipfile").write_text("")
    assert find_python_service_dir(repo) == "service"


# --- StackInfo ---------------------------------------------------------------------------------------------------

def test_stackinfo_list_defaults_not_shared():
    a = StackInfo("flask", True, None, None, False)
    b = StackInfo("flask", True, None, None, False)
    a.services.append({"id": "x"})
    a.env_vars.append({"key": "K"})
    assert b.services == [] and b.env_vars == [] and b.detected_files == []
    assert a.entrypoint is None and a.ai_requirements is None
