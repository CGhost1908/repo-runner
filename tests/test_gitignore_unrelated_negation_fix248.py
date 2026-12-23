"""Fix #248: .gitignore'daki ilgisiz olumsuzlama (`!/.env.test`, `!/tmp/pids/`) `_gitignored` kararini bozmaz.

(sh1nj1/collavre: Rails varsayilan .gitignore'u `!/.env.test` gibi satirlar tasidigi icin Fix #219 hic uygulanmadi,
`Propshaft::MissingAssetError: collavre_history.js` surdu.) Ag ve surec yok.
"""
import json

import pytest

from backend.services import node_codegen
from backend.services.polyglot import _plan

RAILS_IGNORE = """/.env*
!/.env.test
/log/*
!/log/.keep
/tmp/*
!/tmp/
!/tmp/pids/
!/tmp/pids/.keep
/app/assets/builds/*
!/app/assets/builds/.keep
"""


def test_unrelated_negations_do_not_hide_the_ignored_directory():
    assert node_codegen._gitignored("app/assets/builds", RAILS_IGNORE)


@pytest.mark.parametrize("extra", ["!/app/assets/builds/app.js", "!/app/assets/builds", "!app/assets/*", "!/app/"])
def test_related_negation_keeps_the_uncertain_answer(extra):
    assert not node_codegen._gitignored("app/assets/builds", "/app/assets/builds/*\n" + extra + "\n")


def test_directory_not_ignored_stays_false_with_any_negations():
    assert not node_codegen._gitignored("app/assets/builds", "!/.env.test\n/log/*\n")


def test_existing_behaviours_unchanged():
    assert node_codegen._gitignored("src/generated", "/src/generated/\n")
    assert node_codegen._gitignored("src/generated", "src/*\n")
    assert not node_codegen._gitignored("a/b", "a\n!a/b\n")
    assert not node_codegen._gitignored("a/b", "c\n")


def test_rails_plan_gets_js_build_with_default_rails_gitignore(tmp_path):
    files = {"Gemfile": 'source "https://rubygems.org"\ngem "rails"\ngem "propshaft"\ngem "jsbundling-rails"\n',
             "package.json": json.dumps({"scripts": {"build": "node script/build.cjs"}}),
             ".gitignore": RAILS_IGNORE, "app/assets/builds/.keep": ""}
    for name, body in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    plan = _plan(tmp_path, 3000)
    assert plan["run"].startswith("(npm install && npm run build || echo WARNING: JS build failed) && bundle exec rails server")


def test_rails_plan_unchanged_when_builds_dir_is_not_ignored(tmp_path):
    files = {"Gemfile": 'source "https://rubygems.org"\ngem "rails"\ngem "propshaft"\ngem "jsbundling-rails"\n',
             "package.json": json.dumps({"scripts": {"build": "node script/build.cjs"}}),
             ".gitignore": "!/.env.test\n/log/*\n", "app/assets/builds/.keep": ""}
    for name, body in files.items():
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    assert _plan(tmp_path, 3000)["run"].startswith("bundle exec rails server")
