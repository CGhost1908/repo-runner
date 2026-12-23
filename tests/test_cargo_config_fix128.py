"""Fix #128: .cargo/config.toml'daki konteynerde olmayan baglayici/hedef ortam degiskeniyle etkisizlesir."""
from backend.services import polyglot


def _cfg(root, text):
    (root / ".cargo").mkdir(parents=True, exist_ok=True)
    (root / ".cargo" / "config.toml").write_text(text, encoding="utf-8")


def test_mold_linker_flag_is_overridden(tmp_path):
    # rari-build/rari
    _cfg(tmp_path, '[target.x86_64-unknown-linux-gnu]\nrustflags = ["-C", "link-arg=-fuse-ld=mold"]\n'
                   '[target.aarch64-apple-darwin]\nrustflags = ["-C", "link-arg=-fuse-ld=lld"]\n')
    env, notes = polyglot._cargo_config_overrides(tmp_path)
    assert env == ("RUSTFLAGS=-Copt-level=0",) and notes


def test_other_rustflags_are_not_dropped(tmp_path):
    _cfg(tmp_path, '[target.x86_64-unknown-linux-gnu]\nrustflags = ["-C", "link-arg=-fuse-ld=mold", '
                   '"--cfg", "tokio_unstable"]\n')
    assert polyglot._cargo_config_overrides(tmp_path)[0] == ()


def test_foreign_build_target_and_custom_linker(tmp_path):
    # Fix #315 sonrasi x86_64 musl zorlanmaz (test_rust_musl_target_fix315); baska hedefler gnu'ya cevrilir
    _cfg(tmp_path, '[build]\ntarget = "aarch64-unknown-linux-musl"\n'
                   '[target.x86_64-unknown-linux-gnu]\nlinker = "clang"\n')
    env, _ = polyglot._cargo_config_overrides(tmp_path)
    assert "CARGO_BUILD_TARGET=x86_64-unknown-linux-gnu" in env
    assert "CARGO_TARGET_X86_64_UNKNOWN_LINUX_GNU_LINKER=cc" in env
    assert all(" " not in e for e in env)


def test_no_config(tmp_path):
    assert polyglot._cargo_config_overrides(tmp_path) == ((), [])
