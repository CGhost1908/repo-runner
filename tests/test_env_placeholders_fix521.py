"""Fix #521/#522: sablondaki gecersizligi kesin yer tutucular `.env`e etkin satir olarak yazilmaz."""
from backend.api import routes
from backend.services import env_placeholders, sidecars

# Shmakov/Honeypot .env.example kesiti
HONEYPOT = """HONEYPOT_SERVER__HTTP_PORT=80
# TLS (optional)
HONEYPOT_SERVER__TLS_CERT=/path/to/cert.pem
HONEYPOT_SERVER__TLS_KEY=/path/to/key.pem
HONEYPOT_DATABASE__URL=honeypot.db
"""
# DFE-Digital/early-years-foundation-recovery .env.example kesiti
RAILS = "RAILS_ENV=test\nRAILS_MASTER_KEY=xxxxxxxxxxxxxxxx\nBOT_TOKEN=bot\n"


def _provision(tmp_path, text):
    (tmp_path / ".env.example").write_text(text, encoding="utf-8")
    logs = []
    routes._sync_env_vars_to_files([tmp_path], {}, log_cb=logs.append, repo_root=tmp_path)
    return sidecars.read_dotenv(tmp_path / ".env"), logs


def test_certificate_paths_that_exist_nowhere_do_not_turn_tls_on(tmp_path):
    env, logs = _provision(tmp_path, HONEYPOT)
    assert env == {"HONEYPOT_SERVER__HTTP_PORT": "80", "HONEYPOT_DATABASE__URL": "honeypot.db"}
    assert any("HONEYPOT_SERVER__TLS_CERT, HONEYPOT_SERVER__TLS_KEY" in x for x in logs)


def test_malformed_rails_master_key_is_not_used(tmp_path):
    env, _ = _provision(tmp_path, RAILS)
    assert env == {"RAILS_ENV": "test", "BOT_TOKEN": "bot"}


def test_real_values_and_other_paths_stay(tmp_path):
    text = ("RAILS_MASTER_KEY=0123456789abcdef0123456789abcdef\nUPLOAD_DIR=/path/to/uploads\n"
            "TLS_CERT=certs/dev.pem\nRAILS_MASTER_KEY_FILE=x\nSSL_CERT=\n")
    assert env_placeholders.neutralize(text) == (text, [])


def test_existing_env_file_is_never_rewritten(tmp_path):
    (tmp_path / ".env").write_text("TLS_CERT=/path/to/cert.pem\n", encoding="utf-8")
    _provision(tmp_path, HONEYPOT)
    assert (tmp_path / ".env").read_text(encoding="utf-8") == "TLS_CERT=/path/to/cert.pem\n"
