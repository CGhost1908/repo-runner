"""Fix #310: Hugo'nun kaldirdigi/sonradan ekledigi ozellik imzasiyla tek, sinirli surum yeniden denemesi."""
import inspect

import pytest

from backend.api import routes
from backend.services import hugo_removed_feature, hugo_retry, polyglot

GA_ASYNC = ('ERROR render of "/" failed: execute of template failed: template: list.html:27:14: executing "list.html" '
            'at <template "_internal/google_analytics_async.html" .>: html/template:list.html:27:14: '
            'no such template "_internal/google_analytics_async.html"')
LOCALE = ('ERROR render of "/" failed: template: index.rss.xml:7:57: executing "index.rss.xml" at '
          "<.Site.Language.Locale>: can't evaluate field Locale in type *langs.Language")


@pytest.fixture
def site(tmp_path):
    (tmp_path / "hugo.toml").write_text("title='x'", encoding="utf-8")
    (tmp_path / "content").mkdir()
    (tmp_path / "layouts").mkdir()
    return tmp_path


def _svc(site, port=8315):
    plan = polyglot._plan(site, port)
    cmd = polyglot._containerize(site, port, plan["image"], plan["install"], plan["run"], ())
    return {"framework": "hugo_docker", "install_command": None, "run_command": cmd, "port": port}


def test_table_is_single_constant_with_known_versions():
    versions = {v for _, _, v, _ in hugo_removed_feature.SIGNATURE_VERSIONS}
    assert versions == {"0.124.1", "0.158.0"}
    for version in versions:
        assert polyglot._hugo_tag(version) or polyglot._hugo_ghcr_tag(version)  # etiket yayimli


def test_removed_google_analytics_retries_with_last_version_that_has_it(site):
    run = {}
    out = hugo_removed_feature.plan_retry(run, ["x", GA_ASYNC], _svc(site), site)
    assert out is not None
    svc, version, why = out
    assert version == "0.124.1" and run[hugo_retry.RETRY_KEY] == "0.124.1"
    assert "hugomods/hugo:exts-0.124.1" in svc["run_command"] and "hugo server" in svc["run_command"]
    assert "v0.125.0" in why and svc["install_command"] is None


def test_added_locale_field_retries_with_first_version_that_has_it(site):
    run = {}
    svc, version, _ = hugo_removed_feature.plan_retry(run, [LOCALE], _svc(site), site)
    assert version == "0.158.0" and "hugo:0.158.0" in svc["run_command"]


def test_no_signature_no_call_and_state_untouched(site):
    run = {}
    assert hugo_removed_feature.plan_retry(run, ["ERROR error building site", "some other failure"], _svc(site), site) is None
    assert run == {}


def test_not_hugo_docker_no_retry(site):
    run = {}
    assert hugo_removed_feature.plan_retry(run, [GA_ASYNC], {**_svc(site), "framework": "hugo"}, site) is None
    assert run == {}


def test_declared_version_has_priority(site):
    (site / "netlify.toml").write_text('[build.environment]\nHUGO_VERSION = "0.120.4"\n', encoding="utf-8")
    run = {}
    assert hugo_removed_feature.plan_retry(run, [GA_ASYNC], _svc(site), site) is None
    assert hugo_removed_feature.plan_retry(run, [LOCALE], _svc(site), site) is None
    assert run == {}


def test_hugo_toml_min_declared_version_has_priority(site):
    (site / "hugo.toml").write_text("[module.hugoVersion]\nmin = '0.120.0'\n", encoding="utf-8")
    assert hugo_removed_feature.plan_retry({}, [GA_ASYNC], _svc(site), site) is None


def test_retry_is_bounded_to_one_and_shared_with_251(site):
    run = {}
    assert hugo_removed_feature.plan_retry(run, [GA_ASYNC], _svc(site), site) is not None
    assert hugo_removed_feature.plan_retry(run, [GA_ASYNC], _svc(site), site) is None
    assert hugo_retry.plan_retry(run, ["is not compatible with this Hugo version: Min 0.163.0"], _svc(site), site) is None


def test_no_retry_when_running_image_already_on_the_right_side(site):
    svc = _svc(site)
    old = hugo_removed_feature.plan_retry({}, [GA_ASYNC], svc, site)[0]  # 0.124.1 imajinda
    assert hugo_removed_feature.plan_retry({}, [GA_ASYNC], old, site) is None
    new = hugo_removed_feature.plan_retry({}, [LOCALE], svc, site)[0]  # 0.158.0 imajinda
    assert hugo_removed_feature.plan_retry({}, [LOCALE], new, site) is None


def test_wiring_logs_fix310_and_251_is_tried_first():
    src = inspect.getsource(routes._try_hugo_version_retry)
    assert "(Fix #310)" in src and "[RETRY]" in src
    assert src.index("hugo_retry.plan_retry") < src.index("hugo_removed_feature.plan_retry")
