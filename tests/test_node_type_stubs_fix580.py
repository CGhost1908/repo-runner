"""Fix #580: bos `@types` yer tutuculari kurulumdan sonra kaldirilir (npm: @types/color-convert@3.0.1)."""
import json
import os
import subprocess

from backend.services import node_type_stubs as nts
from backend.services.env_manager import EnvManager

STUB = {"name": "@types/color-convert", "version": "3.0.1", "main": "", "dependencies": {"color-convert": "*"},
        "description": "Stub TypeScript definitions entry for color-convert, which provides its own types definitions"}
REAL = {"name": "@types/node", "types": "index.d.ts", "description": "TypeScript definitions for node"}


def _package(folder, meta, types=False):
    folder.mkdir(parents=True)
    (folder / "package.json").write_text(json.dumps(meta), encoding="utf-8")
    if types:
        (folder / "index.d.ts").write_text("export {}", encoding="utf-8")
    return folder


def _link(link, target):
    link.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        link.symlink_to(target, target_is_directory=True)


def test_only_empty_stubs_go_and_linked_targets_stay(tmp_path):
    types = tmp_path / "node_modules" / "@types"
    _package(types / "node", REAL, types=True)
    _package(types / "flat", STUB)
    _package(types / "typed", STUB, types=True)
    store = _package(tmp_path / "node_modules" / ".pnpm" / "cc" / "color-convert", STUB)
    _link(types / "color-convert", store)
    _link(tmp_path / "packages" / "client" / "auth" / "node_modules" / "@types" / "color-convert", store)
    assert nts.prune(tmp_path) == ["@types/color-convert", "@types/flat"]
    assert sorted(p.name for p in types.iterdir()) == ["node", "typed"] and (store / "package.json").is_file()
    assert nts.prune(tmp_path) == []


def test_runs_after_a_successful_node_install(tmp_path, monkeypatch):
    log = []

    def install(self, cmd, repo_dir, log_cb, run_id=""):
        _package(tmp_path / "node_modules" / "@types" / "color-convert", STUB)
        return 0

    monkeypatch.setattr(EnvManager, "_run_pip_cmd", install)
    assert EnvManager().install_dependencies(tmp_path, "pnpm install", log.append) is True
    assert not (tmp_path / "node_modules" / "@types" / "color-convert").exists() and "@types/color-convert" in log[-1]
