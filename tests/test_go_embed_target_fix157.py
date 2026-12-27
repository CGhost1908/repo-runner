"""Fix #157: eslesmeyen `//go:embed` hedefi (opsre/go-ldap-admin `all:dist`, ppxb/miyabi `web/dist`).
Plan analizi yan etkisiz olmali; ag/Docker/canli calistirma yok."""
import json
import os

import pytest

from backend.services import go_embed, polyglot

MOD = "module github.com/x/app\n\ngo 1.22\n"


def _w(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _repo(root, files, mod=MOD):
    _w(root, "go.mod", mod)
    for rel, text in files.items():
        _w(root, rel, text)
    return root


def _embed_go(directive, pkg="main"):
    return f'package {pkg}\n\nimport "embed"\n\n{directive}\nvar FS embed.FS\n\nfunc main() {{}}\n'


def _snapshot(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


def test_missing_all_dist_in_subpackage_gets_placeholder(tmp_path):
    # opsre/go-ldap-admin: main.go -> public/static (embed alt pakette)
    _repo(tmp_path, {
        "main.go": 'package main\n\nimport _ "github.com/x/app/public/static"\n\nfunc main() {}\n',
        "public/static/static.go": _embed_go("//go:embed all:dist", "static"),
    })
    before = _snapshot(tmp_path)
    plan = polyglot._plan(tmp_path, 8000)
    assert _snapshot(tmp_path) == before  # plan analizi yazmaz
    assert plan["docker_only"] is True
    assert "'public/static/dist/index.html'" in plan["docker_pre"]
    assert "yer tutucu" in plan["note"] and "tam başarı değil" in plan["note"]


def test_frontend_with_build_script_is_built_first(tmp_path):
    # ppxb/miyabi: embed.go `web/dist`, web/package.json build script'i + pnpm kilidi
    _repo(tmp_path, {
        "main.go": _embed_go("//go:embed web/dist"),
        "web/package.json": json.dumps({"scripts": {"build": "vite build"}}),
        "web/pnpm-lock.yaml": "lockfileVersion: 9\n",
    })
    plan = polyglot._plan(tmp_path, 8000)
    pre = plan["docker_pre"]
    assert "apt-get install" in pre and "nodejs" in pre
    assert ("corepack enable && (timeout 120 pnpm --version || timeout 120 pnpm --version || true) > /dev/null 2>&1 && "
            "pnpm install && pnpm run build") in pre
    assert pre.index("pnpm run build") < pre.index("index.html")  # yer tutucu yalniz derleme sonrasi yedek
    assert "önce arayüz derlenecek" in plan["note"]


def test_frontend_npm_uses_ci_with_package_lock(tmp_path):
    _repo(tmp_path, {
        "main.go": _embed_go("//go:embed web/dist"),
        "web/package.json": json.dumps({"scripts": {"build": "vite build"}}),
        "web/package-lock.json": "{}",
    })
    assert "npm ci && npm run build" in polyglot._plan(tmp_path, 8000)["docker_pre"]


def test_frontend_with_other_output_dir_is_not_used(tmp_path):
    _repo(tmp_path, {
        "main.go": _embed_go("//go:embed static"),
        "web/package.json": json.dumps({"scripts": {"build": "vite build"}}),
    })
    pre = polyglot._plan(tmp_path, 8000)["docker_pre"]
    assert "apt-get" not in pre and "'static/index.html'" in pre


def test_quoted_multiple_and_all_prefix_patterns(tmp_path):
    pats = go_embed._embed_patterns('//go:embed "a b/x" `c.txt` all:d // yorum\n//go:embed f')
    assert pats == [("a b/x", False), ("c.txt", False), ("d", True), ("f", False)]


def test_existing_matching_target_needs_nothing(tmp_path):
    _repo(tmp_path, {"main.go": _embed_go("//go:embed web/dist"), "web/dist/index.html": "<html>"})
    plan = polyglot._plan(tmp_path, 8000)
    assert "docker_pre" not in plan and "Fix #157" not in (plan.get("note") or "")


def test_dot_underscore_files_dont_count_without_all(tmp_path):
    _repo(tmp_path, {"main.go": _embed_go("//go:embed dist"), "dist/.gitkeep": "", "dist/_x.txt": ""})
    assert "'dist/index.html'" in polyglot._plan(tmp_path, 8000)["docker_pre"]
    _repo(tmp_path, {"main.go": _embed_go("//go:embed all:dist")})  # all: ile .gitkeep yeterli
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)


def test_glob_pattern_placeholder_really_matches(tmp_path):
    _repo(tmp_path, {"main.go": _embed_go("//go:embed dist/*.html")})
    plan = polyglot._plan(tmp_path, 8000)
    assert "'dist/placeholder.html'" in plan["docker_pre"]
    assert go_embed._glob_name("*.html") == "placeholder.html"
    assert go_embed._glob_name("_*.tpl") is None


def test_test_files_and_vendor_are_skipped(tmp_path):
    _repo(tmp_path, {
        "main.go": 'package main\n\nimport _ "github.com/x/app/vendor/lib"\n\nfunc main() {}\n',
        "main_test.go": _embed_go("//go:embed testdata_only"),
        "vendor/lib/lib.go": _embed_go("//go:embed nothing", "lib"),
    })
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)


def test_unreferenced_package_embed_is_ignored(tmp_path):
    _repo(tmp_path, {"main.go": "package main\n\nfunc main() {}\n", "other/o.go": _embed_go("//go:embed missing", "other")})
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)


def test_escaping_and_unsafe_paths_are_refused(tmp_path):
    _repo(tmp_path, {"main.go": _embed_go("//go:embed ../outside")})
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)
    _repo(tmp_path, {"main.go": _embed_go("//go:embed /abs/dir")})
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)
    _repo(tmp_path, {"main.go": _embed_go("//go:embed it's")})  # kabukta guvenle tirnaklanamayan ad
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)


def test_existing_file_is_not_overwritten_or_replaced(tmp_path):
    _repo(tmp_path, {"main.go": _embed_go("//go:embed config.yaml"), "config.yaml": ""})
    # bos ama var olan dosya eslesir: hicbir sey yazilmaz
    assert "docker_pre" not in polyglot._plan(tmp_path, 8000)
    assert go_embed._placeholder_cmd(tmp_path, ".", "config.yaml", False) is None


def test_placeholder_command_guards_existing_content(tmp_path):
    cmd = go_embed._placeholder_cmd(tmp_path, ".", "ui/dist", False)[1]
    assert cmd.startswith("find 'ui/dist' -type f ! -name '.*' ! -name '_*'") and "grep -q ." in cmd
    file_cmd = go_embed._placeholder_cmd(tmp_path, ".", "ui/app.js", False)[1]
    assert file_cmd.startswith("[ -e 'ui/app.js' ] ||")  # var olan dosya ezilmez


def test_symlink_target_is_refused(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    try:
        os.symlink(outside, repo / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink olusturulamadi")
    assert go_embed._placeholder_cmd(repo, ".", "link/dist", False) is None
    assert go_embed._placeholder_cmd(repo, ".", "link", False) is None


def test_main_package_in_cmd_dir_resolves_embed_relative_to_package(tmp_path):
    _repo(tmp_path, {"cmd/app/main.go": _embed_go("//go:embed ui")})
    pre = polyglot._plan(tmp_path, 8000)["docker_pre"]
    assert "'cmd/app/ui/index.html'" in pre


def test_no_embed_plan_unchanged(tmp_path):
    _repo(tmp_path, {"main.go": "package main\n\nfunc main() {}\n"})
    plan = polyglot._plan(tmp_path, 8000)
    assert plan["install"] == "go mod download" and "docker_pre" not in plan and not plan.get("docker_only")
