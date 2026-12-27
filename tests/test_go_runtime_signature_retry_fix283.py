"""Fix #283: Go runtime-internals signature in the build log -> ONE retry on golang:1.X from go.mod; otherwise unchanged."""
import pytest

from backend.services import polyglot

CMD = "docker run --rm -p 8080:8080 golang:1 sh -c 'go run .'"
SIG = "../mod/sonic@v1.14.1/x.go:12:3: undefined: GoMapIterator"


def _repo(tmp_path, gomod="module x\n\ngo 1.22\n"):
    if gomod is not None:
        (tmp_path / "go.mod").write_text(gomod, encoding="utf-8")
    return tmp_path


def _plan(tmp_path, lines, run=None, exists=lambda image: True, cmd=CMD):
    run = {} if run is None else run
    return run, polyglot.plan_go_runtime_retry(run, lines, {"run_command": cmd, "port": 8080}, tmp_path, exists)


def test_signature_and_tag_retry_on_gomod_version(tmp_path):
    seen = []
    run, out = _plan(_repo(tmp_path), ["ok", SIG], exists=lambda i: seen.append(i) or True)
    assert out[1] == "golang:1.22" and "golang:1.22 sh" in out[0]["run_command"] and "golang:1 " not in out[0]["run_command"]
    assert seen == ["golang:1.22"] and run[polyglot.GO_RUNTIME_RETRY_KEY] == "golang:1.22"


@pytest.mark.parametrize("line", [
    "undefined: GoMapIterator",
    "x.go:3:1: undefined: runtime.mapiterinit",
    "link: invalid reference to runtime.mapiterinit",
    "//go:linkname foo: undefined: bar",
])
def test_signature_examples(line):
    assert polyglot.go_runtime_signature([line])


def test_no_signature_is_unchanged(tmp_path):
    run, out = _plan(_repo(tmp_path), ["main.go:5: undefined: foo", "build failed"])
    assert out is None and run == {}


def test_missing_tag_is_unchanged(tmp_path):
    run, out = _plan(_repo(tmp_path), [SIG], exists=lambda i: False)
    assert out is None and run == {}


def test_no_gomod_version_is_unchanged(tmp_path):
    assert _plan(_repo(tmp_path, "module x\n"), [SIG])[1] is None
    assert _plan(_repo(tmp_path, None), [SIG])[1] is None


def test_retry_happens_once(tmp_path):
    repo = _repo(tmp_path)
    run, first = _plan(repo, [SIG])
    assert first is not None
    _, second = _plan(repo, [SIG], run=run)
    assert second is None
    # the retried command no longer uses the default image either
    assert _plan(repo, [SIG], cmd=first[0]["run_command"])[1] is None


def test_docker_manifest_failure_means_missing(monkeypatch):
    def boom(*a, **k):
        raise OSError("no docker")
    monkeypatch.setattr(polyglot.subprocess, "run", boom)
    assert polyglot.docker_manifest_exists("golang:1.22") is False
