"""Fix #927: bellege sigmayan tsup zincirinde tip dosyalari uretilmez (Crossmint/crossmint-sdk)."""
import json

import pytest

from backend.services import tsup_no_dts
from backend.services.detector_node import _with_workspace_builds

HEAVY = "pnpm generate && cross-env NODE_OPTIONS='--max-old-space-size=8192' tsup"


def _repo(root, base="tsup", wallets=HEAVY):
    def package(folder, name, deps, **scripts):
        (root / folder).mkdir(parents=True)
        (root / folder / "package.json").write_text(json.dumps(
            {"name": name, "main": "dist/index.js", "scripts": scripts, "dependencies": deps}), encoding="utf-8")

    (root / "package.json").write_text('{"name": "root", "private": true}', encoding="utf-8")
    (root / "pnpm-workspace.yaml").write_text("packages:\n  - 'packages/*'\n  - 'apps/*'\n", encoding="utf-8")
    package("packages/base", "@x/base", {}, build=base)
    package("packages/wallets", "@x/wallets", {"@x/base": "workspace:*"}, build=wallets)
    package("apps/web", "@x/web", {"@x/wallets": "workspace:*"}, dev="next dev", start="next start")
    return root / "apps/web/package.json"


def _command(tmp_path, monkeypatch, script="dev", ram=16078, **kw):
    monkeypatch.setattr(tsup_no_dts, "memory_mb", lambda: ram and (ram, 1))
    return _with_workspace_builds(_repo(tmp_path, **kw), "pnpm", f"pnpm run {script}")


PLAIN = "pnpm --filter @x/base run build && pnpm --filter @x/wallets run build && pnpm run "


def test_types_are_skipped_when_the_build_asks_for_more_than_half_the_memory(tmp_path, monkeypatch):
    assert _command(tmp_path, monkeypatch) == (
        "pnpm --filter @x/base run build --no-dts && pnpm --filter @x/wallets run build --no-dts && pnpm run dev")


@pytest.mark.parametrize("script,kw", [
    ("start", {}), ("dev", {"ram": 32000}), ("dev", {"ram": None}), ("dev", {"wallets": "tsup"}), ("dev", {"base": "tsc -b"}),
    ("dev", {"base": "tsup && node scripts/types.js"})])
def test_other_chains_stay_the_same(tmp_path, monkeypatch, script, kw):
    assert _command(tmp_path, monkeypatch, script, **kw) == PLAIN + script


def test_npm_needs_the_separator(monkeypatch):
    monkeypatch.setattr(tsup_no_dts, "memory_mb", lambda: (16078, 1))
    assert tsup_no_dts.flagged("npm", "dev", ["npm run build -w a"], [HEAVY]) == ["npm run build -w a -- --no-dts"]
