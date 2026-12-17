"""Fix #143: bildirilmis Hugo surumu imaj etiketini belirler."""
from backend.services import polyglot


def _site(tmp_path, name, text):
    f = tmp_path / name
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(text, encoding="utf-8")


def test_workflow_pin_selects_tag(tmp_path):
    # felipecordero/felipecordero.github.io: HUGO_VERSION 0.147.3, exts (0.154.5) ile tema kirildi
    _site(tmp_path, ".github/workflows/hugo.yml", "env:\n  HUGO_VERSION: 0.147.3\n")
    assert polyglot._hugo_image(tmp_path) == "hugomods/hugo:exts-0.147.3"


def test_netlify_and_peaceiris_and_tool_versions(tmp_path):
    _site(tmp_path, "netlify.toml", '[build.environment]\n  HUGO_VERSION = "0.120.4"\n')
    assert polyglot._hugo_declared_version(tmp_path) == "0.120.4"
    other = tmp_path / "b"
    _site(other, ".github/workflows/gh.yaml", "      - uses: peaceiris/actions-hugo@v3\n        with:\n"
                                              "          hugo-version: '0.128.0'\n")
    assert polyglot._hugo_declared_version(other) == "0.128.0"
    tv = tmp_path / "c"
    _site(tv, ".tool-versions", "hugo extended_0.140.2\n")
    assert polyglot._hugo_declared_version(tv) == "0.140.2"


def test_unpublished_or_too_old_pin_falls_back(tmp_path):
    # rladies/rladiesguide: 0.167.0 bildiriyor ama hugomods'ta yok
    _site(tmp_path, "netlify.toml", 'HUGO_VERSION = "0.167.0"\n')
    assert not polyglot._hugo_image(tmp_path).startswith("hugomods/hugo:exts-0.167")
    _site(tmp_path, "netlify.toml", 'HUGO_VERSION = "0.80.0"\n')
    assert "0.80.0" not in polyglot._hugo_image(tmp_path)


def test_hugo_site_with_package_json_installs_node_modules(tmp_path):
    # Fix #144 - felipecordero.github.io: PostCSS 'Cannot find module tailwindcss'
    _site(tmp_path, "hugo.toml", "baseURL = '/'\n")
    (tmp_path / "content").mkdir()
    (tmp_path / "layouts").mkdir()
    plan = polyglot._plan(tmp_path, 9000)
    assert plan["framework"] == "hugo" and plan["run"].startswith("hugo server")
    _site(tmp_path, "package.json", '{"devDependencies": {"tailwindcss": "3"}}')
    _site(tmp_path, "package-lock.json", "{}")
    assert polyglot._plan(tmp_path, 9000)["run"].startswith("npm ci --no-audit --no-fund && hugo server")
