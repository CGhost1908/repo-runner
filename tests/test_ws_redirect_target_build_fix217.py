"""Fix #217: kok betik `pnpm --filter <uye> start` ile bir uye pakete yonleniyor ve uye `node dist/server.js` calistiriyor,
ama dist/ derlenmemis (roshan-raj/Alumni-Connect). Kesin sinyalde uyenin 'build' betigi once calisir; aksi halde komut ayni."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services import detector_node


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _mono(root: Path, root_scripts, api_scripts, *, deps=None, dist=False, extra_pkgs=None):
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'api'\n  - 'packages/*'\n")
    (root / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    _w(root / "package.json", {"name": "root", "private": True, "scripts": root_scripts})
    _w(root / "api" / "package.json", {"name": "@a/api", "scripts": api_scripts, "dependencies": deps or {}})
    for name, pkg in (extra_pkgs or {}).items():
        _w(root / "packages" / name / "package.json", pkg)
    if dist:
        _w(root / "api" / "dist" / "server.js", "console.log(1)")
    return StackDetector()._inspect_package_json(root / "package.json", 3000)["run_command"]


API = {"build": "tsc -p tsconfig.build.json", "start": "node dist/server.js"}
BASE = "PORT=3000 pnpm start"  # kural devreye girmeyince uretilen komut
ROOT = {"start": "pnpm --filter @a/api start"}


def test_missing_entry_of_redirect_target_builds_first(tmp_path):
    cmd = _mono(tmp_path, ROOT, API)
    assert cmd.startswith("PORT=3000 pnpm --filter @a/api run build && ")
    assert cmd.count("build") == 1 and cmd.endswith("pnpm start")


def test_existing_entry_keeps_command_identical(tmp_path):
    with_dist = _mono(tmp_path, ROOT, API, dist=True)
    assert with_dist == BASE


def test_no_build_script_keeps_command(tmp_path):
    assert _mono(tmp_path, ROOT, {"start": "node dist/server.js"}) == BASE


def test_pre_hook_or_non_node_entry_keeps_command(tmp_path):
    assert "build" not in _mono(tmp_path, ROOT, {**API, "prestart": "tsc"})
    other = tmp_path / "o"
    assert "build" not in _mono(other, ROOT, {"build": "tsc", "start": "nest start"})


def test_non_filter_root_script_keeps_command(tmp_path):
    assert _mono(tmp_path, {"start": "node api/dist/server.js"}, API) == BASE


def test_dependency_builds_come_before_target_build(tmp_path):
    lib = {"name": "@a/lib", "main": "dist/index.js", "scripts": {"build": "tsup"}}
    cmd = _mono(tmp_path, ROOT, API, deps={"@a/lib": "workspace:*"}, extra_pkgs={"lib": lib})
    assert cmd.index("--filter @a/lib run build") < cmd.index("--filter @a/api run build") < cmd.index("pnpm start")


def test_unsafe_package_name_keeps_command(tmp_path):
    _w(tmp_path / "pnpm-workspace.yaml", "packages:\n  - 'api'\n")
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    _w(tmp_path / "package.json", {"name": "root", "scripts": {"start": "pnpm --filter api start"}})
    _w(tmp_path / "api" / "package.json", {"name": "api; rm -rf /", "scripts": API})
    cmd = StackDetector()._inspect_package_json(tmp_path / "package.json", 3000)["run_command"]
    assert "rm -rf" not in cmd and "build" not in cmd


def test_redirect_regex_only_matches_explicit_forms():
    m = detector_node._REDIRECT_SCRIPT_RE
    assert m.match("pnpm --filter @a/api start").group(1) == "start"
    assert m.match("pnpm -F api run dev:api").group(1) == "dev:api"
    assert m.match("yarn workspace api start").group(1) == "start"
    assert not m.match("pnpm --filter api start && echo x")
    assert not m.match("pnpm start")
