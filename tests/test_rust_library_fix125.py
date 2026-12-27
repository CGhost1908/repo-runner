"""Fix #125: binary uretmeyen kok Rust paketi kutuphane; README'deki Cargo.toml ornegi arguman sayilmaz."""
from backend.services import polyglot
from backend.services.readme_args import readme_cli_plan


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _rovo(root):
    _w(root, "Cargo.toml", '[workspace]\nmembers = ["rovo-macros", "rovo-lsp"]\n\n'
                           '[package]\nname = "rovo"\nversion = "0.4.21"\n\n[dependencies]\naxum = "0.8"\n')
    _w(root, "src/lib.rs", "pub fn x() {}\n")
    _w(root, "rovo-macros/Cargo.toml", '[package]\nname = "rovo-macros"\n[lib]\nproc-macro = true\n')
    _w(root, "rovo-macros/src/lib.rs", "")
    _w(root, "rovo-lsp/Cargo.toml", '[package]\nname = "rovo-lsp"\n[dependencies]\ntower-lsp = "0.20"\n')
    _w(root, "rovo-lsp/src/main.rs", "fn main() {}\n")


def test_library_root_with_editor_tool_member_is_library(tmp_path):
    _rovo(tmp_path)
    assert polyglot._rust_library_reason(tmp_path)
    assert polyglot.analyze_polyglot(tmp_path, 8000, [], []).framework == "library"


def test_member_web_server_is_not_library(tmp_path):
    _rovo(tmp_path)
    _w(tmp_path, "rovo-lsp/Cargo.toml", '[package]\nname = "rovo-lsp"\n[dependencies]\naxum = "0.8"\n')
    assert polyglot._rust_library_reason(tmp_path) is None
    assert polyglot._cargo_run(tmp_path) == "cargo run -p rovo-lsp --bin rovo-lsp"


def test_root_binary_is_not_library(tmp_path):
    _w(tmp_path, "Cargo.toml", '[package]\nname = "app"\n[dependencies]\naxum = "0.8"\n')
    _w(tmp_path, "src/main.rs", "fn main() {}\n")
    assert polyglot._rust_library_reason(tmp_path) is None


def test_readme_dependency_snippet_is_not_an_invocation(tmp_path):
    _w(tmp_path, "README.md", '```toml\nrovo = { version = "0.4.21", features = ["swagger"] }\n```\n'
                              '```sh\nrovo serve --port 8080\n```\n')
    args, _ = readme_cli_plan(tmp_path, ["rovo"], 8000)
    assert "{" not in args and "=" not in args.split()[0]
    assert args.startswith("serve")
