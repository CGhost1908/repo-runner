"""Fix #214: uretilmemis Prisma istemcisi icin baslatmadan once `prisma generate` (kume: prisma_codegen).

Kapsanan: palavido-dev/gratis-gis (workspace uyesinde schema), Nerimity/nerimity-server (kokte schema + `output`).
Belirsizlikte ya da etkilenmeyen projelerde komut birebir ayni kalir.
"""
import json
import re
from pathlib import Path

from backend.services import command_risk
from backend.services.detector import StackDetector

SCHEMA = 'generator client {\n  provider = "prisma-client-js"\n}\n\ndatasource db {\n  provider = "postgresql"\n}\n'
SCHEMA_OUT = 'generator client {\n  provider = "prisma-client"\n  output   = "../src/generated/prisma"\n}\n'


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _s(cmd: str) -> str:
    """Bastaki PORT=<n> ortam oneki atilir (dogrulanan: onekin yalniz basta, bir kez durdugu)."""
    assert cmd.count("PORT=") <= 1
    return re.sub(r"^PORT=\d+ ", "", cmd)


def _root_app(root: Path, scripts=None, extra=None, schema=SCHEMA, lock="pnpm-lock.yaml") -> str:
    data = {"name": "app", "scripts": scripts or {"dev": "nest start --watch"},
            "dependencies": {"@prisma/client": "7", "express": "4"}, "devDependencies": {"prisma": "7"}}
    data.update(extra or {})
    _w(root / "package.json", data)
    _w(root / "prisma" / "schema.prisma", schema)
    (root / lock).write_text("", encoding="utf-8")
    return _s(StackDetector()._inspect_package_json(root / "package.json", 3000)["run_command"])


def _monorepo(root: Path, members: dict, root_scripts=None, lock="pnpm-lock.yaml") -> str:
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'apps/*'\n")
    _w(root / "package.json", {"name": "root", "scripts": root_scripts or {"dev": "turbo run dev"},
                               "devDependencies": {"turbo": "2"}})
    (root / lock).write_text("", encoding="utf-8")
    for name, spec in members.items():
        _w(root / "apps" / name / "package.json", spec["pkg"])
        if spec.get("schema"):
            _w(root / "apps" / name / "prisma" / "schema.prisma", spec["schema"])
    return _s(StackDetector()._inspect_package_json(root / "package.json", 3000)["run_command"])


def _api(schema=SCHEMA, scripts=None, deps=None):
    return {"pkg": {"name": "@acme/api", "scripts": scripts or {"dev": "nest build && node dist/main.js"},
                    "dependencies": deps or {"@prisma/client": "7"}, "devDependencies": {"prisma": "7"}},
            "schema": schema}


def test_root_schema_gets_generate_first(tmp_path):
    cmd = _root_app(tmp_path)
    assert cmd.startswith("pnpm exec prisma generate && ")
    assert cmd.count("generate") == 1 and "pnpm run dev" in cmd


def test_env_prefix_stays_in_front(tmp_path):
    from backend.services.node_prisma import with_prisma_generate
    _root_app(tmp_path)
    assert with_prisma_generate(tmp_path / "package.json", "pnpm", "PORT=3000 pnpm run dev") == \
        "PORT=3000 pnpm exec prisma generate && pnpm run dev"


def test_output_dir_schema_nerimity_shape(tmp_path):
    cmd = _root_app(tmp_path, schema=SCHEMA_OUT, scripts={"dev": "concurrently \"pnpm dev-api\" \"pnpm dev-ws\"",
                                                           "dev-api": "tsdown --watch"})
    assert "prisma generate &&" in cmd


def test_workspace_member_single_candidate_gratis_shape(tmp_path):
    cmd = _monorepo(tmp_path, {"portal-api": _api(), "web": {"pkg": {"name": "web", "scripts": {"dev": "vite"}}}})
    assert cmd.startswith("pnpm --filter @acme/api exec prisma generate && ")
    assert "pnpm run dev" in cmd


def test_npm_and_yarn_forms(tmp_path):
    a = tmp_path / "a"
    assert "npx --no-install prisma generate && " in _root_app(a, lock="package-lock.json")
    b = tmp_path / "b"
    assert "yarn run prisma generate && " in _root_app(b, lock="yarn.lock")
    c = tmp_path / "c"
    assert _monorepo(c, {"api": _api()}, lock="package-lock.json").startswith("npm exec -w @acme/api -- prisma generate && ")


def test_two_member_candidates_unchanged(tmp_path):
    other = _api()
    other["pkg"] = {**other["pkg"], "name": "@acme/other"}
    cmd = _monorepo(tmp_path, {"api": _api(), "other": other})
    assert "prisma" not in cmd


def test_postinstall_generate_unchanged(tmp_path):
    cmd = _root_app(tmp_path, scripts={"dev": "nest start", "postinstall": "prisma generate"})
    assert "prisma" not in cmd


def test_dev_script_mentions_prisma_unchanged(tmp_path):
    assert "prisma generate" not in _root_app(tmp_path, scripts={"dev": "prisma migrate dev && nest start"})


def test_turbo_generate_pipeline_unchanged(tmp_path):
    _w(tmp_path / "turbo.json", '{"tasks": {"dev": {"dependsOn": ["^db:generate"]}}}')
    cmd = _monorepo(tmp_path, {"api": _api()})
    assert "prisma generate" not in cmd


def test_existing_output_dir_unchanged(tmp_path):
    _w(tmp_path / "src" / "generated" / "prisma" / "client.ts", "export {}")
    assert "prisma generate" not in _root_app(tmp_path, schema=SCHEMA_OUT)


def test_two_generators_unchanged(tmp_path):
    two = SCHEMA + '\ngenerator erd {\n  provider = "prisma-erd-generator"\n}\n'
    assert "prisma generate" not in _root_app(tmp_path, schema=two)


def test_missing_prisma_dependency_unchanged(tmp_path):
    _w(tmp_path / "package.json", {"name": "x", "scripts": {"dev": "node a.js"}, "dependencies": {"@prisma/client": "7"}})
    _w(tmp_path / "prisma" / "schema.prisma", SCHEMA)
    assert "prisma generate" not in StackDetector()._inspect_package_json(tmp_path / "package.json", 3000)["run_command"]


def test_schema_without_client_dep_member_unchanged(tmp_path):
    cmd = _monorepo(tmp_path, {"api": _api(deps={"express": "4"})})
    assert "prisma" not in cmd


def test_unaffected_project_command_identical(tmp_path, monkeypatch):
    """Prisma'siz proje: uretilen komut, kural devre disiyken uretilenle birebir ayni."""
    from backend.services import node_prisma
    from backend.services.node_prisma import with_prisma_generate
    _w(tmp_path / "package.json", {"name": "plain", "scripts": {"dev": "vite"}, "devDependencies": {"vite": "5"}})
    (tmp_path / "pnpm-lock.yaml").write_text("", encoding="utf-8")
    pkg = tmp_path / "package.json"
    for cmd in ("pnpm run dev", "PORT=3000 pnpm run dev", "npm run dev -- --port 3000", None):
        assert with_prisma_generate(pkg, "pnpm", cmd) == cmd
    after = StackDetector()._inspect_package_json(pkg, 3000)
    monkeypatch.setattr(node_prisma, "with_prisma_generate", lambda p, pm, run: run)
    before = StackDetector()._inspect_package_json(pkg, 3000)
    assert after == before and "prisma" not in json.dumps(after)


def test_already_has_generate_not_duplicated(tmp_path):
    from backend.services.node_prisma import with_prisma_generate
    _root_app(tmp_path)
    cmd = "pnpm exec prisma generate && pnpm run dev"
    assert with_prisma_generate(tmp_path / "package.json", "pnpm", cmd) == cmd


def test_bun_unchanged(tmp_path):
    from backend.services.node_prisma import with_prisma_generate
    _root_app(tmp_path)
    assert with_prisma_generate(tmp_path / "package.json", "bun", "bun run dev") == "bun run dev"


def test_command_risk_clean():
    cmds = ["pnpm exec prisma generate && pnpm run dev", "pnpm --filter @acme/api exec prisma generate && pnpm run dev",
            "npx --no-install prisma generate && npm run dev"]
    assert command_risk.assess(cmds) == []
