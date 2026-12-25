"""Fix #773: `tailwindcss-rails` kullanan depoda tailwind.css sunucudan once uretilir (package.json gerekmez).

vol1ura/Sat_9am_5km (4dde2e7.log:951): `The asset "tailwind.css" is not present in the asset pipeline.` -> her istek 500.
"""
import pytest

from backend.services import command_risk
from backend.services.polyglot import _plan

IGNORE = "/app/assets/builds/*\n!/app/assets/builds/.keep\n"
BUILD = "bundle exec rails tailwindcss:build"


def _repo(root, gem='gem "tailwindcss-rails"\n', **files):
    base = {"Gemfile": f'source "https://rubygems.org"\ngem "rails"\n{gem}', ".gitignore": IGNORE,
            "app/assets/builds/.keep": "", "app/assets/tailwind/application.css": '@import "tailwindcss";\n', **files}
    for name, text in base.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return _plan(root, 3000)["run"]


def test_css_is_built_before_the_server_and_failure_only_warns(tmp_path):
    run = _repo(tmp_path)
    assert f"({BUILD} || echo WARNING: tailwind build failed) && " in run
    assert run.index(BUILD) < run.index("rails server")
    assert not command_risk.gate([run], False)


def test_js_build_and_tailwind_run_together(tmp_path):
    run = _repo(tmp_path, gem='gem "tailwindcss-rails"\ngem "jsbundling-rails"\n',
                **{"package.json": '{"scripts": {"build": "esbuild x"}}'})
    assert run.index("npm run build") < run.index(BUILD) < run.index("rails server")


@pytest.mark.parametrize("change", [{"gem": ""}, {"app/assets/builds/tailwind.css": "body{}"}, {".gitignore": "/log/*\n"}])
def test_other_rails_apps_keep_their_command(tmp_path, change):
    assert "tailwindcss:build" not in _repo(tmp_path, **change)
