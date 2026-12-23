"""Fix #219: jsbundling-rails + bos/ignore'lu app/assets/builds -> Rails sunucusundan once JS derlemesi
(sh1nj1/collavre: Propshaft::MissingAssetError). Belirsizlikte plan birebir ayni kalir."""
import json
from pathlib import Path

from backend.services.polyglot import _plan

PORT = 3000
GEMS = 'source "https://rubygems.org"\ngem "rails"\ngem "propshaft"\ngem "jsbundling-rails"\n'
FILES = {"Gemfile": GEMS, "package.json": json.dumps({"scripts": {"build": "node script/build.cjs"}}),
         ".gitignore": "/app/assets/builds/*\n!/app/assets/builds/.keep\n", "app/assets/builds/.keep": ""}


def _repo(root: Path, **over):
    files = {**FILES, **over}
    for name, body in files.items():
        if body is None:
            continue
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def _plain(tmp_path, **over):
    return _plan(_repo(tmp_path, **over), PORT)


def test_signal_prepends_js_build_and_node(tmp_path):
    plan = _plain(tmp_path)
    assert plan["framework"] == "ruby_rails"
    assert plan["run"].startswith("(npm install && npm run build || echo WARNING: JS build failed) && bundle exec rails server")
    assert "nodejs" in plan["docker_pre"] and "npm" in plan["docker_pre"]


def test_package_lock_uses_npm_ci(tmp_path):
    assert "npm ci &&" in _plain(tmp_path, **{"package-lock.json": "{}"})["run"]


def test_unaffected_projects_are_identical_to_baseline(tmp_path):
    base = _plain(tmp_path / "base", **{"Gemfile": GEMS.replace('gem "jsbundling-rails"\n', "")})
    assert base["run"].startswith("bundle exec rails server") and "nodejs" not in base["docker_pre"]
    # her bir sinyal eksikse ayni (baseline) komut/on hazirlik
    for name, over in {
        "no_build_script": {"package.json": json.dumps({"scripts": {"test": "jest"}})},
        "not_ignored": {".gitignore": "log\n"},
        "output_present": {"app/assets/builds/app.js": "x"},
        "yarn": {"yarn.lock": ""},
        "pnpm": {"pnpm-lock.yaml": ""},
        "no_package_json": {"package.json": None},
    }.items():
        p = _plain(tmp_path / name, **over)
        assert p["run"] == base["run"] and p["docker_pre"] == base["docker_pre"], name


def test_non_rails_ruby_unaffected(tmp_path):
    plan = _plain(tmp_path, Gemfile='gem "sinatra"\ngem "jsbundling-rails"\n')
    assert "npm run build" not in plan["run"]
