"""Fix #884: `--extends` ile baglanan Nuxt katmaninin uretilmemis tsconfig'i icin `dev:prepare` calisir (nuxt-content/docus)."""
import json

import pytest

from backend.services.node_selfimport import with_self_import_prepare

SCRIPTS = {"dev": "pnpm run docs:dev", "docs:dev": "cd docs && TMPDIR=/tmp nuxt dev --extends ../layer",
           "dev:prepare": "nuxt prepare layer && nuxt prepare docs --extends ../layer"}
TSCONFIG = json.dumps({"files": [], "references": [{"path": "./.nuxt/tsconfig.app.json"}]})
RUN = "pnpm run dev --port 8301"


def _repo(tmp_path, scripts=SCRIPTS, tsconfig=TSCONFIG):
    (tmp_path / "package.json").write_text(json.dumps({"name": "docus", "scripts": scripts}), encoding="utf-8")
    (tmp_path / "layer").mkdir()
    (tmp_path / "layer" / "tsconfig.json").write_text(tsconfig, encoding="utf-8")
    return tmp_path / "package.json"


def test_prepare_runs_before_dev(tmp_path):
    command = with_self_import_prepare(_repo(tmp_path), "pnpm", RUN)
    assert "pnpm run dev:prepare" in command and command.endswith(RUN)


def test_nothing_changes_once_generated(tmp_path):
    package = _repo(tmp_path)
    (tmp_path / "layer" / ".nuxt").mkdir()
    (tmp_path / "layer" / ".nuxt" / "tsconfig.app.json").write_text("{}", encoding="utf-8")
    assert with_self_import_prepare(package, "pnpm", RUN) == RUN


@pytest.mark.parametrize("scripts, tsconfig", [
    ({k: v for k, v in SCRIPTS.items() if k != "dev:prepare"}, TSCONFIG), (SCRIPTS, "{}"),
    ({**SCRIPTS, "docs:dev": "cd docs && nuxt dev"}, TSCONFIG), ({**SCRIPTS, "docs:dev": "nuxt dev --extends ../../x"}, TSCONFIG)])
def test_other_layouts_are_untouched(tmp_path, scripts, tsconfig):
    assert with_self_import_prepare(_repo(tmp_path, scripts, tsconfig), "pnpm", RUN) == RUN
