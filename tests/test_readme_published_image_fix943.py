"""Fix #943: kaynak derlemesi deponun kendi koduyla dustu -> README'deki, repo sahibine ait yayimlanmis imaj SON yedek
(duyet/glossary-rs, kanit-105.md L35). Agsiz, tmp_path; Docker/surec baslatilmaz."""
import json
import re
import subprocess

import pytest

from backend.services import published_image_fallback as pf
from backend.services import readme_source_fallback as rsf
from tools.trials import loop, report

SVC = {"install_command": None, "run_command": "docker run --rm rr_x sh -c 'cargo run'", "port": 8308, "framework": "rust_docker"}
FAIL = ["$ docker run --rm rr_x sh -c 'cargo run'", "error[E0277]: the trait bound is not satisfied",
        "error: could not compile `app` (lib) due to 3 previous errors", "[ERROR] Application process exited unexpectedly (Exit code: 101)."]
GHCR = "docker run -d -p 8080:8080 -e DATABASE_URL -e SECRET_KEY ghcr.io/Acme/tool:0.1.0"


def _repo(tmp_path, *lines, extra=""):
    root = tmp_path / "repo"
    root.mkdir(parents=True, exist_ok=True)
    (root / "README.md").write_text("# T\n\n## Using Docker image\n\n```bash\n" + "\n".join(lines) + "\n```\n" + extra, encoding="utf-8")
    return root


def _plan(root, owner="acme", lines=FAIL, run=None, values=None, notes=None, svc=SVC):
    return pf.plan_retry({} if run is None else run, lines, svc, root, owner, values, notes)


def test_ghcr_image_becomes_last_resort_command_with_loopback_port_and_env_names(tmp_path):
    run, notes = {}, []
    out, cand = _plan(_repo(tmp_path, GHCR), run=run, notes=notes,
                      values=lambda names: {"SECRET_KEY": "abc123", "DATABASE_URL": "postgres://u@db/x"})
    cmd = out["run_command"]
    assert cand == {"image": "ghcr.io/Acme/tool:0.1.0", "container_port": 8080, "env_names": ["DATABASE_URL", "SECRET_KEY"]}
    assert "-p 127.0.0.1:8308:8080" in cmd and cmd.endswith("ghcr.io/Acme/tool:0.1.0") and cmd.startswith("docker run --rm --name rr_repo_8308")
    assert "-e SECRET_KEY=abc123" in cmd and "-e DATABASE_URL=postgres://u@db/x" in cmd
    assert "0.0.0.0" not in cmd and " -v " not in cmd and "--privileged" not in cmd and " -d " not in cmd
    assert run[pf.RETRY_KEY] == "ghcr.io/Acme/tool:0.1.0" and out["install_command"] is None
    assert _plan(_repo(tmp_path / "b", GHCR), run=run) is None  # tek deneme


def test_docker_hub_image_and_case_insensitive_owner(tmp_path):
    out, cand = _plan(_repo(tmp_path, "docker run --rm -p 127.0.0.1:3000:3000/tcp -e API_PORT=3000 ACME/Tool:latest".replace("ACME", "AcMe")),
                      owner="ACME")
    assert cand["image"] == "AcMe/Tool:latest" and cand["container_port"] == 3000 and cand["env_names"] == ["API_PORT"]
    assert "-p 127.0.0.1:8308:3000" in out["run_command"] and out["run_command"].endswith("AcMe/Tool:latest")
    assert pf.candidates("```\ndocker run -p 80:80 docker.io/acme/x\n```", "acme")[0]["image"] == "docker.io/acme/x"


def test_env_without_local_value_is_not_written_and_no_secret_is_invented(tmp_path):
    notes = []
    out, _ = _plan(_repo(tmp_path, GHCR), notes=notes)  # hicbir deger yok
    assert " -e " not in out["run_command"]
    assert any("DATABASE_URL, SECRET_KEY" in n and "sır uydurulmaz" in n for n in notes)


def test_env_values_come_from_documented_local_generator(tmp_path):
    from backend.services import local_secret
    root = _repo(tmp_path, GHCR)
    (root / ".env.example").write_text("# Generate with: openssl rand -hex 32\nSECRET_KEY=\nDATABASE_URL=\n", encoding="utf-8")
    values = lambda names: local_secret.generate(names, root, [root / ".env.example"])[0]  # noqa: E731
    out, _ = _plan(root, values=values)
    assert re.search(r"-e SECRET_KEY=\S{16,}", out["run_command"]) and "DATABASE_URL" not in out["run_command"]


@pytest.mark.parametrize("line", [
    "docker run -p 8080:8080 ghcr.io/other/tool:1", "docker run -p 8080:8080 other/tool", "docker run -p 8080:8080 nginx",
    "docker run -p 8080:8080 quay.io/acme/tool", "docker run -p 8080:8080 registry.example.com/acme/tool",
    "docker run -p 8080:8080 ghcr.io/acmeX/tool", "docker run -p 8080:8080 ghcr.io/acme-corp/tool"])
def test_image_of_another_owner_is_not_tried(tmp_path, line):
    notes = []
    assert _plan(_repo(tmp_path, line), notes=notes) is None
    assert notes and all("denenmedi" in n for n in notes)


@pytest.mark.parametrize("flag, word", [
    ("-v /data:/data", "-v"), ("-v/data:/data", "-v"), ("-itv /data:/data", "-v"), ("--volume /d:/d", "--volume"),
    ("--mount type=bind,src=/d,dst=/d", "--mount"), ("--privileged", "--privileged"), ("--network host", "--network host"),
    ("--net=host", "--network host"), ("--network=host", "--network host"), ("--gpus all", "--gpus"), ("--cap-add SYS_ADMIN", "--cap-add"),
    ("-v /var/run/docker.sock:/var/run/docker.sock", "docker.sock"), ("--device /dev/sda", "--device"), ("--env-file .env", "--env-file")])
def test_risky_lines_are_never_tried_and_reason_is_logged(tmp_path, flag, word):
    notes = []
    assert _plan(_repo(tmp_path, f"docker run -p 8080:8080 {flag} ghcr.io/acme/tool:1"), notes=notes) is None
    assert notes and word in notes[0], notes


def test_risky_line_skipped_but_next_clean_line_is_used(tmp_path):
    notes = []
    root = _repo(tmp_path, "docker run -v /d:/d -p 8080:8080 ghcr.io/acme/tool:1", "docker run -p 9000:9000 ghcr.io/acme/tool:2")
    _, cand = _plan(root, notes=notes)
    assert cand["image"] == "ghcr.io/acme/tool:2" and len(notes) == 1 and "-v" in notes[0]


def test_readme_command_is_not_run_raw_args_after_image_dropped(tmp_path):
    root = _repo(tmp_path, "docker run -d --name my \\", "  -p 8080:8080 -e KEY=real-secret \\", "  ghcr.io/acme/tool:1 serve --flag; rm -rf /")
    out, cand = _plan(root)
    cmd = out["run_command"]
    assert cand["env_names"] == ["KEY"] and "real-secret" not in cmd and "serve" not in cmd and "rm -rf" not in cmd and "--name my" not in cmd
    assert cmd == "docker run --rm --name rr_repo_8308 -p 127.0.0.1:8308:8080 ghcr.io/acme/tool:1"


def test_no_port_or_no_owner_or_non_run_line_means_no_attempt(tmp_path):
    assert _plan(_repo(tmp_path, "docker run ghcr.io/acme/tool:1")) is None
    assert _plan(_repo(tmp_path / "a", GHCR), owner="") is None
    assert _plan(_repo(tmp_path / "b", "docker pull ghcr.io/acme/tool:1", "docker compose up")) is None
    assert pf.owner_of("https://github.com/Acme/tool.git") == "acme" and pf.owner_of("C:/x/tool") == ""


def test_not_triggered_when_build_succeeds_or_product_error_or_other_fallback_ran(tmp_path):
    root = _repo(tmp_path, GHCR)
    run = {}
    assert _plan(root, lines=["$ docker run x", "Compiling app", "Finished dev"], run=run) is None and run == {}  # basari: dokunulmaz
    assert _plan(root, lines=[*FAIL, "toomanyrequests: rate limit"], run=run) is None and run == {}  # urun/altyapi hatasi
    assert _plan(root, lines=["$ docker run x", "no space left on device"], run=run) is None and run == {}
    assert _plan(root, lines=["$ docker run x", "Server started on :8080"], run=run) is None
    assert _plan(root, run={pf.RETRY_KEY: "ghcr.io/acme/tool"}) is None
    assert _plan(root, svc={**SVC, "port": 0}) is None


def test_chain_order_published_image_is_after_readme_source_fallback():
    import inspect
    from backend.api import routes
    src = inspect.getsource(routes._retry_after_exit)
    assert src.rindex("_try_published_image_retry") > src.rindex("_try_readme_source_retry") and src.rstrip().endswith("return False")
    chain = inspect.getsource(routes._retry_after_install_failure)
    assert chain.index("_try_readme_source_retry") < chain.index("_try_published_image_retry")
    last = [ln for ln in src.splitlines() if re.match(r"\s+_try_\w+,", ln)][-1]
    assert "_try_published_image_retry" in last  # tuple'in SON halkasi


def test_existing_922_rule_is_unchanged_by_the_new_module(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    (root / "README.md").write_text("## Build from source\n\n```\nuv sync\npython x.py start\n```\n", encoding="utf-8")
    (root / "x.py").write_text("print(1)\n", encoding="utf-8")
    svc = {"install_command": "docker build -t rr_x .", "run_command": "docker run --rm rr_x", "port": 8000, "framework": "dockerfile"}
    lines = ["$ docker run --rm rr_x", "start.sh: line 1: exec: gunicorn: not found"]
    assert rsf.plan_retry({}, lines, svc, root, tag_exists=lambda t: True) is not None
    assert pf.own_failure(lines) and not pf.own_failure(["$ docker run x", "all good"])


def test_created_date_from_inspect_or_unknown():
    ok = lambda args: subprocess.CompletedProcess(args, 0, "2022-03-20T11:22:33.4Z\n", "")  # noqa: E731
    assert pf.created("ghcr.io/acme/tool:1", ok) == "2022-03-20T11:22:33.4Z"
    assert pf.created("x", lambda a: subprocess.CompletedProcess(a, 1, "", "no such image")) == pf.UNKNOWN_DATE
    assert pf.created("x", lambda a: subprocess.CompletedProcess(a, 0, "garbage", "")) == pf.UNKNOWN_DATE

    def boom(args):
        raise FileNotFoundError("docker")
    assert pf.created("x", boom) == pf.UNKNOWN_DATE


def test_mark_line_and_loop_evidence_round_trip():
    first, final = pf.mark_line("ghcr.io/acme/tool:1"), pf.mark_line("ghcr.io/acme/tool:1", "2022-03-20T11:22:33Z")
    assert pf.MARK == "yayımlanmış imaj, HEAD kaynağı değil" and pf.MARK in first
    assert loop.published_image_evidence(["x", first]) == {"not": pf.MARK, "image": "ghcr.io/acme/tool:1", "created": pf.UNKNOWN_DATE}
    got = loop.published_image_evidence([first, "y", final])
    assert got == {"not": pf.MARK, "image": "ghcr.io/acme/tool:1", "created": "2022-03-20T11:22:33Z"}
    assert loop.published_image_evidence(["[FALLBACK] README kaynak yolu (#922): Build"]) is None and loop.published_image_evidence([]) is None


def _r(repo, verdict="success", **kw):
    r = {"repo": repo, "source": "sample", "commit": "c1", "verdict": verdict, "final_framework": "flask", "statuses": ["running"], "at": 1.0}
    if verdict == "fail":
        r.update(stage="start", **{"class": "build_failed"}, log_tail=["x"])
    r.update(kw)
    return r


def _rows(text):
    return {line.split("|")[1].strip(): line.split("|")[2].strip() for line in text.splitlines() if line.startswith("| ") and line.count("|") == 3}


def _render(recs, tmp_path, name):
    p = tmp_path / name
    p.write_text("\n".join(json.dumps(r) for r in recs), encoding="utf-8")
    return report.render(report.load(p), [])


LABEL = "Başarı, yayımlanmış imajla (HEAD değil, Fix #943)"
EVID = {"not": pf.MARK, "image": "ghcr.io/acme/tool:1", "created": "2022-03-20T11:22:33Z"}


def test_report_row_counts_only_final_success_with_field_and_rates_unchanged(tmp_path):
    base = [_r("o/a"), _r("o/b"), _r("o/c", "fail")]
    with_field = [_r("o/a"), _r("o/b", published_image=EVID), _r("o/c", "fail", published_image=EVID)]
    old, new = _rows(_render(base, tmp_path, "old.jsonl")), _rows(_render(with_field, tmp_path, "new.jsonl"))
    assert LABEL not in old  # eski kayit: satir yok
    assert new[LABEL] == "1"  # basarisiz kayit sayilmaz
    assert {k: v for k, v in new.items() if k != LABEL} == old  # oranlar ve diger satirlar birebir ayni
    assert report.published_image_rows({"o/a": _r("o/a", published_image=EVID), "o/b": _r("o/b", published_image=EVID)}) == [[LABEL, 2]]
    assert report.published_image_rows({"o/a": _r("o/a"), "o/b": _r("o/b", "fail", published_image=EVID)}) == []



def test_database_url_comes_from_the_repos_own_postgres_service(tmp_path):
    from backend.services import published_image_fallback as rule, sidecars
    (tmp_path / "docker-compose.yml").write_text(
        "services:\n  postgres:\n    image: postgres:18\n    ports:\n      - 5432:5432\n"
        "    environment:\n      POSTGRES_PASSWORD: p@ss\n", encoding="utf-8")
    services = sidecars.infra_services(tmp_path)
    assert rule.database_url(services) == {"DATABASE_URL": "postgres://postgres:p%40ss@127.0.0.1:5432/postgres"}
    assert rule.database_url(services * 2) == {} == rule.database_url([])
