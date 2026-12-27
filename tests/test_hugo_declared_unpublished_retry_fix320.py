"""Fix #320: bildirilen Hugo surumunun imaji yayimlanmamissa (coredns.io: netlify 0.100.2) kaldirilan-ozellik yeniden
denemesi yine calisir. Ag/Docker yok."""
import pytest

from backend.services import hugo_removed_feature, polyglot

GA_ASYNC = 'ERROR html/template:single.html:27:14: no such template "_internal/google_analytics_async.html"'
LOCALE = "can't evaluate field Locale in type *langs.Language"


@pytest.fixture
def site(tmp_path):
    (tmp_path / "hugo.toml").write_text("title='x'", encoding="utf-8")
    (tmp_path / "layouts").mkdir()
    (tmp_path / "content").mkdir()
    return tmp_path


def _svc(site, port=8301):
    plan = polyglot._plan(site, port)
    cmd = polyglot._containerize(site, port, plan["image"], plan["install"], plan["run"], ())
    return {"framework": "hugo_docker", "install_command": None, "run_command": cmd, "port": port}


def _pin(site, version):
    (site / "netlify.toml").write_text(f'[build.environment]\n  HUGO_VERSION = "{version}"\n', encoding="utf-8")


def test_unpublished_declared_version_retries_with_last_version_that_has_feature(site):
    _pin(site, "0.100.2")
    assert polyglot._hugo_tag("0.100.2") is None and polyglot._hugo_ghcr_tag("0.100.2") is None
    run = {}
    out = hugo_removed_feature.plan_retry(run, [GA_ASYNC], _svc(site), site)
    assert out is not None and out[1] == "0.124.1"
    assert "hugomods/hugo:exts-0.124.1" in out[0]["run_command"]


def test_published_declared_version_still_has_priority(site):
    _pin(site, "0.120.4")
    assert hugo_removed_feature.plan_retry({}, [GA_ASYNC], _svc(site), site) is None


def test_declared_newer_than_removal_has_no_retry(site):
    _pin(site, "0.130.0")  # yayimli ve kaldirmadan sonra: bildirilen surum onceliklidir
    assert polyglot._hugo_tag("0.130.0")
    assert hugo_removed_feature.plan_retry({}, [GA_ASYNC], _svc(site), site) is None


def test_added_feature_never_uses_the_unpublished_declared_path(site):
    _pin(site, "0.100.2")
    assert hugo_removed_feature.plan_retry({}, [LOCALE], _svc(site), site) is None


def test_no_declared_version_unchanged(site):
    assert hugo_removed_feature.plan_retry({}, [GA_ASYNC], _svc(site), site)[1] == "0.124.1"
