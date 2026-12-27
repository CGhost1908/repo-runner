"""Fix #880: yarim silinmis klon (bos `.git`) kullanilmaz, dongu noktali adlari siler (coredns/coredns.io 66ba566)."""
import os

import pytest

from backend.services import repo_manager as rm
from tools.trials import loop


def _half_removed(tmp_path):
    clone = tmp_path / "coredns_io"
    (clone / ".git").mkdir(parents=True)
    (clone / "layouts").mkdir()
    return clone


def test_half_removed_clone_is_not_used_and_is_kept_aside(tmp_path):
    clone = _half_removed(tmp_path)
    assert rm._is_usable_clone(clone) is False
    rm._set_aside_half_removed(clone)
    assert not clone.exists() and [p.name.split("-")[0] for p in tmp_path.iterdir()] == ["coredns_io.half"]


@pytest.mark.parametrize("entry", ["file", "folder"])
def test_whole_clone_stays(tmp_path, entry):
    clone = tmp_path / "app"
    clone.mkdir()
    if entry == "file":
        (clone / ".git").write_text("gitdir: ../x", encoding="utf-8")
    else:
        (clone / ".git").mkdir()
        (clone / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
    rm._set_aside_half_removed(clone)
    assert clone.exists() and rm._is_usable_clone(clone)


def test_trial_loop_removes_names_ending_with_a_dot(tmp_path, monkeypatch):
    clone = _half_removed(tmp_path)
    odd = f"{clone}\\public\\posts." if os.name == "nt" else f"{clone}/public/posts."
    os.makedirs(f"\\\\?\\{odd}" if os.name == "nt" else odd)
    monkeypatch.setattr(loop, "WORKSPACE", tmp_path)
    loop.remove_tree(clone)
    assert not clone.exists()


def test_workspace_name_matches_the_product():
    assert loop.workspace_name("coredns/coredns.io") == "coredns_io"
