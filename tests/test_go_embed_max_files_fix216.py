"""Fix #216: go:embed kapanis taramasinin dosya siniri (`_MAX_FILES`) gercek bir main paketini kesiyordu
(ppxb/miyabi: 482 dosya, sinir 300 -> plan {} -> `pattern web/dist: no matching files found`).
Sinir artik yalniz kacak tarama icin; ag/Docker yok."""
import json

from backend.services import go_embed, polyglot

MOD = "module github.com/x/app\n\ngo 1.22\n"


def _w(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _big_repo(root, n_files):
    _w(root, "go.mod", MOD)
    _w(root, "main.go", 'package main\n\nimport (\n\t"embed"\n\t_ "github.com/x/app/internal/big"\n)\n\n'
       '//go:embed web/dist\nvar FS embed.FS\n\nfunc main() {}\n')
    _w(root, "web/package.json", json.dumps({"scripts": {"build": "vite build"}}))
    for i in range(n_files):
        _w(root, f"internal/big/f{i}.go", f"package big\n\nfunc F{i}() {{}}\n")
    return root


def test_closure_over_old_limit_still_finds_embed(tmp_path):
    n = 400  # eski sinir 300'u asar, yeni sinirin altinda
    assert 300 < n < go_embed._MAX_FILES
    _big_repo(tmp_path, n)
    found = go_embed._closure_patterns(tmp_path)
    assert found is not None and (".", "web/dist", False) in found
    plan = polyglot._plan(tmp_path, 8000)
    assert plan["docker_only"] is True and "web/dist" in plan["docker_pre"]


def test_runaway_scan_is_still_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(go_embed, "_MAX_FILES", 50)
    _big_repo(tmp_path, 80)
    assert go_embed._closure_patterns(tmp_path) is None  # sinir asilirsa belirsiz: hicbir sey degismez
    assert go_embed.go_embed_plan(tmp_path) == {}


def test_small_projects_plan_is_identical_with_old_limit(tmp_path, monkeypatch):
    _big_repo(tmp_path, 10)
    new = go_embed.go_embed_plan(tmp_path)
    monkeypatch.setattr(go_embed, "_MAX_FILES", 300)  # eski deger
    assert go_embed.go_embed_plan(tmp_path) == new and new
