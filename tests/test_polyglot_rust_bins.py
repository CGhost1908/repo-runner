"""Fix #69: Rust binary secimi; src/bin/<ad>/main.rs ve [[bin]] gorulur, secim sirasi deterministik. Ag/Docker yok."""
from pathlib import Path

from backend.services.polyglot import _cargo_run, _crate_bins, _rust_cli_reason, _toml


def _mk(tmp_path: Path, files: dict[str, str]) -> Path:
    for rel, content in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
    return tmp_path


def _pkg(name: str, extra: str = "") -> str:
    return f'[package]\nname = "{name}"\nversion = "0.1.0"\n{extra}'


MAIN = "fn main() {}\n"


def test_zebra_like_workspace_picks_server_dir_bin(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["srv", "util"]\n',
        "srv/Cargo.toml": _pkg("srv", '\n[dependencies]\nhyper = "1"\n'),
        "srv/src/bin/srv/main.rs": MAIN,
        "srv/src/lib.rs": "",
        "util/Cargo.toml": _pkg("util", '\n[[bin]]\nname = "tool"\npath = "src/bin/tool/main.rs"\n'),
        "util/src/bin/tool/main.rs": MAIN,
    })
    assert _crate_bins(repo / "srv", _toml(repo / "srv/Cargo.toml")) == ["srv"]
    assert _cargo_run(repo) == "cargo run -p srv --bin srv"


def test_bin_table_with_custom_path(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["a"]\n',
        "a/Cargo.toml": _pkg("a", '\n[[bin]]\nname = "x"\npath = "src/x.rs"\n'),
        "a/src/x.rs": MAIN,
    })
    assert _crate_bins(repo / "a", _toml(repo / "a/Cargo.toml")) == ["x"]
    assert _cargo_run(repo) == "cargo run -p a --bin x"


def test_member_default_run_picks_named_bin(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["m"]\n',
        "m/Cargo.toml": _pkg("m", 'default-run = "b"\n'),
        "m/src/bin/a.rs": MAIN,
        "m/src/bin/b.rs": MAIN,
    })
    assert _cargo_run(repo) == "cargo run -p m --bin b"


def test_root_default_run_keeps_plain_cargo_run(tmp_path):
    repo = _mk(tmp_path, {"Cargo.toml": _pkg("r", 'default-run = "b"\n'), "src/bin/a.rs": MAIN, "src/bin/b.rs": MAIN})
    assert _cargo_run(repo) == "cargo run"


def test_root_default_members_wins(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["api", "util"]\ndefault-members = ["util"]\n',
        "api/Cargo.toml": _pkg("api", '\n[dependencies]\naxum = "0.8"\n'),
        "api/src/main.rs": MAIN,
        "util/Cargo.toml": _pkg("util"),
        "util/src/main.rs": MAIN,
    })
    assert _cargo_run(repo) == "cargo run -p util --bin util"


def test_classic_main_plus_bin_file_unchanged(tmp_path):
    repo = _mk(tmp_path, {"Cargo.toml": _pkg("app"), "src/main.rs": MAIN, "src/bin/a.rs": MAIN})
    assert _crate_bins(repo, _toml(repo / "Cargo.toml")) == ["app", "a"]
    assert _cargo_run(repo) == "cargo run -p app --bin app"  # Fix #69 oncesiyle ayni cikti


def test_bin_path_src_main_replaces_package_name(tmp_path):
    # clippy/relate: [[bin]] path = "src/main.rs" -> paket adi hayali binary olarak eklenmez
    repo = _mk(tmp_path, {
        "Cargo.toml": _pkg("clippy", '\n[[bin]]\nname = "cargo-clippy"\npath = "src/main.rs"\n'
                                     '\n[[bin]]\nname = "driver"\npath = "src/driver.rs"\n'),
        "src/main.rs": MAIN,
        "src/driver.rs": MAIN,
    })
    assert _crate_bins(repo, _toml(repo / "Cargo.toml")) == ["cargo-clippy", "driver"]


def test_broken_bin_tables_do_not_crash(tmp_path):
    for i, raw in enumerate(['bin = "x"\n', 'bin = [1, "y"]\n', '[[bin]]\nname = 5\n', '[[bin]]\npath = "src/z.rs"\n']):
        d = _mk(tmp_path / str(i), {"Cargo.toml": raw + "\n" + _pkg("p") if raw.startswith("bin") else _pkg("p") + "\n" + raw,
                                    "src/bin/ok/main.rs": MAIN})
        assert _crate_bins(d, _toml(d / "Cargo.toml")) == ["ok"]
        assert _cargo_run(d) == "cargo run"
    assert _crate_bins(tmp_path, {"package": "bozuk", "bin": None}) == []


def test_tie_is_alphabetical_not_first_found(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["zz", "aa"]\n',
        "zz/Cargo.toml": _pkg("zz"), "zz/src/main.rs": MAIN,
        "aa/Cargo.toml": _pkg("aa"), "aa/src/main.rs": MAIN,
    })
    assert _cargo_run(repo) == "cargo run -p aa --bin aa"


def test_same_name_as_package_beats_other_bins(tmp_path):
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["node"]\n',
        "node/Cargo.toml": _pkg("node"),
        "node/src/bin/node/main.rs": MAIN,
        "node/src/bin/alpha.rs": MAIN,
    })
    assert _cargo_run(repo) == "cargo run -p node --bin node"


def test_lib_only_check_uses_same_helper(tmp_path):
    # Fix #67 lib_only artik yalniz _crate_bins: [[bin]] tanimli uyedeki sunucu crate'i CLI kararini ezer
    repo = _mk(tmp_path, {
        "Cargo.toml": '[workspace]\nmembers = ["cli", "srv"]\n',
        "cli/Cargo.toml": _pkg("cli", '\n[dependencies]\nclap = "4"\n'), "cli/src/main.rs": MAIN,
        "srv/Cargo.toml": _pkg("srv", '\n[[bin]]\nname = "s"\npath = "src/s.rs"\n\n[dependencies]\naxum = "0.8"\n'),
        "srv/src/s.rs": MAIN,
    })
    assert _rust_cli_reason(repo) is None
