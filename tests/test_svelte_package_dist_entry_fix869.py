"""Fix #869: svelte-package ciktisi `dist/X.svelte` kaynak sayilmaz; derlenmemis kardes paketin `package` betigi dev'den once kosar."""
import json
from pathlib import Path

from backend.services.node_selfimport import _entries_missing, with_sibling_import_prepare

PKG = "svelte-package && publint"


def _w(root: Path, rel: str, data) -> None:
    f = root / rel
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _repo(root: Path, exports: dict, built: bool = False) -> None:
    _w(root, "package.json", {"name": "mono", "private": True, "scripts": {"dev": "vp run -r --parallel dev"}})
    _w(root, "pnpm-workspace.yaml", "packages:\n  - example\n  - packages/*\n")
    _w(root, "packages/lib/package.json", {"name": "my-lib", "svelte": "./dist/index.js", "exports": exports,
                                           "scripts": {"build": "vp build", "package": PKG}})
    _w(root, "example/package.json", {"name": "example", "scripts": {"dev": "vp dev"}, "devDependencies": {"my-lib": "workspace:*"}})
    _w(root, "example/src/routes/+page.svelte", "<script>import { Tags } from 'my-lib'</script>\n")
    if built:
        _w(root, "packages/lib/dist/index.js", "export {}")
        _w(root, "packages/lib/dist/Meta.svelte", "<p/>")


def _cmd(root):
    return with_sibling_import_prepare(root / "package.json", "pnpm", "pnpm run dev")


DIST_SVELTE = {".": {"types": "./dist/index.d.ts", "svelte": "./dist/index.js"},
               "./Meta.svelte": {"types": "./dist/Meta.svelte.d.ts", "svelte": "./dist/Meta.svelte"}}


def test_dist_svelte_export_triggers_package_script(tmp_path):
    _repo(tmp_path, DIST_SVELTE)
    out = _cmd(tmp_path)
    assert out.endswith("&& pnpm run dev") and "run package" in out and "my-lib" in out


def test_built_dist_is_left_alone(tmp_path):
    _repo(tmp_path, DIST_SVELTE, built=True)
    assert _cmd(tmp_path) == "pnpm run dev"


def test_source_svelte_entry_outside_dist_still_means_no_build(tmp_path):
    _repo(tmp_path, {".": {"svelte": "./src/lib/Meta.svelte"}})
    assert _cmd(tmp_path) == "pnpm run dev"
    assert _entries_missing(tmp_path / "packages/lib", {"exports": {".": "./src/Comp.svelte"}}) is False


def test_dist_ts_style_entries_unchanged_without_signal(tmp_path):
    # kardes ornek tarafindan iceri aktarilmiyorsa komut ayni kalir
    _repo(tmp_path, DIST_SVELTE)
    (tmp_path / "example/src/routes/+page.svelte").write_text("<p>hi</p>", encoding="utf-8")
    assert _cmd(tmp_path) == "pnpm run dev"
