"""Fix #218: .gitignore'daki, diskte olmayan cikti dizinine yazan tek kod uretim betigi baslatmadan once calisir
(Nerimity/nerimity-server `proto:gen` -> src/generated). Belirsizlikte komut birebir ayni kalir."""
import json
from pathlib import Path

from backend.services.detector import StackDetector
from backend.services import node_codegen

GEN = "proto-loader-gen-types --keepCase --outDir=src/generated ./proto/socket.proto"


def _w(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _run(root: Path, scripts, gitignore="node_modules\nsrc/generated\n", lock="pnpm-lock.yaml", files=()):
    _w(root / "package.json", {"name": "app", "scripts": scripts, "dependencies": {"express": "4"}})
    (root / lock).write_text("", encoding="utf-8")
    if gitignore is not None:
        _w(root / ".gitignore", gitignore)
    for f in files:
        _w(root / f, "x")
    return StackDetector()._inspect_package_json(root / "package.json", 3000)["run_command"]


BASE = {"dev": "node server.js"}


def _plain(root):
    return _run(root / "plain", BASE)


def test_ignored_missing_output_runs_codegen_first(tmp_path):
    cmd = _run(tmp_path, {**BASE, "proto:gen": GEN})
    assert "(pnpm run proto:gen || echo WARNING: codegen script proto:gen failed) && " in cmd
    assert cmd.endswith(" && " + _plain(tmp_path))  # ortam atamasi (PORT=) uygulama komutunda kalir, alt kabuktan once degil


def test_npm_and_yarn_forms(tmp_path):
    assert "(npm run proto:gen ||" in _run(tmp_path / "a", {**BASE, "proto:gen": GEN}, lock="package-lock.json")
    assert "(yarn run proto:gen ||" in _run(tmp_path / "b", {**BASE, "proto:gen": GEN}, lock="yarn.lock")


def test_output_not_ignored_or_already_generated_keeps_command(tmp_path):
    base = _plain(tmp_path)
    assert _run(tmp_path / "a", {**BASE, "proto:gen": GEN}, gitignore="node_modules\n") == base
    assert _run(tmp_path / "b", {**BASE, "proto:gen": GEN}, gitignore=None) == base
    assert _run(tmp_path / "c", {**BASE, "proto:gen": GEN}, files=["src/generated/x.ts"]) == base


def test_negation_in_gitignore_is_uncertain(tmp_path):
    assert _run(tmp_path, {**BASE, "proto:gen": GEN}, gitignore="src/generated\n!src/generated/keep\n") == _plain(tmp_path)


def test_two_candidates_or_unsafe_body_keep_command(tmp_path):
    base = _plain(tmp_path)
    two = {**BASE, "proto:gen": GEN, "gen:api": "openapi --output=src/generated ./a.yaml"}
    assert _run(tmp_path / "a", two) == base
    assert _run(tmp_path / "b", {**BASE, "proto:gen": GEN + " && rm -rf x"}) == base
    assert _run(tmp_path / "c", {**BASE, "proto:gen": "gen --outDir=../outside"}, gitignore="outside\n") == base
    assert _run(tmp_path / "d", {**BASE, "proto:gen": "gen --outDir=/abs/dir"}) == base
    assert _run(tmp_path / "e", {**BASE, "proto:gen": "protoc a.proto"}) == base  # acik cikti dizini yok


def test_lifecycle_already_calls_script_keeps_command(tmp_path):
    base = _plain(tmp_path)
    assert _run(tmp_path / "a", {**BASE, "proto:gen": GEN, "postinstall": "pnpm run proto:gen"}) == base
    assert _run(tmp_path / "b", {**BASE, "proto:gen": GEN, "predev": "npm run proto:gen"}) == base


def test_non_generator_script_names_are_ignored(tmp_path):
    assert _run(tmp_path, {**BASE, "types": "tsc --outDir=src/generated"}) == _plain(tmp_path)


def test_gitignore_matcher():
    assert node_codegen._gitignored("src/generated", "/src/generated/\n")
    assert node_codegen._gitignored("src/generated", "src/*\n")
    assert node_codegen._gitignored("a/b", "a\n")
    assert not node_codegen._gitignored("a/b", "c\n")
    assert not node_codegen._gitignored("a/b", "a\n!a/b\n")


def test_keep_file_negation_does_not_make_it_uncertain():
    assert node_codegen._gitignored("app/assets/builds", "/app/assets/builds/*\n!/app/assets/builds/.keep\n")
