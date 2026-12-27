"""Fix #231: go run hedef paketindeki tek sabit dinleme literali port eslemesini belirler (uozi-tech/cosy)."""
from pathlib import Path

from backend.services import polyglot


def _repo(tmp_path: Path, main_src: str, other: dict | None = None) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "go.mod").write_text("module example.com/app\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "playground").mkdir()
    (tmp_path / "playground" / "main.go").write_text(main_src, encoding="utf-8")
    for rel, text in (other or {}).items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
    return tmp_path


GIN = 'package main\nimport "github.com/gin-gonic/gin"\nfunc main() {\n\tr := gin.Default()\n\tr.Run(":9001")\n}\n'


def test_single_literal_in_target_package_sets_app_port(tmp_path):
    repo = _repo(tmp_path, GIN, {"docs/x.go": 'package docs\nvar _ = ":3000"\n'})
    plan = polyglot._plan(repo, 8315)
    assert plan["health_port"] == 9001
    cmd = polyglot._containerize(repo, 8315, plan["image"], plan["install"], plan["run"], app_port=plan["health_port"])
    assert "-p 8315:9001 -e PORT=9001" in cmd


def test_http_listenandserve_and_net_listen_forms(tmp_path):
    for body, port in (('http.ListenAndServe(":8085", nil)', 8085), ('net.Listen("tcp", "0.0.0.0:7070")', 7070)):
        repo = _repo(tmp_path / str(port), f"package main\nfunc main() {{ {body} }}\n")
        assert polyglot._go_target_listen_port(repo, "./playground") == port


def test_two_different_literals_pick_nothing(tmp_path):
    repo = _repo(tmp_path, GIN.replace("r.Run", 'r.RunTLS(":9443"); r.Run'), {})
    (repo / "playground" / "b.go").write_text('package main\nfunc b() { http.ListenAndServe(":8085", nil) }\n', encoding="utf-8")
    assert polyglot._go_target_listen_port(repo, "./playground") is None
    assert "health_port" not in polyglot._plan(repo, 8315)


def test_no_literal_keeps_previous_plan_and_command(tmp_path):
    repo = _repo(tmp_path, 'package main\nimport "os"\nfunc main() { _ = os.Getenv("PORT") }\n')
    plan = polyglot._plan(repo, 8315)
    assert "health_port" not in plan
    assert polyglot._containerize(repo, 8315, plan["image"], plan["install"], plan["run"], app_port=plan.get("health_port")).startswith(
        "docker run --rm --name rr_")
    assert "-p 8315:8315 -e PORT=8315" in polyglot._containerize(repo, 8315, plan["image"], plan["install"], plan["run"],
                                                                   app_port=plan.get("health_port"))


def test_readme_health_port_wins_over_literal(tmp_path, monkeypatch):
    repo = _repo(tmp_path, GIN)
    monkeypatch.setattr("backend.services.readme_args.readme_plan_health_port", lambda *_a: (4040, "readme"))
    assert polyglot._plan(repo, 8315)["health_port"] == 4040
