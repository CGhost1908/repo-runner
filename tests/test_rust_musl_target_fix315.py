"""Fix #315: repo `.cargo/config.toml` x86_64 musl hedefi bildirirse gnu'ya zorlanmaz; konteynerde musl hazirlanir."""
from backend.services import polyglot


def _cfg(root, text):
    (root / ".cargo").mkdir(parents=True, exist_ok=True)
    (root / ".cargo" / "config.toml").write_text(text, encoding="utf-8")


def test_declared_x86_64_musl_is_not_forced_to_gnu(tmp_path):
    # qarax/qarax: gnu'da qarax-init ioctl tipi uyusmazligi (E0308)
    _cfg(tmp_path, '[build]\ntarget = "x86_64-unknown-linux-musl"\n')
    env, notes = polyglot._cargo_config_overrides(tmp_path)
    assert not any(e.startswith("CARGO_BUILD_TARGET=") for e in env)
    assert not any("hedefi x86_64-unknown-linux-musl; konteynerde" in n for n in notes)
    assert polyglot._rust_wants_musl(tmp_path)


def test_musl_prelude_installs_tools_and_target():
    pre = polyglot.RUST_MUSL_PRELUDE
    assert "musl-tools" in pre and "rustup target add x86_64-unknown-linux-musl" in pre
    assert pre.count("UYARI") == 2  # apt/rustup hatasi derlemeyi kesmez


def test_projects_without_musl_declaration_are_unchanged(tmp_path):
    assert not polyglot._rust_wants_musl(tmp_path)  # config yok
    _cfg(tmp_path, '[build]\ntarget = "x86_64-unknown-linux-gnu"\n')
    assert not polyglot._rust_wants_musl(tmp_path)
    _cfg(tmp_path, '[build]\ntarget = "aarch64-unknown-linux-musl"\n')
    assert not polyglot._rust_wants_musl(tmp_path)
    assert "CARGO_BUILD_TARGET=x86_64-unknown-linux-gnu" in polyglot._cargo_config_overrides(tmp_path)[0]
    _cfg(tmp_path, '[alias]\nxtask = "run"\n')
    assert not polyglot._rust_wants_musl(tmp_path)
