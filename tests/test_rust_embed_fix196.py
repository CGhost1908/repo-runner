"""Fix #196: eksik rust-embed klasoru konteynerde `mkdir -p` ile acilir (dinotty, agentum). Ag/docker/surec yok."""
from backend.services import polyglot, rust_embed

CARGO = '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n'
EMBED = '#[derive(Embed)]\n#[folder = "{f}"]\npub struct Assets;\n'


def _repo(root, folder, member=None, derive="Embed"):
    base = root / member if member else root
    (base / "src").mkdir(parents=True)
    (base / "Cargo.toml").write_text(CARGO, encoding="utf-8")
    src = EMBED.replace("Embed)", f"{derive})").format(f=folder)
    (base / "src" / "main.rs").write_text(src + "fn main() {}\n", encoding="utf-8")
    return root


def _cmd(path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(path, 9000, [], [])
    assert info.framework == "rust_docker"
    return info


def test_missing_folder_relative_to_root(tmp_path):
    _repo(tmp_path, "frontend/dist/")
    assert rust_embed.missing_embed_dirs(tmp_path) == ["frontend/dist"]
    assert rust_embed.embed_prelude(tmp_path) == "mkdir -p frontend/dist"


def test_missing_folder_relative_to_member_manifest(tmp_path):
    _repo(tmp_path, "../agentum-web/dist/", member="crates/agentum", derive="RustEmbed")
    assert rust_embed.missing_embed_dirs(tmp_path) == ["crates/agentum-web/dist"]


def test_existing_folder_is_left_alone(tmp_path):
    _repo(tmp_path, "frontend/dist/")
    (tmp_path / "frontend" / "dist").mkdir(parents=True)
    assert rust_embed.missing_embed_dirs(tmp_path) == []
    assert rust_embed.embed_prelude(tmp_path) == ""


def test_unsafe_or_escaping_folders_are_skipped(tmp_path):
    for folder in ("../../outside/dist", "$CARGO_MANIFEST_DIR/dist", "/abs/dist", "web dist/", "a;b/"):
        d = tmp_path / str(abs(hash(folder)))
        d.mkdir()
        _repo(d, folder)
        assert rust_embed.missing_embed_dirs(d) == [], folder


def test_command_gets_mkdir_before_cargo(tmp_path, monkeypatch):
    _repo(tmp_path, "frontend/dist/")
    info = _cmd(tmp_path, monkeypatch)
    assert 'sh -c "mkdir -p frontend/dist; ' in info.run_command
    assert rust_embed.NOTE in info.detected_files


def test_command_unchanged_without_embed(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "Cargo.toml").write_text(CARGO, encoding="utf-8")
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    info = _cmd(tmp_path, monkeypatch)
    assert "mkdir" not in info.run_command
    assert rust_embed.NOTE not in info.detected_files


def test_non_rust_project_unaffected(tmp_path, monkeypatch):
    (tmp_path / "go.mod").write_text("module x\n\ngo 1.22\n", encoding="utf-8")
    (tmp_path / "main.go").write_text("package main\nfunc main() {}\n", encoding="utf-8")
    (tmp_path / "x.rs").write_text(EMBED.format(f="dist/"), encoding="utf-8")
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert "mkdir -p dist" not in (info.run_command or "")
