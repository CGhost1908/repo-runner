"""Fix #929: rust-toolchain.toml'li depoda paralel maturin derlemeleri rustup indirmesinde yarisir (ChurtLabs/FlintTrade L2286). Agsiz."""
from backend.services import readme_source_fallback as rf
from tests.test_readme_source_fallback_fix922 import _plan, _repo


def _cmd(root):
    return _plan(root)[0]["run_command"]


def test_preinstall_runs_once_after_rustup_and_before_parallel_build(tmp_path):
    root = _repo(tmp_path)
    for name in ("rust-toolchain.toml", "rust-toolchain"):
        (root / name).write_text('[toolchain]\nchannel = "stable"\n', encoding="utf-8")
        cmd = _cmd(root)
        assert cmd.count("rustup show active-toolchain") == 1  # komut kabuk alintisiyla gomulur; tek kez
        assert cmd.index("sh.rustup.rs") < cmd.index("rustup show active-toolchain") < cmd.index("uv sync")
        assert "rustc --version" in cmd
        (root / name).unlink()


def test_no_preinstall_without_rust_toolchain_file(tmp_path):
    cmd = _cmd(_repo(tmp_path))
    assert "rustup" not in cmd and "rustc" not in cmd


def test_preinstall_is_generic_and_non_fatal():
    assert "1." not in rf.RUST_PREINSTALL and "packages/" not in rf.RUST_PREINSTALL
    assert rf.RUST_PREINSTALL.count("||") >= 2 and "UYARI" in rf.RUST_PREINSTALL
