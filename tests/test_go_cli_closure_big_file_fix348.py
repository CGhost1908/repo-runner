"""Fix #348: CLI urunu kapsama analizi tek buyuk (>300 KB) kaynak dosyada iptal olmaz (Fix #155/#319 devre disi kaliyordu).
Hedefin asil amaci korunur: buyuk dosyanin icinde dinleme cagrisi varsa proje hala sunucudur. Ag/Docker yok; yalniz tmp_path."""
from backend.services import polyglot

MOD = "module github.com/x/tool\n\ngo 1.22\n"
CLI_MAIN = 'package main\n\nimport (\n\t"flag"\n\n\t"github.com/x/tool/internal/spec"\n)\n\nfunc main() { flag.Parse(); spec.Run() }\n'
SRV_MAIN = 'package main\n\nimport "net/http"\n\nfunc main() { http.ListenAndServe(":8080", nil) }\n'
README = "# tool\n\n```bash\ntool -o openapi.yaml           # YAML\n```\n"
FILLER = "// " + "x" * 90 + "\n"


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _repo(root, big_body):
    _w(root, "go.mod", MOD)
    _w(root, "cmd/tool/main.go", CLI_MAIN)
    _w(root, "cmd/toold/main.go", SRV_MAIN)
    _w(root, "README.md", README)
    _w(root, "internal/spec/spec.go", "package spec\n\nfunc Run() {}\n")
    # 400 KB'lik tek dosya: eski 300 KB siniri analizi iptal ederdi, yeni sinir (1 MB) altinda
    _w(root, "internal/spec/extractor.go", "package spec\n\n" + FILLER * 4400 + big_body)
    assert (root / "internal/spec/extractor.go").stat().st_size > 300_000
    return root


def test_big_closure_file_without_listen_still_cli(tmp_path):
    _repo(tmp_path, "func Extract() {}\n")
    assert polyglot._go_main_target(tmp_path) == "./cmd/toold"
    reason = polyglot._go_cli_reason(tmp_path)
    assert reason and "Fix #319" in reason


def test_listen_call_inside_big_file_keeps_server(tmp_path):
    _repo(tmp_path, 'func Extract() { http.ListenAndServe(":9", nil) }\n')
    assert polyglot._go_cli_reason(tmp_path) is None


def test_file_over_new_cap_still_aborts(tmp_path):
    _repo(tmp_path, "func Extract() {}\n")
    _w(tmp_path, "internal/spec/data.go", "package spec\n\n" + FILLER * 11000)  # > 1 MB uretilmis veri
    assert (tmp_path / "internal/spec/data.go").stat().st_size > polyglot._GO_CLOSURE_MAX_BYTES
    assert polyglot._go_cli_reason(tmp_path) is None
