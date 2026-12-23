"""Fix #253: playground/example importing the package's own name -> root prepare script (dev:prepare > prepack > build) runs once."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services.node_selfimport import imports_own_name, prepare_script, with_self_import_prepare


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _run(root):
    return StackDetector()._inspect_package_json(root / "package.json", 3000)


NUXT = {"name": "my-mod", "scripts": {"dev": "nuxi dev playground", "prepack": "nuxt-module-build build",
                                      "dev:prepare": "nuxt-module-build build --stub && nuxi prepare playground"}}


def test_nuxt_module_playground_runs_dev_prepare_first(tmp_path):
    _w(tmp_path, "package.json", NUXT)
    _w(tmp_path, "playground/nuxt.config.ts", "export default defineNuxtConfig({ modules: ['@nuxt/content', 'my-mod'] })")
    info = _run(tmp_path)
    run = info["run_command"]
    assert run.startswith("(pnpm run dev:prepare || echo WARNING: dev:prepare failed) && ") or run.startswith("(npm run dev:prepare")
    assert run.count("dev:prepare") == 2 and run.endswith("npm run dev -- --port 3000") and "Fix #253" in info["note"]


def test_priority_dev_prepare_then_prepack_then_build(tmp_path):
    scripts = {"dev": "vite", "build": "tsc", "prepack": "tsc -p .", "dev:prepare": "stub"}
    _w(tmp_path, "package.json", {"name": "lib", "scripts": scripts})
    _w(tmp_path, "example/main.ts", "import { x } from 'lib'")
    assert prepare_script(tmp_path) == "dev:prepare"
    del scripts["dev:prepare"]
    _w(tmp_path, "package.json", {"name": "lib", "scripts": scripts})
    assert prepare_script(tmp_path) == "prepack"
    del scripts["prepack"]
    _w(tmp_path, "package.json", {"name": "lib", "scripts": scripts})
    assert prepare_script(tmp_path) == "build"


def test_subpath_import_counts_but_substring_name_does_not(tmp_path):
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite", "build": "tsc"}})
    _w(tmp_path, "playground/a.ts", "import x from 'lib-other'; import y from 'mylib'")
    assert not imports_own_name(tmp_path, "lib")
    _w(tmp_path, "playground/b.ts", 'import z from "lib/runtime"')
    assert imports_own_name(tmp_path, "lib")


def test_unchanged_without_import_script_or_when_dist_exists(tmp_path):
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite"}})  # betik yok
    _w(tmp_path, "example/main.ts", "import 'lib'")
    assert with_self_import_prepare(tmp_path / "package.json", "npm", "npm run dev") == "npm run dev"
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite", "build": "tsc"}})
    assert with_self_import_prepare(tmp_path / "package.json", "npm", "npm run dev").startswith("(npm run build")
    _w(tmp_path, "dist/index.js", "x")
    assert with_self_import_prepare(tmp_path / "package.json", "npm", "npm run dev") == "npm run dev"


def test_unchanged_when_lifecycle_or_command_already_prepares(tmp_path):
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite", "build": "tsc", "postinstall": "npm run build"}})
    _w(tmp_path, "example/main.ts", "import 'lib'")
    assert with_self_import_prepare(tmp_path / "package.json", "npm", "npm run dev") == "npm run dev"
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite", "build": "tsc"}})
    assert with_self_import_prepare(tmp_path / "package.json", "npm", "npm run build && npm run dev") == "npm run build && npm run dev"


def test_composes_with_prisma_fix214_without_conflict(tmp_path):
    _w(tmp_path, "package.json", {"name": "lib", "scripts": {"dev": "vite", "build": "tsc"},
                                  "dependencies": {"prisma": "5", "@prisma/client": "5"}})
    _w(tmp_path, "prisma/schema.prisma", 'generator client {\n  provider = "prisma-client-js"\n}\n')
    _w(tmp_path, "example/main.ts", "import 'lib'")
    run = _run(tmp_path)["run_command"]
    assert run.count("prisma generate") == 1 and run.count("run build") == 1
    assert run.index("prisma generate") < run.index("run build")  # #214 en basta kalir: derleme istemci tiplerine ihtiyac duyar


def test_fix244_subpackage_run_is_not_affected(tmp_path):
    # kok kutuphane, playground kendi sunucusu: #244 playground paketini calistirir; o paket kendi adini iceri aktarmiyor
    _w(tmp_path, "package.json", {"name": "lib", "main": "dist/index.js", "scripts": {"dev": "tsdown --watch", "build": "tsdown"}})
    _w(tmp_path, "playground/package.json", {"name": "pg", "scripts": {"dev": "nuxt dev", "build": "nuxt build"}})
    _w(tmp_path, "playground/app.vue", "import 'lib'")
    svc = StackDetector().analyze(tmp_path, 8301).services[0]
    assert svc["working_dir"] == "playground" and "Fix #244" in svc["note"] and "Fix #253" not in svc["note"]
    assert "run build" not in svc["run_command"]
