"""Fix #255: ruby ffi `Could not open library 'libX.so'` -> table-mapped Debian package installed in the container, one retry."""
import re

from backend.services import polyglot, ruby_ffi_lib as rfl

LOG = ["Gem Load Error is: Could not open library 'assimp': assimp: cannot open shared object file.",
       "Could not open library 'libassimp.so': libassimp.so: cannot open shared object file: No such file or directory."]


def _svc(tmp_path, image="ruby:3.4"):
    cmd = polyglot._containerize(tmp_path, 3000, image, "bundle install", "bundle exec rails server -b 0.0.0.0 -p 3000", ())
    return {"framework": "ruby_rails_docker", "install_command": None, "run_command": cmd, "port": 3000}


def test_table_has_assimp_and_only_real_debian_dev_package_names():
    assert rfl.LIB_TO_DEBIAN["assimp"] == "libassimp-dev"
    for lib, pkg in rfl.LIB_TO_DEBIAN.items():
        assert re.fullmatch(r"lib[a-z0-9]+(?:-[a-z0-9.]+)*-dev", pkg), pkg  # Debian gelistirme paketi bicimi
        assert re.fullmatch(r"[a-z0-9]+", lib)


def test_signature_parsing_uses_so_form_only():
    assert rfl.libs_from_log(LOG) == ["assimp"]  # 'assimp' (lib on eksiz, .so'suz) satiri sayilmaz
    assert rfl.libs_from_log(["Could not open library 'libvips.so.42'"]) == ["vips"]
    assert rfl.libs_from_log(["Could not open library 'libnope.so'"]) == ["nope"]
    assert rfl.packages_for(["Could not open library 'libnope.so'"]) == []  # tabloda yok


def test_retry_installs_package_inside_container_once(tmp_path):
    run = {}
    out = rfl.plan_retry(run, LOG, _svc(tmp_path))
    assert out is not None
    svc, pkgs = out
    cmd = svc["run_command"]
    assert pkgs == ["libassimp-dev"] and run[rfl.RETRY_KEY] == pkgs
    assert cmd.startswith("docker run") and 'sh -c "(apt-get update && apt-get install -y --no-install-recommends libassimp-dev' in cmd
    assert cmd.count("apt-get install") == 1 and "bundle exec rails server" in cmd
    assert rfl.plan_retry(run, LOG, _svc(tmp_path)) is None  # tek deneme


def test_unknown_library_or_host_command_or_alpine_changes_nothing(tmp_path):
    run = {}
    assert rfl.plan_retry(run, ["Could not open library 'libnope.so'"], _svc(tmp_path)) is None
    host = {"framework": "ruby_rails", "run_command": "bundle exec rails server -p 3000"}
    assert rfl.plan_retry(run, LOG, host) is None  # ana makine yolu: kurulum yok
    assert rfl.plan_retry(run, LOG, _svc(tmp_path, "ruby:3.4-alpine")) is None
    assert rfl.plan_retry(run, [], _svc(tmp_path)) is None
    assert run == {}


def test_already_installed_package_is_not_retried(tmp_path):
    svc = _svc(tmp_path)
    svc["run_command"] = svc["run_command"].replace('sh -c "', 'sh -c "apt-get install -y libassimp-dev; ', 1)
    assert rfl.plan_retry({}, LOG, svc) is None
