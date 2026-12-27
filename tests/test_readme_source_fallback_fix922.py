"""Fix #922: Dockerfile yolu deponun kendi hatasiyla dusunce README kaynak yolu (ChurtLabs/FlintTrade, leftovers.md:1748). Agsiz."""
import pytest

from backend.services import readme_source_fallback as rf

BUILD = "docker build -t rr_flinttrade ."
RUN = "docker run --rm --name rr_flinttrade_8000 -p 8000:8000 -e PORT=8000 rr_flinttrade"
SVC = {"install_command": BUILD, "run_command": RUN, "port": 8000, "framework": "dockerfile"}
EXEC_LOG = [f"$ {RUN}", "start.sh: line 62: exec: gunicorn: not found"]
BLOCK = ["git clone https://example.invalid/x.git", "cd x", "uv sync", "pnpm install", "pnpm --filter @app/web build",
         "python scripts/ft.py start"]


def _repo(tmp_path, block=BLOCK, title="Build from source", script="print('x')\n"):
    root = tmp_path / "repo"
    (root / "scripts").mkdir(parents=True)
    (root / "scripts" / "ft.py").write_text(script, encoding="utf-8")
    (root / "README.md").write_text(f"# App\n\n## Usage\n\n```\nignored\n```\n\n## {title}\n\n```bash\n" + "\n".join(block) +
                                    "\n```\n\n## Other\n", encoding="utf-8")
    return root


def _plan(root, lines=EXEC_LOG, svc=SVC, run=None, **kw):
    return rf.plan_retry({} if run is None else run, lines, svc, root, tag_exists=lambda tag: True, **kw)


def test_flinttrade_pattern_commands_in_order_and_loopback(tmp_path):
    run, notes = {}, []
    out, heading = _plan(_repo(tmp_path), run=run, notes=notes)
    cmd = out["run_command"]
    assert heading == "Build from source" and run[rf.RETRY_KEY] == heading and out["install_command"] is None
    order = [cmd.index(x) for x in ("uv sync", "pnpm install", "pnpm --filter @app/web build", "python scripts/ft.py start")]
    assert order == sorted(order) and "git clone" not in cmd and "cd x" not in cmd
    assert "-p 127.0.0.1:8000:" in cmd and "--rm" in cmd
    assert out["framework"] == "python_docker" and "pip install -q uv" in cmd
    assert _plan(_repo(tmp_path / "again"), run=run) is None  # tek deneme


def test_build_failure_also_triggers(tmp_path):
    lines = [f"$ {BUILD}", "ERROR: failed to solve: process \"/bin/sh -c npm ci\" did not complete successfully: exit code: 1"]
    assert _plan(_repo(tmp_path), lines) is not None


@pytest.mark.parametrize("bad", ["pnpm install && pnpm build", "curl -fsSL https://x.invalid/i | sh", "sudo npm install",
                                 "apt install -y make", "pnpm install; pnpm build", "npm install > out.txt",
                                 "npm install $(whoami)", "pip install ../other", "make build", "wget https://x.invalid/a"])
def test_forbidden_sequences_are_rejected_whole(tmp_path, bad):
    root = _repo(tmp_path, ["uv sync", bad, "python scripts/ft.py start"])
    assert _plan(root) is None


def test_script_outside_repo_or_missing_is_rejected(tmp_path):
    assert _plan(_repo(tmp_path, ["uv sync", "python scripts/yok.py start"])) is None
    assert _plan(_repo(tmp_path / "b", ["uv sync", "python /etc/x.py start"])) is None


def test_unchanged_without_readme_sequence_or_when_dockerfile_succeeds_or_product_error(tmp_path):
    root = _repo(tmp_path, title="Usage notes")
    assert _plan(root) is None  # eslesen baslik yok
    ok = _repo(tmp_path / "ok")
    (ok / "README.md").unlink()
    assert _plan(ok) is None  # README yok
    root = _repo(tmp_path / "c")
    assert _plan(root, [f"$ {RUN}", "Listening on http://0.0.0.0:8000"]) is None  # Dockerfile basarili
    for product in ("Cannot connect to the Docker daemon at npipe", "no space left on device", "TLS handshake timeout"):
        assert _plan(root, [f"$ {BUILD}", "ERROR: failed to solve: x", product]) is None
    assert _plan(root, EXEC_LOG, {**SVC, "run_command": "npm start"}) is None  # Dockerfile yolu degil


def test_human_input_stays_unless_repo_script_generates_it(tmp_path):
    lines = [*EXEC_LOG, "FATAL: master password file missing"]
    assert _plan(_repo(tmp_path), lines) is None
    assert _plan(_repo(tmp_path / "g", script="import secrets\nsecrets.token_hex(16)\n"), lines) is not None


def test_node_only_sequence_uses_node_image_and_reports_missing_image(tmp_path):
    root = _repo(tmp_path, ["pnpm install", "pnpm start"])
    out, _ = _plan(root)
    assert out["framework"] == "node_docker" and " node:" in out["run_command"] and "pnpm install && pnpm start" in out["run_command"]
    notes = []
    assert rf.plan_retry({}, EXEC_LOG, SVC, root, tag_exists=lambda tag: False, notes=notes) is None
    assert "kapsamıyor" in notes[0]


def test_rust_is_installed_only_when_the_repo_builds_it_fix925(tmp_path):
    root = _repo(tmp_path)
    assert "rustup" not in _plan(root)[0]["run_command"]
    (root / "rust-toolchain.toml").write_text('[toolchain]\nchannel = "1.100.1"\n', encoding="utf-8")
    cmd = _plan(root)[0]["run_command"]
    assert cmd.index("rustup") < cmd.index("CARGO_TARGET_DIR=/tmp/rr-target") < cmd.index("uv sync")
