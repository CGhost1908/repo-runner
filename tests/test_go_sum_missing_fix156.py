"""Fix #156: go.sum yok/eksik iken `go mod download` yerine `go mod tidy` (MQEnergy/go-skeleton: go.sum .gitignore'da).
Yalniz dosya okur; ag/Docker/canli calistirma yok."""
from backend.services import polyglot
from backend.services.go_sum import go_sum_incomplete

MAIN = 'package main\n\nfunc main() {}\n'
HASH = "h1:AAAA="


def _w(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _repo(root, mod_body, sum_text=None, extra=None):
    _w(root, "go.mod", "module github.com/x/app\n\ngo 1.22\n\n" + mod_body)
    _w(root, "main.go", MAIN)
    if sum_text is not None:
        _w(root, "go.sum", sum_text)
    for rel, text in (extra or {}).items():
        _w(root, rel, text)
    return root


def _install(root):
    return polyglot._plan(root, 8000)["install"]


def test_missing_go_sum_with_require_uses_tidy(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\n")
    assert go_sum_incomplete(tmp_path)
    plan = polyglot._plan(tmp_path, 8000)
    assert plan["install"] == "go mod tidy"
    assert "Fix #156" in plan["note"]


def test_block_require_with_indirect_and_comments_missing_entry(tmp_path):
    _repo(tmp_path, "require (\n\tgithub.com/a/b v1.0.0 // direct\n\tgithub.com/c/d v2.1.0 // indirect\n)\n",
          f"github.com/a/b v1.0.0 {HASH}\ngithub.com/a/b v1.0.0/go.mod {HASH}\n")
    assert go_sum_incomplete(tmp_path)  # c/d kaydi yok
    assert _install(tmp_path) == "go mod tidy"


def test_complete_go_sum_keeps_download(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\n",
          f"github.com/a/b v1.0.0 {HASH}\ngithub.com/a/b v1.0.0/go.mod {HASH}\n")
    assert not go_sum_incomplete(tmp_path)
    plan = polyglot._plan(tmp_path, 8000)
    assert plan["install"] == "go mod download"
    assert "Fix #156" not in (plan.get("note") or "")


def test_only_go_mod_hash_is_not_counted_as_missing(tmp_path):
    # saglam go.sum'da bazi modullerin yalniz /go.mod hash'i bulunabilir
    _repo(tmp_path, "require (\n\tgithub.com/a/b v1.0.0\n\tgithub.com/c/d v2.0.0 // indirect\n)\n",
          f"github.com/a/b v1.0.0 {HASH}\ngithub.com/a/b v1.0.0/go.mod {HASH}\ngithub.com/c/d v2.0.0/go.mod {HASH}\n")
    assert not go_sum_incomplete(tmp_path)
    assert _install(tmp_path) == "go mod download"


def test_no_require_keeps_download_even_without_go_sum(tmp_path):
    _repo(tmp_path, "")
    assert not go_sum_incomplete(tmp_path)
    assert _install(tmp_path) == "go mod download"


def test_valid_vendor_keeps_download(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\n", extra={"vendor/modules.txt": "# github.com/a/b v1.0.0\n## explicit\ngithub.com/a/b\n"})
    assert not go_sum_incomplete(tmp_path)
    assert _install(tmp_path) == "go mod download"


def test_empty_vendor_modules_txt_is_not_valid(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\n", extra={"vendor/modules.txt": ""})
    assert go_sum_incomplete(tmp_path)


def test_local_replace_is_not_missing(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\nreplace github.com/a/b => ../b\n")
    assert not go_sum_incomplete(tmp_path)
    _repo(tmp_path, "require (\n\tgithub.com/a/b v1.0.0\n)\nreplace (\n\tgithub.com/a/b v1.0.0 => ./third_party/b\n)\n")
    assert not go_sum_incomplete(tmp_path)


def test_replace_to_other_module_checks_target_entry(tmp_path):
    body = "require github.com/a/b v1.0.0\nreplace github.com/a/b => github.com/fork/b v1.0.1\n"
    _repo(tmp_path, body, f"github.com/a/b v1.0.0 {HASH}\n")  # eski modulun kaydi yetmez
    assert go_sum_incomplete(tmp_path)
    _repo(tmp_path, body, f"github.com/fork/b v1.0.1 {HASH}\ngithub.com/fork/b v1.0.1/go.mod {HASH}\n")
    assert not go_sum_incomplete(tmp_path)


def test_go_work_sum_counts_only_with_go_work(tmp_path):
    _repo(tmp_path, "require github.com/a/b v1.0.0\n", extra={"go.work.sum": f"github.com/a/b v1.0.0 {HASH}\n"})
    assert go_sum_incomplete(tmp_path)  # go.work yok: go.work.sum okunmaz
    _w(tmp_path, "go.work", "go 1.22\n\nuse .\n")
    assert not go_sum_incomplete(tmp_path)


def test_pre_module_go_plan_unchanged(tmp_path):
    # go.mod'suz eski Go (dep): bugunku `go mod init ... && go mod tidy` plani korunur, #156 notu eklenmez
    _w(tmp_path, "Gopkg.toml", "")
    _w(tmp_path, "main.go", MAIN)
    plan = polyglot._plan(tmp_path, 8000)
    assert plan["install"].endswith("go mod tidy") and "Fix #156" not in (plan.get("note") or "")
