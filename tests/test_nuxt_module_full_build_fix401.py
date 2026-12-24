"""Fix #401: `exports` derlenmis dist/runtime/*.js istiyorsa Nuxt modulu stub'tan sonra tam derlenir."""
import json
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector
from backend.services.node_pm import resolve_node_cmd

STUB = "nuxt-module-build build --stub && nuxt-module-build prepare"


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _run(root: Path, port: int = 8301) -> str:
    return StackDetector().analyze(root, port).services[0]["run_command"]


def _nuxt_llms(root: Path, runtime: str = "src/runtime/index.ts") -> None:
    """nuxt-content/nuxt-llms package.json'undan alinmis alanlar."""
    _w(root / "package.json", {
        "name": "nuxt-llms", "main": "./dist/module.mjs",
        "exports": {".": {"types": "./dist/module.d.mts", "import": "./dist/module.mjs"},
                    "./runtime": {"types": "./dist/runtime/index.d.ts", "import": "./dist/runtime/index.js"}},
        "scripts": {"prepack": "nuxt-module-build prepare && nuxt-module-build build", "dev": "nuxi dev playground",
                    "dev:prepare": STUB + " && nuxi prepare playground"},
        "devDependencies": {"nuxt": "^4.7.1"}})
    _w(root / "pnpm-lock.yaml", "")
    _w(root / "playground/nuxt.config.ts", "export default defineNuxtConfig({ modules: ['nuxt-llms'] })")
    _w(root / runtime, "export {}")


def test_self_importing_module_is_fully_built_after_stub(tmp_path):
    _nuxt_llms(tmp_path)
    assert _run(tmp_path) == ("(pnpm run dev:prepare || echo WARNING: dev:prepare failed) && "
                              "(pnpm run prepack || echo WARNING: prepack failed) && pnpm run dev --port 8301")


def test_plain_js_runtime_needs_only_stub(tmp_path):
    _nuxt_llms(tmp_path, runtime="src/runtime/index.js")
    assert "prepack" not in _run(tmp_path)


def _mcp_toolkit(root: Path, dev: str) -> None:
    """nuxt-modules/mcp-toolkit: kok dev turbo ile oyun alanina gider; modul ./server -> dist/runtime/server/index.js."""
    _w(root / "package.json", {"name": "mono", "private": True, "packageManager": "pnpm@12.16.1",
                               "scripts": {"dev": dev}, "devDependencies": {"turbo": "^2"}})
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n  - 'packages/*'\n")
    _w(root / "apps/playground/package.json", {
        "name": "@nuxtjs/mcp-toolkit-playground", "scripts": {"dev": "nuxi dev"},
        "dependencies": {"@nuxtjs/mcp-toolkit": "workspace:*", "nuxt": "^4.7.1"}})
    _w(root / "packages/nuxt-mcp-toolkit/package.json", {
        "name": "@nuxtjs/mcp-toolkit",
        "exports": {".": {"import": "./dist/module.mjs"}, "./server": {"import": "./dist/runtime/server/index.js"}},
        "scripts": {"build": "nuxt-module-build build", "dev:prepare": STUB, "prepack": "nuxt-module-build build"}})
    _w(root / "packages/nuxt-mcp-toolkit/src/runtime/server/index.ts", "export {}")


def test_turbo_dev_is_bypassed_so_stub_does_not_return(tmp_path):
    _mcp_toolkit(tmp_path, "turbo run dev --filter=@nuxtjs/mcp-toolkit-playground")
    cmd = _run(tmp_path, 8308)
    assert cmd == ("PORT=8308 pnpm --filter @nuxtjs/mcp-toolkit run dev:prepare && "
                   "(pnpm --filter @nuxtjs/mcp-toolkit run prepack || echo WARNING: prepack failed for @nuxtjs/mcp-toolkit) && "
                   "pnpm --filter @nuxtjs/mcp-toolkit-playground run dev")
    assert command_risk.assess([cmd]) == []


def test_other_turbo_form_keeps_root_script(tmp_path):
    _mcp_toolkit(tmp_path, "turbo run dev lint --filter=@nuxtjs/mcp-toolkit-playground")
    assert _run(tmp_path, 8308).endswith("pnpm run dev")


def test_chain_steps_reach_the_runner_as_alternatives(tmp_path):
    _nuxt_llms(tmp_path)
    steps = json.loads(resolve_node_cmd(_run(tmp_path).split())[-1])
    assert [a[-1] for a in steps[1]["alt"]] == ["prepack", "failed"]
