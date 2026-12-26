"""Fix #844: README'nin anlattigi yerel sertifika betigi kapsayicida kosulur (qarax/qarax kesitleri)."""
import pytest

from backend.services import documented_certs_retry as rule

LOG = ['{"msg":"Failed to load the node TLS files: failed to read /etc/qarax/node-tls/ca-cert.pem: No such file or directory '
       '(os error 2)"}', "[ERROR] Application process exited unexpectedly (Exit code: 1)."]
README = """```bash
scripts/gen-node-tls.sh ./node-tls 10.0.0.42 node-02.example.com

# Control plane
install -d -m 700 /etc/qarax/node-tls
cp node-tls/control-plane/* /etc/qarax/node-tls/

ssh root@10.0.0.42 'install -d -m 700 /etc/qarax-node/tls'
scp node-tls/nodes/10.0.0.42/* root@10.0.0.42:/etc/qarax-node/tls/
```
"""
SVC = {"run_command": 'docker run --rm -v "C:/x:/app" -w /app rust:1 sh -c "cargo run"'}


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "gen-node-tls.sh").write_text("openssl genpkey", encoding="utf-8")
    (tmp_path / "README.md").write_text(README, encoding="utf-8")
    return tmp_path


def test_documented_steps_run_once_in_a_temporary_folder(repo):
    run = {}
    command = rule.plan_retry(run, LOG, SVC, repo)["run_command"]
    assert command.endswith(
        'sh -c "(mkdir -p /tmp/rr-certs && cd /tmp/rr-certs && sh /app/scripts/gen-node-tls.sh ./node-tls 10.0.0.42 '
        'node-02.example.com && install -d -m 700 /etc/qarax/node-tls && cp node-tls/control-plane/* /etc/qarax/node-tls/) '
        '&& cargo run"')
    assert rule.plan_retry(run, LOG, SVC, repo) is None


@pytest.mark.parametrize("change", ["other_dir", "in_repo", "no_openssl", "no_script", "no_copy", "unsafe", "native"])
def test_without_the_evidence_nothing_changes(repo, change):
    log, svc, readme = LOG, SVC, repo / "README.md"
    if change == "other_dir":
        log = [LOG[0].replace("/etc/qarax/node-tls", "/etc/ssl/x")]
    elif change == "in_repo":
        log = [LOG[0].replace("/etc/qarax/node-tls", "/app/certs")]
    elif change == "no_openssl":
        (repo / "scripts" / "gen-node-tls.sh").write_text("curl x", encoding="utf-8")
    elif change == "no_script":
        (repo / "scripts" / "gen-node-tls.sh").unlink()
    elif change == "no_copy":
        readme.write_text(README.replace("cp node", "# cp node"), encoding="utf-8")
    elif change == "unsafe":
        readme.write_text(README.replace("./node-tls 10.0.0.42 node", "./node-tls; rm -rf / node"), encoding="utf-8")
    else:
        svc = {"run_command": "cargo run"}
    assert rule.plan_retry({}, log, svc, repo) is None
