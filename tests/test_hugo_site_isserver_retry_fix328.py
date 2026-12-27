"""Fix #328: Hugo removed `.Site.IsServer` (v0.139.0) -> one retry on the last published image that still has it."""
import pytest

from backend.services import hugo_removed_feature, hugo_retry, polyglot

IS_SERVER = ('ERROR error building site: render: failed to render pages: render of "/tags/x" failed: '
             '"/app/themes/t/layouts/_default/baseof.html:21:7": execute of template failed: template: list.html:21:7: '
             'executing "list.html" at <partial "google-analytics-async.html" .>: error calling partial: '
             'execute of template failed: template: _partials/google-analytics-async.html:1:15: '
             "executing \"_partials/google-analytics-async.html\" at <.Site.IsServer>: "
             "can't evaluate field IsServer in type page.Site")


@pytest.fixture
def site(tmp_path):
    (tmp_path / "config.toml").write_text("title='x'", encoding="utf-8")
    (tmp_path / "content").mkdir()
    (tmp_path / "layouts").mkdir()
    return tmp_path


def _svc(site, port=8301):
    plan = polyglot._plan(site, port)
    cmd = polyglot._containerize(site, port, plan["image"], plan["install"], plan["run"], ())
    return {"framework": "hugo_docker", "install_command": None, "run_command": cmd, "port": port}


def test_signature_matches_and_retries_once_on_older_image(site):
    run = {}
    out = hugo_removed_feature.plan_retry(run, ["x", IS_SERVER], _svc(site), site)
    assert out is not None
    svc, version, why = out
    assert version == "0.124.1" and run[hugo_retry.RETRY_KEY] == "0.124.1"
    assert "hugomods/hugo:exts-0.124.1" in svc["run_command"] and "v0.139.0" in why
    # a second failure on the retried run never retries again (upper bound 1)
    assert hugo_removed_feature.plan_retry(run, [IS_SERVER], svc, site) is None


def test_other_site_field_errors_do_not_match(site):
    run = {}
    other = IS_SERVER.replace("IsServer", "IsMultiLingual")
    assert hugo_removed_feature.plan_retry(run, [other], _svc(site), site) is None
    assert run == {}


def test_declared_version_still_has_priority(site):
    (site / "netlify.toml").write_text('[build.environment]\nHUGO_VERSION = "0.120.4"\n', encoding="utf-8")
    run = {}
    assert hugo_removed_feature.plan_retry(run, [IS_SERVER], _svc(site), site) is None
    assert run == {}


def test_already_old_image_is_not_retried(site):
    svc = _svc(site)
    svc = {**svc, "run_command": svc["run_command"].replace("hugomods/hugo:exts", "hugomods/hugo:exts-0.120.4")}
    assert hugo_removed_feature.plan_retry({}, [IS_SERVER], svc, site) is None
