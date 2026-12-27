"""Fix #444: Rails JS on kosulu dogru Node surumu ve paket yoneticisiyle; vite_rails / node_modules varlik yollari icin yalniz kurulum."""
import json

import pytest

from backend.services.polyglot import _plan, analyze_polyglot

IGNORE = "/app/assets/builds/*\n!/app/assets/builds/.keep\n"


def _repo(root, gems, package, **files):
    base = {"Gemfile": 'source "https://rubygems.org"\ngem "rails"\n' + "".join(f'gem "{g}"\n' for g in gems),
            "package.json": json.dumps(package), ".gitignore": IGNORE, **files}
    for name, text in base.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def test_collavre_node_version_comes_from_engines(tmp_path):
    run = _plan(_repo(tmp_path, ["propshaft", "jsbundling-rails"], {"engines": {"node": ">=24"}, "scripts": {"build": "node script/build.cjs"}},
                      **{"package-lock.json": "{}"}), 3000)["run"]
    assert "&& n 24 &&" in run and "npm ci && npm run build || echo WARNING" in run
    assert run.index("n 24") < run.index("npm ci") < run.index("rails server")


def test_early_years_yarn_berry_with_css(tmp_path):
    run = _plan(_repo(tmp_path, ["jsbundling-rails", "cssbundling-rails"],
                      {"packageManager": "yarn@4.18.0", "scripts": {"build": "esbuild x", "build:css": "sass x"}}, **{"yarn.lock": ""}), 3000)["run"]
    assert ("corepack enable && (timeout 120 yarn --version || timeout 120 yarn --version || true) > /dev/null 2>&1 && "
            "yarn install && yarn run build && yarn run build:css") in run


@pytest.mark.parametrize("gems,files,node", [
    (["vite_rails"], {"config/vite.json": "{}", ".node-version": "24.24.0\n"}, "n 24"),
    ([], {"config/initializers/assets.rb": '%w[moment].each do |path|\n  Rails.application.config.assets.paths << '
                                           'Rails.root.join("node_modules/#{path}")\nend\n'}, "n 24"),
])
def test_modules_only(tmp_path, gems, files, node):
    run = _plan(_repo(tmp_path, gems, {"scripts": {"lint": "x"}}, **{"yarn.lock": ""}, **files), 3000)["run"]
    assert node in run and "yarn install || echo WARNING" in run and "run build" not in run


def test_no_signal_no_node(tmp_path):
    commented = "# Rails.application.config.assets.paths << Rails.root.join('node_modules')\n"
    run = _plan(_repo(tmp_path, [], {"scripts": {"build": "x"}}, **{"config/initializers/assets.rb": commented}), 3000)["run"]
    assert "npm" not in run and run.startswith("bundle exec rails server")


def test_fragment_survives_the_docker_shell(tmp_path):
    repo = _repo(tmp_path, ["jsbundling-rails"], {"scripts": {"build": "x"}})
    cmd = analyze_polyglot(repo, 8308, [], []).run_command
    script = cmd.split(' sh -c "', 1)[1]
    assert "$" not in script and script.count('"') == 1 and "tj/n/v10.2.0/bin/n" in script
