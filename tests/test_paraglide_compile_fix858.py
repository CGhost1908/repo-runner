"""Fix #858: cok metinli paraglide projesi Vite acilmadan once kendi betigiyle derlenir (paoloviviani/Cerea)."""
import json

import pytest

from backend.services.node_codegen import with_codegen_script

RUN = "npm run dev -- --port 8301"


def _repo(tmp_path, scripts, config='export default defineConfig({\n\toutdir: "./src/lib/paraglide",\n});', ignore="src/lib/paraglide\n"):
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"dev": "vite dev", **scripts}}), encoding="utf-8")
    (tmp_path / ".gitignore").write_text(ignore, encoding="utf-8")
    (tmp_path / "project.inlang").mkdir()
    (tmp_path / "project.inlang" / "paraglide.config.ts").write_text(config, encoding="utf-8")
    return tmp_path / "package.json"


@pytest.mark.parametrize("body, config", [
    ("paraglide-js compile --project ./project.inlang", None),
    ("paraglide-js compile --project ./project.inlang --outdir ./src/lib/paraglide", "")])
def test_own_compile_script_runs_before_vite(tmp_path, body, config):
    pkg = _repo(tmp_path, {"i18n:compile": body}, *([] if config is None else [config]))
    assert with_codegen_script(pkg, "npm", RUN) == f"(npm run i18n:compile || echo WARNING: codegen script i18n:compile failed) && {RUN}"


@pytest.mark.parametrize("scripts, config, ignore", [
    ({"i18n:compile": "paraglide-js compile"}, "", "src/lib/paraglide\n"),
    ({"i18n:compile": "paraglide-js compile"}, 'outdir: "./src/lib/paraglide"', "dist\n"),
    ({"i18n:compile": "paraglide-js compile", "predev": "npm run i18n:compile"}, 'outdir: "./src/lib/paraglide"', "src/lib/paraglide\n"),
    ({"i18n:check": "node check.js"}, 'outdir: "./src/lib/paraglide"', "src/lib/paraglide\n")])
def test_unclear_or_already_wired_projects_keep_their_command(tmp_path, scripts, config, ignore):
    assert with_codegen_script(_repo(tmp_path, scripts, config, ignore), "npm", RUN) == RUN
