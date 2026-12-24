"""Fix #536 (Madde 10bc): GTK -sys crate'i olan Rust projesi konteynerde libgtk-*-dev kurar (davefx/clipboardwire:
`gdk-sys` -> "Package gdk-3.0 was not found in the pkg-config search path"). Ag yok: yalniz tmp_path ve sahte docker."""
import pytest

from backend.services import polyglot, rust_system_libs


def _project(tmp_path, lock):
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\n', encoding="utf-8")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    if lock is not None:
        (tmp_path / "Cargo.lock").write_text(lock, encoding="utf-8")


def _analyze(tmp_path, monkeypatch):
    monkeypatch.setattr(polyglot.shutil, "which", lambda name: "/usr/bin/docker" if name == "docker" else None)
    info = polyglot.analyze_polyglot(tmp_path, 9000, [], [])
    assert info.framework == "rust_docker"
    return info


def _lock(*crates):
    return "".join(f'[[package]]\nname = "{c}"\nversion = "0.18.2"\n\n' for c in crates)


@pytest.mark.parametrize("crate,pkg", [("gdk-sys", "libgtk-3-dev"), ("gtk-sys", "libgtk-3-dev"),
                                       ("gtk4-sys", "libgtk-4-dev"), ("gdk4-sys", "libgtk-4-dev")])
def test_gtk_sys_crate_installs_dev_package_before_cargo(tmp_path, monkeypatch, crate, pkg):
    _project(tmp_path, _lock("serde", crate))
    info = _analyze(tmp_path, monkeypatch)
    assert f"apt-get install -y --no-install-recommends {pkg}" in info.run_command
    assert info.run_command.index(pkg) < info.run_command.index("cargo run")
    assert any(n.startswith("Fix #536") and pkg in n for n in info.detected_files)


def test_gtk3_and_gtk4_crates_install_both_packages_once(tmp_path):
    _project(tmp_path, _lock("gdk-sys", "gtk-sys", "gtk4-sys"))
    assert rust_system_libs.packages(tmp_path) == ["libgtk-3-dev", "libgtk-4-dev"]


def test_without_signal_command_is_identical(tmp_path, monkeypatch):
    # Basarili bicim: GTK'siz Rust projesi (ornegin actix) eskisiyle ayni komutu uretir; libclang kurali ayri calisir
    _project(tmp_path, _lock("actix-web", "serde"))
    plain = _analyze(tmp_path, monkeypatch)
    assert "apt-get" not in plain.run_command and not any("Fix #536" in n for n in plain.detected_files)
    assert rust_system_libs.prelude(tmp_path) == ("", "")
    _project(tmp_path, _lock("actix-web", "bindgen"))
    clang = _analyze(tmp_path, monkeypatch)
    assert "libclang-dev" in clang.run_command and "libgtk" not in clang.run_command


def test_no_lockfile_and_substring_names_unchanged(tmp_path):
    _project(tmp_path, None)
    assert rust_system_libs.packages(tmp_path) == []
    _project(tmp_path, _lock("gtk-sys-helper", "my-gdk-sys"))
    assert rust_system_libs.packages(tmp_path) == []


def test_prelude_is_shell_safe_and_does_not_stop_the_build(tmp_path):
    _project(tmp_path, _lock("gtk-sys"))
    pre, note = rust_system_libs.prelude(tmp_path)
    assert '"' not in pre and "$" not in pre
    assert pre.endswith("|| echo 'UYARI: libgtk-3-dev kurulamadi, derlemeye devam ediliyor')")  # apt hatasi derlemeyi durdurmaz
    assert note.startswith("Fix #536")
