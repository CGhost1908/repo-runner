"""Fix #149: Ruby gem'lerinin istedigi sistem kutuphaneleri (libvips, libarchive, nodejs) ve Jekyll icin webrick
yalniz Docker yolunda, bundle install'dan once kurulur."""
import pytest

from backend.services import polyglot

APT = "apt-get update && apt-get install -y --no-install-recommends"


def _w(root, rel, text):
    (root / rel).write_text(text, encoding="utf-8")


def _lock(*gems, extra=""):
    body = "".join(f"    {g}\n" for g in gems)
    return f"GEM\n  remote: https://rubygems.org/\n  specs:\n{body}{extra}\nBUNDLED WITH\n   2.5.9\n"


def _pre(tmp_path):
    return _plan(tmp_path)["docker_pre"]


def _plan(tmp_path):
    return polyglot._plan(tmp_path, 4000)


@pytest.mark.parametrize("gem,pkg", [
    ("ruby-vips", "libvips-dev"),
    ("ffi-libarchive", "libarchive-dev"),
    ("libarchive", "libarchive-dev"),
    ("execjs", "nodejs"),
])
def test_each_mapping_from_gemfile(tmp_path, gem, pkg):
    _w(tmp_path, "Gemfile", f'gem "rails"\ngem "{gem}"\n')
    pre = _pre(tmp_path)
    assert f"{APT} {pkg} " in pre


def test_gem_only_in_lockfile(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "image_processing"\n')
    _w(tmp_path, "Gemfile.lock", _lock("rails (7.1.0)", "ruby-vips (2.2.1)"))
    assert f"{APT} libvips-dev " in _pre(tmp_path)


def test_lockfile_dependency_line_does_not_count(tmp_path):
    # 6 bosluklu satir baska gem'in bagimliligidir; 'ruby-vips-extra' benzer ad
    _w(tmp_path, "Gemfile", 'gem "rails"\n')
    _w(tmp_path, "Gemfile.lock", _lock("image_processing (1.12)\n      ruby-vips (>= 2.0)", "ruby-vips-extra (1.0)"))
    assert _pre(tmp_path) == ""


def test_embedded_js_runtime_skips_nodejs(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "execjs"\n')
    _w(tmp_path, "Gemfile.lock", _lock("execjs (2.9.1)", "mini_racer (0.9.0)"))
    assert _pre(tmp_path) == ""


def test_embedded_js_runtime_in_gemfile_skips_nodejs(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "execjs"\ngem "therubyracer"\n')
    assert "nodejs" not in _pre(tmp_path)


def test_multiple_packages_single_sorted_apt_command(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "execjs"\ngem "ruby-vips"\ngem "ffi-libarchive"\ngem "libarchive"\n')
    pre = _pre(tmp_path)
    assert pre.count("apt-get install") == 1
    assert f"{APT} libarchive-dev libvips-dev nodejs " in pre


def test_apt_failure_warns_and_does_not_stop_install(tmp_path, monkeypatch):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "ruby-vips"\n')
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/x/docker" if n == "docker" else None)
    plan = _plan(tmp_path)
    cmd = polyglot._containerize(tmp_path, 4000, plan["image"], plan["install"], plan["run"], pre=plan["docker_pre"])
    script = cmd.split(' sh -c "', 1)[1].rstrip('"')
    group, rest = script.split("); ", 1)
    assert "|| echo 'UYARI" in group and group.startswith("(apt-get update")
    assert rest.startswith("bundle install && bundle exec rails server")  # || bundle install'i kapsamaz
    assert '"' not in script and "$" not in script


def test_apt_runs_before_bundle_install(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "execjs"\n')
    cmd = polyglot._containerize(tmp_path, 4000, "ruby:3.3", "bundle install", "bundle exec rails server",
                                 pre=_pre(tmp_path))
    assert cmd.index("apt-get") < cmd.index("bundle install")


def test_jekyll_old_lock_gets_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "github-pages"\n')
    _w(tmp_path, "Gemfile.lock", _lock("jekyll (3.10.0)", "github-pages (231)"))
    plan = _plan(tmp_path)
    assert plan["framework"] == "jekyll" and plan["image"].startswith("ruby:3")
    pre = plan["docker_pre"]
    assert f"gem install webrick -v {polyglot.WEBRICK_VERSION} --no-document --install-dir /opt/rr_webrick" in pre
    assert "export RUBYLIB=/opt/rr_webrick/gems/webrick-" in pre
    assert "apt-get" not in pre
    # kullanicinin Gemfile'i degismez
    assert (tmp_path / "Gemfile").read_text(encoding="utf-8") == 'gem "github-pages"\n'
    assert "bundle add" not in pre


def test_jekyll_without_lock_github_pages_gets_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "github-pages", group: :jekyll_plugins\n')
    assert "webrick" in _pre(tmp_path)


def test_jekyll_without_lock_old_constraint_gets_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "jekyll", "~> 3.8"\n')
    assert "webrick" in _pre(tmp_path)


def test_jekyll_new_lock_no_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "jekyll"\n')
    _w(tmp_path, "Gemfile.lock", _lock("jekyll (4.3.4)"))
    assert _pre(tmp_path) == ""


def test_jekyll_without_lock_unconstrained_no_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "jekyll"\n')
    assert _pre(tmp_path) == ""


def test_jekyll_webrick_already_declared(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "jekyll", "~> 3.9"\ngem "webrick"\n')
    assert _pre(tmp_path) == ""
    _w(tmp_path, "Gemfile", 'gem "jekyll", "~> 3.9"\n')
    _w(tmp_path, "Gemfile.lock", _lock("jekyll (3.9.5)", "webrick (1.8.1)"))
    assert _pre(tmp_path) == ""


def test_jekyll_old_ruby_image_no_webrick(tmp_path):
    _w(tmp_path, "Gemfile", 'ruby "2.7.8"\ngem "jekyll", "~> 3.8"\n')
    plan = _plan(tmp_path)
    assert plan["image"] == "ruby:2.7.8" and plan["docker_pre"] == ""


def test_jekyll_gets_apt_and_webrick_together(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "github-pages"\ngem "execjs"\n')
    pre = _pre(tmp_path)
    assert pre.index("apt-get") < pre.index("gem install webrick") < pre.index("export RUBYLIB")


def test_local_path_has_no_apt_or_webrick(tmp_path, monkeypatch):
    _w(tmp_path, "Gemfile", 'gem "github-pages"\ngem "ruby-vips"\n')
    _w(tmp_path, "_config.yml", "title: x\n")
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/x/bundle" if n == "bundle" else None)
    info = polyglot.analyze_polyglot(tmp_path, 4000, [], [])
    assert info.install_command == "bundle install"
    assert "apt-get" not in info.run_command and "webrick" not in info.run_command
    assert info.run_command.startswith("PORT=4000 bundle exec jekyll serve")


def test_docker_path_includes_prelude(tmp_path, monkeypatch):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "ruby-vips"\n')
    monkeypatch.setattr(polyglot.shutil, "which", lambda n: "/x/docker" if n == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 4000, [], [])
    assert info.install_command is None
    assert "apt-get install -y --no-install-recommends libvips-dev" in info.run_command


def test_unrelated_project_command_unchanged(tmp_path):
    _w(tmp_path, "Gemfile", 'gem "rails"\ngem "pg"\n')
    _w(tmp_path, "Gemfile.lock", _lock("rails (7.1.0)", "pg (1.5.4)"))
    plan = _plan(tmp_path)
    assert plan["docker_pre"] == ""
    cmd = polyglot._containerize(tmp_path, 4000, plan["image"], plan["install"], plan["run"], pre=plan["docker_pre"])
    expected = polyglot._containerize(tmp_path, 4000, plan["image"], plan["install"], plan["run"])
    assert cmd == expected
    assert 'sh -c "bundle install && bundle exec rails server -b 0.0.0.0 -p 4000"' in cmd
