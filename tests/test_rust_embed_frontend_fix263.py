"""Fix #263: rust-embed klasoru yoksa ve ust dizini build betikli tek paketse, cargo'dan once o paket derlenir."""
import json

from backend.services import polyglot, rust_embed

CARGO = '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\naxum = "0.7"\n'


def _repo(root, folders, pkgs=None, locks=None):
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text(CARGO, encoding="utf-8")
    src = "".join(f'#[derive(RustEmbed)]\n#[folder = "{f}"]\npub struct A{i};\n' for i, f in enumerate(folders))
    (root / "src" / "main.rs").write_text(src + "fn main() {}\n", encoding="utf-8")
    for rel, data in (pkgs or {}).items():
        (root / rel).mkdir(parents=True, exist_ok=True)
        (root / rel / "package.json").write_text(json.dumps(data), encoding="utf-8")
    for rel in locks or []:
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text("", encoding="utf-8")
    return root


def _info(path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(path, 9000, [], [])
    assert info.framework == "rust_docker"
    return info


def test_single_frontend_package_is_built_before_cargo(tmp_path, monkeypatch):
    _repo(tmp_path, ["frontend/dist/"], {"frontend": {"scripts": {"build": "vite build"}}}, ["pnpm-lock.yaml"])
    pre = rust_embed.frontend_build_prelude(tmp_path)
    assert "apt-get install" in pre and "nodejs npm" in pre
    assert ("corepack enable && (timeout 120 pnpm --version || timeout 120 pnpm --version || true) > /dev/null 2>&1 && "
            "pnpm install && pnpm run build") in pre
    cmd = _info(tmp_path, monkeypatch).run_command
    assert cmd.index("mkdir -p frontend/dist") < cmd.index("cd frontend") < cmd.index("cargo run")
    assert rust_embed.FRONTEND_NOTE in _info(tmp_path, monkeypatch).detected_files


def test_npm_default_and_lockfile_variants(tmp_path):
    _repo(tmp_path, ["web/dist"], {"web": {"scripts": {"build": "x"}}})
    assert "npm install && npm run build" in rust_embed.frontend_build_prelude(tmp_path)
    (tmp_path / "web" / "package-lock.json").write_text("{}", encoding="utf-8")
    assert "npm ci && npm run build" in rust_embed.frontend_build_prelude(tmp_path)


def test_target_exists_changes_nothing(tmp_path, monkeypatch):
    _repo(tmp_path, ["frontend/dist/"], {"frontend": {"scripts": {"build": "vite build"}}})
    (tmp_path / "frontend" / "dist").mkdir()
    assert rust_embed.frontend_build_prelude(tmp_path) == ""
    cmd = _info(tmp_path, monkeypatch).run_command
    assert "npm" not in cmd and "mkdir" not in cmd


def test_multiple_candidate_packages_change_nothing_beyond_mkdir(tmp_path, monkeypatch):
    pk = {"scripts": {"build": "x"}}
    _repo(tmp_path, ["a/dist", "b/dist"], {"a": pk, "b": pk})
    assert rust_embed.frontend_build_prelude(tmp_path) == ""
    cmd = _info(tmp_path, monkeypatch).run_command
    assert "mkdir -p a/dist b/dist" in cmd and "npm" not in cmd


def test_no_package_or_no_build_script_keeps_old_behaviour(tmp_path, monkeypatch):
    _repo(tmp_path, ["frontend/dist"])
    assert rust_embed.frontend_build_prelude(tmp_path) == ""
    d = tmp_path / "o"
    d.mkdir()
    _repo(d, ["frontend/dist"], {"frontend": {"scripts": {"dev": "vite"}}})
    assert rust_embed.frontend_build_prelude(d) == ""
    assert "npm" not in _info(d, monkeypatch).run_command
