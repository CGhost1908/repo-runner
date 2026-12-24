"""Fix #402: `build` betigi olmayan workspace bagimliligi, dist'i eksikse `prepack` ile uretilir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _pimolu(root: Path, prepack: str) -> str:
    """pimoludev/ui: react -> themes (yalniz build:* + prepack) -> design-tokens; 6c868ad.log:141 TS2307 themes/presets."""
    _w(root / "pnpm-workspace.yaml", "packages:\n  - 'packages/*'\n  - 'registry/*'\n  - 'apps/*'\n")
    _w(root / "pnpm-lock.yaml", "")
    _w(root / "packages/design-tokens/package.json", {
        "name": "@pimolu/design-tokens", "exports": {"./x": "./dist/x.js"}, "scripts": {"build": "node scripts/build.mjs"}})
    _w(root / "packages/themes/package.json", {
        "name": "@pimolu/themes", "dependencies": {"@pimolu/design-tokens": "0.1.0-beta.14"},
        "exports": {"./presets.css": "./style-presets.css",
                    "./presets": {"types": "./dist/presets.d.ts", "default": "./dist/presets.js"}},
        "scripts": {"build:presets": "node scripts/build-presets.mjs", "prepack": prepack, "test": "node --test"}})
    _w(root / "packages/themes/style-presets.css", "")
    _w(root / "registry/react/package.json", {
        "name": "@pimolu/react", "main": "./dist/index.js", "scripts": {"build": "node scripts/build.mjs"},
        "dependencies": {"@pimolu/themes": "0.1.0-beta.14"}})
    app = root / "apps/website/package.json"
    _w(app, {"name": "@pimolu/website", "scripts": {"dev": "pnpm docs:generate && next dev -p 3001"},
             "dependencies": {"@pimolu/react": "workspace:*", "next": "16.4.6"}})
    return StackDetector()._inspect_package_json(app, 8308)["run_command"]


def test_prepack_runs_between_its_dependency_and_its_consumer(tmp_path):
    cmd = _pimolu(tmp_path, "pnpm clean && pnpm --dir ../design-tokens build && pnpm build:presets")
    assert cmd == ("pnpm --filter @pimolu/design-tokens run build && pnpm --filter @pimolu/themes run prepack && "
                   "pnpm --filter @pimolu/react run build && pnpm run dev")


def test_publishing_prepack_is_not_run(tmp_path):
    assert "themes" not in _pimolu(tmp_path, "git diff --exit-code && pnpm build:presets")
