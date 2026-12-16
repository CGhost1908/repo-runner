"""Fix #123: pnpm/yarn PATH'te yoksa betik icindeki ic cagrilar icin corepack shim'leri."""
import os

from backend.services import node_pm


def _which(present):
    return lambda name: f"/bin/{name}" if name in present else None


def test_shims_created_when_pnpm_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(node_pm.shutil, "which", _which({"corepack", "node"}))
    d = node_pm.corepack_shim_dir(tmp_path / "shims")
    names = sorted(p.name for p in d.iterdir())
    assert 'exec corepack pnpm "$@"' in (d / "pnpm").read_text(encoding="utf-8")  # Git Bash / POSIX
    if os.name == "nt":
        assert names == ["pnpm", "pnpm.cmd", "yarn", "yarn.cmd"]
        assert "corepack pnpm %*" in (d / "pnpm.cmd").read_text(encoding="utf-8")
    else:
        assert names == ["pnpm", "yarn"]


def test_no_shims_when_tools_present_or_no_corepack(tmp_path, monkeypatch):
    monkeypatch.setattr(node_pm.shutil, "which", _which({"corepack", "pnpm", "yarn"}))
    assert node_pm.corepack_shim_dir(tmp_path / "a") is None
    monkeypatch.setattr(node_pm.shutil, "which", _which(set()))
    assert node_pm.corepack_shim_dir(tmp_path / "b") is None


def test_with_corepack_shims_prepends_once_without_mutating(tmp_path, monkeypatch):
    monkeypatch.setattr(node_pm, "corepack_shim_dir", lambda base=None: tmp_path)
    env = {"PATH": "C:/x"}
    out = node_pm.with_corepack_shims(env)
    assert out["PATH"] == f"{tmp_path}{os.pathsep}C:/x"
    assert env == {"PATH": "C:/x"}
    assert node_pm.with_corepack_shims(out) == out
