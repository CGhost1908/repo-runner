"""Fix #254: missing repo-internal logs/ dir -> create only that dir, one bounded retry; outside/.. paths do nothing."""
import pytest

from backend.services import log_dir_retry as ldr

CFG = "ValueError: Unable to configure handler 'file'"


def _lines(path, doubled=False):
    shown = str(path).replace("\\", "\\\\") if doubled else str(path)
    return ["Traceback (most recent call last):",
            f"FileNotFoundError: [Errno 2] No such file or directory: '{shown}'",
            "", "The above exception was the direct cause of the following exception:", CFG]


SVC = {"framework": "python", "install_command": "pip install -r requirements.txt", "run_command": "python manage.py runserver"}


def test_creates_only_the_log_dir_and_retries_once(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    run = {}
    out = ldr.plan_retry(run, _lines(repo / "logs" / "app.log", doubled=True), SVC, repo)
    assert out is not None
    svc, made = out
    assert made == repo / "logs" and made.is_dir() and list(made.iterdir()) == []  # dosya olusturulmadi
    assert svc["run_command"] == SVC["run_command"] and svc["install_command"] is None
    assert run[ldr.RETRY_KEY]
    assert ldr.plan_retry(run, _lines(repo / "logs" / "other" / "app.log"), SVC, repo) is None  # 2. deneme yok


def test_relative_path_resolves_against_repo(tmp_path):
    assert ldr.plan_retry({}, _lines("logs/app.log"), SVC, tmp_path) is not None
    assert (tmp_path / "logs").is_dir()


@pytest.mark.parametrize("make", [
    lambda repo, out: out / "logs" / "x.log",                  # repo disi mutlak yol
    lambda repo, out: "../logs/x.log",                         # `..` iceren goreli
    lambda repo, out: str(repo / "sub" / ".." / ".." / "logs" / "x.log"),  # `..` ile disari
    lambda repo, out: "/etc/app/x.log",                        # sistem yolu
])
def test_outside_or_dotdot_paths_do_nothing(tmp_path, make):
    repo, out = tmp_path / "repo", tmp_path / "out"
    repo.mkdir(), out.mkdir()
    before = sorted(p.name for p in tmp_path.rglob("*"))
    run = {}
    assert ldr.plan_retry(run, _lines(make(repo, out)), SVC, repo) is None
    assert sorted(p.name for p in tmp_path.rglob("*")) == before and run == {}


def test_missing_grandparent_or_not_log_or_no_configure_line_do_nothing(tmp_path):
    assert ldr.plan_retry({}, _lines(tmp_path / "a" / "b" / "x.log"), SVC, tmp_path) is None  # tek seviye
    assert not (tmp_path / "a").exists()
    assert ldr.plan_retry({}, _lines(tmp_path / "logs" / "x.txt"), SVC, tmp_path) is None
    only_fnf = _lines(tmp_path / "logs" / "x.log")[:2]
    assert ldr.plan_retry({}, only_fnf, SVC, tmp_path) is None and not (tmp_path / "logs").exists()


def test_existing_dir_and_repo_root_are_not_retried(tmp_path):
    (tmp_path / "logs").mkdir()
    assert ldr.plan_retry({}, _lines(tmp_path / "logs" / "x.log"), SVC, tmp_path) is None  # dizin var: neden bu degil
    assert ldr.plan_retry({}, _lines(tmp_path / "x.log"), SVC, tmp_path) is None            # repo kokunu "olusturma"


def test_symlinked_parent_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        (repo / "link").symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlink olusturulamadi")
    assert ldr.plan_retry({}, _lines(repo / "link" / "logs" / "x.log"), SVC, repo) is None
    assert not (real / "logs").exists()


# Fix #278: surec hayatta kalsa da (Django otomatik yeniden yukleyici) imza ayni; yalniz karar, hicbir sey olusturmaz.
def test_retryable_while_alive_decides_without_creating(tmp_path):
    lines = _lines(tmp_path / "logs" / "app.log", doubled=True)
    assert ldr.retryable_while_alive({}, lines, tmp_path) is True
    assert not (tmp_path / "logs").exists()
    assert ldr.retryable_while_alive({ldr.RETRY_KEY: "x"}, lines, tmp_path) is False   # 2. deneme yok
    assert ldr.retryable_while_alive({}, ["Watching for file changes"], tmp_path) is False
    assert ldr.retryable_while_alive({}, _lines(tmp_path.parent / "out" / "x.log"), tmp_path) is False  # repo disi
    (tmp_path / "logs").mkdir()
    assert ldr.retryable_while_alive({}, lines, tmp_path) is False   # dizin zaten var
