"""Fix #690: Go modulunun eksik ic paketi, deponun kendi derleme adiminda yazan `cp -r` ile yerine konur (ag, Go, Docker yok).

euanwm/OpenWeightlifting 4866749: `dbtools/collate.go:4:2: package backend/event_data is not in std`. Paket depo kokunde;
Makefile ve build.yml derlemeden once kopyaliyor."""
import asyncio

import pytest

from backend.api import routes
from backend.models import RunRequest, ServiceConfig
from backend.services import go_copied_package as gcp

MAKEFILE = "build_backend:\n\tcp -r event_data/ backend/event_data/\n\tcd backend && go build -o backend\n"
WORKFLOW = "jobs:\n  b:\n    steps:\n      - name: Move event_data\n        run: |\n          cp -r event_data/ backend/\n"
INLINE = "jobs:\n  b:\n    steps:\n      - run: cp -r event_data/ backend/ && cd backend && go build\n"
DATABASE = 'package database\n\nimport (\n\t"embed"\n)\n\n//go:embed **/*.csv\nvar Database embed.FS\n'


def _repo(root, recipe=("Makefile", MAKEFILE), source="event_data"):
    files = {"backend/go.mod": "module backend\n\ngo 1.26\n",
             "backend/main.go": 'package main\n\nimport (\n\t"backend/dbtools"\n\t"net/http"\n)\n\nfunc main() { dbtools.X(); http.ListenAndServe(":8080", nil) }\n',
             "backend/dbtools/collate.go": 'package dbtools\n\nimport (\n\tdatabase "backend/event_data"\n)\n\nfunc X() { _ = database.Database }\n',
             f"{source}/database.go": DATABASE, f"{source}/UK/1.csv": "a,b\n"}
    for name, text in [*files.items(), *([recipe] if recipe else [])]:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


@pytest.mark.parametrize("recipe", [("Makefile", MAKEFILE), (".github/workflows/build.yml", WORKFLOW), (".github/workflows/build.yml", INLINE),
                                    ("backend/Makefile", "run:\n\t@cp -R ../event_data .\n\tgo run backend local\n")])
def test_documented_copy_puts_the_missing_package_in_place(tmp_path, recipe):
    logs = []
    assert gcp.prepare(_repo(tmp_path, recipe), tmp_path / "backend", logs.append) == ["event_data"]
    assert (tmp_path / "backend/event_data/database.go").read_text(encoding="utf-8") == DATABASE
    assert (tmp_path / "backend/event_data/UK/1.csv").is_file() and "Fix #690" in logs[0]
    assert (tmp_path / "event_data/UK/1.csv").is_file()
    assert gcp.prepare(tmp_path, tmp_path / "backend", logs.append) == [] and len(logs) == 1


@pytest.mark.parametrize("recipe", [
    None,
    ("Makefile", "x:\n\techo go\n"),
    ("Makefile", "x:\n\tcp -r other/ backend/event_data/\n"),
    ("Makefile", "x:\n\tcp -r $(SRC) backend/event_data/\n"),
    ("Makefile", "x:\n\tcp -r event_data/ ../event_data/\n"),
    ("Makefile", "x:\n\t# cp -r event_data/ backend/event_data/\n"),
])
def test_without_a_matching_written_step_nothing_is_copied(tmp_path, recipe):
    assert gcp.prepare(_repo(tmp_path / "r", recipe), tmp_path / "r/backend", lambda _m: None) == []
    assert not (tmp_path / "r/backend/event_data").exists() and not (tmp_path / "event_data").exists()


def test_source_outside_the_repo_and_existing_package_are_left_alone(tmp_path):
    root = _repo(tmp_path / "r", ("Makefile", "x:\n\tcp -r ../event_data backend/\n"), source="../event_data")
    assert gcp.prepare(root, root / "backend", lambda _m: None) == []
    other = _repo(tmp_path / "s")
    (other / "backend/event_data").mkdir()
    (other / "backend/event_data/mine.go").write_text("package database\n", encoding="utf-8")
    assert gcp.prepare(other, other / "backend", lambda _m: None) == []
    assert [p.name for p in (other / "backend/event_data").iterdir()] == ["mine.go"]


def test_too_big_or_failed_copy_leaves_nothing_behind(tmp_path, monkeypatch):
    _repo(tmp_path)
    monkeypatch.setattr(gcp, "MAX_BYTES", 1)
    assert gcp.prepare(tmp_path, tmp_path / "backend", lambda _m: None) == []
    monkeypatch.setattr(gcp, "MAX_BYTES", 10**6)

    def broken(_src, dst, **_k):
        dst.mkdir()
        raise OSError("disk full")

    monkeypatch.setattr(gcp.shutil, "copytree", broken)
    logs = []
    assert gcp.prepare(tmp_path, tmp_path / "backend", logs.append) == [] and "disk full" in logs[-1]
    assert sorted(p.name for p in (tmp_path / "backend").iterdir()) == ["dbtools", "go.mod", "main.go"]


@pytest.mark.parametrize("multi", [True, False])
def test_pipeline_copies_before_the_install(tmp_path, monkeypatch, multi):
    _repo(tmp_path)
    seen = []

    def install(folder, *_a, **_k):
        seen.append((tmp_path / "backend/event_data/database.go").is_file())
        return False

    async def none(*_a, **_k):
        return None

    monkeypatch.setattr(routes.repo_manager, "prepare_repo", lambda *_a: tmp_path)
    monkeypatch.setattr(routes.env_manager, "install_dependencies", install)
    monkeypatch.setattr(routes, "_service_container_retry", none)
    monkeypatch.setattr(routes, "_service_rule_retry", none)
    monkeypatch.setattr(routes, "_retry_after_install_failure", none)
    monkeypatch.setitem(routes.active_runs, "r690", {"logs": [], "status": None})
    back = ServiceConfig(id="b", name="b", role="backend", working_dir="backend", port=8080, install_command="go mod download", run_command="go run .")
    front = ServiceConfig(id="f", name="f", role="frontend", working_dir="frontend", port=8301, run_command="npm run dev")
    if not multi:
        (tmp_path / "Makefile").write_text("x:\n\tcp -r data/event_data .\n", encoding="utf-8")
        for name in ("go.mod", "main.go", "dbtools"):
            (tmp_path / "backend" / name).rename(tmp_path / name)
        (tmp_path / "data").mkdir()
        (tmp_path / "event_data").rename(tmp_path / "data/event_data")
        monkeypatch.setattr(routes.env_manager, "install_dependencies",
                            lambda *_a, **_k: seen.append((tmp_path / "event_data/database.go").is_file()) or False)
    asyncio.run(routes._execute_pipeline("r690", RunRequest(repo_url="https://github.com/a/b", port=8301, services=[back, front] if multi else None,
        custom_install_command=None if multi else "go mod download", custom_run_command=None if multi else "go run .")))
    assert seen and seen[0]
