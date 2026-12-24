"""Fix #446: eski Ruby imajinda kilitteki Bundler kurulur, ikili gem yerine kaynak gem secilir, apt nodejs yoksa Node `n` ile gelir."""
import pytest

from backend.services import polyglot

LOCK = "GEM\n  specs:\n    ffi (1.17.4)\n    execjs (2.8.1)\n\nPLATFORMS\n  {plat}\n\nBUNDLED WITH\n   {ver}\n"


def _install(root, ver, image, plat="ruby"):
    (root / "Gemfile.lock").write_text(LOCK.format(ver=ver, plat=plat), encoding="utf-8")
    return polyglot._bundle_install(root, image)


# metaflop/metaflop-www 6c868ad: "running version of Bundler (2.1.4) is older than the version that created the lockfile
# (2.4.21)" ve "ffi-1.17.4-x86_64-linux-musl requires ruby version < 4.1.dev, >= 3.0 ... ruby 2.7.7p221"
def test_metaflop_ruby_27(tmp_path):
    cmd = _install(tmp_path, "2.4.21", "ruby:2.7.7")
    assert cmd == ("(gem install bundler -v 2.4.21 --no-document || echo 'UYARI: Bundler 2.4.21 kurulamadi, imajdaki surumle "
                   "devam ediliyor'); export BUNDLE_FORCE_RUBY_PLATFORM=true; bundle install")


@pytest.mark.parametrize("ver,image,plat,parts", [
    ("2.1.4", "ruby:2.7.7", "ruby", ["export BUNDLE_FORCE_RUBY_PLATFORM=true; bundle install"]),
    ("2.4.21", "ruby:3.0.2", "ruby", ["-v 2.4.21"]),
    ("2.4.21", "ruby:2.7.7", "ruby\n  x86_64-linux", ["-v 2.4.21"]),
])
def test_partial_needs(tmp_path, ver, image, plat, parts):
    cmd = _install(tmp_path, ver, image, plat)
    assert all(p in cmd for p in parts)
    assert ("gem install bundler" in cmd) is (ver == "2.4.21")
    assert ("FORCE_RUBY" in cmd) is (plat == "ruby" and "2.7" in image)


@pytest.mark.parametrize("ver,image", [("2.4.21", "ruby:3.1"), ("2.2.3", "ruby:3.0.2"), ("4.0.1", "ruby:3.4"), ("2.4.1", "ruby:3")])
def test_modern_ruby_unchanged(tmp_path, ver, image):
    assert _install(tmp_path, ver, image) == "bundle install"


def test_node_fallback_when_apt_has_no_nodejs(tmp_path):
    (tmp_path / "Gemfile").write_text('gem "sinatra"\ngem "uglifier"\n', encoding="utf-8")
    (tmp_path / "Gemfile.lock").write_text(LOCK.format(ver="2.4.21", plat="ruby"), encoding="utf-8")
    pre = polyglot._plan(tmp_path, 4000)["docker_pre"]
    assert pre.index("apt-get install") < pre.index("(command -v node > /dev/null || (curl -fsSL -o /usr/local/bin/n")
    assert "$" not in pre and '"' not in pre
