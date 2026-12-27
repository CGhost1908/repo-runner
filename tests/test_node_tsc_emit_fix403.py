"""Fix #403: yalniz tsc calistiran workspace bagimliliginin tur hatasi uygulamanin baslamasini engellemez."""
import json
import sys
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector
from backend.services.node_pm import _CHAIN_RUNNER
from backend.services.node_tsc_emit import dev_target_after_dependency_build


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _hikarinagi(root: Path, options=None, build="tsc -p tsconfig.json",
                prep="pnpm --filter @hikarinagi/consumer-web^... --if-present build") -> str:
    """Hikarinagi/web kok package.json betikleri ve apm-node paketi (gercek dosyalardan)."""
    _w(root / "package.json", {"name": "hikarinagi-web-source", "private": True, "packageManager": "pnpm@10.10.0", "scripts": {
        "build:frontend-deps": prep, "dev": "pnpm build:frontend-deps && pnpm --filter @hikarinagi/consumer-web dev"}})
    _w(root / "pnpm-workspace.yaml", "packages:\n  - apps/consumer/web\n  - packages/*\n")
    _w(root / "apps/consumer/web/package.json", {
        "name": "@hikarinagi/consumer-web", "scripts": {"dev": "nuxt dev --port 3628"},
        "dependencies": {"@hikarinagi/apm-node": "workspace:*", "nuxt": "^4"}})
    _w(root / "packages/apm-node/package.json", {
        "name": "@hikarinagi/apm-node", "main": "dist/index.js", "exports": {".": {"default": "./dist/index.js"}},
        "scripts": {"build": build}})
    _w(root / "packages/apm-node/tsconfig.json", {"compilerOptions": {"rootDir": "src", "outDir": "dist", **(options or {})}})
    return StackDetector().analyze(root, 8301).services[0]["run_command"]


def test_type_errors_do_not_stop_the_chain_and_root_rebuild_is_skipped(tmp_path):
    cmd = _hikarinagi(tmp_path)
    assert cmd == ("(pnpm --filter @hikarinagi/apm-node run build || echo WARNING: type errors in @hikarinagi/apm-node) && "
                   "pnpm --filter @hikarinagi/consumer-web run dev --port 8301")
    assert command_risk.assess([cmd]) == []


def test_no_emit_on_error_keeps_strict_chain(tmp_path):
    cmd = _hikarinagi(tmp_path, options={"noEmitOnError": True})
    assert cmd == "pnpm --filter @hikarinagi/apm-node run build && pnpm run dev --port 8301"


def test_other_build_tools_keep_strict_chain(tmp_path):
    assert "||" not in _hikarinagi(tmp_path, build="tsc -p tsconfig.json && node copy.mjs")


def test_root_prep_doing_more_than_dependency_build_is_kept(tmp_path):
    cmd = _hikarinagi(tmp_path, prep="node gen.mjs && pnpm -r build")
    assert cmd.endswith("&& pnpm run dev --port 8301")
    assert dev_target_after_dependency_build({"dev": "pnpm x && pnpm --filter a dev", "x": "pnpm --filter b^... build"}, "dev") is None


def test_chain_runner_continues_after_exit_2(capfd):
    import subprocess
    fail = [sys.executable, "-c", "import sys; sys.exit(2)"]
    steps = [{"alt": [fail, ["echo", "WARNING:", "type", "errors"]]}, [sys.executable, "-c", "print('started')"]]
    out = subprocess.run([sys.executable, "-c", _CHAIN_RUNNER, json.dumps(steps)], capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.strip().endswith("started")
