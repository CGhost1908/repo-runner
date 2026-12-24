"""Fix #332: patch-package kullanan repoda `bun install` genel onbellegi bozmasin (or3-chat bicimi)."""
from backend.services.node_pm import bun_copy_backend_tokens


def test_patches_dir_switches_bun_install_to_copyfile(tmp_path):
    (tmp_path / "patches").mkdir()
    (tmp_path / "patches" / "@nuxt+icon+2.6.3.patch").write_text("diff", encoding="utf-8")
    assert bun_copy_backend_tokens(["bun", "install"], tmp_path) == ["bun", "install", "--backend=copyfile"]


def test_patch_package_script_without_patches_dir(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"postinstall": "patch-package && nuxt prepare"}}', encoding="utf-8")
    assert bun_copy_backend_tokens(["bun", "install"], tmp_path)[-1] == "--backend=copyfile"


def test_unchanged_for_other_commands_and_plain_repos(tmp_path):
    (tmp_path / "package.json").write_text('{"scripts": {"dev": "vite"}}', encoding="utf-8")
    assert bun_copy_backend_tokens(["bun", "install"], tmp_path) == ["bun", "install"]
    (tmp_path / "patches").mkdir()
    (tmp_path / "patches" / "a.patch").write_text("x", encoding="utf-8")
    assert bun_copy_backend_tokens(["pnpm", "install"], tmp_path) == ["pnpm", "install"]
    assert bun_copy_backend_tokens(["bun", "install", "--backend=symlink"], tmp_path) == ["bun", "install", "--backend=symlink"]
