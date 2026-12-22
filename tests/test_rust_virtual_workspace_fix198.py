"""Fix #198: bin hedefi olmayan sanal Cargo workspace (actix-extras, Authkestra) kutuphane sayilir; `cargo run` calismaz."""
from backend.services import polyglot


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _ws(root, members=("crates/a", "crates/b"), extra=""):
    _w(root, "Cargo.toml", "[workspace]\nresolver = \"2\"\nmembers = [" + ", ".join(f'"{m}"' for m in members) + "]\n" + extra)
    for m in members:
        _w(root, f"{m}/Cargo.toml", f'[package]\nname = "{m.split("/")[-1]}"\n')
        _w(root, f"{m}/src/lib.rs", "pub fn x() {}\n")


def test_virtual_workspace_without_bins_is_library(tmp_path):
    _ws(tmp_path)
    _w(tmp_path, "crates/a/examples/demo/main.rs", "fn main() {}\n")  # example `cargo run` hedefi degildir
    assert "Fix #198" in polyglot._rust_library_reason(tmp_path)
    assert polyglot.analyze_polyglot(tmp_path, 8000, [], []).framework == "library"


def test_member_with_main_rs_is_not_library(tmp_path):
    _ws(tmp_path)
    _w(tmp_path, "crates/b/src/main.rs", "fn main() {}\n")
    assert polyglot._rust_library_reason(tmp_path) is None


def test_member_with_declared_bin_or_src_bin_is_not_library(tmp_path):
    _ws(tmp_path)
    _w(tmp_path, "crates/a/Cargo.toml", '[package]\nname = "a"\n[[bin]]\nname = "srv"\npath = "src/srv.rs"\n')
    assert polyglot._rust_library_reason(tmp_path) is None
    _ws(tmp_path)
    _w(tmp_path, "crates/b/src/bin/tool.rs", "fn main() {}\n")
    assert polyglot._rust_library_reason(tmp_path) is None


def test_unresolved_or_empty_members_do_not_decide(tmp_path):
    _w(tmp_path, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
    assert polyglot._rust_library_reason(tmp_path) is None
    _w(tmp_path, "Cargo.toml", "[workspace]\nmembers = []\n")
    assert polyglot._rust_library_reason(tmp_path) is None


def test_workspace_members_without_lib_target_do_not_decide(tmp_path):
    _w(tmp_path, "Cargo.toml", '[workspace]\nmembers = ["x"]\n')
    _w(tmp_path, "x/Cargo.toml", '[package]\nname = "x"\n')
    assert polyglot._rust_library_reason(tmp_path) is None


def test_glob_members_and_lib_table(tmp_path):
    _w(tmp_path, "Cargo.toml", '[workspace]\nmembers = ["crates/*"]\n')
    _w(tmp_path, "crates/m/Cargo.toml", '[package]\nname = "m"\n[lib]\nproc-macro = true\n')
    assert "Fix #198" in polyglot._rust_library_reason(tmp_path)


def test_root_package_rules_unchanged(tmp_path):
    _w(tmp_path, "Cargo.toml", '[package]\nname = "app"\n')
    _w(tmp_path, "src/main.rs", "fn main() {}\n")
    assert polyglot._rust_library_reason(tmp_path) is None
    assert polyglot._cargo_run(tmp_path) == "cargo run"
