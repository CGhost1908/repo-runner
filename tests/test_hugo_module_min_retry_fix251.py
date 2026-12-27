"""Fix #251: `is not compatible with this Hugo version: Min X` imzasiyla tek, sinirli Hugo surum yeniden denemesi."""
import pytest

from backend.services import hugo_retry, polyglot

WARN = ('hugo: collected modules in 5952 msWARN  Module "github.com/zetxek/adritian-free-hugo-theme" is not '
        'compatible with this Hugo version: Min 0.163.0 extended; run "hugo mod graph" for more information.')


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


def test_signature_parsing():
    assert hugo_retry.hugo_min_from_log(["x", WARN]) == "0.163.0"
    assert hugo_retry.hugo_min_from_log(["Min 0.163.0 extended"]) is None  # imza uyari cumlesi olmadan sayilmaz
    two = [WARN, WARN.replace("0.163.0", "0.165.1")]
    assert hugo_retry.hugo_min_from_log(two) == "0.165.1"
    assert hugo_retry.hugo_min_from_log(["Module x is not compatible with this Hugo version: Min 0.147"]) == "0.147"


def test_retry_picks_image_for_min_version(site):
    run = {}
    out = hugo_retry.plan_retry(run, [WARN], _svc(site), site)
    assert out is not None
    svc, need = out
    assert need == "0.163.0" and run[hugo_retry.RETRY_KEY] == "0.163.0"
    assert polyglot._hugo_tag("0.163.0") or polyglot._hugo_ghcr_tag("0.163.0")
    cmd = svc["run_command"]
    assert cmd.startswith("docker run") and "hugomods/hugo:exts " not in cmd and "0.163.0" in cmd
    assert "hugo server" in cmd and svc["install_command"] is None


def test_retry_is_bounded_to_one(site):
    run = {}
    assert hugo_retry.plan_retry(run, [WARN], _svc(site), site) is not None
    assert hugo_retry.plan_retry(run, [WARN], _svc(site), site) is None


def test_no_signature_or_not_hugo_docker_no_retry(site):
    run = {}
    assert hugo_retry.plan_retry(run, ["ERROR error building site"], _svc(site), site) is None
    svc = _svc(site)
    assert hugo_retry.plan_retry(run, [WARN], {**svc, "framework": "hugo"}, site) is None
    assert hugo_retry.plan_retry(run, [WARN], {**svc, "framework": "node_docker"}, site) is None
    assert run == {}  # reddedilen karar durum yazmaz


def test_no_retry_when_running_image_already_meets_min(site):
    svc = _svc(site)  # hugomods/hugo:exts = 0.154.5
    assert hugo_retry.plan_retry({}, [WARN.replace("0.163.0", "0.150.0")], svc, site) is None
    assert hugo_retry.plan_retry({}, [WARN.replace("0.163.0", "0.154.5")], svc, site) is None


def test_no_retry_when_no_image_tag_exists(site):
    assert hugo_retry.plan_retry({}, [WARN.replace("0.163.0", "0.999.0")], _svc(site), site) is None


def test_official_image_command_uses_sh_entrypoint(site):
    svc, _ = hugo_retry.plan_retry({}, [WARN.replace("0.163.0", "0.170.0")], _svc(site), site)
    assert "ghcr.io/gohugoio/hugo:v0.170.0" in svc["run_command"]
    assert "--entrypoint sh" in svc["run_command"]  # Fix #220 davranisi korunur


def test_plan_without_retry_is_unchanged(site):
    # Yeniden deneme yalniz gunluk imzasiyla devreye girer; plan uretimi ayni kalir
    before = polyglot._plan(site, 8315)
    hugo_retry.plan_retry({}, [WARN], _svc(site), site)
    assert polyglot._plan(site, 8315) == before


def test_route_helper_retries_once_then_stops(site, monkeypatch):
    import asyncio
    from backend.api import routes
    from backend.models import RunRequest, StatusEnum

    seen = []

    async def fake_exec(run_id, req):
        seen.append(req)

    monkeypatch.setattr(routes, "_execute_pipeline", fake_exec)
    svc = _svc(site)
    routes.active_runs["t251"] = {"status": StatusEnum.RUNNING, "logs": [WARN], "port": 8315}
    stack = type("S", (), {"framework": "hugo_docker", "install_command": None, "run_command": svc["run_command"]})()
    req = RunRequest(repo_url="https://example.invalid/o/r", port=8315)
    try:
        ok = asyncio.run(routes._try_hugo_version_retry("t251", req, site, site, stack, lambda m: None))
        again = asyncio.run(routes._try_hugo_version_retry("t251", req, site, site, stack, lambda m: None))
    finally:
        routes.active_runs.pop("t251", None)
    assert ok is True and again is False and len(seen) == 1
    assert seen[0].services[0].run_command.startswith("docker run") and "0.163.0" in seen[0].services[0].run_command
    assert seen[0].services[0].install_command is None and seen[0].services[0].port == 8315
