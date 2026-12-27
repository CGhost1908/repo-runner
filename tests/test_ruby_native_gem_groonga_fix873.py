"""Fix #873: Gemfile.lock'ta `rroonga` (groonga yerel uzantisi) varsa konteynerde libgroonga-dev apt ile kurulur (ana makineye degil).

Kanit: myokoym/aozorasearch cbbe641.log:190-194 `checking for groonga version (>= 12.0.2)... no (nonexistent)` ->
`configuring... failed`. Esleme gem adina gore tek tabloda (polyglot.RUBY_GEM_APT_PACKAGES) tutulur."""
from backend.services import polyglot

APT = "apt-get update && apt-get install -y --no-install-recommends"


def _w(root, rel, text):
    (root / rel).write_text(text, encoding="utf-8")


def _lock(*gems):
    body = "".join(f"    {g}\n" for g in gems)
    return f"GEM\n  remote: https://rubygems.org/\n  specs:\n{body}\nBUNDLED WITH\n   2.4.19\n"


def _plan(root):
    return polyglot._plan(root, 8308)


def test_rroonga_in_lockfile_installs_groonga_dev_in_container(tmp_path):
    _w(tmp_path, "Gemfile", 'source "https://rubygems.org"\ngemspec\n')
    _w(tmp_path, "config.ru", "run ->(e) { [200, {}, []] }\n")
    _w(tmp_path, "Gemfile.lock", _lock("pkg-config (1.6.5)", "rroonga (15.0.4)\n      pkg-config"))
    plan = _plan(tmp_path)
    assert f"{APT} libgroonga-dev " in plan["docker_pre"]
    assert plan["install"].endswith("bundle install")


def test_rroonga_in_gemfile_without_lock(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rack"\ngem "rroonga"\n')
    assert f"{APT} libgroonga-dev " in _plan(tmp_path)["docker_pre"]


def test_rroonga_only_as_dependency_line_does_not_count(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rack"\n')
    _w(tmp_path, "Gemfile.lock", _lock("other (1.0)\n      rroonga (>= 5.0.0)"))
    assert _plan(tmp_path)["docker_pre"] == ""


def test_no_native_gem_signal_keeps_prelude_unchanged(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rack"\n')
    _w(tmp_path, "Gemfile.lock", _lock("rack (3.0.0)"))
    assert _plan(tmp_path)["docker_pre"] == ""


def test_table_is_keyed_by_gem_name_and_keeps_existing_rows():
    t = polyglot.RUBY_GEM_APT_PACKAGES
    assert t["rroonga"] == "libgroonga-dev"
    assert t["ruby-vips"] == "libvips-dev" and t["execjs"] == "nodejs"


def test_rroonga_combines_with_existing_rows_in_one_sorted_apt_command(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rack"\ngem "ruby-vips"\ngem "rroonga"\n')
    pre = _plan(tmp_path)["docker_pre"]
    assert pre.count("apt-get install") == 1
    assert f"{APT} libgroonga-dev libvips-dev " in pre
