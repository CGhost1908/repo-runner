"""Fix #930: phase_table tek-sorgu ata cizgesi `git merge-base --is-ancestor` ile birebir esdeger olmali (ag yok, yerel git)."""
import itertools
import subprocess
from pathlib import Path

import pytest

from tools.trials import phase_table as pt


def _g(repo: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t", "PATH": __import__("os").environ["PATH"],
           "SYSTEMROOT": __import__("os").environ.get("SYSTEMROOT", "")}
    p = subprocess.run(["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
                       capture_output=True, encoding="utf-8", env=env)
    assert p.returncode == 0, p.stderr
    return p.stdout.strip()


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(name, encoding="utf-8")
    _g(repo, "add", name)
    _g(repo, "commit", "-q", "-m", name)
    return _g(repo, "rev-parse", "HEAD")


@pytest.fixture(autouse=True)
def _fresh_caches():
    pt.reset_caches()
    yield
    pt.reset_caches()


@pytest.fixture()
def repo(tmp_path):
    _g(tmp_path, "init", "-q", "-b", "main")
    c = {"a": _commit(tmp_path, "a"), "b": _commit(tmp_path, "b")}
    _g(tmp_path, "checkout", "-q", "-b", "side")
    c["s"] = _commit(tmp_path, "s")
    _g(tmp_path, "checkout", "-q", "main")
    c["c"] = _commit(tmp_path, "c")
    _g(tmp_path, "merge", "-q", "--no-ff", "-m", "m", "side")
    c["m"] = _g(tmp_path, "rev-parse", "HEAD")
    c["d"] = _commit(tmp_path, "d")
    parents = pt.parse_parents(_g(tmp_path, "rev-list", "--parents", "--all"))
    return tmp_path, c, parents


def test_linear_ancestor_and_not(repo):
    _, c, g = repo
    assert pt.is_ancestor(c["a"], c["b"], g)
    assert pt.is_ancestor(c["a"][:7], c["d"][:7], g)
    assert not pt.is_ancestor(c["b"], c["a"], g)  # ters yon ata degil
    assert pt.is_ancestor(c["a"], c["a"], g)  # kendisi (git ile ayni)


def test_not_ancestor_on_diverged_branches(repo):
    _, c, g = repo
    assert not pt.is_ancestor(c["s"], c["c"], g)
    assert not pt.is_ancestor(c["c"], c["s"], g)


def test_merge_commit_reaches_both_parents(repo):
    _, c, g = repo
    assert len(g[c["m"]]) == 2
    assert pt.is_ancestor(c["s"], c["m"], g) and pt.is_ancestor(c["c"], c["m"], g)
    assert pt.is_ancestor(c["s"], c["d"], g)  # yan dal birlesme uzerinden


def test_invalid_or_unknown_sha_is_false(repo):
    _, c, g = repo
    for bad in ("", "zzzz", "abc", "0" * 40, "deadbeef", "HEAD", "main", c["a"][:3]):
        assert not pt.is_ancestor(bad, c["d"], g)
        assert not pt.is_ancestor(c["a"], bad, g)


def test_equals_git_merge_base_exhaustively(repo):
    path, c, g = repo
    for x, y in itertools.product(c.values(), repeat=2):
        r = subprocess.run(["git", "-C", str(path), "merge-base", "--is-ancestor", x, y])
        assert pt.is_ancestor(x, y, g) == (r.returncode == 0), (x, y)


def test_git_allows_rev_list_but_not_writes():
    with pytest.raises(ValueError):
        pt.git("push")
    with pytest.raises(ValueError):
        pt.git("merge-base", "a", "b")


# --- gercek depo: #921 kod commit'i ve yonetici Fix'leri (depo gecmisi yoksa atlanir) ---
def _real_graph():
    try:
        return pt.parent_map()
    except Exception:  # pragma: no cover
        pytest.skip("depo gecmisi yok")


def test_rule_921_points_to_code_commit():
    rules = {fix: sha for fix, sha, _ in pt.RULES}
    assert rules["#921"] == "899a52e"
    g = _real_graph()
    if pt.full_sha("899a52e", g) is None:
        pytest.skip("899a52e yok")
    assert pt.resolve_commit("899a52e").startswith("899a52e")


def test_real_repo_equals_merge_base_for_rules():
    g = _real_graph()
    shas = [s for _, s, _ in pt.RULES if pt.full_sha(s, g)][:25]
    if len(shas) < 2:
        pytest.skip("yeterli kural commit'i yok")
    head = pt.full_sha(shas[-1], g)
    for s in shas:
        r = subprocess.run(["git", "-C", str(pt.ROOT), "merge-base", "--is-ancestor", s, head])
        assert pt.is_ancestor(s, head, g) == (r.returncode == 0), s
