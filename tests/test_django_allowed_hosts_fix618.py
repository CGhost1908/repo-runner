"""Fix #618: ortamdan okunan ALLOWED_HOSTS localhost'u icermiyorsa yerel kosuya eklenir (agsiz)."""
import pytest

from backend.api import routes
from backend.services import django_allowed_hosts

RUN = "python manage.py runserver 0.0.0.0:8301"


def _repo(root, setting, env):
    (root / "config" / "settings").mkdir(parents=True)
    (root / "manage.py").write_text("", encoding="utf-8")
    (root / "config" / "settings" / "base.py").write_text(f"DEBUG = False\n{setting}\n", encoding="utf-8")
    (root / ".env").write_text(env, encoding="utf-8")
    return root


def test_launch_env_allows_localhost_when_the_template_leaves_it_empty(tmp_path):
    # bitmakerla/estela base.py:97 + .env.example `DJANGO_ALLOWED_HOSTS=`; gunluk: "GET / HTTP/1.1" 400 143
    repo = _repo(tmp_path, 'ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS").split(",")', "DJANGO_ALLOWED_HOSTS=\n")
    _, env = routes._prepare_python_cmd_and_env(RUN, repo, repo, None, {})
    assert env["DJANGO_ALLOWED_HOSTS"] == "localhost,127.0.0.1"
    _, env = routes._prepare_python_cmd_and_env(RUN, repo, repo, None, {"DJANGO_ALLOWED_HOSTS": ""})
    assert env["DJANGO_ALLOWED_HOSTS"] == "localhost,127.0.0.1"
    _, env = routes._prepare_python_cmd_and_env(RUN, repo, repo, None, {"DJANGO_ALLOWED_HOSTS": "mine"})
    assert env["DJANGO_ALLOWED_HOSTS"] == "mine"
    assert (repo / ".env").read_text(encoding="utf-8") == "DJANGO_ALLOWED_HOSTS=\n"


@pytest.mark.parametrize("setting,env,expected", [
    ('ALLOWED_HOSTS = os.environ.get("HOSTS", "").split(",")', "HOSTS=example.com\n", {"HOSTS": "example.com,localhost,127.0.0.1"}),
    ('ALLOWED_HOSTS = env.list("HOSTS")', "HOSTS=\n", {"HOSTS": "localhost,127.0.0.1"}),
    ('ALLOWED_HOSTS = env.list("HOSTS")', "HOSTS=localhost\n", {}),
    ('ALLOWED_HOSTS = env.list("HOSTS")', "HOSTS=*\n", {}),
    ('ALLOWED_HOSTS = env.list("HOSTS", default=["*"])', "", {}),                 # ad hic yazilmamis: koddaki varsayilan gecerli
    ('ALLOWED_HOSTS = json.loads(os.environ["HOSTS"])', "HOSTS=[]\n", {}),        # virgullu liste degil
    ('ALLOWED_HOSTS = os.environ.get("HOSTS", "").split(" ")', "HOSTS=\n", {}),
    ('# ALLOWED_HOSTS = env.list("HOSTS")', "HOSTS=\n", {}),
])
def test_only_comma_lists_without_a_local_name_change(tmp_path, setting, env, expected):
    repo = _repo(tmp_path, setting, env)
    assert django_allowed_hosts.values(RUN.split(), repo, repo) == expected
    assert django_allowed_hosts.values(["python", "app.py"], repo, repo) == {}
