"""polyglot.py saf yardimcilari: _needs_linux, dockerfile_needs_prebuilt, infer_app_port uc degerleri,
_toml, _crate_bins, _needs_c_noerror, _hugo_image. Yalniz tmp_path + monkeypatch; ag/docker yok."""
import os
import types

import pytest

from backend.services import polyglot
from backend.services.env_manager import EnvManager


def _fake_os(monkeypatch, name):
    monkeypatch.setattr(polyglot, "os", types.SimpleNamespace(name=name, environ=os.environ))


# --- _needs_linux(repo_dir, plan) -----------------------------------------------------------------

def _lock(tmp_path, *names):
    body = "".join(f'[[package]]\nname = "{n}"\nversion = "0.1.0"\n\n' for n in names)
    (tmp_path / "Cargo.lock").write_text("version = 3\n\n" + body)


@pytest.mark.parametrize("crate", ["jemalloc-sys", "tikv-jemalloc-sys", "jemallocator", "nix", "libsystemd", "rocksdb"])
def test_needs_linux_true_for_unix_only_crates_on_windows(tmp_path, monkeypatch, crate):
    _fake_os(monkeypatch, "nt")
    _lock(tmp_path, "serde", crate)
    assert polyglot._needs_linux(tmp_path, {"framework": "rust"}) is True


def test_needs_linux_false_for_portable_lock(tmp_path, monkeypatch):
    _fake_os(monkeypatch, "nt")
    _lock(tmp_path, "serde", "tokio", "nix-compat", "rocksdb-ext")
    assert polyglot._needs_linux(tmp_path, {"framework": "rust"}) is False


@pytest.mark.parametrize("lock_text", [None, ""])
def test_needs_linux_false_for_missing_or_empty_lock(tmp_path, monkeypatch, lock_text):
    _fake_os(monkeypatch, "nt")
    if lock_text is not None:
        (tmp_path / "Cargo.lock").write_text(lock_text)
    assert polyglot._needs_linux(tmp_path, {"framework": "rust"}) is False


def test_needs_linux_false_off_windows_or_non_rust(tmp_path, monkeypatch):
    _lock(tmp_path, "jemalloc-sys")
    _fake_os(monkeypatch, "posix")
    assert polyglot._needs_linux(tmp_path, {"framework": "rust"}) is False
    _fake_os(monkeypatch, "nt")
    assert polyglot._needs_linux(tmp_path, {"framework": "go"}) is False


# --- dockerfile_needs_prebuilt(repo_dir) ----------------------------------------------------------

@pytest.mark.parametrize("dockerfile", [
    "FROM alpine\nCOPY bin/app /app\nCMD [\"/app\"]\n",
    "FROM alpine\nCOPY ./dist/ /srv/\n",
    "FROM alpine\nCOPY --chown=1000:1000 target/release/app /app\n",
    "FROM alpine\nADD build /srv\n",
])
def test_prebuilt_true_when_copying_build_output_without_building(tmp_path, dockerfile):
    (tmp_path / "Dockerfile").write_text(dockerfile)
    assert polyglot.dockerfile_needs_prebuilt(tmp_path) is True


def test_prebuilt_true_for_gitignored_source(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM alpine\nCOPY out/server /server\n")
    (tmp_path / ".gitignore").write_text("# yorum\n!keep\n*.log\n/out/\n")
    assert polyglot.dockerfile_needs_prebuilt(tmp_path) is True


@pytest.mark.parametrize("dockerfile", [
    "FROM golang:1.21 AS build\nRUN go build -o /bin/app .\nFROM alpine\nCOPY --from=build /bin/app /app\n",
    "FROM golang:1.21\nCOPY . .\nRUN go build -o bin/app . \\\n && true\nCOPY bin/app /app\n",
    "FROM node:20\nCOPY . .\nRUN npm run build\nCOPY dist /srv\n",
    "FROM alpine\nCOPY . /src\nCOPY src/ /app/\n",
    "FROM alpine\nCOPY [\"bin/app\", \"/app\"]\n",
])
def test_prebuilt_false_when_built_inside_or_source_only(tmp_path, dockerfile):
    (tmp_path / "Dockerfile").write_text(dockerfile)
    assert polyglot.dockerfile_needs_prebuilt(tmp_path) is False


@pytest.mark.parametrize("dockerfile,gitignore", [(None, None), ("", None), ("", ""), ("FROM alpine\nCOPY app /app\n", "")])
def test_prebuilt_false_for_missing_or_empty_files(tmp_path, dockerfile, gitignore):
    if dockerfile is not None:
        (tmp_path / "Dockerfile").write_text(dockerfile)
    if gitignore is not None:
        (tmp_path / ".gitignore").write_text(gitignore)
    assert polyglot.dockerfile_needs_prebuilt(tmp_path) is False


# --- infer_app_port: bos / bozuk / 0 / aralik disi -------------------------------------------------

def test_infer_app_port_empty_repo_is_none(tmp_path):
    assert polyglot.infer_app_port(tmp_path) is None


def test_infer_app_port_ignores_out_of_range_and_db_literals(tmp_path):
    (tmp_path / "main.go").write_text('listen(":99999")\nport = 80\naddr = ":5432"\nbind 0.0.0.0:6379\n')
    assert polyglot.infer_app_port(tmp_path) is None


def test_infer_app_port_non_numeric_expose_falls_back_to_base_image(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM nginx:1.25\nEXPOSE $PORT\n")
    assert polyglot.infer_app_port(tmp_path) == 80


def test_expose_zero_is_falsy_so_dockerfile_cmds_fall_back_to_requested_port(tmp_path):
    (tmp_path / "Dockerfile").write_text("FROM alpine\nEXPOSE 0\n")
    assert polyglot.infer_app_port(tmp_path) == 0
    _, run = polyglot._dockerfile_cmds(tmp_path, 8111)
    assert "-p 8111:8111" in run and "-e PORT=8111" in run


# --- _toml / _crate_bins --------------------------------------------------------------------------

def test_toml_missing_empty_broken_and_valid(tmp_path):
    p = tmp_path / "Cargo.toml"
    assert polyglot._toml(p) == {}
    p.write_text("")
    assert polyglot._toml(p) == {}
    p.write_text("[package\nname = ")
    assert polyglot._toml(p) == {}
    p.write_text('[package]\nname = "srv"\n')
    assert polyglot._toml(p) == {"package": {"name": "srv"}}


def test_crate_bins_collects_bin_main_and_src_bin_without_duplicates(tmp_path):
    (tmp_path / "src" / "bin").mkdir(parents=True)
    (tmp_path / "src" / "main.rs").write_text("fn main(){}")
    (tmp_path / "src" / "bin" / "tool.rs").write_text("fn main(){}")
    (tmp_path / "src" / "bin" / "api.rs").write_text("fn main(){}")
    manifest = {"package": {"name": "srv"}, "bin": [{"name": "api", "path": "src/bin/api.rs"}, {"path": "x.rs"}]}
    assert polyglot._crate_bins(tmp_path, manifest) == ["api", "srv", "tool"]


def test_crate_bins_empty_manifest_and_dir(tmp_path):
    assert polyglot._crate_bins(tmp_path, {}) == []


# --- _needs_c_noerror -----------------------------------------------------------------------------

def test_needs_c_noerror_branches(tmp_path, monkeypatch):
    monkeypatch.delenv("CFLAGS", raising=False)
    assert polyglot._needs_c_noerror(tmp_path) is False          # Cargo.lock yok
    (tmp_path / "Cargo.lock").write_text("")
    assert polyglot._needs_c_noerror(tmp_path) is False          # bos kilit
    _lock(tmp_path, "serde", "openssl-sys")
    assert polyglot._needs_c_noerror(tmp_path) is True
    (tmp_path / "Dockerfile").write_text("ENV CFLAGS=-O2\n")
    assert polyglot._needs_c_noerror(tmp_path) is False          # repo zaten CFLAGS veriyor
    (tmp_path / "Dockerfile").unlink()
    monkeypatch.setenv("CFLAGS", "")
    assert polyglot._needs_c_noerror(tmp_path) is False          # ortamda tanimli (bos da olsa)


# --- _hugo_image ----------------------------------------------------------------------------------

@pytest.mark.parametrize("date,image", [
    ("2019-04-01T00:00:00Z", "hugomods/hugo:exts-0.111.3"),
    ("2022-12-31", "hugomods/hugo:exts-0.111.3"),
    ("2023-06-01", "hugomods/hugo:exts-0.120.4"),
    ("2024-01-01", "hugomods/hugo:exts"),
    (None, "hugomods/hugo:exts"),
])
def test_hugo_image_by_commit_year(tmp_path, monkeypatch, date, image):
    monkeypatch.setattr(EnvManager, "repo_commit_date", staticmethod(lambda repo_dir: date))
    assert polyglot._hugo_image(tmp_path) == image
