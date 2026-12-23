"""Fix #319: README'nin belgeledigi urun binary'si (cmd/<modul adi>) CLI, secilen main paketi yardimci sunucu (apispec/apidiag).
Ag/Docker yok; yalniz tmp_path."""
from backend.services import polyglot

MOD = "module github.com/x/tool\n\ngo 1.22\n"
CLI_MAIN = 'package main\n\nimport "flag"\n\nfunc main() { flag.Parse() }\n'
SRV_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
README = "# tool\n\n```bash\ntool -o openapi.yaml           # YAML\ntoold --dir ./x\n```\n"


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _repo(root, product, helper, readme=README):
    _w(root, "go.mod", MOD)
    _w(root, "cmd/tool/main.go", product)
    _w(root, "cmd/toold/main.go", helper)
    if readme is not None:
        _w(root, "README.md", readme)
    return root


def _analyze(root, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda cmd: "/usr/bin/go" if cmd == "go" else None)
    return polyglot.analyze_polyglot(root, 8000, ["go.mod"], [])


def test_cli_product_with_server_helper_is_cli(tmp_path, monkeypatch):
    _repo(tmp_path, CLI_MAIN, SRV_MAIN)
    assert polyglot._go_main_target(tmp_path) == "./cmd/toold"  # yardimci sunucu secilir
    info = _analyze(tmp_path, monkeypatch)
    assert info.framework == "cli" and info.run_command is None
    assert any("Fix #319" in f for f in info.detected_files)


def test_product_is_server_stays_server(tmp_path):
    _repo(tmp_path, SRV_MAIN, SRV_MAIN)
    assert polyglot._go_cli_reason(tmp_path) is None


def test_no_readme_invocation_of_product_unchanged(tmp_path):
    _repo(tmp_path, CLI_MAIN, SRV_MAIN, readme="# tool\n\nA service.\n")
    assert polyglot._go_cli_reason(tmp_path) is None
    _repo(tmp_path, CLI_MAIN, SRV_MAIN, readme=None)
    (tmp_path / "README.md").unlink()
    assert polyglot._go_cli_reason(tmp_path) is None


def test_product_selected_already_is_not_affected(tmp_path):
    _w(tmp_path, "go.mod", MOD)
    _w(tmp_path, "cmd/tool/main.go", SRV_MAIN)
    _w(tmp_path, "README.md", README)
    assert polyglot._go_cli_reason_product_binary(tmp_path) is None


def test_dockerfile_expose_blocks_cli(tmp_path):
    _repo(tmp_path, CLI_MAIN, SRV_MAIN)
    _w(tmp_path, "Dockerfile", "FROM golang\nEXPOSE 8080\n")
    assert polyglot._go_cli_reason(tmp_path) is None
